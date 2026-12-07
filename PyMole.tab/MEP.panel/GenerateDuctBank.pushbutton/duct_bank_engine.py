# -*- coding: utf-8 -*-
"""
P13 Duct Bank Automation Engine v3.0
Shared Core Engine for GenerateDuctBank and RecheckAll
- Supports unlimited Systems (LV, ELV, LT, ICT, MV-A, MV-B, FIBER, + Custom)
- Supports 3 Cross-Section Layout Modes: grid / layers (mixed sizes like MV) / coords
- Bottom-Aligned Conduits (v_from_bottom_mm) & Bottom-Flush Spacers (botDiff = 0mm)
- Point-Based Unhosted (ROAD LEVEL) + Optional Line-Based Spacer Mode + Perforated DirectShape Fallback
- Cascading Config (Built-in -> External Project Config -> User Custom Config)
- Learn From Sample Duct + CSV (Excel) Import / Export + CNT Parameter Inheritance
Compatible with IronPython 2.7 & CPython 3 on Autodesk Revit 2020 - 2026+
"""

import os
import re
import csv
import sys
import json
import math
import codecs

import clr
clr.AddReference("System")
clr.AddReference("System.Core")
from System.Collections.Generic import List

from pyrevit import DB

# Exact conversion factor: 1 foot = 304.8 mm
MM_TO_FEET = 1.0 / 304.8
FEET_TO_MM = 304.8
GUID_PARAM_NAME = "ParentDuct_GUID"
COMMENT_PREFIX = "DuctBankHost:"
CFG_MARKER = "|Cfg:"

SPACER_CATEGORIES = [
    DB.BuiltInCategory.OST_ElectricalEquipment,
    DB.BuiltInCategory.OST_GenericModel,
    DB.BuiltInCategory.OST_ElectricalFixtures,
    DB.BuiltInCategory.OST_SpecialityEquipment,
    DB.BuiltInCategory.OST_StructuralFraming,
]

DEFAULT_SPACER_SETTINGS = {
    "reference_level_name": "ROAD LEVEL",
    "placement_mode": "point_unhosted",
    "align_z": "bottom_flush",
    "family_keywords": ["spacer block", "spacer", u"หวี", "comb", u"ตัวคั่น"],
    "exclude_keywords": ["line base", "line-base", "linebased", "line_base"],
    "line_based_families": [
        "g-ELE_Spacer Block Line Base",
        "g-ELE_FIBER_Spacer Block Line Base 110mm",
        "g-ELE_FIBER_Spacer Block Line Base",
    ],
    "rotation_offset_deg": 0.0,
    "auto_detect_rotation": True,
    "default_thickness_mm": 100.0,
    "default_width_inset_mm": 50.0,
    "default_top_inset_mm": 25.0,
    "pit_offset_mm": 200.0,
    "bend_offset_mm": 500.0,
    "max_spacing_mm": 2000.0,
    "allow_directshape_fallback": True,
    "directshape_cut_holes": True,
    "auto_connect_bends": True,
    "auto_connect_transitions": True,
    "trim_conduits_to_manhole_wall": True,
    "auto_inherit_cnt_ps": True,
    "preserve_existing_child_params": True,
    "inherit_parameters": [
        "CNT_System Type",
        "CNT_Zone Element",
        "CNT_Remarks",
        "PS_Warnings",
    ],
}

DEFAULT_DIAMETER_ALIASES = {
    "200": [200.0, 203.0, 195.0],
    "160": [160.0, 150.0, 155.0],
    "110": [110.0, 100.0, 103.0],
    "63": [63.0, 65.0, 60.0],
    "50": [50.0, 53.0, 40.0],
}

CSV_COLUMNS = [
    "code",
    "type_name",
    "systems",
    "match_duct_types",
    "width_mm",
    "height_mm",
    "layout_mode",
    "columns",
    "rows",
    "conduit_diameter_mm",
    "pitch_x_mm",
    "pitch_y_mm",
    "v_from_bottom_mm",
    "layers_or_coords_json",
    "spacer_family",
    "spacer_type",
    "use_without_duct_conduit",
    "start_spacer_offset_mm",
    "end_spacer_offset_mm",
    "max_spacer_spacing_mm",
]


# ----------------------------------------------------------------------
# 1. Safe Helpers (Revit 2020 - 2026+ & IPy2/Py3 Compatible)
# ----------------------------------------------------------------------
def get_id_val(elem_or_id):
    if elem_or_id is None:
        return 0
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return elem_or_id.Value
    if hasattr(elem_or_id, "IntegerValue"):
        return elem_or_id.IntegerValue
    try:
        return int(elem_or_id)
    except Exception:
        return str(elem_or_id)


def get_ws_id_val(ws_or_id):
    if ws_or_id is None:
        return None
    if hasattr(ws_or_id, "Id"):
        ws_or_id = ws_or_id.Id
    if hasattr(ws_or_id, "IntegerValue"):
        return ws_or_id.IntegerValue
    if hasattr(ws_or_id, "Value"):
        return int(ws_or_id.Value)
    try:
        return int(ws_or_id)
    except Exception:
        return None


def safe_lower(text):
    if text is None:
        return u""
    try:
        return text.lower()
    except Exception:
        return u""


def safe_upper(text):
    if text is None:
        return u""
    try:
        return text.upper()
    except Exception:
        return u""


def unicode_safe(obj):
    try:
        return u"{}".format(obj)
    except Exception:
        return str(obj)


def has_word_token(text_upper, token_upper):
    if not text_upper or not token_upper:
        return False
    pattern = r"(?<![A-Z])" + re.escape(token_upper) + r"(?![A-Z])"
    return re.search(pattern, text_upper) is not None


def is_duct(element):
    """ตรวจว่าเป็น Rectangular/Round Duct จริง (OST_DuctCurves เท่านั้น — ไม่รวม Duct Fittings!)"""
    if element is None:
        return False
    try:
        if isinstance(element, DB.Mechanical.Duct):
            return True
    except Exception:
        pass
    if not element.Category:
        return False
    try:
        cat_id = get_id_val(element.Category.Id)
        if cat_id == int(DB.BuiltInCategory.OST_DuctCurves):
            return True
    except Exception:
        pass
    return False


def get_duct_dimensions_mm(duct):
    w_ft = 0.0
    h_ft = 0.0
    if hasattr(duct, "Width"):
        try:
            w_ft = duct.Width
        except Exception:
            pass
    if hasattr(duct, "Height"):
        try:
            h_ft = duct.Height
        except Exception:
            pass
    if w_ft <= 0:
        p_w = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        if p_w and p_w.HasValue:
            w_ft = p_w.AsDouble()
    if h_ft <= 0:
        p_h = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if p_h and p_h.HasValue:
            h_ft = p_h.AsDouble()
    if w_ft <= 0:
        for n in [u"Width", u"ความกว้าง", u"Duct Width"]:
            p = duct.LookupParameter(n)
            if p and p.HasValue:
                w_ft = p.AsDouble()
                break
    if h_ft <= 0:
        for n in [u"Height", u"ความสูง", u"Duct Height"]:
            p = duct.LookupParameter(n)
            if p and p.HasValue:
                h_ft = p.AsDouble()
                break
    w_mm = round(w_ft * FEET_TO_MM, 0) if w_ft > 0 else 810.0
    h_mm = round(h_ft * FEET_TO_MM, 0) if h_ft > 0 else 560.0
    return int(w_mm), int(h_mm)


def get_duct_type_name(doc, duct):
    duct_type_elem = doc.GetElement(duct.GetTypeId())
    if not duct_type_elem:
        return u"Unknown"
    p_t = duct_type_elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
    if p_t and p_t.AsString():
        return p_t.AsString()
    return duct_type_elem.Name or u"Unknown"


def get_symbol_names(sym):
    f_name = u""
    t_name = u""
    try:
        if sym.Family:
            f_name = sym.Family.Name or u""
    except Exception:
        pass
    try:
        p_t = sym.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p_t and p_t.AsString():
            t_name = p_t.AsString()
        else:
            t_name = sym.Name or u""
    except Exception:
        pass
    return f_name, t_name


def get_config_dimensions_mm(cfg):
    w = cfg.get("width_mm")
    h = cfg.get("height_mm")
    if w and h:
        return int(round(float(w))), int(round(float(h)))
    text = u"{} {} {}".format(
        cfg.get("type_name", u""),
        cfg.get("duct_type", u""),
        cfg.get("spacer_type", u"")
    )
    m = re.search(r"(\d{3,4})\s*[xX]\s*(\d{3,4})", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


# ----------------------------------------------------------------------
# 2. Cascading Config Storage (Built-in -> External Project -> User Custom)
# ----------------------------------------------------------------------
def get_user_p13_dir():
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    p13_dir = os.path.join(appdata, "pyRevit", "P13")
    if not os.path.isdir(p13_dir):
        try:
            os.makedirs(p13_dir)
        except Exception:
            pass
    return p13_dir


def get_user_custom_config_path():
    return os.path.join(get_user_p13_dir(), "duct_bank_custom.json")


def get_user_settings_path():
    return os.path.join(get_user_p13_dir(), "duct_bank_settings.json")


def load_user_settings():
    path = get_user_settings_path()
    if os.path.isfile(path):
        try:
            with codecs.open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_user_settings(settings_dict):
    path = get_user_settings_path()
    with codecs.open(path, "w", encoding="utf-8") as f:
        json.dump(settings_dict, f, ensure_ascii=False, indent=2)
    return path


def load_custom_config_raw():
    path = get_user_custom_config_path()
    if os.path.isfile(path):
        try:
            with codecs.open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {"version": "3.0.0", "systems": {}, "spacer_settings": {}, "duct_bank_types": []}


def save_custom_config_raw(data):
    path = get_user_custom_config_path()
    with codecs.open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def upsert_custom_profile(profile_dict, system_code=None, system_rule=None):
    """เพิ่มหรืออัปเดต Profile (และ System ใหม่ถ้ามี) ลงใน duct_bank_custom.json"""
    custom = load_custom_config_raw()
    if system_code and system_rule:
        if "systems" not in custom or not isinstance(custom["systems"], dict):
            custom["systems"] = {}
        custom["systems"][system_code] = system_rule

    types_list = custom.get("duct_bank_types", [])
    code_key = safe_lower(profile_dict.get("code", u"")).strip()
    name_key = safe_lower(profile_dict.get("type_name", u"")).strip()

    replaced = False
    for idx, existing in enumerate(types_list):
        ec = safe_lower(existing.get("code", u"")).strip()
        en = safe_lower(existing.get("type_name", u"")).strip()
        if (code_key and ec == code_key) or (name_key and en == name_key):
            types_list[idx] = profile_dict
            replaced = True
            break

    if not replaced:
        types_list.append(profile_dict)

    custom["duct_bank_types"] = types_list
    return save_custom_config_raw(custom), replaced


def delete_custom_profile(code_or_name):
    custom = load_custom_config_raw()
    target = safe_lower(code_or_name).strip()
    orig = custom.get("duct_bank_types", [])
    kept = [
        p for p in orig
        if safe_lower(p.get("code", u"")).strip() != target
        and safe_lower(p.get("type_name", u"")).strip() != target
    ]
    custom["duct_bank_types"] = kept
    save_custom_config_raw(custom)
    return len(orig) - len(kept)


def _merge_config_layer(merged, layer_data, source_label):
    if not isinstance(layer_data, dict):
        return

    if isinstance(layer_data.get("spacer_settings"), dict):
        merged["spacer_settings"].update(layer_data["spacer_settings"])

    # รองรับทั้งคีย์ 'systems' (v3) และ 'system_rules' (v2)
    sys_src = layer_data.get("systems") or layer_data.get("system_rules") or {}
    if isinstance(sys_src, dict):
        for scode, srule in sys_src.items():
            if isinstance(srule, dict):
                base_r = dict(merged["systems"].get(scode, {}))
                base_r.update(srule)
                merged["systems"][scode] = base_r

    if isinstance(layer_data.get("diameter_aliases_mm"), dict):
        merged["diameter_aliases"].update(layer_data["diameter_aliases_mm"])

    layer_types = layer_data.get("duct_bank_types") or layer_data.get("profiles") or []
    for item in layer_types:
        if not isinstance(item, dict):
            continue
        p = dict(item)
        p["_source"] = source_label
        code_k = safe_lower(p.get("code", u"")).strip()
        name_k = safe_lower(p.get("type_name", u"")).strip()
        key = code_k or name_k
        if not key:
            continue
        merged["_profile_map"][key] = p
        if key not in merged["_profile_order"]:
            merged["_profile_order"].append(key)


def load_config_database(base_dir=None):
    """
    โหลดฐานข้อมูลแบบ Cascading 3 ชั้น:
    1. Built-in duct_bank_config.json (มาตรฐาน v3 ครบ 7 ระบบ)
    2. External Project Config JSON (ถ้าผู้ใช้ตั้งค่าชี้ไป Server/ACC)
    3. User Custom Config (%APPDATA%\\pyRevit\\P13\\duct_bank_custom.json) + User Settings
    """
    if base_dir is None:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    candidates = [
        os.path.join(base_dir, "duct_bank_config.json"),
        os.path.join(base_dir, "..", "GenerateDuctBank.pushbutton", "duct_bank_config.json"),
    ]
    builtin_path = None
    for c in candidates:
        nc = os.path.normpath(c)
        if os.path.isfile(nc):
            builtin_path = nc
            break

    if not builtin_path:
        raise IOError(u"ไม่พบไฟล์ duct_bank_config.json ที่:\n{}".format(base_dir))

    with codecs.open(builtin_path, "r", encoding="utf-8") as f:
        builtin_data = json.load(f)

    merged = {
        "spacer_settings": dict(DEFAULT_SPACER_SETTINGS),
        "systems": {},
        "diameter_aliases": dict(DEFAULT_DIAMETER_ALIASES),
        "_profile_map": {},
        "_profile_order": [],
        "loaded_sources": [builtin_path],
    }
    _merge_config_layer(merged, builtin_data, "built-in")

    # Layer 2: External Project Config
    user_settings = load_user_settings()
    proj_cfg_path = user_settings.get("project_config_path", "")
    if proj_cfg_path and os.path.isfile(proj_cfg_path):
        try:
            with codecs.open(proj_cfg_path, "r", encoding="utf-8") as f:
                proj_data = json.load(f)
            _merge_config_layer(merged, proj_data, "project")
            merged["loaded_sources"].append(proj_cfg_path)
        except Exception:
            pass

    # Layer 3: User Custom Config
    custom_path = get_user_custom_config_path()
    if os.path.isfile(custom_path):
        try:
            with codecs.open(custom_path, "r", encoding="utf-8") as f:
                custom_data = json.load(f)
            _merge_config_layer(merged, custom_data, "custom")
            merged["loaded_sources"].append(custom_path)
        except Exception:
            pass

    # Apply explicit user setting overrides from UI (duct_bank_settings.json)
    if user_settings.get("placement_mode"):
        merged["spacer_settings"]["placement_mode"] = user_settings["placement_mode"]
    if user_settings.get("reference_level_name"):
        merged["spacer_settings"]["reference_level_name"] = user_settings["reference_level_name"]
    if "auto_connect_bends" in user_settings:
        merged["spacer_settings"]["auto_connect_bends"] = bool(user_settings["auto_connect_bends"])
    if "auto_connect_transitions" in user_settings:
        merged["spacer_settings"]["auto_connect_transitions"] = bool(user_settings["auto_connect_transitions"])
    if "trim_conduits_to_manhole_wall" in user_settings:
        merged["spacer_settings"]["trim_conduits_to_manhole_wall"] = bool(user_settings["trim_conduits_to_manhole_wall"])
    if "auto_inherit_cnt_ps" in user_settings:
        merged["spacer_settings"]["auto_inherit_cnt_ps"] = bool(user_settings["auto_inherit_cnt_ps"])
    if "preserve_existing_child_params" in user_settings:
        merged["spacer_settings"]["preserve_existing_child_params"] = bool(user_settings["preserve_existing_child_params"])
    if isinstance(user_settings.get("preserve_parameters"), list) and user_settings["preserve_parameters"]:
        merged["spacer_settings"]["inherit_parameters"] = [
            unicode_safe(x).strip() for x in user_settings["preserve_parameters"] if unicode_safe(x).strip()
        ]

    ordered_types = [merged["_profile_map"][k] for k in merged["_profile_order"]]
    by_type_name = {}
    by_code = {}
    for item in ordered_types:
        tn = safe_lower(item.get("type_name", u"")).strip()
        cd = safe_lower(item.get("code", u"")).strip()
        if tn:
            by_type_name[tn] = item
        if cd:
            by_code[cd] = item

    return {
        "types": ordered_types,
        "by_type_name": by_type_name,
        "by_code": by_code,
        "systems": merged["systems"],
        "spacer_settings": merged["spacer_settings"],
        "user_settings": user_settings,
        "diameter_aliases": merged["diameter_aliases"],
        "path": builtin_path,
        "custom_path": custom_path,
        "project_path": proj_cfg_path,
        "loaded_sources": merged["loaded_sources"],
    }


def resolve_spacer_spacing_rules(config_data, system_code, cfg_cache):
    """
    คำนวณค่าระยะหวี (pit_off_mm, bend_off_mm, max_sp_mm) ตามลำดับความสำคัญ:
    1. User UI Override เฉพาะระบบ (system_spacer_overrides[system_code])
    2. User UI Global Override ทุกระบบ (global_spacer_rules เมื่อเปิด spacer_rules_override_all)
    3. Custom Profile ที่ผู้ใช้สร้างเอง
    4. System Rule (systems[system_code])
    5. Built-in Profile / Default (200 / 500 / 2000 mm)
    """
    user_st = cfg_cache.get("user_settings", {}) or {}
    spacer_settings = cfg_cache.get("spacer_settings", {}) or {}
    systems_dict = cfg_cache.get("systems", {}) or {}
    sys_rule = systems_dict.get(system_code, {}) if system_code else {}

    # 1. Per-system override from Settings UI
    sys_overrides = user_st.get("system_spacer_overrides", {}) or {}
    if system_code and isinstance(sys_overrides.get(system_code), dict):
        ov = sys_overrides[system_code]
        return (
            float(ov.get("pit_offset_mm", 200.0)),
            float(ov.get("bend_offset_mm", 500.0)),
            float(ov.get("max_spacing_mm", 2000.0)),
        )

    # 2. Global override from Settings UI
    glob_ov = user_st.get("global_spacer_rules")
    if user_st.get("spacer_rules_override_all", False) and isinstance(glob_ov, dict):
        return (
            float(glob_ov.get("pit_offset_mm", 200.0)),
            float(glob_ov.get("bend_offset_mm", 500.0)),
            float(glob_ov.get("max_spacing_mm", 2000.0)),
        )

    # 3. Custom Profile explicit settings
    if config_data and config_data.get("_source") == "custom":
        return (
            float(config_data.get("start_spacer_offset_mm", sys_rule.get("pit_offset_mm", 200.0))),
            float(config_data.get("end_spacer_offset_mm", sys_rule.get("bend_offset_mm", 500.0))),
            float(config_data.get("max_spacer_spacing_mm", sys_rule.get("max_spacing_mm", 2000.0))),
        )

    # 4 & 5. Profile / System / Global Default
    pit_default = float(sys_rule.get("pit_offset_mm", spacer_settings.get("pit_offset_mm", 200.0)))
    bend_default = float(sys_rule.get("bend_offset_mm", spacer_settings.get("bend_offset_mm", 500.0)))
    max_default = float(sys_rule.get("max_spacing_mm", spacer_settings.get("max_spacing_mm", 2000.0)))

    if isinstance(glob_ov, dict) and not sys_rule:
        pit_default = float(glob_ov.get("pit_offset_mm", pit_default))
        bend_default = float(glob_ov.get("bend_offset_mm", bend_default))
        max_default = float(glob_ov.get("max_spacing_mm", max_default))

    pit_off = float(config_data.get("start_spacer_offset_mm", pit_default)) if config_data else pit_default
    bend_off = float(config_data.get("end_spacer_offset_mm", bend_default)) if config_data else bend_default
    max_sp = float(config_data.get("max_spacer_spacing_mm", max_default)) if config_data else max_default
    return pit_off, bend_off, max_sp


# ----------------------------------------------------------------------
# 3. Dynamic Multi-System Detection & Workset Resolution (All 7+ Systems)
# ----------------------------------------------------------------------
def get_user_worksets_cache(doc):
    if not doc.IsWorkshared:
        return []
    try:
        return list(DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset))
    except Exception:
        return []


def get_element_workset_info(elem, user_worksets):
    try:
        p_part = elem.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
        if p_part and p_part.HasValue:
            ws_id = p_part.AsInteger()
            for ws in user_worksets:
                if get_ws_id_val(ws.Id) == ws_id:
                    return ws_id, ws.Name
            return ws_id, u"Workset {}".format(ws_id)
    except Exception:
        pass
    return None, u""


def get_sorted_system_codes(systems_dict):
    return sorted(
        systems_dict.keys(),
        key=lambda k: (int(systems_dict[k].get("priority", 50)), -len(k), k)
    )


def detect_duct_system(doc, duct, user_worksets, systems_dict):
    """
    ตรวจจับระบบจากตัว Duct โดยตรง รองรับทุกระบบในตาราง systems (LV, ELV, LT, ICT, MV-A, MV-B, FIBER + Custom):
    1. เช็ค Prefix ของชื่อ Duct Type ก่อน (เช่น 'LV- D5-Duct 1x1-50mm (Lighting)' -> LV ไม่ใช่ LT!)
    2. เช็ค CNT_System Type / System Name / Current Workset ตามลำดับ priority
    """
    ordered_codes = get_sorted_system_codes(systems_dict)
    duct_type_up = safe_upper(get_duct_type_name(doc, duct)).strip()

    # 1. Prefix check on Duct Type Name (highest confidence!)
    for scode in ordered_codes:
        sc_up = safe_upper(scode)
        # เช่น "MV-A-", "LV-", "ELV-", "LT-", "ICT-", "FIBER-"
        if re.match(r"^" + re.escape(sc_up) + r"(?:[\s\-_]|$)", duct_type_up):
            return scode

    # 2. Check clues in strict priority order (Duct Type -> System Params -> Current Workset fallback)
    param_clues = []
    try:
        p_cnt = duct.LookupParameter("CNT_System Type")
        if p_cnt and p_cnt.HasValue and p_cnt.AsString():
            param_clues.append(safe_upper(p_cnt.AsString()))
    except Exception:
        pass
    try:
        p_sys = duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if p_sys and p_sys.AsElementId() != DB.ElementId.InvalidElementId:
            se = doc.GetElement(p_sys.AsElementId())
            if se and se.Name:
                param_clues.append(safe_upper(se.Name))
    except Exception:
        pass
    try:
        p_sn = duct.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
        if p_sn and p_sn.AsString():
            param_clues.append(safe_upper(p_sn.AsString()))
    except Exception:
        pass

    ws_clues = []
    _, cur_ws_name = get_element_workset_info(duct, user_worksets)
    if cur_ws_name:
        ws_clues.append(safe_upper(cur_ws_name))

    for clue_text in (duct_type_up, u" ".join(param_clues), u" ".join(ws_clues)):
        if not clue_text:
            continue
        for scode in ordered_codes:
            rule = systems_dict.get(scode, {})
            kws = rule.get("keywords", [scode])
            for kw in kws:
                kw_up = safe_upper(kw)
                if has_word_token(clue_text, kw_up):
                    return scode

    return None


def find_workset_for_system(system_code, user_worksets, systems_dict):
    if not system_code or not user_worksets:
        return None
    rule = systems_dict.get(system_code, {})
    preferred = [safe_upper(n).strip() for n in rule.get("workset_preferred", [])]
    ws_kws = [safe_upper(k) for k in rule.get("workset_keywords", [system_code])]

    for pref in preferred:
        for ws in user_worksets:
            if safe_upper(ws.Name).strip() == pref:
                return ws

    best_ws = None
    best_score = -1
    for ws in user_worksets:
        w_up = safe_upper(ws.Name)
        if w_up.startswith("*LINKED"):
            continue
        if system_code == "LV" and has_word_token(w_up, "ELV"):
            continue
        score = 0
        for idx, kw in enumerate(ws_kws):
            if has_word_token(w_up, kw):
                score += (50 - idx * 10)
        if score > 0:
            if "CNT_MEP" in w_up:
                score += 20
            if any(bad in w_up for bad in ["OLD", "TEMP", "BACKUP", "REF", "ARCHIVE"]):
                score -= 40
            if score > best_score:
                best_score = score
                best_ws = ws
    return best_ws


def resolve_workset_assignment(doc, duct, user_worksets, systems_dict, config_data=None):
    system_code = detect_duct_system(doc, duct, user_worksets, systems_dict)
    if not system_code and config_data:
        system_code = config_data.get("system_code") or None
    if not doc.IsWorkshared:
        return None, u"Not Workshared", system_code, False

    if system_code:
        ws = find_workset_for_system(system_code, user_worksets, systems_dict)
        if ws:
            rule = systems_dict.get(system_code, {})
            align_parent = bool(rule.get("align_parent_duct_workset", True))
            return get_ws_id_val(ws.Id), ws.Name, system_code, align_parent

    cur_id, cur_name = get_element_workset_info(duct, user_worksets)
    if cur_id and cur_id > 0:
        return cur_id, cur_name, system_code, False

    return None, u"Default", system_code, False


def set_element_workset(elem, ws_id_int):
    if not ws_id_int:
        return
    try:
        p_ws = elem.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
        if p_ws and not p_ws.IsReadOnly:
            if p_ws.AsInteger() != ws_id_int:
                p_ws.Set(ws_id_int)
    except Exception:
        pass


# ----------------------------------------------------------------------
# 4. 3-Mode Layout Engine (grid / layers / coords) & Profile Matching
# ----------------------------------------------------------------------
def expand_profile_conduits(cfg, duct_w_mm, duct_h_mm):
    """
    แปลง Profile เป็นพิกัดหน้าตัดท่อทุกเส้นในระบบพิกัดของ Duct:
    คืนค่า list ของ dict: {'u_mm', 'v_from_bottom_mm', 'local_y_mm', 'dia_mm', 'conduit_type_override'}
    รองรับครบ 3 โหมด:
    - 'coords': พิกัดท่ออิสระทีละเส้น
    - 'layers': หลายชั้น/หลายขนาดผสมในกล่องเดียว (เช่น MV-A/B: 2x2 Ø200 + 4x1 Ø110)
    - 'grid': ตารางแถว×คอลัมน์ อ้างอิง v_from_bottom_mm จากก้น Duct (หรือกึ่งกลางถ้าไม่ระบุ)
    """
    mode = safe_lower(cfg.get("layout_mode", "grid")).strip()
    result = []

    if mode == "coords" and cfg.get("coords"):
        for item in cfg["coords"]:
            u_mm = float(item.get("u_mm", 0.0))
            v_bot = float(item.get("v_from_bottom_mm", duct_h_mm * 0.5))
            dia = float(item.get("diameter_mm", cfg.get("conduit_diameter_mm", 110.0)))
            result.append({
                "u_mm": u_mm,
                "v_from_bottom_mm": v_bot,
                "local_y_mm": v_bot - (duct_h_mm * 0.5),
                "dia_mm": dia,
                "conduit_type_override": item.get("conduit_type"),
            })
        return result

    if mode == "layers" and cfg.get("layers"):
        for layer in cfg["layers"]:
            v_bot = float(layer.get("v_from_bottom_mm", 155.0))
            cols = int(layer.get("columns", 1))
            px = float(layer.get("pitch_x_mm", 250.0))
            dia = float(layer.get("diameter_mm", cfg.get("conduit_diameter_mm", 110.0)))
            u_shift = float(layer.get("u_offset_mm", 0.0))
            ctype_ov = layer.get("conduit_type")
            for c in range(cols):
                u_mm = ((c - (cols - 1) / 2.0) * px) + u_shift
                result.append({
                    "u_mm": u_mm,
                    "v_from_bottom_mm": v_bot,
                    "local_y_mm": v_bot - (duct_h_mm * 0.5),
                    "dia_mm": dia,
                    "conduit_type_override": ctype_ov,
                })
        return result

    # Default: grid mode
    rows = int(cfg.get("rows", 1))
    cols = int(cfg.get("columns", 1))
    px = float(cfg.get("pitch_x_mm", 250.0))
    py = float(cfg.get("pitch_y_mm", 250.0))
    dia = float(cfg.get("conduit_diameter_mm", 110.0))
    v_base = cfg.get("v_from_bottom_mm")

    for r in range(rows):
        if v_base is not None:
            v_bot = float(v_base) + (r * py)
            local_y = v_bot - (duct_h_mm * 0.5)
        else:
            local_y = (r - (rows - 1) / 2.0) * py
            v_bot = local_y + (duct_h_mm * 0.5)

        for c in range(cols):
            u_mm = (c - (cols - 1) / 2.0) * px
            result.append({
                "u_mm": u_mm,
                "v_from_bottom_mm": v_bot,
                "local_y_mm": local_y,
                "dia_mm": dia,
                "conduit_type_override": None,
            })

    return result


def get_profile_conduit_count(cfg):
    mode = safe_lower(cfg.get("layout_mode", "grid")).strip()
    if mode == "coords" and cfg.get("coords"):
        return len(cfg["coords"])
    if mode == "layers" and cfg.get("layers"):
        return sum(int(l.get("columns", 1)) for l in cfg["layers"])
    return int(cfg.get("rows", 1)) * int(cfg.get("columns", 1))


def get_profile_summary_badge(cfg):
    mode = safe_lower(cfg.get("layout_mode", "grid")).strip()
    cnt = get_profile_conduit_count(cfg)
    if mode == "layers" and cfg.get("layers"):
        parts = []
        for l in cfg["layers"]:
            parts.append(u"{}xØ{:.0f}".format(int(l.get("columns", 1)), float(l.get("diameter_mm", 110))))
        return u"{} ท่อ [Layers: {}]".format(cnt, u" + ".join(parts))
    if mode == "coords" and cfg.get("coords"):
        return u"{} ท่อ [Custom Coords]".format(cnt)
    return u"{} ท่อ ({}C×{}R Ø{:.0f}mm @ {:.0f}mm, Vbot={:.0f})".format(
        cnt,
        int(cfg.get("columns", 1)),
        int(cfg.get("rows", 1)),
        float(cfg.get("conduit_diameter_mm", 110.0)),
        float(cfg.get("pitch_x_mm", 250.0)),
        float(cfg.get("v_from_bottom_mm", 155.0)) if cfg.get("v_from_bottom_mm") is not None else 0.0
    )


def extract_diameter_hint_mm(duct_type_name):
    m = re.search(r"(\d{2,3})\s*mm", safe_lower(duct_type_name))
    if not m:
        return None
    val = int(m.group(1))
    if val in (100, 103, 110):
        return 110
    if val in (150, 155, 160):
        return 160
    if val in (60, 63, 65):
        return 63
    if val in (40, 50, 53):
        return 50
    return val


def _cfg_dims_match(cfg, w_mm, h_mm, tol=15):
    cw, ch = get_config_dimensions_mm(cfg)
    if cw is not None and ch is not None:
        if abs(w_mm - cw) <= tol and abs(h_mm - ch) <= tol:
            return True, (w_mm == cw and h_mm == ch)
    for alt in cfg.get("alt_dimensions_mm", []):
        if isinstance(alt, (list, tuple)) and len(alt) == 2:
            aw, ah = int(round(float(alt[0]))), int(round(float(alt[1])))
            if abs(w_mm - aw) <= tol and abs(h_mm - ah) <= tol:
                return True, (w_mm == aw and h_mm == ah)
    return False, False


def auto_match_duct_config(doc, duct, config_cache, system_code=None, saved_cfg_name=None):
    """
    จับคู่ Duct กับ Profile อย่างแม่นยำ (รองรับกล่องขนาดซ้ำกัน เช่น 450x350 มีทั้ง D3/D9/D21):
    1. ใช้ชื่อคอนฟิกเดิมที่บันทึกไว้ใน Tag (ถ้าขนาดกล่องยังไม่เปลี่ยน)
    2. จับคู่จาก Duct Type Name (match_duct_types / code) + System + ขนาด W×H ตรงทิศ
    3. จับคู่จากขนาด W×H ตรงทิศ + System + Diameter/Matrix hint
    """
    raw_types = config_cache.get("types", [])
    if not raw_types:
        return None

    w_mm, h_mm = get_duct_dimensions_mm(duct)

    # 1. Restore saved config from tag if dimensions still compatible
    if saved_cfg_name:
        key = safe_lower(saved_cfg_name).strip()
        saved_cfg = config_cache.get("by_type_name", {}).get(key) or config_cache.get("by_code", {}).get(key)
        if saved_cfg:
            dim_ok, _ = _cfg_dims_match(saved_cfg, w_mm, h_mm, tol=20)
            if dim_ok:
                return saved_cfg

    duct_type_name = get_duct_type_name(doc, duct)
    clean_name = safe_lower(duct_type_name).strip()
    dia_hint = extract_diameter_hint_mm(duct_type_name)
    m_mat = re.search(r"(?<![0-9])(\d)\s*[xX]\s*(\d)(?![0-9])", clean_name)
    mat_hint = (int(m_mat.group(1)), int(m_mat.group(2))) if m_mat else None
    m_pitch = re.search(r"@\s*(\d{2,3})", clean_name)
    pitch_hint = int(m_pitch.group(1)) if m_pitch else None

    best_cfg = None
    best_score = 0

    for cfg in raw_types:
        score = 0
        dim_ok, dim_exact = _cfg_dims_match(cfg, w_mm, h_mm, tol=15)

        # A. Explicit match_duct_types patterns (แยก D3 / D9 / D21 / D4 / D2 ออกจากกันได้เด็ดขาด!)
        matched_pattern_len = 0
        for pat in cfg.get("match_duct_types", []):
            p_low = safe_lower(pat).strip()
            if p_low and p_low in clean_name:
                if len(p_low) > matched_pattern_len:
                    matched_pattern_len = len(p_low)
        if matched_pattern_len > 0:
            score += 200 + min(matched_pattern_len, 40)

        # Exact type_name or duct_type match
        if clean_name == safe_lower(cfg.get("type_name", u"")).strip() or clean_name == safe_lower(cfg.get("duct_type", u"")).strip():
            score += 300

        # B. Exact non-swapped W×H match
        if dim_ok:
            score += 100
            if dim_exact:
                score += 25
        else:
            # ถ้าชื่อ match_duct_types ตรง เช่น ELV-D2 แต่ขนาดถูกแก้เป็น 610x460 (ขนาดของ D4!)
            # ให้คะแนนเฉพาะเมื่อไม่มีตัวอื่นตรงขนาดจริง
            if matched_pattern_len == 0:
                continue
            score -= 120

        # C. System compatibility
        cfg_systems = [safe_upper(s) for s in cfg.get("systems", [])]
        if system_code and cfg_systems:
            if safe_upper(system_code) in cfg_systems:
                score += 60
            else:
                score -= 70

        # D. Diameter / Matrix / Pitch hints
        cfg_dia = int(round(float(cfg.get("conduit_diameter_mm", 110.0))))
        if dia_hint is not None:
            if abs(cfg_dia - dia_hint) <= 10:
                score += 40
            elif safe_lower(cfg.get("layout_mode", "grid")) != "layers":
                score -= 35

        cfg_cols = int(cfg.get("columns", 1))
        cfg_rows = int(cfg.get("rows", 1))
        if mat_hint:
            if mat_hint == (cfg_cols, cfg_rows):
                score += 35
            elif mat_hint == (cfg_rows, cfg_cols):
                score += 10

        if pitch_hint is not None:
            cfg_px = int(round(float(cfg.get("pitch_x_mm", 250.0))))
            if abs(cfg_px - pitch_hint) <= 10:
                score += 35
            else:
                score -= 25

        # Custom profile tie-breaker bonus
        if cfg.get("_source") == "custom":
            score += 5

        if score > best_score:
            best_score = score
            best_cfg = cfg

    return best_cfg if best_score >= 90 else None


# ----------------------------------------------------------------------
# 5. Geometry Frame & End Conditions (Pre-cached, Spacer-Safe)
# ----------------------------------------------------------------------
class DuctCoordinateFrame(object):
    def __init__(self, p0, p1, duct=None):
        self.p0 = p0
        self.p1 = p1
        self.vector = p1 - p0
        self.length = self.vector.GetLength()
        if self.length < 0.001:
            raise ValueError(u"ความยาวของ Duct สั้นเกินไป")

        self.tangent = self.vector.Normalize()
        z_axis = DB.XYZ(0, 0, 1)
        dot_z = abs(self.tangent.DotProduct(z_axis))

        if dot_z > 0.999:
            u_vec = None
            if duct is not None:
                try:
                    conn_mgr = duct.ConnectorManager
                    if conn_mgr:
                        for conn in conn_mgr.Connectors:
                            cs = conn.CoordinateSystem
                            if cs is not None:
                                bx = cs.BasisX
                                proj = bx - self.tangent * bx.DotProduct(self.tangent)
                                if proj.GetLength() > 1e-4:
                                    u_vec = proj.Normalize()
                                    break
                except Exception:
                    pass
            if u_vec is not None:
                self.u = u_vec
                self.v = self.tangent.CrossProduct(self.u).Normalize()
            else:
                ref_axis = DB.XYZ(0, 1, 0)
                self.u = ref_axis.CrossProduct(self.tangent).Normalize()
                self.v = self.tangent.CrossProduct(self.u).Normalize()
        else:
            self.u = z_axis.CrossProduct(self.tangent).Normalize()
            self.v = self.tangent.CrossProduct(self.u).Normalize()

    def get_local_to_world_offset(self, local_x_ft, local_y_ft):
        return (self.u * local_x_ft) + (self.v * local_y_ft)

    def get_point_along_curve(self, distance_ft):
        return self.p0 + (self.tangent * distance_ft)


def is_manhole_element(doc, elem):
    try:
        if isinstance(elem, DB.FamilyInstance) and elem.SuperComponent is not None:
            return False
        fam_name = u""
        type_name = u""
        if isinstance(elem, DB.FamilyInstance) and elem.Symbol:
            fam_name, type_name = get_symbol_names(elem.Symbol)
        el_name = elem.Name or u""
        combined = safe_lower(u"{} {} {}".format(fam_name, type_name, el_name))
        if any(k in combined for k in [u"spacer", u"หวี", u"comb", u"ตัวคั่น"]):
            return False
        if elem.LookupParameter("CNT_Connection 1") is not None:
            return True
        if any(k in combined for k in [u"manhole", u"chamber", u"pit", u"บ่อ", u"handhole", u"pullbox", u"pull box"]):
            return True
        if re.search(r"(?<![a-z])mh(?![a-z])", combined):
            return True
    except Exception:
        pass
    return False


def collect_manhole_bounds_cache(doc):
    boxes = []
    try:
        eq_collector = (
            DB.FilteredElementCollector(doc)
            .OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment)
            .WhereElementIsNotElementType()
            .ToElements()
        )
        margin = DB.XYZ(1.0, 1.0, 1.0)
        for eq in eq_collector:
            if not is_manhole_element(doc, eq):
                continue
            eq_box = eq.get_BoundingBox(None)
            if not eq_box:
                continue
            boxes.append((eq_box.Min - margin, eq_box.Max + margin, eq))
    except Exception:
        pass
    return boxes


def is_transition_fitting(elem):
    try:
        if isinstance(elem, DB.FamilyInstance) and elem.Symbol and elem.Symbol.Family:
            p_pt = elem.Symbol.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
            if p_pt and p_pt.HasValue and p_pt.AsInteger() == int(DB.PartType.Transition):
                return True
    except Exception:
        pass
    try:
        if u"transition" in safe_lower(elem.Name):
            return True
    except Exception:
        pass
    return False


def find_manholes_at_duct_ends(doc, duct, manhole_bounds_cache):
    """หา Manhole Element ที่อยู่ติดปลาย p0 และ p1 ของ Duct คืนค่า (mh_at_p0, mh_at_p1)"""
    curve = duct.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    mh0 = None
    mh1 = None

    try:
        conn_mgr = duct.ConnectorManager
        if conn_mgr:
            for conn in conn_mgr.Connectors:
                is_p0 = conn.Origin.DistanceTo(p0) < conn.Origin.DistanceTo(p1)
                if not conn.IsConnected:
                    continue
                for ref in conn.AllRefs:
                    owner = ref.Owner
                    if not owner or owner.Id == duct.Id:
                        continue
                    if is_manhole_element(doc, owner):
                        if is_p0 and mh0 is None:
                            mh0 = owner
                        elif (not is_p0) and mh1 is None:
                            mh1 = owner
    except Exception:
        pass

    if mh0 is None or mh1 is None:
        # ขยายกรอบ BBox เล็กน้อย (500mm) เผื่อปลาย Duct จ่อขอบนอกบ่อหรือเยื้องระดับเล็กน้อย
        tol_ft = 500.0 * MM_TO_FEET
        best_d0 = 1e9
        best_d1 = 1e9
        for item in (manhole_bounds_cache or []):
            min_pt, max_pt = item[0], item[1]
            eq = item[2] if len(item) > 2 else None
            if eq is None:
                continue
            center = (min_pt + max_pt) * 0.5
            if mh0 is None and (min_pt.X - tol_ft <= p0.X <= max_pt.X + tol_ft and
                                min_pt.Y - tol_ft <= p0.Y <= max_pt.Y + tol_ft and
                                min_pt.Z - tol_ft <= p0.Z <= max_pt.Z + tol_ft):
                d0 = p0.DistanceTo(center)
                if d0 < best_d0:
                    best_d0 = d0
                    mh0 = eq
            if mh1 is None and (min_pt.X - tol_ft <= p1.X <= max_pt.X + tol_ft and
                                min_pt.Y - tol_ft <= p1.Y <= max_pt.Y + tol_ft and
                                min_pt.Z - tol_ft <= p1.Z <= max_pt.Z + tol_ft):
                d1 = p1.DistanceTo(center)
                if d1 < best_d1:
                    best_d1 = d1
                    mh1 = eq

    return mh0, mh1


def _extract_manhole_wall_faces(mh_elem):
    """ดึงรายการ Face ผนังแนวตั้ง/เอียงของบ่อ Manhole จาก 3D Solid จริง (ไม่รวมพื้น/ฝาบ่อ)"""
    faces = []
    try:
        opts = DB.Options()
        opts.ComputeReferences = False
        opts.DetailLevel = DB.ViewDetailLevel.Fine
        geom = mh_elem.get_Geometry(opts)
        if not geom:
            return faces

        def collect_faces(ge):
            for gobj in ge:
                if isinstance(gobj, DB.Solid) and gobj.Volume > 1e-4:
                    for f in gobj.Faces:
                        faces.append(f)
                elif isinstance(gobj, DB.GeometryInstance):
                    sub = gobj.GetInstanceGeometry()
                    if sub:
                        collect_faces(sub)

        collect_faces(geom)
    except Exception:
        pass
    return faces


def compute_conduit_end_flush_to_manhole_wall(end_pt, into_mh_dir, mh_wall_faces):
    """
    ยิง Ray จากปลายท่อเข้าไปในผนังบ่อ Manhole เพื่อหาผิวผนังด้านใน (Inner Wall Face):
    - ผนังบ่อจริงจะมี 2 ผิวคู่กัน (ผิวนอก s_outer -> ผิวใน s_inner หนา 50..500mm) -> ตัด/ยืดท่อให้เสมอผิวใน s_inner เป๊ะ!
    - ถ้าบ่อเป็นกล่องตัน (มีผิวเดียว) -> ตัด/ยืดให้เสมอผิวนั้นแทน ไม่ทะลุข้ามบ่อ
    คืนค่าจุดปลายใหม่ DB.XYZ หรือ end_pt เดิมหากไม่พบจุดตัดที่เหมาะสม
    """
    if not mh_wall_faces:
        return end_pt

    back_ft = 4.5   # ~1.37 m ถอยออกมานอกบ่อ
    fwd_ft = 6.5    # ~1.98 m ยื่นเข้าไปในบ่อ
    try:
        ray = DB.Line.CreateBound(end_pt - (into_mh_dir * back_ft), end_pt + (into_mh_dir * fwd_ft))
    except Exception:
        return end_pt

    hits_s = []
    for face in mh_wall_faces:
        try:
            res_ref = clr.Reference[DB.IntersectionResultArray]()
            ret = face.Intersect(ray, res_ref)
            comp = ret[0] if isinstance(ret, tuple) else ret
            arr = ret[1] if (isinstance(ret, tuple) and len(ret) > 1) else res_ref.Value
            if comp != DB.SetComparisonResult.Overlap or arr is None:
                continue
            for ir in arr:
                hit_pt = ir.XYZPoint
                # ข้ามพื้น/ฝาบ่อแนวนอน
                try:
                    nrm = face.ComputeNormal(ir.UVPoint)
                    if abs(nrm.Z) > 0.85:
                        continue
                except Exception:
                    pass
                s_val = (hit_pt - end_pt).DotProduct(into_mh_dir)
                hits_s.append(s_val)
        except Exception:
            continue

    if not hits_s:
        return end_pt

    hits_s.sort()
    # Deduplicate hits within 5 mm
    dedup = [hits_s[0]]
    for sv in hits_s[1:]:
        if (sv - dedup[-1]) > (5.0 * MM_TO_FEET):
            dedup.append(sv)

    # หาผิวนอกสุดฝั่งที่ท่อพุ่งเข้า (s_outer_most) แล้วเลือกผิวในสุดภายในความหนาผนัง 50..450 mm
    # เพื่อข้ามคิ้ว/ปลอก/ผนังชั้นนอก (เช่น 150mm) ไปชน "ผิวผนังด้านในจริงของบ่อ" (เช่น 225..300mm) โดยไม่ทะลุข้ามบ่อ!
    min_wall_ft = 50.0 * MM_TO_FEET
    max_wall_ft = 450.0 * MM_TO_FEET
    max_shift_ft = 1800.0 * MM_TO_FEET

    s_outer_most = dedup[0]
    inner_cands = [
        sv for sv in dedup
        if min_wall_ft <= (sv - s_outer_most) <= max_wall_ft and abs(sv) <= max_shift_ft
    ]
    if inner_cands:
        return end_pt + (into_mh_dir * inner_cands[-1])

    for i in range(len(dedup) - 1):
        s_out = dedup[i]
        s_in = dedup[i + 1]
        thick = s_in - s_out
        if min_wall_ft <= thick <= max_wall_ft and abs(s_in) <= max_shift_ft:
            return end_pt + (into_mh_dir * s_in)

    # Fallback: กรณีบ่อเป็นกล่องตัน 1 ผิว -> ชิดผิวที่ใกล้สุด (ไม่เกิน 900mm)
    best_single = min(dedup, key=lambda x: abs(x))
    if abs(best_single) <= (900.0 * MM_TO_FEET):
        return end_pt + (into_mh_dir * best_single)

    return end_pt


def is_bend_fitting(elem):
    try:
        if isinstance(elem, DB.FamilyInstance) and elem.Symbol and elem.Symbol.Family:
            p_pt = elem.Symbol.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
            if p_pt and p_pt.HasValue:
                pt_val = p_pt.AsInteger()
                if pt_val in (int(DB.PartType.Union), int(DB.PartType.Cap), int(DB.PartType.Transition)):
                    return False
                return True
    except Exception:
        pass
    try:
        name_l = safe_lower(elem.Name)
        if any(k in name_l for k in [u"union", u"coupling", u"cap", u"transition"]):
            return False
    except Exception:
        pass
    return True


def classify_duct_ends(doc, duct, manhole_bounds_cache, pit_offset_mm, bend_offset_mm):
    curve = duct.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)

    p0_is_bend = False
    p1_is_bend = False
    p0_is_pit = False
    p1_is_pit = False

    try:
        conn_mgr = duct.ConnectorManager
        if conn_mgr:
            for conn in conn_mgr.Connectors:
                c_pt = conn.Origin
                is_p0 = c_pt.DistanceTo(p0) < c_pt.DistanceTo(p1)
                if conn.IsConnected:
                    for ref in conn.AllRefs:
                        owner = ref.Owner
                        if not owner or owner.Id == duct.Id:
                            continue
                        cat = owner.Category
                        if not cat:
                            continue
                        cat_id = get_id_val(cat.Id)
                        if cat_id == int(DB.BuiltInCategory.OST_DuctFitting):
                            if is_bend_fitting(owner):
                                if is_p0:
                                    p0_is_bend = True
                                else:
                                    p1_is_bend = True
                        elif cat_id in (
                            int(DB.BuiltInCategory.OST_ElectricalEquipment),
                            int(DB.BuiltInCategory.OST_GenericModel),
                            int(DB.BuiltInCategory.OST_PlumbingFixtures),
                        ):
                            if is_manhole_element(doc, owner):
                                if is_p0:
                                    p0_is_pit = True
                                else:
                                    p1_is_pit = True
    except Exception:
        pass

    if (not p0_is_bend and not p0_is_pit) or (not p1_is_bend and not p1_is_pit):
        for item in manhole_bounds_cache:
            min_pt, max_pt = item[0], item[1]
            if not p0_is_bend and not p0_is_pit:
                if min_pt.X <= p0.X <= max_pt.X and min_pt.Y <= p0.Y <= max_pt.Y and min_pt.Z <= p0.Z <= max_pt.Z:
                    p0_is_pit = True
            if not p1_is_bend and not p1_is_pit:
                if min_pt.X <= p1.X <= max_pt.X and min_pt.Y <= p1.Y <= max_pt.Y and min_pt.Z <= p1.Z <= max_pt.Z:
                    p1_is_pit = True
            if (p0_is_bend or p0_is_pit) and (p1_is_bend or p1_is_pit):
                break

    # ปลายที่ต่อกับข้อต่อโค้ง (Bend Fitting) ใช้ bend_offset_mm (500mm)
    # ส่วนปลายที่ชนบ่อ หรือปลายเปิดที่ยังไม่ได้วางบ่อ ใช้ pit_offset_mm (200mm) เท่ากันทั้ง 2 ด้าน!
    start_off = bend_offset_mm if p0_is_bend else pit_offset_mm
    end_off = bend_offset_mm if p1_is_bend else pit_offset_mm
    return start_off, end_off


def calculate_spacer_positions_ft(frame, start_offset_mm, end_offset_mm, max_spacing_mm=2000.0):
    total_length_mm = frame.length * FEET_TO_MM
    dist_start_mm = start_offset_mm
    dist_end_mm = total_length_mm - end_offset_mm
    positions_ft = []
    span_mm = dist_end_mm - dist_start_mm

    if span_mm <= 0:
        positions_ft.append((total_length_mm * 0.5) * MM_TO_FEET)
    else:
        num_intervals = int(math.ceil(span_mm / float(max_spacing_mm)))
        if num_intervals < 1:
            num_intervals = 1
        actual_spacing_mm = span_mm / float(num_intervals)
        for i in range(num_intervals + 1):
            positions_ft.append((dist_start_mm + (i * actual_spacing_mm)) * MM_TO_FEET)
    return positions_ft


# ----------------------------------------------------------------------
# 6. Resolvers (Conduit Types, Point & Line Spacer Symbols, Levels)
# ----------------------------------------------------------------------
def get_all_conduit_types_cache(doc):
    try:
        return list(DB.FilteredElementCollector(doc).OfClass(DB.Electrical.ConduitType).ToElements())
    except Exception:
        return []


def resolve_conduit_type(conduit_types_cache, config_data, system_code, systems_dict, override_name=None):
    """หา Conduit Type รองรับครบทั้ง 7 ระบบ + Without Duct variant"""
    if not conduit_types_cache:
        return None, u"ไม่พบ Conduit Type ในโปรเจกต์"

    use_without = bool(config_data.get("use_without_duct_conduit", False))
    sys_rule = systems_dict.get(system_code, {}) if system_code else {}

    # 1. Determine preferred target name
    preferred_names = []
    if override_name:
        preferred_names.append(override_name)
    if sys_rule:
        if use_without and sys_rule.get("conduit_type_without_duct"):
            preferred_names.append(sys_rule["conduit_type_without_duct"])
        if sys_rule.get("conduit_type"):
            preferred_names.append(sys_rule["conduit_type"])
    if config_data.get("conduit_type"):
        preferred_names.append(config_data["conduit_type"])

    # Exact match in priority order
    for pref in preferred_names:
        p_low = safe_lower(pref).strip()
        for ct in conduit_types_cache:
            p_n = ct.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            name = p_n.AsString() if (p_n and p_n.AsString()) else (ct.Name or u"")
            if safe_lower(name).strip() == p_low:
                return ct, None

    # Scored fallback by system keywords + without_duct preference
    if system_code and sys_rule:
        sys_kws = [safe_upper(k) for k in sys_rule.get("conduit_type_keywords", [system_code, "HDPE"])]
        best_ct = None
        best_score = -999
        for ct in conduit_types_cache:
            p_n = ct.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            name = p_n.AsString() if (p_n and p_n.AsString()) else (ct.Name or u"")
            n_up = safe_upper(name)
            score = 0
            for kw in sys_kws:
                if has_word_token(n_up, kw):
                    score += 50
            if system_code == "LV" and has_word_token(n_up, "ELV"):
                score -= 100
            is_wo = "WITHOUT DUCT" in n_up
            if use_without and is_wo:
                score += 40
            elif not use_without and is_wo:
                score -= 30
            if score > best_score:
                best_score = score
                best_ct = ct
        if best_ct is not None and best_score > 0:
            return best_ct, None

    # Substring fallback
    for pref in preferred_names:
        p_low = safe_lower(pref).strip()
        for ct in conduit_types_cache:
            p_n = ct.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            name = safe_lower(p_n.AsString() if (p_n and p_n.AsString()) else (ct.Name or u""))
            if p_low and (p_low in name or name in p_low):
                return ct, None

    fb = conduit_types_cache[0]
    p_fb = fb.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
    fb_name = p_fb.AsString() if (p_fb and p_fb.AsString()) else (fb.Name or u"Unknown")
    return fb, u"ไม่พบ Conduit Type สำหรับระบบ '{}' ระบบใช้ '{}' แทน".format(system_code or u"Default", fb_name)


def set_conduit_diameter_verified(conduit, target_dia_mm, diameter_aliases):
    dia_param = conduit.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
    if not dia_param or dia_param.IsReadOnly:
        return u"พารามิเตอร์ Diameter เป็น ReadOnly"

    key = str(int(round(float(target_dia_mm))))
    candidates = list(diameter_aliases.get(key, [float(target_dia_mm)]))
    if float(target_dia_mm) not in candidates:
        candidates.insert(0, float(target_dia_mm))

    for cand_mm in candidates:
        try:
            dia_param.Set(float(cand_mm) * MM_TO_FEET)
            actual_mm = dia_param.AsDouble() * FEET_TO_MM
            if abs(actual_mm - cand_mm) <= 5.0:
                if abs(actual_mm - target_dia_mm) > 12.0:
                    return u"ตั้งขนาดท่อเป็น {:.0f}mm แทน {:.0f}mm ตาม Conduit Size".format(actual_mm, target_dia_mm)
                return None
        except Exception:
            continue

    actual_final = dia_param.AsDouble() * FEET_TO_MM
    return u"ตั้งขนาดท่อ {:.0f}mm ไม่สำเร็จ (Revit คงค่า {:.0f}mm)".format(target_dia_mm, actual_final)


def is_curve_based_symbol(sym):
    try:
        fam = sym.Family
        if fam:
            pt = fam.FamilyPlacementType
            if pt in (
                DB.FamilyPlacementType.CurveBased,
                DB.FamilyPlacementType.CurveBasedDetail,
                DB.FamilyPlacementType.CurveDrivenStructural,
            ):
                return True
    except Exception:
        pass
    return False


def is_view_based_symbol(sym):
    try:
        if sym.Family and sym.Family.FamilyPlacementType == DB.FamilyPlacementType.ViewBased:
            return True
    except Exception:
        pass
    return False


def collect_spacer_symbols_cache(doc, spacer_settings):
    """แยกแคช Point-Based Spacer Symbols และ Line-Based Spacer Symbols ใน 1 pass"""
    cat_list = List[DB.BuiltInCategory]()
    for bic in SPACER_CATEGORIES:
        cat_list.Add(bic)
    multi_filter = DB.ElementMulticategoryFilter(cat_list)

    symbols = list(
        DB.FilteredElementCollector(doc)
        .WherePasses(multi_filter)
        .OfClass(DB.FamilySymbol)
        .ToElements()
    )

    exclude_kws = [safe_lower(k) for k in spacer_settings.get("exclude_keywords", [])]
    point_syms = []
    line_syms = []

    for sym in symbols:
        if is_view_based_symbol(sym):
            continue
        f_name, t_name = get_symbol_names(sym)
        combined = safe_lower(u"{} {}".format(f_name, t_name))
        cat_id = get_id_val(sym.Category.Id) if sym.Category else 0
        is_lb = is_curve_based_symbol(sym) or any(ek in combined for ek in exclude_kws)
        rec = (sym, f_name, t_name, combined, cat_id)
        if is_lb:
            line_syms.append(rec)
        else:
            point_syms.append(rec)

    return point_syms, line_syms


def resolve_spacer_symbol(point_syms_cache, config_data, w_mm, h_mm, system_code, systems_dict, spacer_settings):
    """ค้นหา Point-Based Spacer Block FamilySymbol ที่ตรงกับ Profile + System มากที่สุด"""
    if not point_syms_cache:
        return None

    target_fam = safe_lower(config_data.get("spacer_family", u"")).strip()
    target_type = safe_lower(config_data.get("spacer_type", u"")).strip()
    fam_keywords = [safe_lower(k) for k in spacer_settings.get("family_keywords", [u"spacer block", u"spacer", u"หวี"])]
    sys_rule = systems_dict.get(system_code, {}) if system_code else {}
    sys_sp_tokens = [safe_upper(t) for t in sys_rule.get("spacer_tokens", [system_code] if system_code else [])]

    # Collect other systems' tokens to penalize cross-system mismatches
    other_tokens = []
    for other_sc, other_r in systems_dict.items():
        if other_sc != system_code:
            for tk in other_r.get("spacer_tokens", [other_sc]):
                t_up = safe_upper(tk)
                if t_up not in sys_sp_tokens:
                    other_tokens.append(t_up)

    cols = int(config_data.get("columns", 1))
    rows = int(config_data.get("rows", 1))
    dia_mm = int(round(float(config_data.get("conduit_diameter_mm", 110.0))))
    px_mm = int(round(float(config_data.get("pitch_x_mm", 250.0))))
    w_inset = int(round(float(config_data.get("width_inset_mm", spacer_settings.get("default_width_inset_mm", 50.0)))))
    t_inset = int(round(float(config_data.get("top_inset_mm", spacer_settings.get("default_top_inset_mm", 25.0)))))

    sp_w = w_mm - w_inset
    sp_h = h_mm - t_inset
    dim_sp = u"{}x{}".format(sp_w, sp_h)
    dim_duct = u"{}x{}".format(w_mm, h_mm)
    mat_exact = u"{}x{}".format(cols, rows)

    best_match = None
    best_score = 0

    for sym, f_name, t_name, combined, cat_id in point_syms_cache:
        f_low = safe_lower(f_name).strip()
        t_low = safe_lower(t_name).strip()
        c_up = safe_upper(combined)

        is_explicit_fam = bool(target_fam and target_fam != "concrete_spacer" and target_fam in f_low)
        has_kw = any(k in combined for k in fam_keywords)
        if not is_explicit_fam and not has_kw:
            continue

        score = 100
        if is_explicit_fam:
            score += 90
            if f_low == target_fam:
                score += 30
        if target_type and target_type in t_low:
            score += 120
        if cat_id == int(DB.BuiltInCategory.OST_ElectricalEquipment):
            score += 40
        if u"spacer block" in f_low:
            score += 20

        # ขนาดหวีจริง (เช่น 760x535) หรือขนาด Duct (810x560)
        if dim_sp in combined:
            score += 70
        elif dim_duct in combined:
            score += 45

        # Matrix C×R
        if re.search(r"(?<![0-9])" + re.escape(mat_exact) + r"(?![0-9])", combined):
            score += 55

        # Pitch hint (เช่น @150 vs @250)
        if u"@{}".format(px_mm) in combined:
            score += 45

        # Diameter
        dia_str = str(dia_mm)
        if re.search(r"(?<![0-9])" + re.escape(dia_str) + r"(?![0-9])", combined):
            score += 35

        # System tokens (LV / ELV / LT / ICT / MV A / MV B / FIBER) — strict word boundary so 'LV' NEVER matches 'ELV'!
        if sys_sp_tokens:
            if any(has_word_token(c_up, tk) for tk in sys_sp_tokens):
                score += 80
            elif any(has_word_token(c_up, otk) for otk in other_tokens):
                score -= 120

        if score > best_score:
            best_score = score
            best_match = sym

    return best_match


def resolve_line_spacer_symbol(line_syms_cache, config_data, system_code, systems_dict):
    """ค้นหา CurveBased Spacer Symbol สำหรับโหมดวางแบบ Line-Based"""
    if not line_syms_cache:
        return None
    target_lt = safe_lower(config_data.get("line_spacer_type", u"")).strip()
    code_low = safe_lower(config_data.get("code", u"")).strip()
    sys_rule = systems_dict.get(system_code, {}) if system_code else {}
    sys_tokens = [safe_upper(t) for t in sys_rule.get("spacer_tokens", [system_code] if system_code else [])]

    best = None
    best_score = 0
    for sym, f_name, t_name, combined, _ in line_syms_cache:
        t_low = safe_lower(t_name).strip()
        c_up = safe_upper(combined)
        score = 0
        if target_lt and target_lt in t_low:
            score += 150
        if code_low and re.search(r"(?<![a-z0-9])" + re.escape(code_low) + r"(?![a-z0-9])", t_low):
            score += 80
        if sys_tokens:
            if any(has_word_token(c_up, tk) for tk in sys_tokens):
                score += 80
            else:
                score -= 80
        if score > best_score:
            best_score = score
            best = sym

    return best if best_score >= 120 else None


def get_spacer_reference_level(doc, duct, preferred_level_name="ROAD LEVEL"):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    if levels and preferred_level_name:
        target_up = safe_upper(preferred_level_name).strip()
        for lvl in levels:
            if safe_upper(lvl.Name).strip() == target_up:
                return lvl
    lvl_id = get_best_level_id(duct, doc)
    if lvl_id != DB.ElementId.InvalidElementId:
        lvl_el = doc.GetElement(lvl_id)
        if lvl_el:
            return lvl_el
    if levels:
        return min(levels, key=lambda l: abs(l.Elevation))
    return None


def get_best_level_id(duct, doc):
    p_lvl = duct.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM)
    if p_lvl and p_lvl.AsElementId() != DB.ElementId.InvalidElementId:
        return p_lvl.AsElementId()
    if hasattr(duct, "ReferenceLevel") and duct.ReferenceLevel:
        return duct.ReferenceLevel.Id
    if hasattr(duct, "LevelId") and duct.LevelId != DB.ElementId.InvalidElementId:
        return duct.LevelId
    loc = duct.Location
    z = loc.Curve.GetEndPoint(0).Z if loc and loc.Curve else 0.0
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    if levels:
        levels.sort(key=lambda lvl: abs(lvl.Elevation - z))
        return levels[0].Id
    return DB.ElementId.InvalidElementId


# ----------------------------------------------------------------------
# 7. Parameter Inheritance & Snapshot/Restore (CNT_*, PS_*, Custom Params)
# ----------------------------------------------------------------------
AUTO_SKIP_PARAM_PREFIXES = (
    "cnt_connection",
    "cnt_e_coordinate",
    "cnt_n_coordinate",
    "cnt_base level",
    "cnt_symbol",
    "cnt_abbreviation",
)

CHILD_PRIORITY_PARAMS = set([
    "cnt_remarks",
    "ps_warnings",
    "mark",
    "__user_comment__",
])


def _is_auto_capturable_param(pname):
    if not pname:
        return False
    p_low = safe_lower(pname).strip()
    if not (p_low.startswith("cnt_") or p_low.startswith("ps_")):
        return False
    for skip_pf in AUTO_SKIP_PARAM_PREFIXES:
        if p_low.startswith(skip_pf):
            return False
    return True


def _read_param_typed_value(p):
    """อ่านค่าพารามิเตอร์ทุกชนิด (String / Integer / Double / ElementId) คืนค่า (storage_type, val) หรือ None"""
    try:
        if not p or not p.HasValue:
            return None
        st = p.StorageType
        if st == DB.StorageType.String:
            s = p.AsString()
            if s is not None and s.strip():
                return (st, s.strip())
            return None
        if st == DB.StorageType.Integer:
            return (st, p.AsInteger())
        if st == DB.StorageType.Double:
            val = p.AsDouble()
            if abs(val) > 1e-9:
                return (st, val)
            return None
        if st == DB.StorageType.ElementId:
            eid = p.AsElementId()
            if eid and eid != DB.ElementId.InvalidElementId:
                return (st, eid)
            return None
    except Exception:
        pass
    return None


def _extract_user_comment_text(elem):
    """ดึงข้อความที่ผู้ใช้พิมพ์เองใน Comments (ตัดแท็ก DuctBankHost:... ออก)"""
    try:
        p_com = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if not p_com or not p_com.HasValue:
            return u""
        raw = p_com.AsString() or u""
        if COMMENT_PREFIX in raw:
            before = raw.split(COMMENT_PREFIX, 1)[0].strip()
            if before.endswith("|"):
                before = before[:-1].strip()
            return before
        return raw.strip()
    except Exception:
        return u""


def _capture_element_preserved_params(elem, explicit_names, auto_cnt_ps=True):
    """เก็บค่าพารามิเตอร์ที่ต้องรักษาไว้ทั้งหมดจาก Element 1 ตัว"""
    captured = {}
    seen = set()

    # 1. Explicit names list
    for pname in (explicit_names or []):
        pn = unicode_safe(pname).strip()
        if not pn or pn in seen:
            continue
        seen.add(pn)
        try:
            p = elem.LookupParameter(pn)
            tv = _read_param_typed_value(p)
            if tv is not None:
                captured[pn] = tv
        except Exception:
            pass

    # 2. Automatic CNT_* and PS_* capture
    if auto_cnt_ps:
        try:
            for p in elem.Parameters:
                if not p or p.IsReadOnly or not p.HasValue:
                    continue
                defn = p.Definition
                if not defn or not defn.Name:
                    continue
                pn = defn.Name
                if pn in seen:
                    continue
                if _is_auto_capturable_param(pn):
                    seen.add(pn)
                    tv = _read_param_typed_value(p)
                    if tv is not None:
                        captured[pn] = tv
        except Exception:
            pass

    return captured


def read_inherited_parameters(duct, system_code, systems_dict, param_names, auto_cnt_ps=True):
    """
    อ่านค่าที่ฝังอยู่บน Duct แม่ทั้งหมด (CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings,
    รวมถึง CNT_* / PS_* และ Phase Created / Phase Demolished) เพื่อส่งต่อให้ Conduits, Spacers และ Fittings
    """
    inherited = _capture_element_preserved_params(duct, param_names, auto_cnt_ps=auto_cnt_ps)
    if "CNT_System Type" not in inherited and system_code:
        default_st = systems_dict.get(system_code, {}).get("cnt_system_type")
        if default_st:
            inherited["CNT_System Type"] = (DB.StorageType.String, default_st)
    # สืบทอด Phase Created / Phase Demolished จาก Duct แม่ไปฝังใน Conduits, Spacers และ Fittings ด้วย
    try:
        p_pc = duct.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
        if p_pc and p_pc.HasValue:
            inherited["__phase_created_id__"] = (DB.StorageType.ElementId, p_pc.AsElementId())
    except Exception:
        pass
    try:
        p_pd = duct.get_Parameter(DB.BuiltInParameter.PHASE_DEMOLISHED)
        if p_pd and p_pd.HasValue:
            inherited["__phase_demolished_id__"] = (DB.StorageType.ElementId, p_pd.AsElementId())
    except Exception:
        pass
    return inherited


def _merge_majority_param_dicts(dict_list):
    """รวม dict พารามิเตอร์จากหลาย Element โดยเลือกค่าที่มีอยู่จริง/พบบ่อยที่สุด"""
    if not dict_list:
        return {}
    votes = {}
    val_lookup = {}
    for d in dict_list:
        for k, tv in d.items():
            if k not in votes:
                votes[k] = {}
                val_lookup[k] = {}
            vk = u"{}:{}".format(tv[0], tv[1]) if isinstance(tv, tuple) else unicode_safe(tv)
            votes[k][vk] = votes[k].get(vk, 0) + 1
            val_lookup[k][vk] = tv
    merged = {}
    for k, vmap in votes.items():
        best_vk = max(vmap.items(), key=lambda kv: kv[1])[0]
        merged[k] = val_lookup[k][best_vk]
    return merged


def snapshot_old_children_parameters(doc, old_ids, frame, h_mm, param_names, auto_cnt_ps=True):
    """
    Snapshot ค่าพารามิเตอร์ทั้งหมดจาก Conduits / Spacers / Conduit Fittings เดิมก่อนลบ (Purge)
    เพื่อให้ค่าที่เคยกรอกฝังไว้ (เช่น CNT_Remarks, CNT_Zone Element, PS_Warnings, Mark, Comments)
    ไม่สูญหายเวลา Generate ซ้ำ หรือ Re-check!
    """
    snap = {
        "conduit_by_lane": {},
        "conduit_common": {},
        "spacer_common": {},
        "fitting_common": {},
        "restored_param_keys": set(),
    }
    if not old_ids:
        return snap

    conduit_dicts = []
    spacer_dicts = []
    fitting_dicts = []
    seen_fit_ids = set()

    for cid in old_ids:
        try:
            el = doc.GetElement(cid)
            if el is None:
                continue
            cap = _capture_element_preserved_params(el, param_names, auto_cnt_ps=auto_cnt_ps)
            u_com = _extract_user_comment_text(el)
            if u_com:
                cap["__user_comment__"] = (DB.StorageType.String, u_com)

            if isinstance(el, DB.Electrical.Conduit):
                if cap:
                    conduit_dicts.append(cap)
                    snap["restored_param_keys"].update(cap.keys())
                    # บันทึกรายเลนตามพิกัดหน้าตัด (u_mm, v_from_bottom_mm)
                    cloc = el.Location
                    if isinstance(cloc, DB.LocationCurve) and cloc.Curve:
                        mid = (cloc.Curve.GetEndPoint(0) + cloc.Curve.GetEndPoint(1)) * 0.5
                        rel = mid - frame.p0
                        u_mm = rel.DotProduct(frame.u) * FEET_TO_MM
                        v_bot_mm = (rel.DotProduct(frame.v) * FEET_TO_MM) + (h_mm * 0.5)
                        lane_key = (int(round(u_mm / 20.0)), int(round(v_bot_mm / 20.0)))
                        snap["conduit_by_lane"][lane_key] = cap

                # Snapshot connected Conduit Fittings ด้วย (ข้อต่อโค้งเดิมก่อนถูกล้าง)
                if el.ConnectorManager:
                    for conn in el.ConnectorManager.Connectors:
                        if not conn.IsConnected:
                            continue
                        for ref in conn.AllRefs:
                            owner = ref.Owner
                            if not owner or not owner.Category:
                                continue
                            if get_id_val(owner.Category.Id) == int(DB.BuiltInCategory.OST_ConduitFitting):
                                fid = get_id_val(owner.Id)
                                if fid not in seen_fit_ids:
                                    seen_fit_ids.add(fid)
                                    fcap = _capture_element_preserved_params(owner, param_names, auto_cnt_ps=auto_cnt_ps)
                                    fu_com = _extract_user_comment_text(owner)
                                    if fu_com:
                                        fcap["__user_comment__"] = (DB.StorageType.String, fu_com)
                                    if fcap:
                                        fitting_dicts.append(fcap)
                                        snap["restored_param_keys"].update(fcap.keys())
            else:
                if cap:
                    spacer_dicts.append(cap)
                    snap["restored_param_keys"].update(cap.keys())
        except Exception:
            pass

    snap["conduit_common"] = _merge_majority_param_dicts(conduit_dicts)
    snap["spacer_common"] = _merge_majority_param_dicts(spacer_dicts)
    snap["fitting_common"] = _merge_majority_param_dicts(fitting_dicts)
    return snap


def merge_preserved_params(parent_params, old_child_params):
    """
    ผสานค่าจาก Duct แม่ + ค่าที่ Snapshot ไว้จากชิ้นลูกเดิม:
    - ค่าจาก Duct แม่ถูกส่งต่อทั้งหมด (เช่น CNT_System Type, CNT_Zone Element)
    - ค่าที่เคยกรอกบนชิ้นลูกเดิมจะถูกคงไว้ครบ (ถ้า Duct แม่ว่าง หรือเป็นพารามิเตอร์หมายเหตุเฉพาะชิ้น เช่น CNT_Remarks / PS_Warnings / Mark)
    """
    merged = dict(parent_params or {})
    for pname, tv in (old_child_params or {}).items():
        if pname not in merged or safe_lower(pname).strip() in CHILD_PRIORITY_PARAMS:
            merged[pname] = tv
    return merged


def apply_inherited_parameters(elem, inherited_dict):
    for pname, raw_val in (inherited_dict or {}).items():
        if pname == "__user_comment__":
            continue
        if pname == "__phase_created_id__":
            try:
                p_pc = elem.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
                if p_pc and not p_pc.IsReadOnly and isinstance(raw_val, tuple) and raw_val[1] is not None:
                    p_pc.Set(raw_val[1])
            except Exception:
                pass
            continue
        if pname == "__phase_demolished_id__":
            try:
                p_pd = elem.get_Parameter(DB.BuiltInParameter.PHASE_DEMOLISHED)
                if p_pd and not p_pd.IsReadOnly and isinstance(raw_val, tuple) and raw_val[1] is not None:
                    p_pd.Set(raw_val[1])
            except Exception:
                pass
            continue
        try:
            p = elem.LookupParameter(pname)
            if not p or p.IsReadOnly:
                continue
            if isinstance(raw_val, tuple) and len(raw_val) == 2:
                st, val = raw_val
            else:
                st, val = DB.StorageType.String, raw_val

            if p.StorageType == DB.StorageType.String:
                p.Set(unicode_safe(val))
            elif p.StorageType == DB.StorageType.Integer and st == DB.StorageType.Integer:
                p.Set(int(val))
            elif p.StorageType == DB.StorageType.Double and st == DB.StorageType.Double:
                p.Set(float(val))
            elif p.StorageType == DB.StorageType.ElementId and st == DB.StorageType.ElementId:
                p.Set(val)
        except Exception:
            pass


# ----------------------------------------------------------------------
# 8. Precision Spacer Placement (Bottom-Flush on ROAD LEVEL + Line-Based + Perforated DirectShape)
# ----------------------------------------------------------------------
ELEVATION_BIPS = (
    DB.BuiltInParameter.INSTANCE_FREE_HOST_OFFSET_PARAM,
    DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM,
)


def get_writable_elevation_param(inst, preferred_bip=None):
    """คืนค่า (bip, param) ของพารามิเตอร์ระดับ Z ที่เขียนค่าได้จริง (ป้องกันอ่านจาก ReadOnly แล้วไปเขียนทับอีกตัว!)"""
    candidates = []
    if preferred_bip is not None:
        candidates.append(preferred_bip)
    for bip in ELEVATION_BIPS:
        if bip not in candidates:
            candidates.append(bip)

    for bip in candidates:
        try:
            p = inst.get_Parameter(bip)
            if p and (not p.IsReadOnly) and p.StorageType == DB.StorageType.Double:
                return bip, p
        except Exception:
            pass
    return None, None


def get_bbox_ref_z(inst, align_z="bottom_flush"):
    bbox = inst.get_BoundingBox(None)
    if bbox:
        if align_z == "bottom_flush":
            return bbox.Min.Z, bbox
        return 0.5 * (bbox.Min.Z + bbox.Max.Z), bbox
    if isinstance(inst.Location, DB.LocationPoint):
        return inst.Location.Point.Z, None
    return None, None


def adjust_instance_z_verified(doc, inst, target_ref_z, align_z="bottom_flush", preferred_bip=None):
    """
    ปรับระดับ Z ของ FamilyInstance พร้อม doc.Regenerate() และตรวจ BoundingBox จริงทุกครั้ง
    เพื่อป้องกันกรณี Elevation from Level กับ Offset from Host ต่างกัน (เช่น +300mm ใน CHB-SDT-ELE)
    คืนค่า (ok, working_bip, remaining_dz_ft)
    """
    tol_ft = 1.0 * MM_TO_FEET
    cur_z, _ = get_bbox_ref_z(inst, align_z=align_z)
    if cur_z is None:
        return False, preferred_bip, 0.0

    dz = target_ref_z - cur_z
    if abs(dz) <= tol_ft:
        return True, preferred_bip, dz

    candidates = []
    if preferred_bip is not None:
        candidates.append(preferred_bip)
    for bip in ELEVATION_BIPS:
        if bip not in candidates:
            candidates.append(bip)

    for bip in candidates:
        p = inst.get_Parameter(bip)
        if not p or p.IsReadOnly or p.StorageType != DB.StorageType.Double:
            continue
        orig_val = p.AsDouble()
        try:
            p.Set(orig_val + dz)
            doc.Regenerate()
            new_z, _ = get_bbox_ref_z(inst, align_z=align_z)
            if new_z is None:
                continue
            rem_dz = target_ref_z - new_z
            if abs(rem_dz) <= tol_ft:
                return True, bip, rem_dz
            # ถ้าขยับไปถูกทางแต่ยังมีส่วนต่างเล็กน้อย -> ปรับละเอียดอีก 1 รอบ
            if abs(rem_dz) < abs(dz) * 0.5:
                p.Set(p.AsDouble() + rem_dz)
                doc.Regenerate()
                new_z2, _ = get_bbox_ref_z(inst, align_z=align_z)
                if new_z2 is not None and abs(target_ref_z - new_z2) <= tol_ft:
                    return True, bip, target_ref_z - new_z2
            # พารามิเตอร์นี้ไม่ได้คุม Z จริง -> คืนค่าเดิมแล้วลองตัวถัดไป
            p.Set(orig_val)
            doc.Regenerate()
        except Exception:
            try:
                p.Set(orig_val)
                doc.Regenerate()
            except Exception:
                pass

    # Fallback: ย้ายตรงในแกน Z แล้วตรวจ BoundingBox ซ้ำ
    cur_z_fb, _ = get_bbox_ref_z(inst, align_z=align_z)
    if cur_z_fb is not None:
        rem_fb = target_ref_z - cur_z_fb
        if abs(rem_fb) > tol_ft:
            try:
                DB.ElementTransformUtils.MoveElement(doc, inst.Id, DB.XYZ(0.0, 0.0, rem_fb))
                doc.Regenerate()
            except Exception:
                pass
        final_z, _ = get_bbox_ref_z(inst, align_z=align_z)
        if final_z is not None:
            final_rem = target_ref_z - final_z
            return (abs(final_rem) <= (3.0 * MM_TO_FEET)), None, final_rem

    return False, None, dz


def is_workplane_based_symbol(sym):
    try:
        if sym and sym.Family:
            pt = sym.Family.FamilyPlacementType
            if pt in (
                DB.FamilyPlacementType.WorkPlaneBased,
                DB.FamilyPlacementType.OneLevelBasedHosted,
            ):
                return True
            p_wp = sym.Family.get_Parameter(DB.BuiltInParameter.FAMILY_WORK_PLANE_BASED)
            if p_wp and p_wp.HasValue and p_wp.AsInteger() == 1:
                return True
    except Exception:
        pass
    return False


def measure_instance_in_frame(inst, origin_pt, frame):
    """
    วัดขอบเขต 3D Solid จริงของ FamilyInstance ในระบบพิกัดท้องถิ่นของ Duct (u, tangent, v)
    อ้างอิงจาก origin_pt (เช่น duct_bot_pt) — แม่นยำ 0.0 mm แม้ในท่อสโลปเอียงทุกมุม!
    คืนค่า dict {'u_min','u_max','t_min','t_max','v_min','v_max'} หรือ None
    """
    try:
        opts = DB.Options()
        opts.ComputeReferences = False
        opts.IncludeNonVisibleObjects = False
        geom = inst.get_Geometry(opts)
        if not geom:
            return None

        u_min = t_min = v_min = 1e18
        u_max = t_max = v_max = -1e18
        found_pts = False

        def collect_geom(ge):
            nonlocal_pts = []
            for gobj in ge:
                if isinstance(gobj, DB.Solid):
                    if gobj.Volume > 1e-9:
                        for edge in gobj.Edges:
                            for pt in edge.Tessellate():
                                nonlocal_pts.append(pt)
                elif isinstance(gobj, DB.GeometryInstance):
                    sub = gobj.GetInstanceGeometry()
                    if sub:
                        nonlocal_pts.extend(collect_geom(sub))
            return nonlocal_pts

        pts = collect_geom(geom)
        for p in pts:
            rel = p - origin_pt
            uu = rel.DotProduct(frame.u)
            tt = rel.DotProduct(frame.tangent)
            vv = rel.DotProduct(frame.v)
            if uu < u_min:
                u_min = uu
            if uu > u_max:
                u_max = uu
            if tt < t_min:
                t_min = tt
            if tt > t_max:
                t_max = tt
            if vv < v_min:
                v_min = vv
            if vv > v_max:
                v_max = vv
            found_pts = True

        if not found_pts:
            return None
        return {
            "u_min": u_min, "u_max": u_max,
            "t_min": t_min, "t_max": t_max,
            "v_min": v_min, "v_max": v_max,
        }
    except Exception:
        return None


def find_duct_top_planar_face(duct, frame):
    """ค้นหา PlanarFace ด้านบนของ Rectangular Duct ที่มี FaceNormal ชี้ขึ้นตาม +frame.v"""
    try:
        opts = DB.Options()
        opts.ComputeReferences = True
        opts.DetailLevel = DB.ViewDetailLevel.Fine
        geom = duct.get_Geometry(opts)
        if not geom:
            return None

        best_face = None
        best_key = None

        def scan_geom(ge):
            faces = []
            for gobj in ge:
                if isinstance(gobj, DB.Solid) and gobj.Volume > 1e-6:
                    for f in gobj.Faces:
                        if isinstance(f, DB.PlanarFace):
                            faces.append(f)
                elif isinstance(gobj, DB.GeometryInstance):
                    sub = gobj.GetInstanceGeometry()
                    if sub:
                        faces.extend(scan_geom(sub))
            return faces

        for pf in scan_geom(geom):
            dot_v = pf.FaceNormal.DotProduct(frame.v)
            if dot_v > 0.99:
                proj = pf.Origin.DotProduct(frame.v)
                key = (round(proj, 3), pf.Area)
                if best_key is None or key > best_key:
                    best_key = key
                    best_face = pf
        return best_face
    except Exception:
        return None


def _place_sloped_spacers_tilted(
    doc, duct, frame, h_mm, spacer_positions_ft, spacer_sym,
    config_data, spacer_settings, config_type_name, target_ws_id, inherited_params
):
    """
    วางหวีให้เอียงขนานตามสโลปของ Duct (Normal = frame.v) โดยใช้ Overload ที่ถูกต้องตาม Revit API:
    - Priority 1: SketchPlane Host (Unhosted จาก Duct) -> NewFamilyInstance(pt, sym, ref_dir, sketch_plane, NonStructural)
    - Priority 2: Duct Top PlanarFace (มาตรฐาน WorkPlaneBased) -> NewFamilyInstance(top_face, face_pt, ref_dir, sym)
      พร้อมดึง Offset ลงมาชิดท้อง Duct (v_min = 0.0 mm) ด้วย measure_instance_in_frame
    คืนค่า (success_bool, placed_count, mode_label, warnings)
    """
    half_h_ft = (float(h_mm) * 0.5) * MM_TO_FEET
    cfg_rot_offset_deg = float(config_data.get("rotation_offset_deg", spacer_settings.get("rotation_offset_deg", 0.0)))
    auto_detect_rot = bool(spacer_settings.get("auto_detect_rotation", True))
    align_z = safe_lower(config_data.get("align_z", spacer_settings.get("align_z", "bottom_flush")))

    ref_dir = frame.u
    if abs(cfg_rot_offset_deg) > 1e-4:
        rad = math.radians(cfg_rot_offset_deg)
        ref_dir = (frame.u * math.cos(rad) + frame.v.CrossProduct(frame.u) * math.sin(rad)).Normalize()

    duct_p0_bot = frame.p0 - (frame.v * half_h_ft)
    top_face = find_duct_top_planar_face(duct, frame)
    sloped_sp = None
    attempt_errors = []

    def create_on_mode(mode_name, pt_center, shift_u, shift_t, rdir):
        duct_bot_pt = pt_center - (frame.v * half_h_ft)
        shifted_bot = duct_bot_pt + (frame.u * shift_u) + (frame.tangent * shift_t)

        if mode_name == "sketch_dir":
            return doc.Create.NewFamilyInstance(
                shifted_bot, spacer_sym, rdir, sloped_sp, DB.Structure.StructuralType.NonStructural
            )
        if mode_name == "sketch_plain":
            return doc.Create.NewFamilyInstance(
                shifted_bot, spacer_sym, sloped_sp, DB.Structure.StructuralType.NonStructural
            )
        if mode_name == "face_obj" and top_face is not None:
            shifted_ctr = pt_center + (frame.u * shift_u) + (frame.tangent * shift_t)
            dist_f = (top_face.Origin - shifted_ctr).DotProduct(top_face.FaceNormal)
            face_pt = shifted_ctr + (top_face.FaceNormal * dist_f)
            return doc.Create.NewFamilyInstance(top_face, face_pt, rdir, spacer_sym)
        if mode_name == "face_ref" and top_face is not None and top_face.Reference is not None:
            shifted_ctr = pt_center + (frame.u * shift_u) + (frame.tangent * shift_t)
            dist_f = (top_face.Origin - shifted_ctr).DotProduct(top_face.FaceNormal)
            face_pt = shifted_ctr + (top_face.FaceNormal * dist_f)
            return doc.Create.NewFamilyInstance(top_face.Reference, face_pt, rdir, spacer_sym)
        return None

    # ทดสอบหาโหมดที่วางและเอียงตามสโลปได้จริงบนชิ้นแรก
    first_pt = frame.get_point_along_curve(spacer_positions_ft[0])
    first_bot = first_pt - (frame.v * half_h_ft)
    chosen_mode = None
    first_inst = None
    always_vert_detected = False

    # เตรียม SketchPlane (ลอง Priority 1 ก่อน)
    try:
        sloped_plane = DB.Plane.CreateByNormalAndOrigin(frame.v, duct_p0_bot)
        sloped_sp = DB.SketchPlane.Create(doc, sloped_plane)
    except Exception as ex_sp:
        attempt_errors.append(u"SketchPlane: {}".format(unicode_safe(ex_sp)))
        sloped_sp = None

    modes_to_try = []
    if sloped_sp is not None:
        modes_to_try.extend(["sketch_dir", "sketch_plain"])
    if top_face is not None:
        modes_to_try.extend(["face_obj", "face_ref"])
    else:
        attempt_errors.append(u"ไม่พบ Top PlanarFace ของ Duct สโลป")

    for mname in modes_to_try:
        cand = None
        try:
            cand = create_on_mode(mname, first_pt, 0.0, 0.0, ref_dir)
            if cand is None:
                continue
            doc.Regenerate()
            tr = cand.GetTransform()
            z_dot = tr.BasisZ.DotProduct(frame.v)
            if z_dot >= 0.99:
                chosen_mode = mname
                first_inst = cand
                break
            else:
                # Family วางได้แต่ไม่ยอมเอียง (BasisZ ยังชี้ดิ่ง Global Z -> มักติด Always Vertical)
                always_vert_detected = True
                try:
                    doc.Delete(cand.Id)
                    doc.Regenerate()
                except Exception:
                    pass
        except Exception as ex_m:
            attempt_errors.append(u"{}: {}".format(mname, unicode_safe(ex_m)))
            if cand is not None:
                try:
                    doc.Delete(cand.Id)
                    doc.Regenerate()
                except Exception:
                    pass

    # ถ้าใช้ Face แทน SketchPlane ให้ลบ SketchPlane ส่วนเกินทิ้ง
    if chosen_mode not in ("sketch_dir", "sketch_plain") and sloped_sp is not None:
        try:
            doc.Delete(sloped_sp.Id)
        except Exception:
            pass
        sloped_sp = None

    if chosen_mode is None or first_inst is None:
        fam_n = get_symbol_names(spacer_sym)[0]
        if always_vert_detected:
            return False, 0, None, [
                u"Family '{}' เปิดติ๊ก Always Vertical ไว้ใน .rfa ทำให้ Revit ล็อกหวีตั้งดิ่งไม่เอียงตามสโลป "
                u"(เปิด Edit Family -> เอาติ๊ก Always Vertical ออก -> Load into Project แล้วหวีจะเอียงขนานดักอัตโนมัติ)".format(fam_n)
            ]
        return False, 0, None, [
            u"วางหวีเอียงตามสโลปไม่สำเร็จ ({}) -> วางแนวตั้งบน ROAD LEVEL แทน".format(u"; ".join(attempt_errors[:2]))
        ]

    # Calibrate ชิ้นแรก: 1) เช็ก Width vs Thickness ในกรอบท้องถิ่น, 2) จัดศูนย์ (u, t), 3) จัดระยะตั้งฉาก (v)
    cal_shift_u = 0.0
    cal_shift_t = 0.0
    v_control_bip = None
    cal_offset_v = 0.0

    meas = measure_instance_in_frame(first_inst, first_bot, frame)
    if meas and auto_detect_rot and abs(cfg_rot_offset_deg) < 1e-4:
        u_span = meas["u_max"] - meas["u_min"]
        t_span = meas["t_max"] - meas["t_min"]
        if t_span > u_span * 1.15 and (t_span - u_span) > 0.05:
            rot_o = first_inst.Location.Point if isinstance(first_inst.Location, DB.LocationPoint) else first_bot
            axis_v = DB.Line.CreateBound(rot_o, rot_o + frame.v)
            DB.ElementTransformUtils.RotateElement(doc, first_inst.Id, axis_v, -math.pi / 2.0)
            ref_dir = frame.tangent
            doc.Regenerate()
            meas = measure_instance_in_frame(first_inst, first_bot, frame)

    # จัดศูนย์กลางในระนาบสโลป (u, tangent)
    if meas:
        u_ctr = 0.5 * (meas["u_min"] + meas["u_max"])
        t_ctr = 0.5 * (meas["t_min"] + meas["t_max"])
        if abs(u_ctr) > (0.5 * MM_TO_FEET) or abs(t_ctr) > (0.5 * MM_TO_FEET):
            move_in_plane = (frame.u * (-u_ctr)) + (frame.tangent * (-t_ctr))
            DB.ElementTransformUtils.MoveElement(doc, first_inst.Id, move_in_plane)
            cal_shift_u = -u_ctr
            cal_shift_t = -t_ctr
            doc.Regenerate()
            meas = measure_instance_in_frame(first_inst, first_bot, frame)

    # จัดระยะตั้งฉากสโลป (v_min = 0.0 mm ให้ท้องหวีแนบสนิทท้อง Duct สโลป!)
    if meas:
        cur_v = meas["v_min"] if align_z == "bottom_flush" else (0.5 * (meas["v_min"] + meas["v_max"]))
        target_v = 0.0 if align_z == "bottom_flush" else half_h_ft
        dv = target_v - cur_v
        if abs(dv) > (0.5 * MM_TO_FEET):
            for bip in ELEVATION_BIPS:
                p_v = first_inst.get_Parameter(bip)
                if not p_v or p_v.IsReadOnly or p_v.StorageType != DB.StorageType.Double:
                    continue
                orig_v = p_v.AsDouble()
                try:
                    p_v.Set(orig_v + dv)
                    doc.Regenerate()
                    meas2 = measure_instance_in_frame(first_inst, first_bot, frame)
                    if meas2:
                        cur_v2 = meas2["v_min"] if align_z == "bottom_flush" else (0.5 * (meas2["v_min"] + meas2["v_max"]))
                        if abs(target_v - cur_v2) <= (2.0 * MM_TO_FEET):
                            v_control_bip = bip
                            cal_offset_v = p_v.AsDouble()
                            break
                        if abs(target_v - cur_v2) < abs(dv) * 0.5:
                            p_v.Set(p_v.AsDouble() + (target_v - cur_v2))
                            doc.Regenerate()
                            meas3 = measure_instance_in_frame(first_inst, first_bot, frame)
                            if meas3:
                                cur_v3 = meas3["v_min"] if align_z == "bottom_flush" else (0.5 * (meas3["v_min"] + meas3["v_max"]))
                                if abs(target_v - cur_v3) <= (2.0 * MM_TO_FEET):
                                    v_control_bip = bip
                                    cal_offset_v = p_v.AsDouble()
                                    break
                    p_v.Set(orig_v)
                    doc.Regenerate()
                except Exception:
                    try:
                        p_v.Set(orig_v)
                        doc.Regenerate()
                    except Exception:
                        pass

    sp_ucom = inherited_params.get("__user_comment__", (None, u""))[1] if (inherited_params and "__user_comment__" in inherited_params) else None
    tag_child_element(first_inst, duct.UniqueId, config_type_name, user_comment=sp_ucom)
    apply_inherited_parameters(first_inst, inherited_params)
    if target_ws_id:
        set_element_workset(first_inst, target_ws_id)

    placed_count = 1
    warnings = []
    extra_insts = []

    # วางชิ้นที่ 2..N ด้วยค่า Calibrated เดียวกันเป๊ะ!
    for d_pos_ft in spacer_positions_ft[1:]:
        pt = frame.get_point_along_curve(d_pos_ft)
        try:
            inst = create_on_mode(chosen_mode, pt, cal_shift_u, cal_shift_t, ref_dir)
            if inst is None:
                continue
            if chosen_mode == "sketch_plain":
                # align orientation to first_inst if plain overload didn't take ref_dir
                doc.Regenerate()
                tr0 = first_inst.GetTransform()
                tr1 = inst.GetTransform()
                dot_x = max(-1.0, min(1.0, tr1.BasisX.DotProduct(tr0.BasisX)))
                cross_v = tr1.BasisX.CrossProduct(tr0.BasisX).DotProduct(frame.v)
                ang = math.atan2(cross_v, dot_x)
                if abs(ang) > 1e-5:
                    ro = inst.Location.Point if isinstance(inst.Location, DB.LocationPoint) else (pt - frame.v * half_h_ft)
                    DB.ElementTransformUtils.RotateElement(doc, inst.Id, DB.Line.CreateBound(ro, ro + frame.v), ang)
            if v_control_bip is not None:
                p_v = inst.get_Parameter(v_control_bip)
                if p_v and not p_v.IsReadOnly:
                    p_v.Set(cal_offset_v)
            tag_child_element(inst, duct.UniqueId, config_type_name, user_comment=sp_ucom)
            apply_inherited_parameters(inst, inherited_params)
            if target_ws_id:
                set_element_workset(inst, target_ws_id)
            placed_count += 1
            extra_insts.append(inst)
        except Exception as ex_sp:
            warnings.append(u"วางหวีสโลปที่ระยะ {:.2f}m ล้มเหลว: {}".format(d_pos_ft * 0.3048, ex_sp))

    if extra_insts:
        doc.Regenerate()

    mode_label = u"Sloped Plane" if chosen_mode in ("sketch_dir", "sketch_plain") else u"Sloped Duct Face"
    return True, placed_count, mode_label, warnings


def place_family_spacers_calibrated(
    doc, duct, frame, h_mm, spacer_positions_ft, spacer_sym, ref_level,
    config_data, spacer_settings, config_type_name, target_ws_id, inherited_params
):
    """
    วาง FamilyInstance ของหวีพร้อม 3D Calibration & Audit:
    - ถ้า Duct มีสโลป (abs(tangent.Z) > 1e-4) และเป็น WorkPlaneBased -> วางหวีเอียงขนานตามสโลปของ Duct!
    - ถ้า Duct แนวราบ -> วางบน ROAD LEVEL พร้อมตรวจ BoundingBox จริงทั้ง X, Y, Z (bottom_flush = 0.0 mm)
    - ตรวจ Audit หลัง doc.Regenerate() ครบทุกชิ้น กันหวีเด้งออกนอกดัก 100%
    คืนค่า (placed_count, mode_label, warnings)
    """
    if not spacer_sym.IsActive:
        spacer_sym.Activate()
        doc.Regenerate()

    # กรณีท่อมีสโลป (และไม่ตั้งดิ่ง 90°) -> วางหวีเอียงขนานตามแนวสโลป Duct!
    is_sloped = (abs(frame.tangent.Z) > 1e-4) and (abs(frame.tangent.Z) < 0.999)
    sloped_warnings = []
    if is_sloped and is_workplane_based_symbol(spacer_sym):
        ok_sloped, cnt_sloped, sl_label, sl_warns = _place_sloped_spacers_tilted(
            doc, duct, frame, h_mm, spacer_positions_ft, spacer_sym,
            config_data, spacer_settings, config_type_name, target_ws_id, inherited_params
        )
        if ok_sloped and cnt_sloped > 0:
            return cnt_sloped, sl_label, sl_warns
        sloped_warnings.extend(sl_warns)

    base_yaw = math.atan2(frame.tangent.Y, frame.tangent.X)
    cfg_rot_offset_deg = float(config_data.get("rotation_offset_deg", spacer_settings.get("rotation_offset_deg", 0.0)))
    auto_detect_rot = bool(spacer_settings.get("auto_detect_rotation", True))
    align_z = safe_lower(config_data.get("align_z", spacer_settings.get("align_z", "bottom_flush")))
    half_h_ft = (float(h_mm) * 0.5) * MM_TO_FEET

    calibrated = False
    target_yaw = base_yaw + math.radians(cfg_rot_offset_deg)
    calibrated_xy_dx = 0.0
    calibrated_xy_dy = 0.0
    z_control_bip = None
    calibrated_z_bias = 0.0
    placed_records = []
    warnings = list(sloped_warnings)

    for d_pos_ft in spacer_positions_ft:
        pt = frame.get_point_along_curve(d_pos_ft)
        duct_bot_pt = pt - (frame.v * half_h_ft)
        target_ref_z = duct_bot_pt.Z if align_z == "bottom_flush" else pt.Z
        place_pt = DB.XYZ(pt.X + calibrated_xy_dx, pt.Y + calibrated_xy_dy, ref_level.Elevation)

        try:
            inst = doc.Create.NewFamilyInstance(
                place_pt,
                spacer_sym,
                ref_level,
                DB.Structure.StructuralType.NonStructural
            )

            if not calibrated:
                doc.Regenerate()

                # 1. ตรวจมุมหมุนจากสัดส่วน BoundingBox (width > thickness -> หมุน -90° ให้หน้าตัดขวางแนวท่อ)
                if auto_detect_rot and abs(cfg_rot_offset_deg) < 1e-4:
                    bbox_raw = inst.get_BoundingBox(None)
                    if bbox_raw:
                        dx_raw = bbox_raw.Max.X - bbox_raw.Min.X
                        dy_raw = bbox_raw.Max.Y - bbox_raw.Min.Y
                        if dx_raw > dy_raw * 1.15 and (dx_raw - dy_raw) > 0.05:
                            target_yaw = base_yaw - (math.pi / 2.0)

                rot_origin = inst.Location.Point if isinstance(inst.Location, DB.LocationPoint) else place_pt
                cur_rot = inst.Location.Rotation if isinstance(inst.Location, DB.LocationPoint) else 0.0
                delta_rot = target_yaw - cur_rot
                if abs(delta_rot) > 1e-5:
                    axis = DB.Line.CreateBound(rot_origin, rot_origin + DB.XYZ.BasisZ)
                    DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, delta_rot)
                doc.Regenerate()

                # 2. Calibrate XY: จัดศูนย์กลาง 3D BoundingBox ให้ตรงแกนกลาง Duct เป๊ะ (กัน Family Origin เยื้องศูนย์!)
                bbox_rot = inst.get_BoundingBox(None)
                if bbox_rot:
                    bb_cx = 0.5 * (bbox_rot.Min.X + bbox_rot.Max.X)
                    bb_cy = 0.5 * (bbox_rot.Min.Y + bbox_rot.Max.Y)
                    xy_dx = pt.X - bb_cx
                    xy_dy = pt.Y - bb_cy
                    if math.hypot(xy_dx, xy_dy) > (0.5 * MM_TO_FEET):
                        DB.ElementTransformUtils.MoveElement(doc, inst.Id, DB.XYZ(xy_dx, xy_dy, 0.0))
                        doc.Regenerate()
                    calibrated_xy_dx = xy_dx
                    calibrated_xy_dy = xy_dy

                # 3. Calibrate Z: หาพารามิเตอร์ที่คุม Z จริงพร้อมตรวจ BoundingBox หลัง Regenerate
                ok_z, found_bip, _ = adjust_instance_z_verified(doc, inst, target_ref_z, align_z=align_z)
                z_control_bip = found_bip
                if z_control_bip is not None:
                    p_z = inst.get_Parameter(z_control_bip)
                    if p_z and p_z.HasValue:
                        calibrated_z_bias = p_z.AsDouble() - (target_ref_z - ref_level.Elevation)
                calibrated = True
            else:
                rot_origin = inst.Location.Point if isinstance(inst.Location, DB.LocationPoint) else place_pt
                cur_rot = inst.Location.Rotation if isinstance(inst.Location, DB.LocationPoint) else 0.0
                delta_rot = target_yaw - cur_rot
                if abs(delta_rot) > 1e-5:
                    axis = DB.Line.CreateBound(rot_origin, rot_origin + DB.XYZ.BasisZ)
                    DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, delta_rot)

                if z_control_bip is not None:
                    p_z = inst.get_Parameter(z_control_bip)
                    if p_z and not p_z.IsReadOnly:
                        target_elev = (target_ref_z - ref_level.Elevation) + calibrated_z_bias
                        p_z.Set(target_elev)

            sp_ucom = inherited_params.get("__user_comment__", (None, u""))[1] if (inherited_params and "__user_comment__" in inherited_params) else None
            tag_child_element(inst, duct.UniqueId, config_type_name, user_comment=sp_ucom)
            apply_inherited_parameters(inst, inherited_params)
            if target_ws_id:
                set_element_workset(inst, target_ws_id)
            placed_records.append((inst, pt, target_ref_z))
        except Exception as ex_sp:
            warnings.append(u"วาง Spacer ที่ระยะ {:.2f}m ล้มเหลว: {}".format(d_pos_ft * 0.3048, ex_sp))

    # 4. Post-Placement 3D BoundingBox Audit & Auto-Correction (ตรวจทุกชิ้นหลัง Regenerate กันหวีเด้งออกนอกดัก!)
    if placed_records:
        doc.Regenerate()
        tol_audit_ft = 2.0 * MM_TO_FEET
        max_xy_err_mm = 0.0
        max_z_err_mm = 0.0
        corrected_any = False

        for inst, pt, target_ref_z in placed_records:
            cur_z, bb = get_bbox_ref_z(inst, align_z=align_z)
            if not bb:
                continue
            bb_cx = 0.5 * (bb.Min.X + bb.Max.X)
            bb_cy = 0.5 * (bb.Min.Y + bb.Max.Y)
            ex = pt.X - bb_cx
            ey = pt.Y - bb_cy
            if math.hypot(ex, ey) > tol_audit_ft:
                try:
                    DB.ElementTransformUtils.MoveElement(doc, inst.Id, DB.XYZ(ex, ey, 0.0))
                    corrected_any = True
                except Exception:
                    pass

            if cur_z is not None and abs(target_ref_z - cur_z) > tol_audit_ft:
                adjust_instance_z_verified(doc, inst, target_ref_z, align_z=align_z, preferred_bip=z_control_bip)
                corrected_any = True

        if corrected_any:
            doc.Regenerate()

        for inst, pt, target_ref_z in placed_records:
            final_z, fbb = get_bbox_ref_z(inst, align_z=align_z)
            if fbb:
                fcx = 0.5 * (fbb.Min.X + fbb.Max.X)
                fcy = 0.5 * (fbb.Min.Y + fbb.Max.Y)
                xy_err = math.hypot(pt.X - fcx, pt.Y - fcy) * FEET_TO_MM
                if xy_err > max_xy_err_mm:
                    max_xy_err_mm = xy_err
            if final_z is not None:
                z_err = abs(target_ref_z - final_z) * FEET_TO_MM
                if z_err > max_z_err_mm:
                    max_z_err_mm = z_err

        if max_xy_err_mm > 10.0 or max_z_err_mm > 10.0:
            warnings.append(
                u"ตรวจพบหวีบางชิ้นคลาดเคลื่อนจากแกน Duct (XY={:.1f}mm, Z={:.1f}mm) — กรุณาตรวจสอบ Family '{}'".format(
                    max_xy_err_mm, max_z_err_mm, get_symbol_names(spacer_sym)[0]
                )
            )

    return len(placed_records), ref_level.Name, warnings


def place_line_based_spacer(
    doc, duct, frame, h_mm, line_sym, ref_level,
    start_off_mm, end_off_mm, max_spacing_mm,
    config_type_name, target_ws_id, inherited_params
):
    """วางหวีแบบ Line-Based (CurveBased) บน ROAD LEVEL พร้อมตั้งค่า Start/End Offset & Max Spacing"""
    # Line-Based บน Level รองรับเฉพาะแนวราบ (ท่อสโลปให้กลับไปใช้ Point-Based อัตโนมัติ)
    if abs(frame.p1.Z - frame.p0.Z) > (5.0 * MM_TO_FEET):
        return 0, u"ท่อมีสโลป -> สลับไปวางแบบ Point-Based Unhosted อัตโนมัติ"

    if not line_sym.IsActive:
        line_sym.Activate()
        doc.Regenerate()

    half_h_ft = (float(h_mm) * 0.5) * MM_TO_FEET
    bot_z = frame.p0.Z - half_h_ft
    lp0 = DB.XYZ(frame.p0.X, frame.p0.Y, ref_level.Elevation)
    lp1 = DB.XYZ(frame.p1.X, frame.p1.Y, ref_level.Elevation)
    line = DB.Line.CreateBound(lp0, lp1)

    inst = doc.Create.NewFamilyInstance(line, line_sym, ref_level, DB.Structure.StructuralType.NonStructural)
    doc.Regenerate()

    # ตั้งระดับ Z ให้ชิดก้น Duct แบบตรวจยืนยัน BoundingBox จริง
    adjust_instance_z_verified(doc, inst, bot_z, align_z="bottom_flush")

    # ตั้งค่า Parameters ของ Line-Based Family
    param_map = [
        ("Start Offset", start_off_mm * MM_TO_FEET),
        ("End Offset", end_off_mm * MM_TO_FEET),
        ("Max Spacing", max_spacing_mm * MM_TO_FEET),
        ("Spacing EQ From Start End", 1),
        ("Spacing EQ", 0),
        ("Spacing Max From Start", 0),
    ]
    for pname, pval in param_map:
        try:
            p = inst.LookupParameter(pname)
            if p and not p.IsReadOnly:
                p.Set(pval)
        except Exception:
            pass

    sp_ucom = inherited_params.get("__user_comment__", (None, u""))[1] if (inherited_params and "__user_comment__" in inherited_params) else None
    tag_child_element(inst, duct.UniqueId, config_type_name, user_comment=sp_ucom)
    apply_inherited_parameters(inst, inherited_params)
    if target_ws_id:
        set_element_workset(inst, target_ws_id)
    return 1, None


def create_directshape_spacer(
    doc, center_pt, frame, width_mm, height_mm, thickness_mm=100.0,
    conduit_specs=None, cut_holes=True, width_inset_mm=50.0, top_inset_mm=25.0, align_z="bottom_flush"
):
    """
    สร้าง 3D Concrete Spacer Block (DirectShape) ขนาดจริงตามหน้างาน (หดซ้ายขวา 50mm, หัวบน 25mm, ชิดก้น Duct)
    พร้อมเจาะรูกลมตรงตำแหน่งท่อทุกเส้น (รองรับทั้ง Grid, Multi-Layer ผสม Ø200+Ø110, และ Coords)
    """
    sp_w_mm = max(float(width_mm) - float(width_inset_mm), 50.0)
    sp_h_mm = max(float(height_mm) - float(top_inset_mm), 50.0)
    w_ft = sp_w_mm * MM_TO_FEET
    h_ft = sp_h_mm * MM_TO_FEET
    t_ft = float(thickness_mm) * MM_TO_FEET

    half_w = w_ft / 2.0
    half_t = t_ft / 2.0
    duct_half_h = (float(height_mm) * 0.5) * MM_TO_FEET

    # ระนาบฐานของ Spacer
    plane_origin = center_pt - (frame.tangent * half_t)

    if align_z == "bottom_flush":
        y_min = -duct_half_h
        y_max = -duct_half_h + h_ft
    else:
        y_min = -h_ft / 2.0
        y_max = h_ft / 2.0

    c0 = plane_origin - (frame.u * half_w) + (frame.v * y_min)
    c1 = plane_origin + (frame.u * half_w) + (frame.v * y_min)
    c2 = plane_origin + (frame.u * half_w) + (frame.v * y_max)
    c3 = plane_origin - (frame.u * half_w) + (frame.v * y_max)

    outer_loop = DB.CurveLoop()
    outer_loop.Append(DB.Line.CreateBound(c0, c1))
    outer_loop.Append(DB.Line.CreateBound(c1, c2))
    outer_loop.Append(DB.Line.CreateBound(c2, c3))
    outer_loop.Append(DB.Line.CreateBound(c3, c0))

    solid = None
    if cut_holes and conduit_specs:
        try:
            margin_ft = 5.0 * MM_TO_FEET
            holes = []
            holes_valid = True
            for cs in conduit_specs:
                lx = cs["u_mm"] * MM_TO_FEET
                ly = cs["local_y_mm"] * MM_TO_FEET
                hr = (cs["dia_mm"] * 0.5 + 2.0) * MM_TO_FEET
                if (lx - hr < -half_w + margin_ft or lx + hr > half_w - margin_ft or
                        ly - hr < y_min + margin_ft or ly + hr > y_max - margin_ft):
                    holes_valid = False
                    break
                holes.append((lx, ly, hr))

            if holes_valid and len(holes) > 1:
                for i in range(len(holes)):
                    x1, y1, r1 = holes[i]
                    for j in range(i + 1, len(holes)):
                        x2, y2, r2 = holes[j]
                        if math.hypot(x2 - x1, y2 - y1) < (r1 + r2 + 3.0 * MM_TO_FEET):
                            holes_valid = False
                            break
                    if not holes_valid:
                        break

            if holes_valid and holes:
                loop_list = List[DB.CurveLoop]()
                loop_list.Add(outer_loop)
                for lx, ly, hr in holes:
                    hc = plane_origin + (frame.u * lx) + (frame.v * ly)
                    a0 = hc + (frame.u * hr)
                    a1 = hc - (frame.u * hr)
                    mid1 = hc - (frame.v * hr)
                    mid2 = hc + (frame.v * hr)
                    hl = DB.CurveLoop()
                    hl.Append(DB.Arc.Create(a0, a1, mid1))
                    hl.Append(DB.Arc.Create(a1, a0, mid2))
                    loop_list.Add(hl)

                solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(loop_list, frame.tangent, t_ft)
        except Exception:
            solid = None

    if solid is None:
        loop_list = List[DB.CurveLoop]()
        loop_list.Add(outer_loop)
        solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(loop_list, frame.tangent, t_ft)

    geom_list = List[DB.GeometryObject]()
    geom_list.Add(solid)
    sp_cat = DB.BuiltInCategory.OST_ElectricalEquipment
    if not DB.DirectShape.IsValidCategoryId(DB.ElementId(sp_cat), doc):
        sp_cat = DB.BuiltInCategory.OST_ConduitFitting
    ds = DB.DirectShape.CreateElement(doc, DB.ElementId(sp_cat))
    ds.ApplicationId = "P13_DuctBank_Spacer"
    ds.ApplicationDataId = "Spacer"
    ds.SetShape(geom_list)
    ds.Name = u"Concrete Spacer {:.0f}x{:.0f}x{:.0f}mm".format(sp_w_mm, sp_h_mm, float(thickness_mm))
    return ds


# ----------------------------------------------------------------------
# 9. Tracking, Multi-Category Indexing & Purge
# ----------------------------------------------------------------------
def tag_child_element(element, duct_unique_id, config_type_name=None, user_comment=None):
    try:
        p_guid = element.LookupParameter(GUID_PARAM_NAME)
        if p_guid and not p_guid.IsReadOnly:
            p_guid.Set(duct_unique_id)
    except Exception:
        pass

    comment_val = u"{}{}".format(COMMENT_PREFIX, duct_unique_id)
    if config_type_name:
        comment_val = u"{}{}{}".format(comment_val, CFG_MARKER, config_type_name)
    if user_comment:
        uc = unicode_safe(user_comment).strip()
        if uc:
            comment_val = u"{} | {}".format(uc, comment_val)
    try:
        p_com = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p_com and not p_com.IsReadOnly:
            p_com.Set(comment_val)
    except Exception:
        pass


def extract_parent_info(element):
    parent_guid = None
    saved_cfg_name = None

    try:
        p_com = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p_com and p_com.HasValue:
            val = p_com.AsString()
            if val and COMMENT_PREFIX in val:
                raw = val.split(COMMENT_PREFIX, 1)[1]
                if CFG_MARKER in raw:
                    g_part, c_part = raw.split(CFG_MARKER, 1)
                    parent_guid = g_part.strip()
                    saved_cfg_name = c_part.strip()
                else:
                    parent_guid = raw.strip()
    except Exception:
        pass

    if not parent_guid:
        try:
            p_guid = element.LookupParameter(GUID_PARAM_NAME)
            if p_guid and p_guid.HasValue and p_guid.AsString():
                parent_guid = p_guid.AsString().strip()
        except Exception:
            pass

    if not parent_guid:
        try:
            if isinstance(element, DB.DirectShape) and element.ApplicationDataId:
                if element.ApplicationDataId != "Spacer":
                    parent_guid = element.ApplicationDataId.strip()
        except Exception:
            pass

    return parent_guid, saved_cfg_name


def index_all_child_elements(doc):
    """สแกน Conduits + Spacers ครบทุกหมวด (รวม Electrical Equipment ทั้ง Point & Line-Based)"""
    child_map = {}
    saved_cfg_map = {}

    conduits = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Electrical.Conduit)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    for el in conduits:
        pg, cfg_name = extract_parent_info(el)
        if pg:
            if pg not in child_map:
                child_map[pg] = []
            child_map[pg].append(el.Id)
            if cfg_name and pg not in saved_cfg_map:
                saved_cfg_map[pg] = cfg_name

    cat_list = List[DB.BuiltInCategory]()
    for bic in SPACER_CATEGORIES:
        cat_list.Add(bic)
    multi_filter = DB.ElementMulticategoryFilter(cat_list)

    spacer_elems = (
        DB.FilteredElementCollector(doc)
        .WherePasses(multi_filter)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    for el in spacer_elems:
        if isinstance(el, DB.FamilyInstance) and el.SuperComponent is not None:
            continue
        pg, cfg_name = extract_parent_info(el)
        if pg:
            if pg not in child_map:
                child_map[pg] = []
            child_map[pg].append(el.Id)
            if cfg_name and pg not in saved_cfg_map:
                saved_cfg_map[pg] = cfg_name

    return child_map, saved_cfg_map


def purge_children_by_ids(doc, child_ids):
    if not child_ids:
        return 0

    # รวบรวม Conduit Fittings (ข้อต่อโค้ง/ข้อต่อตรง) ที่ต่ออยู่กับ Conduit เดิมด้วย เพื่อไม่ให้เหลือข้อต่อลอยค้าง
    extra_fitting_ids = []
    seen_ids = set(get_id_val(cid) for cid in child_ids)
    for cid in child_ids:
        try:
            el = doc.GetElement(cid)
            if isinstance(el, DB.Electrical.Conduit) and el.ConnectorManager:
                for conn in el.ConnectorManager.Connectors:
                    if not conn.IsConnected:
                        continue
                    for ref in conn.AllRefs:
                        owner = ref.Owner
                        if not owner or not owner.Category:
                            continue
                        if get_id_val(owner.Category.Id) == int(DB.BuiltInCategory.OST_ConduitFitting):
                            oid = get_id_val(owner.Id)
                            if oid not in seen_ids:
                                seen_ids.add(oid)
                                extra_fitting_ids.append(owner.Id)
        except Exception:
            pass

    count = 0
    for cid in list(extra_fitting_ids) + list(child_ids):
        try:
            if doc.GetElement(cid) is not None:
                doc.Delete(cid)
                count += 1
        except Exception:
            pass
    return count


# ----------------------------------------------------------------------
# 10. Runtime Cache & Master Duct Bank Generation Function
# ----------------------------------------------------------------------
def build_runtime_cache(doc, cfg_cache, include_child_map=True):
    point_syms, line_syms = collect_spacer_symbols_cache(doc, cfg_cache["spacer_settings"])
    cache = {
        "worksets": get_user_worksets_cache(doc),
        "conduit_types": get_all_conduit_types_cache(doc),
        "point_spacer_symbols": point_syms,
        "line_spacer_symbols": line_syms,
        "manhole_bounds": collect_manhole_bounds_cache(doc),
        "child_map": {},
        "saved_cfg_map": {},
    }
    if include_child_map:
        cm, scm = index_all_child_elements(doc)
        cache["child_map"] = cm
        cache["saved_cfg_map"] = scm
    return cache


def generate_duct_bank_for_duct(doc, duct, config_data, cfg_cache, runtime_cache, existing_child_ids=None, spacers_only=False):
    report = {
        "duct_id": get_id_val(duct),
        "conduits": 0,
        "created_conduit_ids": [],
        "spacers": 0,
        "spacer_type": u"None",
        "purged": 0,
        "workset_id": None,
        "workset_name": u"",
        "system_code": u"",
        "inherited_params": {},
        "config_type_name": config_data.get("type_name", u""),
        "warnings": [],
        "errors": [],
    }

    loc = duct.Location
    if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
        report["errors"].append(u"Duct ไม่มี LocationCurve")
        return report

    curve = loc.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)

    try:
        frame = DuctCoordinateFrame(p0, p1, duct=duct)
    except Exception as ex:
        report["errors"].append(u"คำนวณเวกเตอร์ไม่สำเร็จ: {}".format(ex))
        return report

    conduit_level_id = get_best_level_id(duct, doc)
    if conduit_level_id == DB.ElementId.InvalidElementId:
        report["errors"].append(u"ไม่พบ Level สำหรับอ้างอิง")
        return report

    spacer_settings = cfg_cache["spacer_settings"]
    systems_dict = cfg_cache["systems"]
    diameter_aliases = cfg_cache["diameter_aliases"]
    config_type_name = config_data.get("type_name", u"")

    # 1. System & Workset
    target_ws_id, ws_name, system_code, align_parent = resolve_workset_assignment(
        doc, duct, runtime_cache["worksets"], systems_dict, config_data=config_data
    )
    report["workset_id"] = target_ws_id
    report["workset_name"] = ws_name
    report["system_code"] = system_code or u"Auto/Inherit"
    if target_ws_id and align_parent:
        set_element_workset(duct, target_ws_id)
        try:
            cm = getattr(duct, "ConnectorManager", None)
            if cm is not None:
                for conn in cm.Connectors:
                    for ref in conn.AllRefs:
                        owner = getattr(ref, "Owner", None)
                        if owner is not None and owner.Category is not None:
                            if get_id_val(owner.Category.Id) == int(DB.BuiltInCategory.OST_DuctFitting):
                                set_element_workset(owner, target_ws_id)
        except Exception:
            pass

    # Read inherited parameters from Parent Duct (CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings + all CNT_*/PS_*)
    inherit_names = spacer_settings.get(
        "inherit_parameters",
        ["CNT_System Type", "CNT_Zone Element", "CNT_Remarks", "PS_Warnings"]
    )
    auto_cnt_ps = bool(spacer_settings.get("auto_inherit_cnt_ps", True))
    preserve_old = bool(spacer_settings.get("preserve_existing_child_params", True))

    inherited_params = read_inherited_parameters(
        duct, system_code, systems_dict, inherit_names, auto_cnt_ps=auto_cnt_ps
    )
    w_mm, h_mm = get_duct_dimensions_mm(duct)

    # 2. Snapshot preserved parameters from old children BEFORE Purging (ค่าที่เคยกรอกบนท่อ/หวีเดิมไม่หาย!)
    old_ids = existing_child_ids if existing_child_ids is not None else runtime_cache["child_map"].get(duct.UniqueId, [])
    old_snap = (
        snapshot_old_children_parameters(doc, old_ids, frame, h_mm, inherit_names, auto_cnt_ps=auto_cnt_ps)
        if (preserve_old and old_ids)
        else {"conduit_by_lane": {}, "conduit_common": {}, "spacer_common": {}, "fitting_common": {}, "restored_param_keys": set()}
    )

    spacer_params = merge_preserved_params(inherited_params, old_snap["spacer_common"])
    fitting_params = merge_preserved_params(inherited_params, old_snap["fitting_common"])
    report["inherited_params"] = fitting_params
    report["preserved_keys"] = sorted(
        k for k in set(list(inherited_params.keys()) + list(old_snap["restored_param_keys"]))
        if k != "__user_comment__"
    )

    purge_ids = old_ids
    if spacers_only and old_ids:
        purge_ids = []
        for oid in old_ids:
            oel = doc.GetElement(oid)
            if oel is not None and oel.Category is not None:
                cid_v = get_id_val(oel.Category.Id)
                if cid_v in (int(DB.BuiltInCategory.OST_Conduit), int(DB.BuiltInCategory.OST_ConduitFitting)):
                    continue
            purge_ids.append(oid)
    report["purged"] = purge_children_by_ids(doc, purge_ids)

    # 3. Expand Conduits (Grid / Layers / Coords) & Envelope Cover Check
    conduit_specs = expand_profile_conduits(config_data, w_mm, h_mm)
    if not conduit_specs:
        report["errors"].append(u"Profile ไม่มีนิยามตำแหน่งท่อ Conduit")
        return report

    # Cover / envelope validation
    for cs in conduit_specs:
        r_mm = cs["dia_mm"] * 0.5
        if (abs(cs["u_mm"]) + r_mm > (w_mm * 0.5) + 2.0 or
                cs["v_from_bottom_mm"] - r_mm < -2.0 or
                cs["v_from_bottom_mm"] + r_mm > h_mm + 2.0):
            report["warnings"].append(
                u"ท่อบางเส้นเกินขอบกล่อง Duct ({}x{}mm) — กรุณาตรวจ Profile '{}'".format(w_mm, h_mm, config_data.get("code", config_type_name))
            )
            break

    # 4. Create Conduits (พร้อมยืด/ตัดปลายท่อให้เสมอผนังในบ่อ และคืนค่าพารามิเตอร์เดิมรายเลน!)
    if not spacers_only:
        trim_mh = bool(spacer_settings.get("trim_conduits_to_manhole_wall", True))
        mh0_faces = []
        mh1_faces = []
        if trim_mh:
            mh0, mh1 = find_manholes_at_duct_ends(doc, duct, runtime_cache["manhole_bounds"])
            if mh0 is not None:
                mh0_faces = _extract_manhole_wall_faces(mh0)
            if mh1 is not None:
                mh1_faces = _extract_manhole_wall_faces(mh1)

        ct_cache_local = {}
        dia_warn_recorded = False
        for idx_c, cs in enumerate(conduit_specs):
            ov_name = cs.get("conduit_type_override")
            ct_key = ov_name or u"__DEFAULT__"
            if ct_key not in ct_cache_local:
                ct_obj, warn_c = resolve_conduit_type(
                    runtime_cache["conduit_types"], config_data, system_code, systems_dict, override_name=ov_name
                )
                ct_cache_local[ct_key] = ct_obj
                if warn_c:
                    report["warnings"].append(warn_c)
            conduit_type = ct_cache_local[ct_key]
            if not conduit_type:
                report["errors"].append(u"ไม่พบ Conduit Type ในโปรเจกต์")
                return report

            offset = frame.get_local_to_world_offset(cs["u_mm"] * MM_TO_FEET, cs["local_y_mm"] * MM_TO_FEET)
            c_start = p0 + offset
            c_end = p1 + offset

            # ยืด/ตัดปลายท่อให้เสมอผนังด้านในบ่อ Manhole พอดี
            if mh0_faces:
                new_cs = compute_conduit_end_flush_to_manhole_wall(c_start, -frame.tangent, mh0_faces)
                if new_cs.DistanceTo(c_end) >= (100.0 * MM_TO_FEET):
                    c_start = new_cs
            if mh1_faces:
                new_ce = compute_conduit_end_flush_to_manhole_wall(c_end, frame.tangent, mh1_faces)
                if c_start.DistanceTo(new_ce) >= (100.0 * MM_TO_FEET):
                    c_end = new_ce

            try:
                conduit = DB.Electrical.Conduit.Create(doc, conduit_type.Id, c_start, c_end, conduit_level_id)
                dia_warn = set_conduit_diameter_verified(conduit, cs["dia_mm"], diameter_aliases)
                if dia_warn and not dia_warn_recorded:
                    report["warnings"].append(dia_warn)
                    dia_warn_recorded = True

                lane_key = (int(round(cs["u_mm"] / 20.0)), int(round(cs["v_from_bottom_mm"] / 20.0)))
                lane_old = old_snap["conduit_by_lane"].get(lane_key) or old_snap["conduit_common"]
                c_params = merge_preserved_params(inherited_params, lane_old)
                c_ucom = c_params.get("__user_comment__", (None, u""))[1] if "__user_comment__" in c_params else None

                tag_child_element(conduit, duct.UniqueId, config_type_name, user_comment=c_ucom)
                apply_inherited_parameters(conduit, c_params)
                if target_ws_id:
                    set_element_workset(conduit, target_ws_id)
                report["conduits"] += 1
                report["created_conduit_ids"].append(conduit.Id)
            except Exception as ex_c:
                report["warnings"].append(u"สร้าง Conduit #{} ล้มเหลว: {}".format(idx_c + 1, ex_c))

    # 5. Compute Spacer Spacing (รองรับ User UI Override เฉพาะระบบ / ทุกระบบ + System defaults!)
    pit_off_mm, bend_off_mm, max_sp_mm = resolve_spacer_spacing_rules(config_data, system_code, cfg_cache)
    report["spacer_rules_used"] = (pit_off_mm, bend_off_mm, max_sp_mm)

    start_off_mm, end_off_mm = classify_duct_ends(doc, duct, runtime_cache["manhole_bounds"], pit_off_mm, bend_off_mm)
    spacer_positions_ft = calculate_spacer_positions_ft(frame, start_off_mm, end_off_mm, max_sp_mm)

    ref_level = get_spacer_reference_level(doc, duct, spacer_settings.get("reference_level_name", "ROAD LEVEL"))
    placement_mode = safe_lower(spacer_settings.get("placement_mode", "point_unhosted"))

    # Option A: Line-Based mode (if user selected in Settings and duct is flat)
    placed_line = False
    if placement_mode == "line_based" and ref_level:
        line_sym = resolve_line_spacer_symbol(
            runtime_cache["line_spacer_symbols"], config_data, system_code, systems_dict
        )
        if line_sym:
            try:
                cnt_lb, lb_warn = place_line_based_spacer(
                    doc, duct, frame, h_mm, line_sym, ref_level,
                    start_off_mm, end_off_mm, max_sp_mm,
                    config_type_name, target_ws_id, spacer_params
                )
                if cnt_lb > 0:
                    f_n, t_n = get_symbol_names(line_sym)
                    report["spacers"] += cnt_lb
                    report["spacer_type"] = u"Line-Based: {} : {}".format(f_n, t_n)
                    placed_line = True
                elif lb_warn:
                    report["warnings"].append(lb_warn)
            except Exception as ex_lb:
                report["warnings"].append(u"Line-Based Spacer ล้มเหลว ({}) -> สลับไป Point-Based".format(ex_lb))

    # Option B: Point-Based Unhosted on ROAD LEVEL / Sloped Plane (Default & Recommended!)
    if not placed_line:
        spacer_sym = resolve_spacer_symbol(
            runtime_cache["point_spacer_symbols"],
            config_data, w_mm, h_mm, system_code, systems_dict, spacer_settings
        )
        if spacer_sym and ref_level:
            f_name, t_name = get_symbol_names(spacer_sym)
            placed_cnt, sp_mode_label, sp_warns = place_family_spacers_calibrated(
                doc, duct, frame, h_mm, spacer_positions_ft, spacer_sym, ref_level,
                config_data, spacer_settings, config_type_name, target_ws_id, spacer_params
            )
            report["spacer_type"] = u"Family: {} : {} ({})".format(f_name, t_name, sp_mode_label or ref_level.Name)
            report["spacers"] += placed_cnt
            report["warnings"].extend(sp_warns)
        elif spacer_settings.get("allow_directshape_fallback", True):
            thickness_mm = float(spacer_settings.get("default_thickness_mm", 100.0))
            w_inset = float(config_data.get("width_inset_mm", spacer_settings.get("default_width_inset_mm", 50.0)))
            t_inset = float(config_data.get("top_inset_mm", spacer_settings.get("default_top_inset_mm", 25.0)))
            align_z = safe_lower(config_data.get("align_z", spacer_settings.get("align_z", "bottom_flush")))
            cut_holes = bool(spacer_settings.get("directshape_cut_holes", True))
            report["spacer_type"] = u"3D Concrete Spacer (DirectShape {:.0f}x{:.0f}x{:.0f}mm)".format(
                max(w_mm - w_inset, 50.0), max(h_mm - t_inset, 50.0), thickness_mm
            )
            sp_ucom = spacer_params.get("__user_comment__", (None, u""))[1] if "__user_comment__" in spacer_params else None
            for d_pos_ft in spacer_positions_ft:
                pt = frame.get_point_along_curve(d_pos_ft)
                try:
                    ds = create_directshape_spacer(
                        doc, pt, frame, w_mm, h_mm,
                        thickness_mm=thickness_mm,
                        conduit_specs=conduit_specs,
                        cut_holes=cut_holes,
                        width_inset_mm=w_inset,
                        top_inset_mm=t_inset,
                        align_z=align_z
                    )
                    tag_child_element(ds, duct.UniqueId, config_type_name, user_comment=sp_ucom)
                    apply_inherited_parameters(ds, spacer_params)
                    ds.ApplicationDataId = duct.UniqueId
                    if target_ws_id:
                        set_element_workset(ds, target_ws_id)
                    report["spacers"] += 1
                except Exception as ex_ds:
                    report["warnings"].append(u"สร้าง 3D Spacer ที่ระยะ {:.2f}m ล้มเหลว: {}".format(d_pos_ft * 0.3048, ex_ds))

    return report


# ----------------------------------------------------------------------
# 10B. Auto Conduit Elbow / Union Fitting Connector at Duct Bends
# ----------------------------------------------------------------------
def find_connected_neighbor_ducts(doc, duct):
    """
    ค้นหา Duct ข้างเคียงที่ต่อเชื่อมกับ duct ผ่าน Duct Fitting (1-2 ชั้น เช่น Elbow / Transition / Union)
    หรือเชื่อมต่อโดยตรง คืนค่า list ของ (my_end_pt, neighbor_duct, neighbor_end_pt, fitting_or_none)
    """
    neighbors = []
    duct_id_val = get_id_val(duct)
    seen_nb = set()

    def walk_fitting(my_pt, fit_elem, visited_fits, depth):
        if depth > 2:
            return
        fid = get_id_val(fit_elem)
        if fid in visited_fits:
            return
        visited_fits.add(fid)
        try:
            fm = fit_elem.MEPModel.ConnectorManager if fit_elem.MEPModel else None
            if not fm:
                return
            for fconn in fm.Connectors:
                if not fconn.IsConnected:
                    continue
                for fref in fconn.AllRefs:
                    fowner = fref.Owner
                    if not fowner:
                        continue
                    foid = get_id_val(fowner)
                    if foid == duct_id_val or foid == fid:
                        continue
                    if is_duct(fowner):
                        if foid not in seen_nb:
                            seen_nb.add(foid)
                            neighbors.append((my_pt, fowner, fref.Origin, fit_elem))
                    elif fowner.Category and get_id_val(fowner.Category.Id) == int(DB.BuiltInCategory.OST_DuctFitting):
                        walk_fitting(my_pt, fowner, visited_fits, depth + 1)
        except Exception:
            pass

    try:
        conn_mgr = duct.ConnectorManager
        if not conn_mgr:
            return neighbors

        for conn in conn_mgr.Connectors:
            if not conn.IsConnected:
                continue
            my_pt = conn.Origin
            for ref in conn.AllRefs:
                owner = ref.Owner
                if not owner or get_id_val(owner) == duct_id_val:
                    continue
                oid = get_id_val(owner)
                if is_duct(owner):
                    if oid not in seen_nb:
                        seen_nb.add(oid)
                        neighbors.append((my_pt, owner, ref.Origin, None))
                elif owner.Category and get_id_val(owner.Category.Id) == int(DB.BuiltInCategory.OST_DuctFitting):
                    walk_fitting(my_pt, owner, set(), 1)
    except Exception:
        pass
    return neighbors


def _collect_conduits_for_neighbor_duct(doc, duct, generated_map, runtime_cache):
    """รวบรวม Conduit ที่เป็นของ duct (ทั้งที่เพิ่งสร้าง, จาก child_map, หรือสแกนภายในกรอบ Duct ข้างเคียง)"""
    uid = duct.UniqueId
    if uid in generated_map:
        res = []
        for cid in generated_map[uid]:
            el = doc.GetElement(cid)
            if isinstance(el, DB.Electrical.Conduit):
                res.append(el)
        return res

    # 1. จาก child_map (เคยสร้างด้วยเครื่องมือ P13 มาก่อน)
    child_ids = runtime_cache.get("child_map", {}).get(uid, [])
    if child_ids:
        res = []
        for cid in child_ids:
            el = doc.GetElement(cid)
            if isinstance(el, DB.Electrical.Conduit):
                res.append(el)
        if res:
            return res

    # 2. Geometric fallback: ค้นหา Conduit ที่ขนานและอยู่ภายในกรอบ BoundingBox ของ Duct ข้างเคียง
    try:
        loc = duct.Location
        if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
            return []
        bb = duct.get_BoundingBox(None)
        if not bb:
            return []
        p0 = loc.Curve.GetEndPoint(0)
        p1 = loc.Curve.GetEndPoint(1)
        frame = DuctCoordinateFrame(p0, p1, duct=duct)
        w_mm, h_mm = get_duct_dimensions_mm(duct)
        half_w = (w_mm * 0.5 * MM_TO_FEET) + 0.1
        half_h = (h_mm * 0.5 * MM_TO_FEET) + 0.1

        pad = DB.XYZ(0.25, 0.25, 0.25)
        outline = DB.Outline(bb.Min - pad, bb.Max + pad)
        bb_filter = DB.BoundingBoxIntersectsFilter(outline)
        nearby = (
            DB.FilteredElementCollector(doc)
            .OfClass(DB.Electrical.Conduit)
            .WherePasses(bb_filter)
            .WhereElementIsNotElementType()
            .ToElements()
        )
        found = []
        for c in nearby:
            cloc = c.Location
            if not isinstance(cloc, DB.LocationCurve) or not cloc.Curve:
                continue
            cp0, cp1 = cloc.Curve.GetEndPoint(0), cloc.Curve.GetEndPoint(1)
            cvec = cp1 - cp0
            if cvec.GetLength() < 0.01:
                continue
            if abs(cvec.Normalize().DotProduct(frame.tangent)) < 0.98:
                continue
            mid = (cp0 + cp1) * 0.5
            rel = mid - p0
            along = rel.DotProduct(frame.tangent)
            if along < -0.5 or along > frame.length + 0.5:
                continue
            if abs(rel.DotProduct(frame.u)) <= half_w and abs(rel.DotProduct(frame.v)) <= half_h:
                found.append(c)
        return found
    except Exception:
        return []


def _get_open_conduit_end_near_point(conduit, junction_pt, max_dist_ft):
    """ดึง Connector ปลายท่อ Conduit ที่ยังไม่ถูกเชื่อมต่อ และอยู่ใกล้จุดต่อ junction_pt ที่สุด"""
    try:
        loc = conduit.Location
        if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
            return None
        crv = loc.Curve
        c_len = crv.Length
        if c_len < 0.05:
            return None

        cm = conduit.ConnectorManager
        if not cm:
            return None

        conns = list(cm.Connectors)
        if len(conns) < 2:
            return None

        best_c = None
        best_d = 1e18
        for c in conns:
            d = c.Origin.DistanceTo(junction_pt)
            if d < best_d:
                best_d = d
                best_c = c

        if not best_c or best_c.IsConnected or best_d > max_dist_ft:
            return None

        other_c = [c for c in conns if c != best_c][0]
        out_vec = best_c.Origin - other_c.Origin
        if out_vec.GetLength() < 1e-6:
            return None
        out_dir = out_vec.Normalize()

        pd = conduit.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
        dia_mm = (pd.AsDouble() * FEET_TO_MM) if (pd and pd.HasValue) else 110.0

        # ระบุว่าปลายนี้อยู่ที่ EndPoint(0) หรือ EndPoint(1) ของ LocationCurve
        ep0 = crv.GetEndPoint(0)
        ep1 = crv.GetEndPoint(1)
        end_idx = 0 if best_c.Origin.DistanceTo(ep0) < best_c.Origin.DistanceTo(ep1) else 1

        return {
            "conduit": conduit,
            "conn": best_c,
            "origin": best_c.Origin,
            "out_dir": out_dir,
            "length": c_len,
            "dia_mm": dia_mm,
            "end_idx": end_idx,
        }
    except Exception:
        return None


def _closest_approach_3d(p1, d1, p2, d2):
    """
    คำนวณจุดเข้าใกล้กันที่สุดของเส้นตรง 2 เส้นใน 3D: L1(s)=p1+s*d1, L2(t)=p2+t*d2
    คืนค่า (bend_deg, skew_dist_ft, s_ft, t_ft, q_mid)
    """
    dot = max(-1.0, min(1.0, d1.DotProduct(d2)))
    # d1 และ d2 ชี้ออกจากปลายท่อเข้าหากัน -> ถ้าเป็นแนวตรงเดียวกัน d1 = -d2 => -dot = +1 => bend_deg = 0°
    bend_deg = math.degrees(math.acos(max(-1.0, min(1.0, -dot))))

    if bend_deg < 1.5 or bend_deg > 178.5:
        diff = p2 - p1
        gap = diff.DotProduct(d1)
        perp = diff - (d1 * gap)
        skew = perp.GetLength()
        return bend_deg, skew, gap * 0.5, gap * 0.5, (p1 + p2) * 0.5

    w0 = p1 - p2
    b = dot
    d = d1.DotProduct(w0)
    e = d2.DotProduct(w0)
    denom = 1.0 - (b * b)
    if abs(denom) < 1e-9:
        return bend_deg, 1e9, 0.0, 0.0, (p1 + p2) * 0.5

    s = (b * e - d) / denom
    t = (e - b * d) / denom
    q1 = p1 + (d1 * s)
    q2 = p2 + (d2 * t)
    skew = q1.DistanceTo(q2)
    return bend_deg, skew, s, t, (q1 + q2) * 0.5


def _try_create_elbow_with_pullback(doc, item_a, item_b, bend_deg, s_ft, t_ft):
    """สร้าง Elbow Fitting พร้อมปรับระยะปลายท่ออัตโนมัติ (ถอยออกหากชน/แคบ หรือยืดเข้าใกล้หากห่าง) และคืนค่าเดิมหากไม่สำเร็จ"""
    try:
        return doc.Create.NewElbowFitting(item_a["conn"], item_b["conn"]), None
    except Exception as first_err:
        # คำนวณระยะเผื่อที่เหมาะสมสำหรับรัศมีโค้ง (มุมเล็ก ~7° ใช้ ~0.5 ft, มุมใหญ่ 90° ใช้ ~1.5 ft)
        half_rad = math.radians(max(2.0, min(bend_deg, 130.0)) * 0.5)
        desired_ft = max(0.5, min(2.0, 1.5 * math.tan(half_rad)))

        saved_curves = []
        try:
            for item, dist_to_int in ((item_a, s_ft), (item_b, t_ft)):
                cond = item["conduit"]
                crv = cond.Location.Curve
                # delta > 0 = ถอยออกจากจุดตัด (หดท่อ), delta < 0 = ยืดเข้าหาจุดตัด
                pull_ft = desired_ft - dist_to_int
                if abs(pull_ft) < 0.05:
                    continue
                if pull_ft > 0.0 and (crv.Length - pull_ft) < 0.4:
                    continue
                saved_curves.append((cond, crv))
                ep0, ep1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
                if item["end_idx"] == 0:
                    new_ep0 = ep0 - (item["out_dir"] * pull_ft)
                    cond.Location.Curve = DB.Line.CreateBound(new_ep0, ep1)
                else:
                    new_ep1 = ep1 - (item["out_dir"] * pull_ft)
                    cond.Location.Curve = DB.Line.CreateBound(ep0, new_ep1)

            if not saved_curves:
                return None, first_err

            doc.Regenerate()
            ca = _get_open_conduit_end_near_point(item_a["conduit"], item_a["origin"], 6.0)
            cb = _get_open_conduit_end_near_point(item_b["conduit"], item_b["origin"], 6.0)
            if ca and cb:
                fitting = doc.Create.NewElbowFitting(ca["conn"], cb["conn"])
                return fitting, None
        except Exception:
            pass

        # ไม่สำเร็จ -> คืนความยาวท่อกลับเหมือนเดิม 100%
        for cond, orig_crv in saved_curves:
            try:
                cond.Location.Curve = orig_crv
            except Exception:
                pass
        try:
            doc.Regenerate()
        except Exception:
            pass
        return None, first_err


def _connect_conduits_across_transition(
    doc, duct_a, ends_a, ends_b, rep_a, diameter_aliases, result
):
    """
    เชื่อมท่อ Conduits ข้ามจุดเปลี่ยนขนาด (Duct Transition):
    - จับคู่ท่อตามระยะเยื้องด้านข้าง (u, v) ที่ใกล้กันที่สุด (ขนาดท่อเท่ากัน)
    - ถ้าตรงแนวเดิม (เยื้อง <= 15mm) -> ต่อตรงด้วย Bridge Conduit / Union
    - ถ้าเยื้องศูนย์ (15..650mm และมุมเอียง 2°..60°) -> สร้างท่อเฉียงเชื่อมกลาง + ข้อต่อโค้ง 2 หัว
      หากหัวใดหัวหนึ่งใส่ข้อต่อไม่สำเร็จ จะลบท่อเฉียงทิ้งสะอาดไม่เหลือเศษค้าง
    """
    loc_a = duct_a.Location
    if not isinstance(loc_a, DB.LocationCurve) or not loc_a.Curve:
        return
    frame_a = DuctCoordinateFrame(loc_a.Curve.GetEndPoint(0), loc_a.Curve.GetEndPoint(1), duct=duct_a)
    level_id = get_best_level_id(duct_a, doc)
    if level_id == DB.ElementId.InvalidElementId:
        return

    target_ws_id = rep_a.get("workset_id")
    inherited_params = rep_a.get("inherited_params", {})
    cfg_name = rep_a.get("config_type_name", u"")
    f_ucom = inherited_params.get("__user_comment__", (None, u""))[1] if "__user_comment__" in inherited_params else None

    cands = []
    for ia, ea in enumerate(ends_a):
        for ib, eb in enumerate(ends_b):
            if abs(ea["dia_mm"] - eb["dia_mm"]) > 6.0:
                continue
            # ต้องมีทิศทางชี้เข้าหากันแบบขนาน (จุดเปลี่ยนขนาด)
            if ea["out_dir"].DotProduct(eb["out_dir"]) > -0.90:
                continue
            diff = eb["origin"] - ea["origin"]
            gap_ft = diff.DotProduct(ea["out_dir"])
            if gap_ft < (20.0 * MM_TO_FEET) or gap_ft > 15.0:
                continue
            lat_vec = diff - (ea["out_dir"] * gap_ft)
            lat_ft = lat_vec.GetLength()
            if lat_ft > (650.0 * MM_TO_FEET):
                continue
            cands.append((lat_ft, ia, ib, gap_ft))

    cands.sort(key=lambda x: x[0])
    used_a = set()
    used_b = set()

    for lat_ft, ia, ib, gap_ft in cands:
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)

        ea = ends_a[ia]
        eb = ends_b[ib]
        lat_mm = lat_ft * FEET_TO_MM
        gap_mm = gap_ft * FEET_TO_MM

        if lat_mm <= 15.0:
            # ตรงแนวกัน -> ต่อด้วย Union หรือ ConnectTo
            try:
                if ea["origin"].DistanceTo(eb["origin"]) < (2.0 * MM_TO_FEET):
                    ea["conn"].ConnectTo(eb["conn"])
                    result["created"] += 1
                else:
                    fit = doc.Create.NewUnionFitting(ea["conn"], eb["conn"])
                    if fit:
                        tag_child_element(fit, duct_a.UniqueId, cfg_name, user_comment=f_ucom)
                        apply_inherited_parameters(fit, inherited_params)
                        if target_ws_id:
                            set_element_workset(fit, target_ws_id)
                        result["created"] += 1
            except Exception:
                result["failed"] += 1
            continue

        # เยื้องศูนย์ -> เช็กมุมเฉียง (ต้อง 2°..60° และมีช่องว่างพอ >= 150mm)
        diag_deg = math.degrees(math.atan2(lat_mm, max(gap_mm, 1.0)))
        if gap_mm < 150.0 or diag_deg < 2.0 or diag_deg > 60.0:
            continue

        # สร้างท่อเฉียงเชื่อมกลาง (หดปลายเล็กน้อยเผื่อใส่ข้อต่อโค้ง 2 หัว)
        p_s = ea["origin"]
        p_e = eb["origin"]
        diag_vec = p_e - p_s
        diag_len = diag_vec.GetLength()
        if diag_len < (120.0 * MM_TO_FEET):
            continue
        diag_dir = diag_vec.Normalize()
        inset = min(diag_len * 0.15, 60.0 * MM_TO_FEET)
        bp0 = p_s + (diag_dir * inset)
        bp1 = p_e - (diag_dir * inset)
        if bp0.DistanceTo(bp1) < (50.0 * MM_TO_FEET):
            continue

        bridge = None
        fit1 = None
        fit2 = None
        try:
            ctype_id = ea["conduit"].GetTypeId()
            bridge = DB.Electrical.Conduit.Create(doc, ctype_id, bp0, bp1, level_id)
            set_conduit_diameter_verified(bridge, ea["dia_mm"], diameter_aliases)
            doc.Regenerate()

            b_end_a = _get_open_conduit_end_near_point(bridge, p_s, 3.0)
            b_end_b = _get_open_conduit_end_near_point(bridge, p_e, 3.0)
            if not b_end_a or not b_end_b:
                raise RuntimeError("Bridge connector missing")

            bdeg1, _, s1, t1, _ = _closest_approach_3d(ea["origin"], ea["out_dir"], b_end_a["origin"], b_end_a["out_dir"])
            fit1, err1 = _try_create_elbow_with_pullback(doc, ea, b_end_a, bdeg1, s1, t1)
            if fit1 is None:
                raise RuntimeError(unicode_safe(err1))

            b_end_b2 = _get_open_conduit_end_near_point(bridge, p_e, 3.0)
            if not b_end_b2:
                raise RuntimeError("Bridge end B missing")
            bdeg2, _, s2, t2, _ = _closest_approach_3d(b_end_b2["origin"], b_end_b2["out_dir"], eb["origin"], eb["out_dir"])
            fit2, err2 = _try_create_elbow_with_pullback(doc, b_end_b2, eb, bdeg2, s2, t2)
            if fit2 is None:
                raise RuntimeError(unicode_safe(err2))

            for elem_new in (bridge, fit1, fit2):
                tag_child_element(elem_new, duct_a.UniqueId, cfg_name, user_comment=f_ucom)
                apply_inherited_parameters(elem_new, inherited_params)
                if target_ws_id:
                    set_element_workset(elem_new, target_ws_id)
            result["created"] += 2
        except Exception:
            # ล้างท่อเฉียงและข้อต่อที่สร้างค้างทิ้งทั้งหมด เพื่อไม่ให้เหลือเศษในโมเดล
            for cleanup_el in (fit2, fit1, bridge):
                if cleanup_el is not None:
                    try:
                        doc.Delete(cleanup_el.Id)
                    except Exception:
                        pass
            try:
                doc.Regenerate()
            except Exception:
                pass
            result["failed"] += 1


def connect_conduits_at_duct_bends(doc, duct_results, cfg_cache, runtime_cache):
    """
    เชื่อมต่อท่อ Conduits ข้ามจุดหักงอ / จุดเปลี่ยนสโลป / จุดเปลี่ยนขนาด (Transition) / จุดต่อตรงของ Duct อัตโนมัติ
    รองรับทั้งโค้งแนวราบ (Plan Bend), โค้งเปลี่ยนสโลป (Vertical Slope Bend), Transition, และท่อข้างเคียงที่มีอยู่เดิม!
    """
    result = {"created": 0, "failed": 0, "warnings": []}
    if not duct_results:
        return result

    auto_transitions = bool(cfg_cache.get("spacer_settings", {}).get("auto_connect_transitions", True))
    diameter_aliases = cfg_cache.get("diameter_aliases", DEFAULT_DIAMETER_ALIASES)

    generated_map = {}
    meta_by_uid = {}
    for duct, rep in duct_results:
        uid = duct.UniqueId
        generated_map[uid] = rep.get("created_conduit_ids", [])
        meta_by_uid[uid] = rep

    processed_pairs = set()
    skew_tol_ft = 20.0 * MM_TO_FEET

    for duct_a, rep_a in duct_results:
        neighbors = find_connected_neighbor_ducts(doc, duct_a)
        if not neighbors:
            continue

        wa, ha = get_duct_dimensions_mm(duct_a)
        max_end_dist_a = max(wa, ha) * MM_TO_FEET + 1.5

        for jpt_a, duct_b, jpt_b, duct_fit in neighbors:
            pair_key = tuple(sorted([get_id_val(duct_a), get_id_val(duct_b)]))
            if pair_key in processed_pairs:
                continue
            processed_pairs.add(pair_key)

            conds_a = _collect_conduits_for_neighbor_duct(doc, duct_a, generated_map, runtime_cache)
            conds_b = _collect_conduits_for_neighbor_duct(doc, duct_b, generated_map, runtime_cache)
            if not conds_a or not conds_b:
                continue

            wb, hb = get_duct_dimensions_mm(duct_b)
            max_end_dist_b = max(wb, hb) * MM_TO_FEET + 1.5

            ends_a = []
            for c in conds_a:
                info = _get_open_conduit_end_near_point(c, jpt_a, max_end_dist_a)
                if info:
                    ends_a.append(info)

            ends_b = []
            for c in conds_b:
                info = _get_open_conduit_end_near_point(c, jpt_b, max_end_dist_b)
                if info:
                    ends_b.append(info)

            if not ends_a or not ends_b:
                continue

            # กรณี Duct Transition (จุดเปลี่ยนขนาด) -> ใช้ตัวเชื่อมข้าม Transition โดยเฉพาะ
            if duct_fit is not None and is_transition_fitting(duct_fit):
                if auto_transitions:
                    _connect_conduits_across_transition(
                        doc, duct_a, ends_a, ends_b, rep_a, diameter_aliases, result
                    )
                continue

            # จับคู่ท่อที่อยู่แนวเดียวกันด้วย 3D Ray-to-Ray Closest Approach (รองรับทั้งโค้งราบและโค้งสโลป!)
            candidates = []
            for ia, ea in enumerate(ends_a):
                for ib, eb in enumerate(ends_b):
                    if abs(ea["dia_mm"] - eb["dia_mm"]) > 6.0:
                        continue
                    bend_deg, skew_ft, s_ft, t_ft, _ = _closest_approach_3d(
                        ea["origin"], ea["out_dir"], eb["origin"], eb["out_dir"]
                    )
                    if skew_ft > skew_tol_ft:
                        continue
                    if bend_deg > 175.0:
                        continue
                    # ระยะจากปลายท่อถึงจุดตัดโค้งต้องสมเหตุสมผล (ไม่เลยไปไกลเกิน 5m และไม่ถอยหลังทะลุอีกปลาย)
                    if bend_deg >= 1.5:
                        if s_ft > 16.0 or t_ft > 16.0:
                            continue
                        if s_ft < -min(ea["length"] * 0.45, 5.0) or t_ft < -min(eb["length"] * 0.45, 5.0):
                            continue
                    else:
                        gap_ft = ea["origin"].DistanceTo(eb["origin"])
                        if gap_ft > 10.0:
                            continue

                    # เกณฑ์จับคู่ 3D ที่แม่นยำ 100% ทุกมุมโค้ง (ทั้ง 7° แนวสโลป และ 90° แนวราบ 30 ท่อ!):
                    # คู่ท่อที่อยู่เลนเดียวกันจริงต้อง: 1) skew ≈ 0, 2) จุดตัดอยู่บนระนาบแบ่งครึ่งมุม (|s - t| ≈ 0!)
                    if bend_deg >= 1.5:
                        asym_ft = abs(s_ft - t_ft)
                        end_gap_ft = ea["origin"].DistanceTo(eb["origin"])
                        score = (skew_ft * 20.0) + (asym_ft * 10.0) + (end_gap_ft * 0.5) + 0.05 * (abs(s_ft) + abs(t_ft))
                    else:
                        end_gap_ft = ea["origin"].DistanceTo(eb["origin"])
                        score = (skew_ft * 20.0) + end_gap_ft
                    candidates.append((score, ia, ib, bend_deg, s_ft, t_ft))

            candidates.sort(key=lambda x: x[0])
            used_a = set()
            used_b = set()

            target_ws_id = rep_a.get("workset_id")
            inherited_params = rep_a.get("inherited_params", {})
            cfg_name = rep_a.get("config_type_name", u"")

            for _, ia, ib, bend_deg, s_ft, t_ft in candidates:
                if ia in used_a or ib in used_b:
                    continue
                used_a.add(ia)
                used_b.add(ib)

                ea = ends_a[ia]
                eb = ends_b[ib]
                fitting = None
                err = None

                if bend_deg < 1.5:
                    # แนวตรงเดียวกัน -> ใช้ Union Fitting หรือ ConnectTo
                    try:
                        if ea["origin"].DistanceTo(eb["origin"]) < (2.0 * MM_TO_FEET):
                            ea["conn"].ConnectTo(eb["conn"])
                            result["created"] += 1
                            continue
                        fitting = doc.Create.NewUnionFitting(ea["conn"], eb["conn"])
                    except Exception as ex_u:
                        err = ex_u
                else:
                    fitting, err = _try_create_elbow_with_pullback(doc, ea, eb, bend_deg, s_ft, t_ft)

                if fitting is not None:
                    f_ucom = inherited_params.get("__user_comment__", (None, u""))[1] if "__user_comment__" in inherited_params else None
                    tag_child_element(fitting, duct_a.UniqueId, cfg_name, user_comment=f_ucom)
                    apply_inherited_parameters(fitting, inherited_params)
                    if target_ws_id:
                        set_element_workset(fitting, target_ws_id)
                    result["created"] += 1
                else:
                    result["failed"] += 1
                    if err and len(result["warnings"]) < 3:
                        result["warnings"].append(
                            u"สร้างข้อต่อโค้งมุม {:.1f}° ไม่สำเร็จ ({}) — ตรวจ Routing Preferences / Bend Type ของ Conduit Type".format(
                                bend_deg, unicode_safe(err)
                            )
                        )

    return result


# ----------------------------------------------------------------------
# 11. Learn From Sample Duct (Zero-Code Infinite Customization!)
# ----------------------------------------------------------------------
def _cluster_values(vals, tol=8.0):
    """จัดกลุ่มค่าที่ใกล้เคียงกันภายใน tolerance (mm)"""
    if not vals:
        return []
    sorted_v = sorted(vals)
    clusters = [[sorted_v[0]]]
    for v in sorted_v[1:]:
        if abs(v - clusters[-1][-1]) <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [round(sum(c) / float(len(c)), 1) for c in clusters]


def analyze_sample_duct(doc, sample_duct, cfg_cache):
    """
    วัดค่าหน้าตัดท่อ Conduits + Spacer Block จาก Duct ตัวอย่าง 1 เส้นในโมเดลจริง
    แล้วสังเคราะห์เป็น Profile Schema v3 (grid / layers / coords) อัตโนมัติ!
    """
    loc = sample_duct.Location
    if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
        raise ValueError(u"Duct ตัวอย่างไม่มี LocationCurve")

    crv = loc.Curve
    p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
    frame = DuctCoordinateFrame(p0, p1, duct=sample_duct)
    w_mm, h_mm = get_duct_dimensions_mm(sample_duct)
    duct_type_name = get_duct_type_name(doc, sample_duct)

    worksets = get_user_worksets_cache(doc)
    sys_code = detect_duct_system(doc, sample_duct, worksets, cfg_cache["systems"])
    _, ws_name = get_element_workset_info(sample_duct, worksets)

    half_w = (w_mm * 0.5 * MM_TO_FEET) + 0.05
    half_h = (h_mm * 0.5 * MM_TO_FEET) + 0.05

    # 1. ค้นหา Conduits ที่ขนานและอยู่ภายในกรอบ Duct ตัวอย่าง
    conduits = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Electrical.Conduit)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    raw_conduits = []
    for c in conduits:
        cloc = c.Location
        if not isinstance(cloc, DB.LocationCurve) or not cloc.Curve:
            continue
        ccrv = cloc.Curve
        cp0, cp1 = ccrv.GetEndPoint(0), ccrv.GetEndPoint(1)
        cvec = cp1 - cp0
        if cvec.GetLength() < 0.01:
            continue
        if abs(cvec.Normalize().DotProduct(frame.tangent)) < 0.98:
            continue
        mid = (cp0 + cp1) * 0.5
        rel = mid - p0
        along = rel.DotProduct(frame.tangent)
        if along < -0.5 or along > frame.length + 0.5:
            continue
        lu = rel.DotProduct(frame.u)
        lv = rel.DotProduct(frame.v)
        if abs(lu) <= half_w and abs(lv) <= half_h:
            pd = c.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
            dia_mm = round(pd.AsDouble() * FEET_TO_MM, 1) if (pd and pd.HasValue) else 110.0
            ct_el = doc.GetElement(c.GetTypeId())
            ct_name = u""
            if ct_el:
                ptn = ct_el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
                ct_name = ptn.AsString() if (ptn and ptn.AsString()) else (ct_el.Name or u"")
            raw_conduits.append({
                "u_mm": round(lu * FEET_TO_MM, 1),
                "v_from_bottom_mm": round((lv * FEET_TO_MM) + (h_mm * 0.5), 1),
                "diameter_mm": dia_mm,
                "conduit_type": ct_name,
            })

    # Deduplicate overlapping segments along the same lane
    uniq_conduits = []
    seen_lanes = set()
    for rc in sorted(raw_conduits, key=lambda x: (x["v_from_bottom_mm"], x["u_mm"])):
        lk = (int(round(rc["u_mm"] / 8.0)), int(round(rc["v_from_bottom_mm"] / 8.0)), int(round(rc["diameter_mm"])))
        if lk not in seen_lanes:
            seen_lanes.add(lk)
            uniq_conduits.append(rc)

    if not uniq_conduits:
        raise ValueError(u"ไม่พบท่อ Conduit อยู่ภายใน Duct ตัวอย่างที่เลือก (กรุณาเลือก Duct ที่มีท่อ Conduit อยู่ด้านในอย่างน้อย 1 เส้น)")

    # 2. ตรวจจับ Spacer Block ที่อยู่ใน Duct ตัวอย่าง (ใช้ Majority Vote + เช็ค Workset กันท่อตัดขวาง)
    found_spacer_fam = u"g-ELE_Spacer Block"
    found_spacer_type = u""
    sp_votes = {}
    duct_ws_id, _ = get_element_workset_info(sample_duct, worksets)
    cat_list = List[DB.BuiltInCategory]()
    for bic in SPACER_CATEGORIES:
        cat_list.Add(bic)
    sp_elems = (
        DB.FilteredElementCollector(doc)
        .WherePasses(DB.ElementMulticategoryFilter(cat_list))
        .WhereElementIsNotElementType()
        .ToElements()
    )
    for sp in sp_elems:
        if not isinstance(sp, DB.FamilyInstance) or not sp.Symbol:
            continue
        fn, tn = get_symbol_names(sp.Symbol)
        if not any(k in safe_lower(fn + u" " + tn) for k in [u"spacer", u"หวี", u"comb"]):
            continue
        if is_curve_based_symbol(sp.Symbol) or u"line base" in safe_lower(fn):
            continue
        if isinstance(sp.Location, DB.LocationPoint):
            rel = sp.Location.Point - p0
            along = rel.DotProduct(frame.tangent)
            if -0.5 <= along <= frame.length + 0.5:
                if abs(rel.DotProduct(frame.u)) <= half_w and abs(rel.DotProduct(frame.v)) <= half_h + 1.0:
                    sp_ws_id, _ = get_element_workset_info(sp, worksets)
                    weight = 10 if (duct_ws_id and sp_ws_id == duct_ws_id) else 1
                    key_sp = (fn, tn)
                    sp_votes[key_sp] = sp_votes.get(key_sp, 0) + weight

    if sp_votes:
        best_sp = max(sp_votes.items(), key=lambda kv: kv[1])[0]
        found_spacer_fam, found_spacer_type = best_sp

    # 3. Classify layout_mode: grid vs layers vs coords
    v_centers = _cluster_values([c["v_from_bottom_mm"] for c in uniq_conduits], tol=10.0)
    rows_grouped = []
    for vc in v_centers:
        row_items = [c for c in uniq_conduits if abs(c["v_from_bottom_mm"] - vc) <= 10.0]
        row_items.sort(key=lambda x: x["u_mm"])
        rows_grouped.append((vc, row_items))

    all_dias = set(int(round(c["diameter_mm"])) for c in uniq_conduits)
    all_ctypes = set(c["conduit_type"] for c in uniq_conduits if c["conduit_type"])
    main_ctype = list(all_ctypes)[0] if all_ctypes else u"LV - HDPE Class I SN16"
    use_without = u"without duct" in safe_lower(main_ctype)

    # Check if every row is uniformly spaced horizontally with single diameter
    layers_clean = True
    layer_defs = []
    for vc, ritems in rows_grouped:
        rdias = set(int(round(c["diameter_mm"])) for c in ritems)
        rctypes = set(c["conduit_type"] for c in ritems)
        if len(rdias) != 1 or len(rctypes) > 1:
            layers_clean = False
            break
        cols_r = len(ritems)
        us = [c["u_mm"] for c in ritems]
        u_mean = round(sum(us) / float(cols_r), 1)
        px_r = 150.0
        if cols_r > 1:
            diffs = [us[i + 1] - us[i] for i in range(cols_r - 1)]
            avg_px = sum(diffs) / float(len(diffs))
            if any(abs(df - avg_px) > 10.0 for df in diffs):
                layers_clean = False
                break
            px_r = round(avg_px, 0)
        ld = {
            "v_from_bottom_mm": round(vc, 0),
            "columns": cols_r,
            "pitch_x_mm": px_r,
            "diameter_mm": float(list(rdias)[0]),
        }
        if abs(u_mean) > 8.0:
            ld["u_offset_mm"] = u_mean
        if len(all_ctypes) > 1 and rctypes:
            ld["conduit_type"] = list(rctypes)[0]
        layer_defs.append(ld)

    # Check if uniform grid
    is_grid = False
    grid_info = {}
    if layers_clean and len(all_dias) == 1 and len(all_ctypes) <= 1:
        col_counts = set(l["columns"] for l in layer_defs)
        u_shifts = [abs(l.get("u_offset_mm", 0.0)) for l in layer_defs]
        px_vals = [l["pitch_x_mm"] for l in layer_defs if l["columns"] > 1]
        py_ok = True
        py_val = px_vals[0] if px_vals else 150.0
        if len(layer_defs) > 1:
            vdiffs = [layer_defs[i + 1]["v_from_bottom_mm"] - layer_defs[i]["v_from_bottom_mm"] for i in range(len(layer_defs) - 1)]
            avg_py = sum(vdiffs) / float(len(vdiffs))
            if any(abs(vd - avg_py) > 10.0 for vd in vdiffs):
                py_ok = False
            else:
                py_val = round(avg_py, 0)
        px_ok = (len(px_vals) <= 1) or all(abs(p - px_vals[0]) <= 10.0 for p in px_vals)
        if len(col_counts) == 1 and all(s <= 8.0 for s in u_shifts) and px_ok and py_ok:
            is_grid = True
            grid_info = {
                "columns": layer_defs[0]["columns"],
                "rows": len(layer_defs),
                "pitch_x_mm": px_vals[0] if px_vals else py_val,
                "pitch_y_mm": py_val,
                "v_from_bottom_mm": layer_defs[0]["v_from_bottom_mm"],
                "diameter_mm": float(list(all_dias)[0]),
            }

    # Suggest code from Duct Type Name (e.g., "D30" or "CUSTOM-810x560")
    m_code = re.search(r"(?<![A-Z0-9])([A-Z]\d{1,2})(?![A-Z0-9])", safe_upper(duct_type_name))
    suggested_code = m_code.group(1) if m_code else u"CUSTOM-{}x{}".format(w_mm, h_mm)
    if sys_code and suggested_code.startswith(("A", "B")):
        suggested_code = u"{}-{}".format(sys_code, suggested_code)

    sys_rule = cfg_cache["systems"].get(sys_code, {}) if sys_code else {}
    profile = {
        "code": suggested_code,
        "type_name": u"{} | {} ({}x{}mm)".format(suggested_code, duct_type_name, w_mm, h_mm),
        "systems": [sys_code] if sys_code else [],
        "match_duct_types": [duct_type_name],
        "width_mm": float(w_mm),
        "height_mm": float(h_mm),
        "spacer_family": found_spacer_fam,
        "spacer_type": found_spacer_type,
        "conduit_type": main_ctype,
        "use_without_duct_conduit": use_without,
        "align_z": "bottom_flush",
        "start_spacer_offset_mm": float(sys_rule.get("pit_offset_mm", 200.0)),
        "end_spacer_offset_mm": float(sys_rule.get("bend_offset_mm", 500.0)),
        "max_spacer_spacing_mm": float(sys_rule.get("max_spacing_mm", 2000.0)),
    }

    if is_grid:
        profile["layout_mode"] = "grid"
        profile["columns"] = grid_info["columns"]
        profile["rows"] = grid_info["rows"]
        profile["conduit_diameter_mm"] = grid_info["diameter_mm"]
        profile["pitch_x_mm"] = grid_info["pitch_x_mm"]
        profile["pitch_y_mm"] = grid_info["pitch_y_mm"]
        profile["v_from_bottom_mm"] = grid_info["v_from_bottom_mm"]
    elif layers_clean:
        profile["layout_mode"] = "layers"
        profile["layers"] = layer_defs
        profile["columns"] = max(l["columns"] for l in layer_defs)
        profile["rows"] = len(layer_defs)
        profile["conduit_diameter_mm"] = max(l["diameter_mm"] for l in layer_defs)
        profile["pitch_x_mm"] = layer_defs[0]["pitch_x_mm"]
        profile["pitch_y_mm"] = 200.0
        profile["v_from_bottom_mm"] = layer_defs[0]["v_from_bottom_mm"]
    else:
        profile["layout_mode"] = "coords"
        profile["coords"] = [
            {
                "u_mm": round(c["u_mm"], 1),
                "v_from_bottom_mm": round(c["v_from_bottom_mm"], 1),
                "diameter_mm": float(c["diameter_mm"]),
                "conduit_type": c["conduit_type"] if len(all_ctypes) > 1 else None,
            }
            for c in uniq_conduits
        ]
        profile["columns"] = len(uniq_conduits)
        profile["rows"] = 1
        profile["conduit_diameter_mm"] = max(c["diameter_mm"] for c in uniq_conduits)
        profile["pitch_x_mm"] = 150.0
        profile["pitch_y_mm"] = 150.0

    return {
        "profile": profile,
        "detected_system": sys_code,
        "detected_workset": ws_name,
        "conduit_count": len(uniq_conduits),
        "spacer_found": bool(found_spacer_type),
    }


# ----------------------------------------------------------------------
# 12. CSV (Excel) Export & Import for Mass Custom Profiles (50-100+ Types)
# ----------------------------------------------------------------------
def _to_csv_str(val):
    if val is None:
        return ""
    if sys.version_info[0] < 3:
        if isinstance(val, unicode):
            return val.encode("utf-8")
        return str(val)
    return str(val)


def export_profiles_to_csv(cfg_cache, csv_path):
    """ส่งออก Profile ทั้งหมดเป็น UTF-8-BOM CSV (เปิดใน Microsoft Excel ภาษาไทยไม่เพี้ยน)"""
    is_py2 = sys.version_info[0] < 3
    mode = "wb" if is_py2 else "w"
    kwargs = {} if is_py2 else {"encoding": "utf-8-sig", "newline": ""}

    with open(csv_path, mode, **kwargs) as f:
        if is_py2:
            f.write(codecs.BOM_UTF8)
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)

        for p in cfg_cache.get("types", []):
            lmode = safe_lower(p.get("layout_mode", "grid"))
            extra_json = ""
            if lmode == "layers" and p.get("layers"):
                extra_json = json.dumps(p["layers"], ensure_ascii=False)
            elif lmode == "coords" and p.get("coords"):
                extra_json = json.dumps(p["coords"], ensure_ascii=False)

            row = [
                p.get("code", ""),
                p.get("type_name", ""),
                ";".join(p.get("systems", [])),
                ";".join(p.get("match_duct_types", [])),
                p.get("width_mm", ""),
                p.get("height_mm", ""),
                lmode,
                p.get("columns", 1),
                p.get("rows", 1),
                p.get("conduit_diameter_mm", 110.0),
                p.get("pitch_x_mm", 250.0),
                p.get("pitch_y_mm", 250.0),
                p.get("v_from_bottom_mm", 155.0),
                extra_json,
                p.get("spacer_family", ""),
                p.get("spacer_type", ""),
                "TRUE" if p.get("use_without_duct_conduit") else "FALSE",
                p.get("start_spacer_offset_mm", 200.0),
                p.get("end_spacer_offset_mm", 500.0),
                p.get("max_spacer_spacing_mm", 2000.0),
            ]
            writer.writerow([_to_csv_str(x) for x in row])

    return len(cfg_cache.get("types", []))


def import_profiles_from_csv(csv_path):
    """นำเข้า Profile จากไฟล์ CSV (Excel) เข้าสู่ duct_bank_custom.json"""
    added = 0
    updated = 0
    errors = []

    with codecs.open(csv_path, "r", encoding="utf-8-sig") as f:
        lines = f.read().splitlines()

    if not lines:
        return 0, 0, [u"ไฟล์ CSV ว่างเปล่า"]

    is_py2 = sys.version_info[0] < 3
    if is_py2:
        raw_lines = [ln.encode("utf-8") for ln in lines]
    else:
        raw_lines = lines

    reader = csv.DictReader(raw_lines)
    for row_idx, row in enumerate(reader, start=2):
        try:
            def _get(k, default=""):
                v = row.get(k)
                if v is None:
                    return default
                if is_py2 and isinstance(v, str):
                    v = v.decode("utf-8")
                return v.strip()

            code = _get("code")
            type_name = _get("type_name")
            if not code and not type_name:
                continue
            if not code:
                code = type_name[:20]
            if not type_name:
                type_name = code

            systems = [s.strip().upper() for s in _get("systems").split(";") if s.strip()]
            matches = [m.strip() for m in _get("match_duct_types").split(";") if m.strip()]
            lmode = safe_lower(_get("layout_mode", "grid")) or "grid"

            prof = {
                "code": code,
                "type_name": type_name,
                "systems": systems,
                "match_duct_types": matches or [code],
                "width_mm": float(_get("width_mm", "810")),
                "height_mm": float(_get("height_mm", "560")),
                "layout_mode": lmode,
                "columns": int(float(_get("columns", "1"))),
                "rows": int(float(_get("rows", "1"))),
                "conduit_diameter_mm": float(_get("conduit_diameter_mm", "110")),
                "pitch_x_mm": float(_get("pitch_x_mm", "250")),
                "pitch_y_mm": float(_get("pitch_y_mm", "250")),
                "v_from_bottom_mm": float(_get("v_from_bottom_mm", "155")),
                "spacer_family": _get("spacer_family", "g-ELE_Spacer Block"),
                "spacer_type": _get("spacer_type", ""),
                "use_without_duct_conduit": safe_upper(_get("use_without_duct_conduit", "FALSE")) in ("TRUE", "1", "YES"),
                "align_z": "bottom_flush",
                "start_spacer_offset_mm": float(_get("start_spacer_offset_mm", "200")),
                "end_spacer_offset_mm": float(_get("end_spacer_offset_mm", "500")),
                "max_spacer_spacing_mm": float(_get("max_spacer_spacing_mm", "2000")),
            }

            extra_json = _get("layers_or_coords_json")
            if extra_json:
                parsed_extra = json.loads(extra_json)
                if lmode == "layers":
                    prof["layers"] = parsed_extra
                elif lmode == "coords":
                    prof["coords"] = parsed_extra

            _, was_replaced = upsert_custom_profile(prof)
            if was_replaced:
                updated += 1
            else:
                added += 1
        except Exception as ex:
            errors.append(u"แถว {}: {}".format(row_idx, unicode_safe(ex)))

    return added, updated, errors
