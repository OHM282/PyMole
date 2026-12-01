# -*- coding: utf-8 -*-
from __future__ import division, unicode_literals
__title__ = "Update\nCoordinates"
__doc__ = """Calculate and update coordinates (meters) into N/E_Coordinate parameters.
- Supports Revit 2024/2025/2026+ and legacy versions
- Updates ALL duplicate parameters matching N_Coordinate / E_Coordinate
- Number parameter -> Value in meters
- Length parameter -> Internal feet (displays in project units, e.g. mm / m)
- Text parameter -> "747960.860"
- Uses Revit ActiveProjectLocation verified against Project Base Point."""
__author__ = "เพิ่มพงษ์"

from pyrevit import forms, script, DB
import math
import sys
import os
import tempfile
import codecs

FEET_TO_METERS = 0.3048

LENGTH_UNIT_IDS = []
for _attr in (
    "Millimeters", "Centimeters", "Decimeters", "Meters",
    "Feet", "Inches", "FeetFractionalInches", "FractionalInches",
    "UsSurveyFeet"
):
    _uid = getattr(DB.UnitTypeId, _attr, None) if hasattr(DB, "UnitTypeId") else None
    if _uid is not None:
        LENGTH_UNIT_IDS.append(_uid)

LENGTH_UNIT_PREFIXES = (
    "autodesk.unit.unit:millimeters",
    "autodesk.unit.unit:centimeters",
    "autodesk.unit.unit:decimeters",
    "autodesk.unit.unit:meters",
    "autodesk.unit.unit:feet",
    "autodesk.unit.unit:inches",
    "autodesk.unit.unit:feetfractionalinches",
    "autodesk.unit.unit:fractionalinches",
    "autodesk.unit.unit:ussurveyfeet",
)


# ================================================================
# 1. MATHEMATICAL & COORDINATE LOGIC
# ================================================================

def get_id_value(element_id):
    if not element_id:
        return -1
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def rotate(x, y, theta):
    """หมุนพิกัดตามมุม (Radians)"""
    rotated_x = math.cos(theta) * x + math.sin(theta) * y
    rotated_y = -math.sin(theta) * x + math.cos(theta) * y
    return (rotated_x, rotated_y)


def find_cord(x, y, theta, bp_ew, bp_ns):
    """
    คำนวณพิกัดจริงจาก Project Base Point (Fallback)
    x, y : เมตร (ตำแหน่งใน Project)
    theta : มุมหมุน (Radians)
    bp_ew, bp_ns : ค่า Offset ของ Base Point (เมตร)
    คืนค่า (North, East) หน่วยเมตร
    """
    rotated_x, rotated_y = rotate(x, y, theta)
    actual_east = rotated_x + bp_ew
    actual_north = rotated_y + bp_ns
    return (actual_north, actual_east)


def feet_to_meters(value):
    return value * FEET_TO_METERS


def meters_to_feet(value):
    return value / FEET_TO_METERS


def normalize_meters(value):
    rounded = round(float(value), 3)
    return 0.0 if rounded == 0.0 else rounded


class WarningSwallower(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        fails = failuresAccessor.GetFailureMessages()
        for f in fails:
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                failuresAccessor.DeleteWarning(f)
        return DB.FailureProcessingResult.Continue


def get_base_point_summary(doc):
    """อ่านข้อมูล Project Base Point สำหรับแสดงผลและตรวจสอบความสอดคล้อง"""
    angle = 0.0
    bp_ewest_m = 0.0
    bp_nsouth_m = 0.0
    raw_ew_ft = None
    raw_ns_ft = None
    bp_pos = None
    base_point_info = "Default"

    base_points = DB.FilteredElementCollector(doc).OfClass(DB.BasePoint).ToElements()
    for bp in base_points:
        if not bp.IsShared:
            angle_param = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_ANGLETON_PARAM)
            if angle_param:
                angle = angle_param.AsDouble()

            ns_param = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_NORTHSOUTH_PARAM)
            ew_param = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_EASTWEST_PARAM)
            if ns_param and ew_param:
                raw_ns_ft = ns_param.AsDouble()
                raw_ew_ft = ew_param.AsDouble()
                bp_pos = bp.Position

                rot_x, rot_y = rotate(bp_pos.X, bp_pos.Y, angle)
                bp_nsouth_ft = raw_ns_ft - rot_y
                bp_ewest_ft = raw_ew_ft - rot_x

                bp_nsouth_m = feet_to_meters(bp_nsouth_ft)
                bp_ewest_m = feet_to_meters(bp_ewest_ft)

                base_point_info = "N: {:.3f} m ({:.6f} ft), E: {:.3f} m ({:.6f} ft), Angle: {:.2f}°".format(
                    bp_nsouth_m, bp_nsouth_ft,
                    bp_ewest_m, bp_ewest_ft,
                    math.degrees(angle)
                )
            break

    return {
        "angle": angle,
        "bp_ewest_m": bp_ewest_m,
        "bp_nsouth_m": bp_nsouth_m,
        "raw_ew_ft": raw_ew_ft,
        "raw_ns_ft": raw_ns_ft,
        "bp_pos": bp_pos,
        "info": base_point_info,
    }


def build_coordinate_converter(doc, bp_data):
    """
    สร้างฟังก์ชันแปลงพิกัด (x_ft, y_ft, z_ft) -> (north_m, east_m)
    โดยใช้ Revit ActiveProjectLocation และตรวจสอบเทียบกับ GetProjectPosition + PBP ก่อนเสมอ
    """
    active_loc = getattr(doc, "ActiveProjectLocation", None)
    bp_pos = bp_data["bp_pos"]
    raw_ew_ft = bp_data["raw_ew_ft"]
    raw_ns_ft = bp_data["raw_ns_ft"]

    if active_loc is not None:
        base_pt = bp_pos if bp_pos is not None else DB.XYZ.Zero
        test_pt = DB.XYZ(base_pt.X + 100.0, base_pt.Y + 200.0, 0.0)

        try:
            pos_test = active_loc.GetProjectPosition(test_pt)
            inv_transform = active_loc.GetTotalTransform().Inverse
            inv_test = inv_transform.OfPoint(test_pt)

            matches_pos = (
                abs(inv_test.X - pos_test.EastWest) < 1e-4
                and abs(inv_test.Y - pos_test.NorthSouth) < 1e-4
            )
            matches_pbp = True
            if bp_pos is not None and raw_ew_ft is not None and raw_ns_ft is not None:
                inv_bp = inv_transform.OfPoint(bp_pos)
                matches_pbp = (
                    abs(inv_bp.X - raw_ew_ft) < 1e-4
                    and abs(inv_bp.Y - raw_ns_ft) < 1e-4
                )

            # เปรียบเทียบกับสูตร find_cord เดิมเพื่อแสดงในรายงาน
            fc_n, fc_e = find_cord(
                feet_to_meters(test_pt.X),
                feet_to_meters(test_pt.Y),
                bp_data["angle"],
                bp_data["bp_ewest_m"],
                bp_data["bp_nsouth_m"],
            )
            api_n = feet_to_meters(pos_test.NorthSouth)
            api_e = feet_to_meters(pos_test.EastWest)
            pbp_diff_m = max(abs(fc_n - api_n), abs(fc_e - api_e))

            if matches_pos and matches_pbp:
                def _convert_inv(x_ft, y_ft, z_ft=0.0):
                    shared_pt = inv_transform.OfPoint(DB.XYZ(x_ft, y_ft, z_ft))
                    return (feet_to_meters(shared_pt.Y), feet_to_meters(shared_pt.X))

                note = "ActiveProjectLocation.GetTotalTransform().Inverse (verified with GetProjectPosition & PBP"
                if pbp_diff_m > 0.002:
                    note += ", diff vs manual PBP formula: {:.3f} m".format(pbp_diff_m)
                note += ")"
                return _convert_inv, note

            def _convert_pos(x_ft, y_ft, z_ft=0.0):
                pos = active_loc.GetProjectPosition(DB.XYZ(x_ft, y_ft, z_ft))
                return (feet_to_meters(pos.NorthSouth), feet_to_meters(pos.EastWest))

            note = "ActiveProjectLocation.GetProjectPosition"
            if pbp_diff_m > 0.002:
                note += " (diff vs manual PBP formula: {:.3f} m)".format(pbp_diff_m)
            return _convert_pos, note
        except Exception:
            pass

    def _convert_fallback(x_ft, y_ft, z_ft=0.0):
        return find_cord(
            feet_to_meters(x_ft),
            feet_to_meters(y_ft),
            bp_data["angle"],
            bp_data["bp_ewest_m"],
            bp_data["bp_nsouth_m"],
        )

    return _convert_fallback, "Project Base Point manual formula (fallback)"


# ================================================================
# 2. PARAMETER SETUP, DISCOVERY & UNIT-SAFE WRITING
# ================================================================

def _is_length_unit(unit_id):
    if unit_id is None:
        return False
    for l_uid in LENGTH_UNIT_IDS:
        try:
            if unit_id == l_uid:
                return True
        except Exception:
            pass
    u_tid = (getattr(unit_id, "TypeId", "") or "").lower()
    if u_tid and any(u_tid.startswith(p) for p in LENGTH_UNIT_PREFIXES):
        return True
    return False


def get_definition_spec(definition):
    """ดึง Spec/DataType ของ Definition รองรับ Revit 2022-2026+ (GetDataType) และ Revit 2021 (GetSpecTypeId)"""
    if not definition:
        return None
    if hasattr(definition, "GetDataType"):
        try:
            spec = definition.GetDataType()
            if spec is not None and (spec.TypeId if hasattr(spec, "TypeId") else spec):
                return spec
        except Exception:
            pass
    if hasattr(definition, "GetSpecTypeId"):
        try:
            spec = definition.GetSpecTypeId()
            if spec is not None and (spec.TypeId if hasattr(spec, "TypeId") else spec):
                return spec
        except Exception:
            pass
    return None


def is_length_parameter(param):
    """ตรวจสอบว่า Parameter เป็นชนิด Length/Distance ที่ Revit เก็บภายในเป็นฟุตหรือไม่"""
    defn = param.Definition
    spec = get_definition_spec(defn)
    if spec is not None:
        spec_tid = (getattr(spec, "TypeId", "") or "").lower()

        num_spec = getattr(DB.SpecTypeId, "Number", None) if hasattr(DB, "SpecTypeId") else None
        if (num_spec is not None and spec == num_spec) or "spec.number" in spec_tid:
            return False

        len_spec = getattr(DB.SpecTypeId, "Length", None) if hasattr(DB, "SpecTypeId") else None
        if (len_spec is not None and spec == len_spec) or spec_tid.startswith("autodesk.spec.aec:length"):
            return True

        dist_spec = getattr(DB.SpecTypeId, "Distance", None) if hasattr(DB, "SpecTypeId") else None
        if (dist_spec is not None and spec == dist_spec) or spec_tid.startswith("autodesk.spec.aec:distance"):
            return True

        is_measurable = False
        try:
            is_measurable = DB.UnitUtils.IsMeasurableSpec(spec)
        except Exception:
            is_measurable = False

        if is_measurable:
            try:
                return _is_length_unit(param.GetUnitTypeId())
            except Exception:
                pass

    # Fallback สำหรับ Revit เวอร์ชันเก่า (2020 และก่อนหน้า)
    if hasattr(defn, "ParameterType"):
        try:
            if defn.ParameterType == DB.ParameterType.Length:
                return True
            if defn.ParameterType == getattr(DB.ParameterType, "Number", None):
                return False
        except Exception:
            pass

    # Last-resort: ตรวจจาก GetUnitTypeId() โดยตรงกรณีหา Spec ไม่ได้
    if hasattr(param, "GetUnitTypeId"):
        try:
            if _is_length_unit(param.GetUnitTypeId()):
                return True
        except Exception:
            pass

    return False


def get_matching_parameters(el, param_name):
    """ดึงพารามิเตอร์ทั้งหมดของชิ้นงานที่มีชื่อตรงกับ param_name (รองรับชื่อซ้ำหลาย GUID)"""
    matched = []
    try:
        params = el.GetParameters(param_name)
        if params:
            matched.extend(list(params))
    except Exception:
        pass

    if not matched:
        try:
            for p in el.Parameters:
                if p.Definition and p.Definition.Name == param_name:
                    matched.append(p)
        except Exception:
            pass

    return matched


def set_coordinate_parameter(param, val_m):
    """เขียนค่าพิกัด (เมตร) ลง Parameter ตาม StorageType และหน่วยจริงของ Parameter"""
    if not param or param.IsReadOnly:
        return "readonly"

    if param.StorageType == DB.StorageType.Double:
        if is_length_parameter(param):
            return "ok_length" if param.Set(meters_to_feet(val_m)) else "failed"
        return "ok_number" if param.Set(float(val_m)) else "failed"

    if param.StorageType == DB.StorageType.String:
        return "ok_text" if param.Set("{:.3f}".format(val_m)) else "failed"

    return "unsupported"


def setup_parameter(doc, app, param_name, param_type, all_cat_names):
    """ตรวจสอบและผูก Shared Parameter โดยไม่สร้าง/เพิ่มตัวซ้ำโดยไม่จำเป็น"""
    existing_bindings = []

    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        if iterator.Key and iterator.Key.Name == param_name:
            existing_bindings.append((iterator.Key, iterator.Current))

    if existing_bindings:
        covered_cat_ids = set()
        for _, binding in existing_bindings:
            if binding and hasattr(binding, "Categories"):
                for cat in binding.Categories:
                    covered_cat_ids.add(get_id_value(cat.Id))

        missing_cats = []
        for c in all_cat_names:
            try:
                b_cat = getattr(DB.BuiltInCategory, c)
                cat = doc.Settings.Categories.get_Item(b_cat)
                if cat and cat.AllowsBoundParameters and get_id_value(cat.Id) not in covered_cat_ids:
                    missing_cats.append(cat)
            except Exception:
                pass

        if not missing_cats:
            return "exists"

        target_def, target_binding = None, None
        for d, b in existing_bindings:
            if isinstance(b, DB.InstanceBinding):
                target_def, target_binding = d, b
                break

        if target_def and target_binding:
            cat_set = app.Create.NewCategorySet()
            for cat in target_binding.Categories:
                cat_set.Insert(cat)
            for cat in missing_cats:
                cat_set.Insert(cat)

            t_rebind = DB.Transaction(doc, "Update {} Categories".format(param_name))
            t_rebind.Start()
            try:
                new_binding = app.Create.NewInstanceBinding(cat_set)
                doc.ParameterBindings.ReInsert(target_def, new_binding)
                t_rebind.Commit()
                return "updated"
            except Exception:
                t_rebind.RollBack()
                return "exists"
        return "exists"

    # หากไม่มี ให้สร้าง Shared Parameter ขึ้นมาใหม่
    original_sp = app.SharedParametersFilename
    sp_file = app.OpenSharedParameterFile()
    target_def = None

    try:
        if not sp_file:
            temp_dir = tempfile.gettempdir()
            temp_sp_path = os.path.join(temp_dir, "Auto_SharedParams_Revit.txt")
            if not os.path.exists(temp_sp_path):
                with codecs.open(temp_sp_path, "w", encoding="utf-8") as f:
                    f.write("")
            try:
                app.SharedParametersFilename = temp_sp_path
                sp_file = app.OpenSharedParameterFile()
            except Exception:
                pass

        if not sp_file:
            return "sp_error"

        for group in sp_file.Groups:
            for definition in group.Definitions:
                if definition.Name == param_name:
                    target_def = definition
                    break
            if target_def:
                break

        if not target_def:
            group_name = "Data"
            group = sp_file.Groups.get_Item(group_name)
            if not group:
                group = sp_file.Groups.Create(group_name)
            try:
                spec = DB.SpecTypeId.String.Text if param_type == "Text" else DB.SpecTypeId.Length
                opt = DB.ExternalDefinitionCreationOptions(param_name, spec)
                target_def = group.Definitions.Create(opt)
            except AttributeError:
                p_t = DB.ParameterType.Text if param_type == "Text" else DB.ParameterType.Length
                opt = DB.ExternalDefinitionCreationOptions(param_name, p_t)
                target_def = group.Definitions.Create(opt)
    finally:
        if original_sp and app.SharedParametersFilename != original_sp:
            try:
                app.SharedParametersFilename = original_sp
            except Exception:
                pass

    if not target_def:
        return "def_not_found"

    cat_set = app.Create.NewCategorySet()
    for c in all_cat_names:
        try:
            b_cat = getattr(DB.BuiltInCategory, c)
            cat = doc.Settings.Categories.get_Item(b_cat)
            if cat and cat.AllowsBoundParameters:
                cat_set.Insert(cat)
        except Exception:
            pass

    if cat_set.IsEmpty:
        return "no_categories"

    binding = app.Create.NewInstanceBinding(cat_set)
    t_param = DB.Transaction(doc, "Setup Parameter: {}".format(param_name))
    t_param.Start()
    try:
        try:
            doc.ParameterBindings.Insert(target_def, binding, DB.GroupTypeId.Data)
        except AttributeError:
            doc.ParameterBindings.Insert(target_def, binding, DB.BuiltInParameterGroup.PG_DATA)
        t_param.Commit()
        return "created"
    except Exception:
        t_param.RollBack()
        return "bind_error"


def get_element_xyz_ft(el):
    """ดึงตำแหน่งอ้างอิงของ Element ในหน่วยภายใน Revit (Feet)"""
    loc = el.Location
    if loc is None:
        bbox = el.get_BoundingBox(None)
        if bbox:
            return (
                (bbox.Min.X + bbox.Max.X) * 0.5,
                (bbox.Min.Y + bbox.Max.Y) * 0.5,
                (bbox.Min.Z + bbox.Max.Z) * 0.5,
            )
    elif isinstance(loc, DB.LocationPoint):
        return (loc.Point.X, loc.Point.Y, loc.Point.Z)
    elif isinstance(loc, DB.LocationCurve):
        mid = loc.Curve.Evaluate(0.5, True)
        return (mid.X, mid.Y, mid.Z)
    else:
        bbox = el.get_BoundingBox(None)
        if bbox:
            return (
                (bbox.Min.X + bbox.Max.X) * 0.5,
                (bbox.Min.Y + bbox.Max.Y) * 0.5,
                (bbox.Min.Z + bbox.Max.Z) * 0.5,
            )

    if hasattr(el, "GetTransform"):
        trf = el.GetTransform()
        if trf:
            return (trf.Origin.X, trf.Origin.Y, trf.Origin.Z)

    return (None, None, None)


# ================================================================
# 3. CONFIG & SETUP
# ================================================================

config = script.get_config()
export_path = getattr(config, "export_path", "")

if not export_path or not os.path.exists(export_path):
    selected_folder = forms.pick_folder(title="📁 Please select a folder for the Export Path")
    if selected_folder:
        config.export_path = selected_folder
        export_path = selected_folder
        script.save_config()

prev_selections = getattr(config, "selected_categories", [])

# ================================================================
# 4. MAIN SCRIPT
# ================================================================

doc = __revit__.ActiveUIDocument.Document
app = doc.Application
output = script.get_output()

# --- STEP 1: UI Selection ---
options_category = {
    '❄️ Mechanical Equipment': DB.BuiltInCategory.OST_MechanicalEquipment,
    '⚡ Electrical Equipment': DB.BuiltInCategory.OST_ElectricalEquipment,
    '🚽 Plumbing Fixtures': DB.BuiltInCategory.OST_PlumbingFixtures,
    '💡 Lighting Fixtures': DB.BuiltInCategory.OST_LightingFixtures,
    '🔌 Data Devices': DB.BuiltInCategory.OST_DataDevices,
    '🔔 Fire Alarm Devices': DB.BuiltInCategory.OST_FireAlarmDevices,
    '📡 Communication Devices': DB.BuiltInCategory.OST_CommunicationDevices,
    '💨 Air Terminals': DB.BuiltInCategory.OST_DuctTerminal,
    '🔧 Pipe Fittings': DB.BuiltInCategory.OST_PipeFitting,
    '⚙️ Pipe Accessories': DB.BuiltInCategory.OST_PipeAccessory,
    '🌬️ Duct Fittings': DB.BuiltInCategory.OST_DuctFitting,
    '🚪 Doors': DB.BuiltInCategory.OST_Doors,
    '🪟 Windows': DB.BuiltInCategory.OST_Windows,
    '🏛️ Columns': DB.BuiltInCategory.OST_Columns,
    '🏗️ Structural Columns': DB.BuiltInCategory.OST_StructuralColumns,
    '🧱 Structural Foundations': DB.BuiltInCategory.OST_StructuralFoundation,
    '🪑 Furniture': DB.BuiltInCategory.OST_Furniture,
    '🧩 Generic Models': DB.BuiltInCategory.OST_GenericModel,
    '📝 Detail Components': DB.BuiltInCategory.OST_DetailComponents,
    '🪧 Signage': DB.BuiltInCategory.OST_Signage,
}


class CategoryOption(forms.TemplateListItem):
    @property
    def name(self):
        return self.item


options = []
for k in sorted(options_category.keys()):
    opt = CategoryOption(k)
    if k in prev_selections:
        opt.state = True
    options.append(opt)

selected = forms.SelectFromList.show(
    options,
    multiselect=True,
    title="Select Categories to Update N/E Coordinates",
    button_name="🚀 Start Calculation"
)

if not selected:
    sys.exit()

selected_keys = [opt.name if hasattr(opt, 'name') else opt for opt in selected]
config.selected_categories = selected_keys
script.save_config()

elements = []
for key in selected_keys:
    if key in options_category:
        bic = options_category[key]
        col = DB.FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType().ToElements()
        elements.extend(list(col))

if not elements:
    forms.alert("❌ No elements found in the selected categories.")
    sys.exit()

# --- STEP 2: Check and Prepare Parameters ---
output.print_md("### **Checking and Preparing Parameters**")

cat_names_for_setup = [options_category[key].ToString() for key in selected_keys if key in options_category]

status_n = setup_parameter(doc, app, "N_Coordinate", "Text", cat_names_for_setup)
status_e = setup_parameter(doc, app, "E_Coordinate", "Text", cat_names_for_setup)

if status_n == "created":
    output.print_md("✅ **N_Coordinate** (Text) auto-created.")
elif status_n in ["exists", "updated"]:
    output.print_md("✅ **N_Coordinate** parameter is ready.")

if status_e == "created":
    output.print_md("✅ **E_Coordinate** (Text) auto-created.")
elif status_e in ["exists", "updated"]:
    output.print_md("✅ **E_Coordinate** parameter is ready.")

output.print_md("---")

# --- STEP 3: Get Base Point & Coordinate Converter ---
bp_data = get_base_point_summary(doc)
base_point_info = bp_data["info"]
convert_to_ne_meters, transform_mode_info = build_coordinate_converter(doc, bp_data)

# --- STEP 4: Processing Loop ---
stats = {
    "success": 0,
    "skipped_group": 0,
    "error": 0,
    "total": len(elements),
    "writes_length": 0,
    "writes_number": 0,
    "writes_text": 0,
    "group_partial_skipped": 0,
}
skipped_ids = []

t = DB.Transaction(doc, "Update Coordinates")
t.Start()

t.SetFailureHandlingOptions(
    t.GetFailureHandlingOptions().SetFailuresPreprocessor(WarningSwallower())
)

# เปิดอนุญาตให้เขียนค่าลงใน Group สำหรับทุก Definition ที่รองรับ (เช่น Text / Number)
iterator = doc.ParameterBindings.ForwardIterator()
while iterator.MoveNext():
    definition = iterator.Key
    if definition and definition.Name in ("N_Coordinate", "E_Coordinate") and isinstance(definition, DB.InternalDefinition):
        try:
            if not definition.VariesAcrossGroups:
                definition.SetAllowVaryBetweenGroups(doc, True)
        except Exception:
            pass

with forms.ProgressBar(title="Calculating... {value}/{max_value}", cancellable=True) as pb:
    count = 0
    for el in elements:
        if pb.cancelled:
            break
        count += 1
        pb.update_progress(count, stats["total"])

        is_in_group = (el.GroupId != DB.ElementId.InvalidElementId)

        try:
            x_ft, y_ft, z_ft = get_element_xyz_ft(el)
        except Exception:
            stats["error"] += 1
            continue

        if x_ft is None:
            stats["error"] += 1
            continue

        try:
            raw_north_m, raw_east_m = convert_to_ne_meters(x_ft, y_ft, z_ft or 0.0)
            north_m = normalize_meters(raw_north_m)
            east_m = normalize_meters(raw_east_m)

            params_set = False
            group_blocked = False

            # วนอัปเดตทุก Parameter ที่ชื่อ N_Coordinate / E_Coordinate (รองรับกรณีมีหลาย GUID ชื่อซ้ำ)
            for p_name, val_m in [("N_Coordinate", north_m), ("E_Coordinate", east_m)]:
                for param in get_matching_parameters(el, p_name):
                    if not param or param.IsReadOnly:
                        continue

                    if is_in_group and not getattr(param.Definition, "VariesAcrossGroups", False):
                        group_blocked = True
                        continue

                    try:
                        res = set_coordinate_parameter(param, val_m)
                        if res == "ok_length":
                            stats["writes_length"] += 1
                            params_set = True
                        elif res == "ok_number":
                            stats["writes_number"] += 1
                            params_set = True
                        elif res == "ok_text":
                            stats["writes_text"] += 1
                            params_set = True
                    except Exception:
                        pass

            if params_set:
                stats["success"] += 1
                if group_blocked:
                    stats["group_partial_skipped"] += 1
            elif is_in_group and group_blocked:
                stats["skipped_group"] += 1
                skipped_ids.append(str(get_id_value(el.Id)))
            else:
                stats["error"] += 1

        except Exception:
            stats["error"] += 1

t.Commit()

# ================================================================
# 5. REPORT UI & EXPORT
# ================================================================

output.print_md("# 📊 Coordinate Update Report")
output.print_md("---\n**Project Base Point Info:** `{}`".format(base_point_info))
output.print_md("**Transform Mode:** `{}`".format(transform_mode_info))
output.print_md("**Total Elements Checked:** {}".format(stats["total"]))
output.print_md(
    "**Parameter Writes Breakdown:** Length (ft→project units): `{}` | Number (m): `{}` | Text (m): `{}`".format(
        stats["writes_length"], stats["writes_number"], stats["writes_text"]
    )
)
if stats["group_partial_skipped"] > 0:
    output.print_md(
        "ℹ️ **Grouped Elements Partial Update:** `{}` elements in Model Groups updated varying params (Text/Number) while skipping non-varying Length params.".format(
            stats["group_partial_skipped"]
        )
    )

table_data = [
    ["✅ Success", str(stats["success"]), "Updated successfully"],
    ["⚠️ Skipped", str(stats["skipped_group"]), "Inside Model Group (Vary by Group Off)"],
    ["❌ Error", str(stats["error"]), "Issue"]
]

output.print_table(table_data=table_data, columns=["Status", "Count", "Desc"], formats=["", "", ""])

if skipped_ids:
    output.print_md("---\n### ⚠️ Skipped Elements")
    output.print_md("`IDs: {}`".format(", ".join(skipped_ids[:50]) + ("..." if len(skipped_ids) > 50 else "")))

output.print_md("---")

if export_path and os.path.exists(export_path):
    try:
        csv_file = os.path.join(export_path, "Coordinate_Update_Report.csv")
        with codecs.open(csv_file, 'w', encoding='utf-8-sig') as f:
            f.write('Project Base Point Info:,"{}"\n'.format(base_point_info))
            f.write('Transform Mode:,"{}"\n\n'.format(transform_mode_info))
            f.write("Status,Count,Desc\n")
            for row in table_data:
                f.write('{},{},"{}"\n'.format(row[0], row[1], row[2]))

        output.print_md("### 📁 Report Exported")
        output.print_md("Report saved to: `{}`".format(csv_file))
    except Exception as e:
        output.print_md("### ❌ Export Error")
        output.print_md("Failed to save report: {}".format(e))

if stats["success"] > 0:
    success_rate = (float(stats["success"]) / float(stats["total"])) * 100.0
    output.print_md("## 🎉 Success Rate: {:.1f}%".format(success_rate))

if stats["error"] == 0 and stats["skipped_group"] == 0:
    output.print_md("## 🎉 All Clear! 100% Success.")
