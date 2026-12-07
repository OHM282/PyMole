# -*- coding: utf-8 -*-
__title__ = 'G-Element\nStatus'
__author__ = 'เพิ่มพงษ์ ทวีกุล'

import clr
import System
import os
import csv
import json
import StringIO
import tempfile
import re
from System.Collections.Generic import List, HashSet

clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Drawing')
clr.AddReference('System.Net')

import Autodesk.Revit.DB as DB
import Autodesk.Revit.UI as UI
from System.Windows.Forms import *
from System.Drawing import *

# --------------------------
# CONFIG
# --------------------------
PARAM_NAME = "g_Element Status"

STATUS_MAP = [
    ("0", "0 : ค่าตั้งต้น (ยังไม่ส่ง Shop Drawing)"),
    ("0.5", "0.5 : ส่งออกไปแล้ว แต่ยังไม่ได้ A"),
    ("1", "1 : ได้ A (Approved)"),
    ("2", "2 : As-Built (ข้ามไม่เขียนทับอัตโนมัติ)")
]

STATUS_RANK = {"0": 0, "0.5": 1, "1": 2, "2": 3}

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "register_config.json")

DEFAULT_REGISTERS = {
    "CHB1A": "",
    "CHB2A": "",
    "CHB3A": ""
}

# รายการ Categories ทั้งหมด (ตรวจสอบตรงตาม Revit API BuiltInCategory)
CAT_LIST = [
    "OST_CableTray", "OST_CableTrayFitting", "OST_CableTrayRun",
    "OST_Ceilings", "OST_Columns",
    "OST_CommunicationDevices", "OST_Conduit", "OST_ConduitFitting", "OST_ConduitRun",
    "OST_CurtainWallPanels", "OST_CurtainWallMullions", "OST_DataDevices", "OST_Doors",
    "OST_DuctAccessory", "OST_DuctCurves", "OST_DuctFitting", "OST_DuctInsulations",
    "OST_DuctLinings", "OST_DuctTerminal", "OST_ElectricalEquipment", "OST_ElectricalFixtures",
    "OST_FireAlarmDevices", "OST_FireProtection", "OST_FlexDuctCurves", "OST_FlexPipeCurves",
    "OST_Floors", "OST_FoodServiceEquipment", "OST_Furniture", "OST_GenericModel",
    "OST_LightingDevices", "OST_LightingFixtures", "OST_MechanicalControlDevices",
    "OST_MechanicalEquipment", "OST_MechanicalEquipmentSet", "OST_MedicalEquipment",
    "OST_NurseCallDevices", "OST_PipeAccessory", "OST_PipeCurves", "OST_PipeFitting",
    "OST_PipeInsulations", "OST_PlaceHolderDucts", "OST_PlaceHolderPipes", "OST_Planting",
    "OST_PlumbingEquipment", "OST_PlumbingFixtures", "OST_Railings", "OST_Ramps",
    "OST_Rebar", "OST_Roads", "OST_Roofs", "OST_SecurityDevices", "OST_Signage",
    "OST_Site", "OST_Sprinklers", "OST_Stairs", "OST_BeamSystem", "OST_StructuralColumns",
    "OST_StructConnections", "OST_StructuralFoundation", "OST_StructuralFraming",
    "OST_StructuralTruss", "OST_TelephoneDevices", "OST_Walls", "OST_Windows", "OST_Wire"
]

EXCLUDED_VIEW_TYPES = set([
    DB.ViewType.DraftingView,
    DB.ViewType.Legend,
    DB.ViewType.Schedule,
    DB.ViewType.DrawingSheet,
    DB.ViewType.Undefined,
    DB.ViewType.Internal,
    DB.ViewType.SystemBrowser,
    DB.ViewType.ProjectBrowser,
    DB.ViewType.CostReport,
    DB.ViewType.LoadsReport,
    DB.ViewType.PresureLossReport,
    DB.ViewType.PanelSchedule,
    DB.ViewType.ColumnSchedule,
    DB.ViewType.Report,
])


def get_target_categories():
    valid_cats = []
    for name in CAT_LIST:
        try:
            if hasattr(DB.BuiltInCategory, name):
                valid_cats.append(getattr(DB.BuiltInCategory, name))
        except:
            pass
    return valid_cats


def get_identity_group_id():
    try:
        return DB.GroupTypeId.IdentityData
    except:
        return DB.BuiltInParameterGroup.PG_IDENTITY_DATA


def get_workset_name(doc, elem):
    if doc.IsWorkshared:
        ws_id = elem.WorksetId
        if ws_id != DB.WorksetId.InvalidWorksetId:
            ws = doc.GetWorksetTable().GetWorkset(ws_id)
            return ws.Name if ws else "Shared"
    return "Non-Shared"


def get_elem_id_val(eid):
    return eid.Value if hasattr(eid, 'Value') else eid.IntegerValue


# =====================================================
# ฟังก์ชันตรวจสอบว่าชิ้นส่วนเป็น Line Base หรือไม่
# =====================================================
def is_linebase_element(el, doc, type_cache=None):
    tid_val = None
    tid = None
    try:
        tid = el.GetTypeId()
        if tid and tid != DB.ElementId.InvalidElementId:
            tid_val = get_elem_id_val(tid)
            if type_cache is not None and tid_val in type_cache:
                return type_cache[tid_val]
    except:
        pass

    names_to_check = []
    try:
        if el.Name:
            names_to_check.append(el.Name)
    except:
        pass

    try:
        if tid and tid != DB.ElementId.InvalidElementId:
            elem_type = doc.GetElement(tid)
            if elem_type:
                if elem_type.Name:
                    names_to_check.append(elem_type.Name)
                fam_name = getattr(elem_type, "FamilyName", None)
                if fam_name:
                    names_to_check.append(fam_name)
    except:
        pass

    try:
        if hasattr(el, "Symbol") and el.Symbol:
            if el.Symbol.Name:
                names_to_check.append(el.Symbol.Name)
            if el.Symbol.Family and el.Symbol.Family.Name:
                names_to_check.append(el.Symbol.Family.Name)
    except:
        pass

    for bip in [DB.BuiltInParameter.ELEM_FAMILY_PARAM, DB.BuiltInParameter.ELEM_TYPE_PARAM]:
        try:
            p = el.get_Parameter(bip)
            if p:
                val = p.AsString() or p.AsValueString()
                if val:
                    names_to_check.append(val)
        except:
            pass

    for p_name in ["FAMILY NAME", "Family Name", "Type Name"]:
        try:
            p = el.LookupParameter(p_name)
            if p:
                val = p.AsString() or p.AsValueString()
                if val:
                    names_to_check.append(val)
        except:
            pass

    is_lb = False
    for name in names_to_check:
        if not name:
            continue
        clean = str(name).lower().replace(" ", "").replace("_", "").replace("-", "")
        if "linebase" in clean:
            is_lb = True
            break

    if type_cache is not None and tid_val is not None:
        type_cache[tid_val] = is_lb

    return is_lb


# =====================================================
# ฟังก์ชันช่วยอ่าน/ล้างค่า Parameter
# =====================================================
def get_param_value(p):
    if not p:
        return "Not Found"
    if not p.HasValue:
        return "Empty"

    st = p.StorageType
    if st == DB.StorageType.String:
        val = p.AsString()
        return val.strip() if val and val.strip() else "Empty"
    elif st == DB.StorageType.Double:
        val = p.AsValueString()
        if not val:
            val = str(p.AsDouble())
        return val.replace(".0", "")
    elif st == DB.StorageType.Integer:
        return str(p.AsInteger())
    elif st == DB.StorageType.ElementId:
        return str(get_elem_id_val(p.AsElementId()))
    return "Empty"


def set_param_value(p, new_val):
    if p.StorageType == DB.StorageType.String:
        p.Set(str(new_val))
    elif p.StorageType == DB.StorageType.Double:
        p.Set(float(new_val))
    elif p.StorageType == DB.StorageType.Integer:
        p.Set(int(float(new_val)))


def clear_param_value(p):
    if not p or p.IsReadOnly:
        return False
    try:
        if hasattr(p, "ClearValue"):
            p.ClearValue()
            return True
    except:
        pass
    try:
        if p.StorageType == DB.StorageType.String:
            p.Set("")
            return True
    except:
        pass
    return False


# =====================================================
# ฟังก์ชันตรวจสอบและสร้าง Shared Parameter อัตโนมัติ (ห้าม ReInsert)
# =====================================================
def setup_parameter(doc, app, param_name, param_type, all_cat_names):
    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        if iterator.Key.Name == param_name:
            return "exists"

    sp_file = app.OpenSharedParameterFile()
    original_sp = app.SharedParametersFilename

    if not sp_file:
        temp_dir = tempfile.gettempdir()
        temp_sp_path = os.path.join(temp_dir, "Auto_SharedParams_Revit.txt")
        if not os.path.exists(temp_sp_path):
            with open(temp_sp_path, "w") as f:
                f.write("")
        try:
            app.SharedParametersFilename = temp_sp_path
            sp_file = app.OpenSharedParameterFile()
        except:
            pass

    if not sp_file:
        return "sp_error"

    target_def = None
    for group in sp_file.Groups:
        for definition in group.Definitions:
            if definition.Name == param_name:
                target_def = definition
                break
        if target_def:
            break

    if not target_def:
        group_name = "Identity Data"
        group = sp_file.Groups.get_Item(group_name)
        if not group:
            group = sp_file.Groups.Create(group_name)
        try:
            if param_type == "Text":
                opt = DB.ExternalDefinitionCreationOptions(param_name, DB.SpecTypeId.String.Text)
            else:
                opt = DB.ExternalDefinitionCreationOptions(param_name, DB.SpecTypeId.Length)
            target_def = group.Definitions.Create(opt)
        except AttributeError:
            if param_type == "Text":
                opt = DB.ExternalDefinitionCreationOptions(param_name, DB.ParameterType.Text)
            else:
                opt = DB.ExternalDefinitionCreationOptions(param_name, DB.ParameterType.Length)
            target_def = group.Definitions.Create(opt)

    if original_sp and app.SharedParametersFilename != original_sp:
        try:
            app.SharedParametersFilename = original_sp
        except:
            pass

    if not target_def:
        return "def_not_found"

    cat_set = app.Create.NewCategorySet()
    for c in all_cat_names:
        try:
            if hasattr(DB.BuiltInCategory, c):
                b_cat = getattr(DB.BuiltInCategory, c)
                cat = doc.Settings.Categories.get_Item(b_cat)
                if cat and cat.AllowsBoundParameters:
                    cat_set.Insert(cat)
        except:
            pass

    if cat_set.IsEmpty:
        return "no_categories"

    binding = app.Create.NewInstanceBinding(cat_set)
    t_param = DB.Transaction(doc, "Setup Parameter: {}".format(param_name))
    t_param.Start()
    try:
        inserted = False
        try:
            inserted = doc.ParameterBindings.Insert(target_def, binding, get_identity_group_id())
        except AttributeError:
            inserted = doc.ParameterBindings.Insert(target_def, binding, DB.BuiltInParameterGroup.PG_IDENTITY_DATA)

        if inserted:
            try:
                it = doc.ParameterBindings.ForwardIterator()
                while it.MoveNext():
                    if it.Key.Name == param_name and isinstance(it.Key, DB.InternalDefinition):
                        if not it.Key.VariesAcrossGroups:
                            it.Key.SetAllowVaryBetweenGroups(doc, True)
                        break
            except:
                pass
            t_param.Commit()
            return "created"
        else:
            t_param.RollBack()
            return "bind_error"
    except:
        t_param.RollBack()
        return "bind_error"


# =====================================================
# ฟังก์ชันจัดการ Google Sheet CSV & Config
# =====================================================
def load_register_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r") as f:
                data = json.load(f)
                if isinstance(data, dict) and data:
                    return data
        except:
            pass
    return dict(DEFAULT_REGISTERS)


def save_register_config(cfg):
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except:
        pass


def normalize_csv_url(url):
    """แปลงลิงก์ Google Sheets ทั่วไป (/edit...#gid=...) ให้เป็นลิงก์ Export CSV อัตโนมัติ"""
    url = url.strip()
    if not url:
        return ""
    if "export?format=csv" in url or "tqx=out:csv" in url:
        return url
    m_id = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if not m_id:
        return url
    sheet_id = m_id.group(1)
    m_gid = re.search(r"gid=(\d+)", url)
    gid = m_gid.group(1) if m_gid else "0"
    return "https://docs.google.com/spreadsheets/d/{}/export?format=csv&gid={}".format(sheet_id, gid)


def fetch_register_csv(url):
    """
    ดึงข้อมูล CSV จาก Google Sheets แบบเรียลไทม์
    คืนค่า (reg_map, error_msg) โดย reg_map = { document_no_upper: status_str }
    """
    csv_url = normalize_csv_url(url)
    if not csv_url:
        return None, "กรุณาระบุ URL ของ Google Sheet ก่อนครับ"

    try:
        System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.Tls12
    except:
        pass

    try:
        wc = System.Net.WebClient()
        wc.Encoding = System.Text.Encoding.UTF8
        wc.Headers.Add("User-Agent", "pyRevit-GStatus")
        raw_text = wc.DownloadString(csv_url)
    except Exception as ex:
        return None, "ไม่สามารถดาวน์โหลด Google Sheet ได้:\n{}\n(ตรวจสอบว่าแชร์เป็น Anyone with the link can view และ URL ถูกต้อง)".format(str(ex))

    if raw_text.lstrip().startswith("<"):
        return None, "ข้อมูลที่ได้ไม่ใช่ CSV (อาจยังไม่ได้เปิดแชร์ Anyone with the link หรือลิงก์ไม่ถูกต้อง)"

    utf8_bytes = raw_text.encode("utf-8")
    reader = csv.reader(StringIO.StringIO(utf8_bytes))
    rows = []
    for r in reader:
        rows.append([c.decode("utf-8").strip() if isinstance(c, str) else str(c).strip() for c in r])

    if not rows:
        return None, "ไม่พบข้อมูลใน Google Sheet"

    # ค้นหาตำแหน่งคอลัมน์จาก Header (Document No., ACC Submit Date, ACC Reply Code, Discipline, Description)
    # ค่า Default สำรองจากรูปแบบไฟล์: G=6, J=9, K=10, Q=16, T=19
    col_disc, col_doc, col_desc, col_submit, col_reply = 6, 9, 10, 16, 19
    header_row_idx = -1

    for idx, r in enumerate(rows[:15]):
        joined = [c.lower().replace("\n", " ").strip() for c in r]
        found_doc = -1
        found_sub = -1
        found_rep = -1
        found_disc = -1
        found_desc = -1
        for ci, cell in enumerate(joined):
            if cell in ["document no.", "document no"] and found_doc == -1:
                found_doc = ci
            elif cell == "acc submit date" and found_sub == -1:
                found_sub = ci
            elif cell == "acc reply code" and found_rep == -1:
                found_rep = ci
            elif "discipline" in cell and found_disc == -1:
                found_disc = ci
            elif "description" in cell and found_desc == -1:
                found_desc = ci
        if found_doc != -1:
            header_row_idx = idx
            col_doc = found_doc
            if found_sub != -1:
                col_submit = found_sub
            if found_rep != -1:
                col_reply = found_rep
            if found_disc != -1:
                col_disc = found_disc
            if found_desc != -1:
                col_desc = found_desc
            break

    reg_map = {}
    start_row = header_row_idx + 1 if header_row_idx != -1 else 0

    for r in rows[start_row:]:
        if len(r) <= col_doc:
            continue
        doc_no = r[col_doc].strip()
        if not doc_no or doc_no.lower() in ["document no.", "document no"]:
            continue

        disc = r[col_disc].strip() if len(r) > col_disc else ""
        desc = r[col_desc].strip() if len(r) > col_desc else ""
        submit_date = r[col_submit].strip() if len(r) > col_submit else ""
        reply_code = r[col_reply].strip().upper() if len(r) > col_reply else ""

        if reply_code == "A":
            st = "1"
        elif submit_date != "":
            st = "0.5"
        else:
            st = "0"

        key = doc_no.upper()
        if key not in reg_map or STATUS_RANK[st] > STATUS_RANK[reg_map[key]["status"]]:
            reg_map[key] = {"status": st, "discipline": disc, "description": desc}

    if not reg_map:
        return None, "ไม่พบรายการ Document No. ในคอลัมน์ที่กำหนด"

    return reg_map, None


def match_sheet_to_register(sheet_number, reg_map):
    """จับคู่ Sheet Number ใน Revit (เช่น C-SPD-SDT-8801-1.0) กับ Document No. ใน Sheet (เช่น CHB1A-003-C-SPD-SDT-8801-1.0)"""
    if not sheet_number:
        return None
    s_up = sheet_number.strip().upper()
    if s_up in reg_map:
        return reg_map[s_up]
    suffix = "-" + s_up
    for doc_no, info in reg_map.items():
        if doc_no.endswith(suffix):
            return info
    return None


PLAN_VIEW_TYPES = set([
    DB.ViewType.FloorPlan,
    DB.ViewType.CeilingPlan,
    DB.ViewType.EngineeringPlan,
    DB.ViewType.AreaPlan,
])


def detect_sheet_system(text):
    """ตรวจจับระบบของแบบจากชื่อ Sheet / Description / Discipline"""
    up = " " + re.sub(r"[^A-Z0-9]+", " ", (text or "").upper()) + " "
    if " LIGHTING " in up:
        return "LIGHTING"
    if " FIBER " in up:
        return "FIBER"
    if " ELV " in up:
        return "ELV"
    if " LV " in up:
        return "LV"
    if " TELECOM " in up or " ICT " in up or " SDT " in up:
        return "TELECOM"
    return None


def workset_matches_system(ws_up, system_tag):
    """ตรวจสอบว่า Workset ตรงกับระบบของแบบหรือไม่"""
    if not system_tag:
        return True
    if system_tag == "LIGHTING":
        return "LIGHTING" in ws_up
    if system_tag == "FIBER":
        return "FIBER" in ws_up
    if system_tag == "ELV":
        return "ELV" in ws_up
    if system_tag == "LV":
        return ("LV" in ws_up and "ELV" not in ws_up)
    if system_tag == "TELECOM":
        return ("TELECOM" in ws_up or "ICT" in ws_up or "ELV" in ws_up)
    return True


def get_view_plan_z_range(doc, view, level_elev_cache):
    """คำนวณช่วงระดับความสูง (z_min, z_max) ของ Plan View จาก ViewRange"""
    z_min, z_max = -1e9, 1e9
    try:
        vr = view.GetViewRange()
        if not vr:
            return z_min, z_max

        def _get_elev(plane):
            lid = vr.GetLevelId(plane)
            if not lid or lid == DB.ElementId.InvalidElementId:
                return None
            lid_val = get_elem_id_val(lid)
            if lid_val not in level_elev_cache:
                lvl = doc.GetElement(lid)
                level_elev_cache[lid_val] = lvl.Elevation if lvl else None
            base_elev = level_elev_cache[lid_val]
            if base_elev is None:
                return None
            return base_elev + vr.GetOffset(plane)

        top_z = _get_elev(DB.PlanViewPlane.TopClipPlane)
        if top_z is not None:
            z_max = top_z

        depth_z = _get_elev(DB.PlanViewPlane.ViewDepthPlane)
        if depth_z is not None:
            z_min = depth_z
        else:
            bot_z = _get_elev(DB.PlanViewPlane.BottomClipPlane)
            if bot_z is not None:
                z_min = bot_z
    except:
        pass
    return z_min, z_max


def get_element_world_aabb(el):
    """ดึง BoundingBox (Min, Max) ในพิกัด World ของ Element"""
    try:
        bb = el.get_BoundingBox(None)
        if bb:
            return bb.Min, bb.Max
    except:
        pass
    try:
        loc = el.Location
        if isinstance(loc, DB.LocationPoint):
            pt = loc.Point
            return pt, pt
        elif isinstance(loc, DB.LocationCurve):
            c = loc.Curve
            p0, p1 = c.GetEndPoint(0), c.GetEndPoint(1)
            return (
                DB.XYZ(min(p0.X, p1.X), min(p0.Y, p1.Y), min(p0.Z, p1.Z)),
                DB.XYZ(max(p0.X, p1.X), max(p0.Y, p1.Y), max(p0.Z, p1.Z)),
            )
    except:
        pass
    return None, None


def aabb_intersects_crop(el_min, el_max, inv_tf, crop_min_x, crop_max_x, crop_min_y, crop_max_y):
    """เช็คการซ้อนทับระหว่าง World AABB ของ Element กับ CropBox (รองรับ Scope Box ที่หมุนเอียง)"""
    xs = (el_min.X, el_max.X)
    ys = (el_min.Y, el_max.Y)
    zs = (el_min.Z, el_max.Z)
    l_min_x = 1e12
    l_max_x = -1e12
    l_min_y = 1e12
    l_max_y = -1e12
    for x in xs:
        for y in ys:
            for z in zs:
                pt = inv_tf.OfPoint(DB.XYZ(x, y, z))
                if pt.X < l_min_x: l_min_x = pt.X
                if pt.X > l_max_x: l_max_x = pt.X
                if pt.Y < l_min_y: l_min_y = pt.Y
                if pt.Y > l_max_y: l_max_y = pt.Y
    return (l_max_x >= crop_min_x and l_min_x <= crop_max_x and
            l_max_y >= crop_min_y and l_min_y <= crop_max_y)


# =====================================================
# ฟังก์ชันสแกน Sheet แบบความเร็วสูง (BoundingBox + CropBox + ViewRange)
# =====================================================
def scan_sheets_for_sync(doc, reg_map, target_cats, main_plans_only=True, filter_by_system=True, progress_cb=None):
    if progress_cb:
        progress_cb("กำลังโหลดชิ้นส่วนทั้งหมดในโมเดลเพียงรอบเดียว...")

    cats_list = List[DB.ElementId]([DB.ElementId(c) for c in target_cats])
    cat_filter = DB.ElementMulticategoryFilter(cats_list)

    # 1. ดึง Element ทั้งหมดในโปรเจกต์ครั้งเดียว (ไม่ต้องสั่ง Revit Render View ที่ปิดอยู่)
    all_raw = DB.FilteredElementCollector(doc).WherePasses(cat_filter).WhereElementIsNotElementType().ToElements()

    elem_records = []  # [(el, eid_val, ws_name, ws_up, cur_st, el_min, el_max)]
    linebase_elems = {}
    type_cache = {}
    skipped_status2 = 0

    for el in all_raw:
        if isinstance(el, DB.RevitLinkInstance) or isinstance(el, DB.ImportInstance):
            continue
        if el.Category and get_elem_id_val(el.Category.Id) == int(DB.BuiltInCategory.OST_RvtLinks):
            continue

        eid_val = get_elem_id_val(el.Id)
        if is_linebase_element(el, doc, type_cache):
            linebase_elems[eid_val] = el
            continue

        p = el.LookupParameter(PARAM_NAME)
        cur_st = get_param_value(p)
        if cur_st == "2":
            skipped_status2 += 1
            continue

        el_min, el_max = get_element_world_aabb(el)
        if el_min is None:
            continue

        ws_name = get_workset_name(doc, el)
        elem_records.append((el, eid_val, ws_name, ws_name.upper(), cur_st, el_min, el_max))

    # 2. เตรียมรายการ Sheet ที่ตรงกับ Register
    sheets = DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet).ToElements()
    candidate_sheets = []
    for sheet in sheets:
        if sheet.IsPlaceholder:
            continue
        reg_info = match_sheet_to_register(sheet.SheetNumber, reg_map)
        if reg_info is not None:
            candidate_sheets.append((sheet, reg_info))

    best_elem_status = {}  # { eid_val: (el, ws_name, cur_st, max_status) }
    level_elev_cache = {}
    matched_sheets = 0
    skipped_drafting_sheets = 0
    skipped_detail_sheets = 0

    total_candidates = len(candidate_sheets)
    for idx, (sheet, reg_info) in enumerate(candidate_sheets):
        if progress_cb and (idx % 5 == 0 or idx == total_candidates - 1):
            progress_cb("กำลังเทียบพิกัดแผ่นที่ {}/{} : {} ...".format(idx + 1, total_candidates, sheet.SheetNumber))

        reg_status = reg_info["status"]
        combined_text = "{} {} {} {}".format(
            sheet.SheetNumber or "", sheet.Name or "",
            reg_info.get("discipline", ""), reg_info.get("description", "")
        )

        if main_plans_only:
            up_title = (sheet.Name or "").upper() + " " + reg_info.get("description", "").upper()
            if "DETAIL SHEET" in up_title or "TYPICAL DETAIL" in up_title or "DRAWING LIST" in up_title:
                skipped_detail_sheets += 1
                continue

        # เตรียมข้อมูล CropBox + ViewRange ของทุก Plan View บน Sheet
        view_boxes = []
        for vid in sheet.GetAllPlacedViews():
            v = doc.GetElement(vid)
            if not v or v.IsTemplate or v.ViewType in EXCLUDED_VIEW_TYPES:
                continue
            if main_plans_only and v.ViewType not in PLAN_VIEW_TYPES:
                continue

            z_min, z_max = get_view_plan_z_range(doc, v, level_elev_cache)
            crop_active = getattr(v, "CropBoxActive", False)
            if crop_active:
                crop = v.CropBox
                inv_tf = crop.Transform.Inverse
                view_boxes.append((True, inv_tf, crop.Min.X, crop.Max.X, crop.Min.Y, crop.Max.Y, z_min, z_max))
            else:
                view_boxes.append((False, None, 0.0, 0.0, 0.0, 0.0, z_min, z_max))

        if not view_boxes:
            skipped_drafting_sheets += 1
            continue

        sys_tag = detect_sheet_system(combined_text) if filter_by_system else None
        matched_sheets += 1

        # 3. เทียบ BoundingBox ของ Element กับ CropBox + ViewRange ใน Memory
        for (el, eid_val, ws_name, ws_up, cur_st, el_min, el_max) in elem_records:
            if sys_tag and not workset_matches_system(ws_up, sys_tag):
                continue

            # ถ้ามีสถานะสูงกว่าหรือเท่ากับแผ่นนี้อยู่แล้ว ไม่ต้องเสียเวลาเช็คพิกัดซ้ำ
            if eid_val in best_elem_status:
                if STATUS_RANK[reg_status] <= STATUS_RANK[best_elem_status[eid_val][3]]:
                    continue

            in_sheet = False
            for (crop_active, inv_tf, c_min_x, c_max_x, c_min_y, c_max_y, z_min, z_max) in view_boxes:
                if el_max.Z < z_min or el_min.Z > z_max:
                    continue
                if not crop_active or aabb_intersects_crop(el_min, el_max, inv_tf, c_min_x, c_max_x, c_min_y, c_max_y):
                    in_sheet = True
                    break

            if in_sheet:
                best_elem_status[eid_val] = (el, ws_name, cur_st, reg_status)

    sync_groups = {}  # { (ws, cur, target): [elems...] }
    already_synced = 0

    for eid_val, (el, ws_name, cur_st, target_st) in best_elem_status.items():
        if cur_st == target_st:
            already_synced += 1
            continue

        key = (ws_name, cur_st, target_st)
        if key not in sync_groups:
            sync_groups[key] = []
        sync_groups[key].append(el)

    stats = {
        "matched_sheets": matched_sheets,
        "skipped_drafting_sheets": skipped_drafting_sheets,
        "skipped_detail_sheets": skipped_detail_sheets,
        "total_elements": len(best_elem_status),
        "skipped_status2": skipped_status2,
        "already_synced": already_synced,
        "linebase_count": len(linebase_elems)
    }
    return sync_groups, linebase_elems.values(), stats


def checkout_worksets_for_elements(doc, elements_iterable):
    if not doc.IsWorkshared:
        return
    ws_to_checkout = set()
    for el in elements_iterable:
        wid = el.WorksetId
        if wid != DB.WorksetId.InvalidWorksetId:
            ws_to_checkout.add(wid)
    if ws_to_checkout:
        try:
            hs = HashSet[DB.WorksetId]()
            for wid in ws_to_checkout:
                hs.Add(wid)
            DB.WorksharingUtils.CheckoutWorksets(doc, hs)
        except:
            try:
                DB.WorksharingUtils.CheckoutWorksets(doc, List[DB.WorksetId](list(ws_to_checkout)))
            except:
                pass


# =====================================================
# UI FORM (รองรับทั้ง Sync Google Sheet และ Manual Active View)
# =====================================================
class ElementStatusForm(Form):
    def __init__(self, doc, grouped_active, setup_status, active_linebase_elems, target_cats):
        self.doc = doc
        self.grouped_active = grouped_active
        self.setup_status = setup_status
        self.active_linebase_elems = active_linebase_elems
        self.target_cats = target_cats
        self.reg_config = load_register_config()

        self.mode = None  # "sync" or "manual"
        self.final_data = []
        self.sync_groups = {}
        self.sync_linebase_elems = []

        self.InitializeComponent()

    def InitializeComponent(self):
        self.Text = "PyMole G-Element Status Manager (Google Sheet Sync)"
        self.Width, self.Height = 980, 860
        self.StartPosition = FormStartPosition.CenterScreen
        self.Font = Font("Segoe UI", 9)
        self.BackColor = Color.FromArgb(244, 245, 247)

        root = TableLayoutPanel(Dock=DockStyle.Fill, RowCount=4, ColumnCount=1)
        root.RowStyles.Add(RowStyle(SizeType.Absolute, 80))
        root.RowStyles.Add(RowStyle(SizeType.Percent, 100))
        root.RowStyles.Add(RowStyle(SizeType.Absolute, 145))

        # Header (PyMole Deep Navy #1B365D)
        header_panel = Panel(Dock=DockStyle.Fill, BackColor=Color.FromArgb(27, 54, 93))
        lbl_title = Label(Text="PyMole G-Element Status Manager", ForeColor=Color.White,
                          Font=Font("Segoe UI", 14, FontStyle.Bold), AutoSize=True, Location=Point(15, 12))
        status_txt = "READY (Auto-Setup Completed)" if self.setup_status in ["created", "exists"] else "ERROR"
        status_clr = Color.LimeGreen if "READY" in status_txt else Color.OrangeRed
        detail_txt = "Parameter Status: " + status_txt
        if len(self.active_linebase_elems) > 0:
            detail_txt += "  |  Filtered Line Base (Active View): {}".format(len(self.active_linebase_elems))
        self.lbl_status = Label(Text=detail_txt, ForeColor=status_clr,
                                Font=Font("Segoe UI", 10, FontStyle.Bold), AutoSize=True, Location=Point(17, 44))
        header_panel.Controls.Add(lbl_title)
        header_panel.Controls.Add(self.lbl_status)

        # Tabs
        self.tabs = TabControl(Dock=DockStyle.Fill, Font=Font("Segoe UI", 9.5))
        tab_sync = TabPage(Text="Sync from Google Sheet (All Sheets)")
        tab_manual = TabPage(Text="Manual Update (Active View)")
        self.tabs.TabPages.Add(tab_sync)
        self.tabs.TabPages.Add(tab_manual)

        self.build_sync_tab(tab_sync, "READY" in status_txt)
        self.build_manual_tab(tab_manual, "READY" in status_txt)

        # Legend
        leg_box = GroupBox(Text="Status Definitions", Dock=DockStyle.Fill, Margin=Padding(10, 5, 10, 5))
        lbl_leg = Label(Text="\n".join([s[1] for s in STATUS_MAP]), Dock=DockStyle.Fill, Padding=Padding(10), Font=Font("Segoe UI", 9.5))
        leg_box.Controls.Add(lbl_leg)

        root.Controls.Add(header_panel, 0, 0)
        root.Controls.Add(self.tabs, 0, 1)
        root.Controls.Add(leg_box, 0, 2)
        self.Controls.Add(root)

    # ---------- TAB 1: GOOGLE SHEET SYNC ----------
    def build_sync_tab(self, parent, is_ready):
        layout = TableLayoutPanel(Dock=DockStyle.Fill, RowCount=4, ColumnCount=1, BackColor=Color.White)
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 112))
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 36))
        layout.RowStyles.Add(RowStyle(SizeType.Percent, 100))
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 70))

        url_panel = Panel(Dock=DockStyle.Fill, Padding=Padding(10))
        url_panel.Controls.Add(Label(Text="Register:", Location=Point(10, 14), AutoSize=True))
        self.cmb_reg = ComboBox(Location=Point(75, 11), Width=110, DropDownStyle=ComboBoxStyle.DropDownList)
        for k in sorted(self.reg_config.keys()):
            self.cmb_reg.Items.Add(k)
        doc_title_up = (self.doc.Title or "").upper()
        sel_idx = 0
        for i in range(self.cmb_reg.Items.Count):
            if str(self.cmb_reg.Items[i]).upper() in doc_title_up:
                sel_idx = i
                break
        if self.cmb_reg.Items.Count > 0:
            self.cmb_reg.SelectedIndex = sel_idx
        self.cmb_reg.SelectedIndexChanged += self.on_reg_changed

        url_panel.Controls.Add(Label(Text="CSV / Sheet URL:", Location=Point(195, 14), AutoSize=True))
        self.txt_url = TextBox(Location=Point(305, 11), Width=470)
        if self.cmb_reg.SelectedItem:
            self.txt_url.Text = self.reg_config.get(str(self.cmb_reg.SelectedItem), "")

        btn_fetch = Button(Text="Fetch && Scan Sheets", Location=Point(785, 9), Width=150, Height=28,
                           BackColor=Color.FromArgb(0, 120, 215), ForeColor=Color.White, FlatStyle=FlatStyle.Flat)
        btn_fetch.Click += self.on_fetch_click

        self.chk_main_plans = CheckBox(Text="สแกนเฉพาะชีทแปลนหลัก (ข้าม Detail Sheet / Typical Detail)",
                                       Location=Point(10, 44), AutoSize=True, Checked=True)
        self.chk_sys_ws = CheckBox(Text="กรอง Workset ให้ตรงระบบของแบบ (ELV / LV / FIBER / LIGHTING / ICT)",
                                   Location=Point(430, 44), AutoSize=True, Checked=True)

        self.lbl_sync_info = Label(Text="วางลิงก์ Google Sheet (Anyone with the link can view) แล้วกด 'Fetch & Scan Sheets'",
                                   Location=Point(10, 76), AutoSize=True, ForeColor=Color.DimGray)

        url_panel.Controls.Add(self.cmb_reg)
        url_panel.Controls.Add(self.txt_url)
        url_panel.Controls.Add(btn_fetch)
        url_panel.Controls.Add(self.chk_main_plans)
        url_panel.Controls.Add(self.chk_sys_ws)
        url_panel.Controls.Add(self.lbl_sync_info)

        sel_bar = FlowLayoutPanel(Dock=DockStyle.Fill, Padding=Padding(8, 3, 0, 0))
        b1 = Button(Text="Select All", Width=110, Height=28, BackColor=Color.WhiteSmoke)
        b2 = Button(Text="Unselect All", Width=110, Height=28, BackColor=Color.WhiteSmoke)
        b1.Click += lambda s, e: self._toggle_grid(self.dgv_sync, True)
        b2.Click += lambda s, e: self._toggle_grid(self.dgv_sync, False)
        sel_bar.Controls.Add(b1); sel_bar.Controls.Add(b2)

        self.dgv_sync = DataGridView(Dock=DockStyle.Fill, RowHeadersVisible=False, AllowUserToAddRows=False,
                                     SelectionMode=DataGridViewSelectionMode.FullRowSelect, BackgroundColor=Color.White)
        self.dgv_sync.Columns.Add(DataGridViewCheckBoxColumn(Name="Selected", HeaderText="Sync?", Width=70))
        self.dgv_sync.Columns.Add(DataGridViewTextBoxColumn(Name="Workset", HeaderText="Workset", Width=300, ReadOnly=True))
        self.dgv_sync.Columns.Add(DataGridViewTextBoxColumn(Name="Current", HeaderText="Current Status", Width=140, ReadOnly=True))
        self.dgv_sync.Columns.Add(DataGridViewTextBoxColumn(Name="Target", HeaderText="Register Status", Width=140, ReadOnly=True))
        self.dgv_sync.Columns.Add(DataGridViewTextBoxColumn(Name="Count", HeaderText="Count", Width=90, ReadOnly=True))

        btn_pnl = FlowLayoutPanel(Dock=DockStyle.Fill, FlowDirection=FlowDirection.RightToLeft, Padding=Padding(0, 8, 20, 0))
        self.btn_sync_ok = Button(Text="SYNC SELECTED", Size=Size(240, 50),
                                  BackColor=Color.FromArgb(0, 110, 60), ForeColor=Color.White,
                                  Font=Font("Segoe UI", 12, FontStyle.Bold), FlatStyle=FlatStyle.Flat, Enabled=False)
        self.btn_sync_ok.Click += self.on_sync_ok_click
        btn_pnl.Controls.Add(self.btn_sync_ok)

        layout.Controls.Add(url_panel, 0, 0)
        layout.Controls.Add(sel_bar, 0, 1)
        layout.Controls.Add(self.dgv_sync, 0, 2)
        layout.Controls.Add(btn_pnl, 0, 3)
        parent.Controls.Add(layout)

    def on_reg_changed(self, s, e):
        if self.cmb_reg.SelectedItem:
            key = str(self.cmb_reg.SelectedItem)
            self.txt_url.Text = self.reg_config.get(key, "")

    def on_fetch_click(self, s, e):
        url = self.txt_url.Text.strip()
        if not url:
            MessageBox.Show("กรุณาวางลิงก์ Google Sheet ก่อนครับ", "G-Status")
            return

        if self.cmb_reg.SelectedItem:
            self.reg_config[str(self.cmb_reg.SelectedItem)] = url
            save_register_config(self.reg_config)

        self.lbl_sync_info.Text = "กำลังโหลดข้อมูลจาก Google Sheet และสแกน Sheet ในโปรเจกต์..."
        self.lbl_sync_info.ForeColor = Color.DarkBlue
        Application.DoEvents()

        reg_map, err = fetch_register_csv(url)
        if err:
            self.lbl_sync_info.Text = "เกิดข้อผิดพลาดในการโหลดข้อมูล"
            self.lbl_sync_info.ForeColor = Color.Red
            MessageBox.Show(err, "G-Status Sync Error")
            return

        def _update_progress(msg):
            self.lbl_sync_info.Text = msg
            Application.DoEvents()

        sync_groups, lb_elems, stats = scan_sheets_for_sync(
            self.doc, reg_map, self.target_cats,
            main_plans_only=self.chk_main_plans.Checked,
            filter_by_system=self.chk_sys_ws.Checked,
            progress_cb=_update_progress
        )
        self.sync_groups = sync_groups
        self.sync_linebase_elems = list(lb_elems)

        self.dgv_sync.Rows.Clear()
        for (ws, cur_st, target_st) in sorted(sync_groups.keys()):
            cnt = len(sync_groups[(ws, cur_st, target_st)])
            self.dgv_sync.Rows.Add(True, ws, cur_st, target_st, cnt)

        self.lbl_sync_info.Text = (
            "โหลด {} รายการ | สแกน {} แผ่น (ข้าม Detail {} / Drafting {}) | Element {} ชิ้น | ตรงแล้ว {} | ข้าม '2': {} | รออัปเดต {} กลุ่ม"
        ).format(
            len(reg_map), stats["matched_sheets"],
            stats["skipped_detail_sheets"], stats["skipped_drafting_sheets"],
            stats["total_elements"], stats["already_synced"],
            stats["skipped_status2"], len(sync_groups)
        )
        self.lbl_sync_info.ForeColor = Color.DarkGreen
        self.btn_sync_ok.Enabled = (len(sync_groups) > 0 or len(self.sync_linebase_elems) > 0) and ("READY" in self.lbl_status.Text)

    def on_sync_ok_click(self, s, e):
        selected_keys = []
        for r in self.dgv_sync.Rows:
            if r.Cells["Selected"].Value:
                selected_keys.append((r.Cells["Workset"].Value, r.Cells["Current"].Value, r.Cells["Target"].Value))
        if not selected_keys and not self.sync_linebase_elems:
            return
        self.final_data = selected_keys
        self.mode = "sync"
        self.DialogResult = DialogResult.OK
        self.Close()

    # ---------- TAB 2: MANUAL UPDATE (ACTIVE VIEW) ----------
    def build_manual_tab(self, parent, is_ready):
        layout = TableLayoutPanel(Dock=DockStyle.Fill, RowCount=4, ColumnCount=1, BackColor=Color.White)
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 42))
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 42))
        layout.RowStyles.Add(RowStyle(SizeType.Percent, 100))
        layout.RowStyles.Add(RowStyle(SizeType.Absolute, 70))

        sel_panel = FlowLayoutPanel(Dock=DockStyle.Fill, Padding=Padding(8, 6, 0, 0))
        for t, f in [("Select All", lambda s, e: self._toggle_grid(self.dgv, True)),
                     ("Unselect All", lambda s, e: self._toggle_grid(self.dgv, False)),
                     ("Select Highlight", self.select_highlight),
                     ("Unselect Highlight", self.unselect_highlight)]:
            b = Button(Text=t, Width=130, Height=30, BackColor=Color.WhiteSmoke)
            b.Click += f
            sel_panel.Controls.Add(b)

        hi_panel = FlowLayoutPanel(Dock=DockStyle.Fill, Padding=Padding(8, 6, 0, 0))
        hi_panel.Controls.Add(Label(Text="Set Status for Highlight:", AutoSize=True, Margin=Padding(0, 6, 5, 0)))
        self.cmb_hi = ComboBox(Width=120, DataSource=[s[0] for s in STATUS_MAP], DropDownStyle=ComboBoxStyle.DropDownList)
        btn_apply = Button(Text="Apply to List", Width=120, Height=28, BackColor=Color.AliceBlue)
        btn_apply.Click += self.apply_highlight_status
        hi_panel.Controls.Add(self.cmb_hi)
        hi_panel.Controls.Add(btn_apply)

        self.dgv = DataGridView(Dock=DockStyle.Fill, RowHeadersVisible=False, AllowUserToAddRows=False,
                                SelectionMode=DataGridViewSelectionMode.FullRowSelect, BackgroundColor=Color.White)
        self.dgv.Columns.Add(DataGridViewCheckBoxColumn(Name="Selected", HeaderText="Update?", Width=70))
        self.dgv.Columns.Add(DataGridViewTextBoxColumn(Name="Workset", HeaderText="Workset", Width=280, ReadOnly=True))
        self.dgv.Columns.Add(DataGridViewTextBoxColumn(Name="Current", HeaderText="Current Status", Width=120, ReadOnly=True))
        self.dgv.Columns.Add(DataGridViewTextBoxColumn(Name="Count", HeaderText="Count", Width=80, ReadOnly=True))
        self.dgv.Columns.Add(DataGridViewComboBoxColumn(Name="NewStatus", HeaderText="New Status", Width=180, DataSource=[s[0] for s in STATUS_MAP]))
        self.populate_manual_data()

        btn_pnl = FlowLayoutPanel(Dock=DockStyle.Fill, FlowDirection=FlowDirection.RightToLeft, Padding=Padding(0, 8, 20, 0))
        self.btn_ok = Button(Text="UPDATE SELECTED", Size=Size(240, 50),
                             BackColor=Color.FromArgb(0, 0, 128), ForeColor=Color.White,
                             Font=Font("Segoe UI", 12, FontStyle.Bold), FlatStyle=FlatStyle.Flat, Enabled=is_ready)
        self.btn_ok.Click += self.on_manual_ok_click
        btn_pnl.Controls.Add(self.btn_ok)

        layout.Controls.Add(sel_panel, 0, 0)
        layout.Controls.Add(hi_panel, 0, 1)
        layout.Controls.Add(self.dgv, 0, 2)
        layout.Controls.Add(btn_pnl, 0, 3)
        parent.Controls.Add(layout)

    def _toggle_grid(self, grid, state):
        for r in grid.Rows:
            r.Cells["Selected"].Value = state

    def select_highlight(self, s, e):
        for r in self.dgv.SelectedRows:
            r.Cells["Selected"].Value = True

    def unselect_highlight(self, s, e):
        for r in self.dgv.SelectedRows:
            r.Cells["Selected"].Value = False

    def apply_highlight_status(self, s, e):
        val = self.cmb_hi.SelectedItem
        for r in self.dgv.SelectedRows:
            r.Cells["NewStatus"].Value = val
            r.Cells["Selected"].Value = True

    def populate_manual_data(self):
        for ws in sorted(self.grouped_active.keys()):
            gs = {}
            for el in self.grouped_active[ws]["elements"]:
                p = el.LookupParameter(PARAM_NAME)
                val = get_param_value(p)
                if val not in gs:
                    gs[val] = []
                gs[val].append(el)
            for status, el_list in gs.items():
                self.dgv.Rows.Add(False, ws, status, len(el_list), "0")

    def on_manual_ok_click(self, s, e):
        self.final_data = []
        for r in self.dgv.Rows:
            if r.Cells["Selected"].Value:
                self.final_data.append({"WS": r.Cells["Workset"].Value, "Old": r.Cells["Current"].Value, "New": r.Cells["NewStatus"].Value})
        if self.final_data:
            self.mode = "manual"
            self.DialogResult = DialogResult.OK
            self.Close()


# =====================================================
# MAIN
# =====================================================
def main():
    doc = __revit__.ActiveUIDocument.Document
    app = doc.Application

    # 1. จัดการ Parameter อัตโนมัติ (ห้าม ReInsert เด็ดขาด)
    setup_status = setup_parameter(doc, app, PARAM_NAME, "Text", CAT_LIST)

    # 2. สแกนชิ้นส่วนใน Active View สำหรับโหมด Manual
    target_cats = get_target_categories()
    cats = List[DB.ElementId]([DB.ElementId(c) for c in target_cats])
    raw_elems = DB.FilteredElementCollector(doc, doc.ActiveView.Id).WherePasses(DB.ElementMulticategoryFilter(cats)).WhereElementIsNotElementType().ToElements()

    grouped_active = {}
    active_linebase = []
    type_cache = {}
    for el in raw_elems:
        if isinstance(el, DB.RevitLinkInstance) or isinstance(el, DB.ImportInstance):
            continue
        if el.Category and get_elem_id_val(el.Category.Id) == int(DB.BuiltInCategory.OST_RvtLinks):
            continue
        if is_linebase_element(el, doc, type_cache):
            active_linebase.append(el)
            continue
        ws = get_workset_name(doc, el)
        if ws not in grouped_active:
            grouped_active[ws] = {"elements": []}
        grouped_active[ws]["elements"].append(el)

    # 3. เปิดหน้าต่าง UI
    form = ElementStatusForm(doc, grouped_active, setup_status, active_linebase, target_cats)
    if form.ShowDialog() != DialogResult.OK:
        return

    # 4. เตรียมรายการ Elements และ Check Out Worksets ก่อนเริ่ม Transaction
    if form.mode == "sync":
        target_elems_to_checkout = []
        for key in form.final_data:
            target_elems_to_checkout.extend(form.sync_groups.get(key, []))
        target_elems_to_checkout.extend(form.sync_linebase_elems)
        checkout_worksets_for_elements(doc, target_elems_to_checkout)
    else:
        ws_map = {}
        target_elems_to_checkout = []
        for task in form.final_data:
            ws_name = task["WS"]
            if ws_name not in ws_map:
                ws_map[ws_name] = {}
                if ws_name in grouped_active and grouped_active[ws_name]["elements"]:
                    target_elems_to_checkout.append(grouped_active[ws_name]["elements"][0])
            ws_map[ws_name][task["Old"]] = task["New"]
        target_elems_to_checkout.extend(active_linebase)
        checkout_worksets_for_elements(doc, target_elems_to_checkout)

    # 5. บันทึกค่าใน Transaction
    with DB.Transaction(doc, "Update G-Status") as tx:
        tx.Start()

        varies_across_groups = False
        iterator = doc.ParameterBindings.ForwardIterator()
        while iterator.MoveNext():
            definition = iterator.Key
            if definition.Name == PARAM_NAME and isinstance(definition, DB.InternalDefinition):
                try:
                    if not definition.VariesAcrossGroups:
                        definition.SetAllowVaryBetweenGroups(doc, True)
                    varies_across_groups = definition.VariesAcrossGroups
                except:
                    varies_across_groups = getattr(definition, 'VariesAcrossGroups', False)
                break

        count = 0
        cleared_linebase_count = 0

        if form.mode == "sync":
            for key in form.final_data:
                new_val = key[2]
                for el in form.sync_groups.get(key, []):
                    if el.GroupId != DB.ElementId.InvalidElementId and not varies_across_groups:
                        continue
                    p = el.LookupParameter(PARAM_NAME)
                    if p and not p.IsReadOnly:
                        cur = get_param_value(p)
                        if cur == "2":
                            continue
                        try:
                            set_param_value(p, new_val)
                            count += 1
                        except:
                            pass
            lb_list = form.sync_linebase_elems
        else:
            for ws_name, status_dict in ws_map.items():
                if ws_name not in grouped_active:
                    continue
                for el in grouped_active[ws_name]["elements"]:
                    if el.GroupId != DB.ElementId.InvalidElementId and not varies_across_groups:
                        continue
                    p = el.LookupParameter(PARAM_NAME)
                    if p and not p.IsReadOnly:
                        cur = get_param_value(p)
                        if cur == "2":
                            continue
                        if cur in status_dict:
                            try:
                                set_param_value(p, status_dict[cur])
                                count += 1
                            except:
                                pass
            lb_list = active_linebase

        for el in lb_list:
            if el.GroupId != DB.ElementId.InvalidElementId and not varies_across_groups:
                continue
            p = el.LookupParameter(PARAM_NAME)
            if p and not p.IsReadOnly and p.HasValue:
                cur = get_param_value(p)
                if cur not in ["Empty", "Not Found", ""]:
                    if clear_param_value(p):
                        cleared_linebase_count += 1

        tx.Commit()

        msg = "อัปเดตสถานะเรียบร้อยแล้วจำนวน {} ชิ้น".format(count)
        if cleared_linebase_count > 0:
            msg += "\n(ล้างค่าออกจากชิ้นส่วน Line Base ที่เคยมีค่า {} ชิ้น)".format(cleared_linebase_count)
        elif len(lb_list) > 0:
            msg += "\n(ข้ามชิ้นส่วน Line Base {} ชิ้น ไม่มีการฝังค่า)".format(len(lb_list))
        UI.TaskDialog.Show("G-Status", msg)


if __name__ == "__main__":
    main()
