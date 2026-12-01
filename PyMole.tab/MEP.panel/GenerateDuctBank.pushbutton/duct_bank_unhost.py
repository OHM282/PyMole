# -*- coding: utf-8 -*-
"""
Unhost Spacer Blocks (v2.0 - 3D BoundingBox Verified)
pyRevit PushButton Script for Revit Electrical Equipment Automation
Author: Permpong Taweekun (P13)
Target: Autodesk Revit (IronPython 2.7 / Python 3 - Revit 2020 to 2026+)
"""

__title__ = "Unhost\nSpacer Blocks"
__author__ = "Permpong Taweekun (P13)"
__doc__ = """ปลด Host ของ Spacer Blocks จาก Duct/Element ไปเกาะกับ Level (ROAD LEVEL)
- ป้องกันการเขียนทับ Offset from Host / Elevation from Level (แก้บั๊กหวีเด้งขึ้น ROAD LEVEL)
- จัดตำแหน่ง 3D ด้วย Transform + BoundingBox จริงทั้ง X, Y, Z และตรวจยืนยันหลัง Regenerate ทุกชิ้น
- หากชิ้นใดคลาดเคลื่อน >= 1.0 mm ระบบจะลบทิ้งตัวใหม่และเก็บตัวเดิมไว้ ไม่ทำลายตำแหน่งในโมเดล
"""

import math
import traceback
import clr

clr.AddReference("System")
import System
from System.Collections.Generic import List

from pyrevit import revit, DB, forms, script

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

FEET_TO_MM = 304.8
MM_TO_FEET = 1.0 / 304.8

IGNORED_BIPS = set([
    DB.BuiltInParameter.ALL_MODEL_FAMILY_NAME,
    DB.BuiltInParameter.ALL_MODEL_TYPE_NAME,
    DB.BuiltInParameter.ELEM_FAMILY_PARAM,
    DB.BuiltInParameter.ELEM_TYPE_PARAM,
    DB.BuiltInParameter.ELEM_FAMILY_AND_TYPE_PARAM,
    DB.BuiltInParameter.ELEM_PARTITION_PARAM,
    DB.BuiltInParameter.INSTANCE_FREE_HOST_OFFSET_PARAM,
    DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM,
    DB.BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM,
    DB.BuiltInParameter.FAMILY_LEVEL_PARAM,
    DB.BuiltInParameter.LEVEL_PARAM,
    DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM,
    DB.BuiltInParameter.SKETCH_PLANE_PARAM,
    DB.BuiltInParameter.HOST_ID_PARAM,
    DB.BuiltInParameter.HOST_VOLUME_COMPUTED,
    DB.BuiltInParameter.HOST_AREA_COMPUTED,
])

IGNORED_PARAM_NAMES = set([
    "offset from host",
    "elevation from level",
    "offset",
    "elevation",
    "level",
    "schedule level",
    "host",
    "work plane",
    "workset",
    "moves with nearby elements",
    "moves with grids",
    "family",
    "type",
    "family and type",
])

ELEVATION_BIPS = (
    DB.BuiltInParameter.INSTANCE_FREE_HOST_OFFSET_PARAM,
    DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM,
)


def get_id_val(elem_or_id):
    if elem_or_id is None:
        return -1
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return int(elem_or_id.Value)
    if hasattr(elem_or_id, "IntegerValue"):
        return int(elem_or_id.IntegerValue)
    return int(elem_or_id)


def make_element_id(val):
    try:
        return DB.ElementId(System.Int64(val))
    except Exception:
        return DB.ElementId(int(val))


def get_reference_level(doc):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    if not levels:
        return None
    for lvl in levels:
        if lvl.Name and lvl.Name.strip().upper() == "ROAD LEVEL":
            return lvl
    return min(levels, key=lambda lvl: abs(lvl.Elevation))


def collect_target_spacer_blocks(doc, scope_code):
    if scope_code == "SELECTED":
        raw_elems = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    elif scope_code == "ACTIVE_VIEW" and doc.ActiveView:
        raw_elems = list(
            DB.FilteredElementCollector(doc, doc.ActiveView.Id)
            .OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment)
            .WhereElementIsNotElementType()
            .ToElements()
        )
    else:
        raw_elems = list(
            DB.FilteredElementCollector(doc)
            .OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment)
            .WhereElementIsNotElementType()
            .ToElements()
        )

    targets = []
    skipped_line_based = 0
    skipped_nested = 0
    already_on_level_or_unhosted = 0

    for elem in raw_elems:
        if not isinstance(elem, DB.FamilyInstance):
            continue

        sym = elem.Symbol
        fam = sym.Family if sym else None
        fam_name = fam.Name if fam else ""

        if "spacer" not in fam_name.lower():
            continue

        # Exclusion 1: Line-based
        if "line base" in fam_name.lower() or isinstance(elem.Location, DB.LocationCurve):
            skipped_line_based += 1
            continue

        # Exclusion 2: Nested / Shared children
        if elem.SuperComponent is not None:
            skipped_nested += 1
            continue

        # Exclusion 3: Already unhosted OR already hosted on a Level (e.g., ROAD LEVEL)
        host = elem.Host
        if host is None or isinstance(host, DB.Level):
            already_on_level_or_unhosted += 1
            continue

        targets.append(elem)

    stats = {
        "targets_count": len(targets),
        "skipped_line_based": skipped_line_based,
        "skipped_nested": skipped_nested,
        "already_ok": already_on_level_or_unhosted,
    }
    return targets, stats


def is_ignored_param(p):
    defn = p.Definition
    if not defn:
        return True

    # 1. Check BuiltInParameter properly via InternalDefinition.BuiltInParameter
    try:
        if isinstance(defn, DB.InternalDefinition):
            if defn.BuiltInParameter in IGNORED_BIPS:
                return True
    except Exception:
        pass

    # 2. Explicit name blacklist (safety net across Revit versions/localized cases)
    try:
        pname_low = (defn.Name or "").strip().lower()
        if pname_low in IGNORED_PARAM_NAMES:
            return True
    except Exception:
        pass

    return False


def snapshot_instance_parameters(elem):
    param_data = []
    workset_id = None

    workset_param = elem.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
    if workset_param and not workset_param.IsReadOnly:
        workset_id = workset_param.AsInteger()

    for p in elem.Parameters:
        if p.IsReadOnly or not p.HasValue:
            continue
        if is_ignored_param(p):
            continue

        defn = p.Definition
        st = p.StorageType
        val = None
        if st == DB.StorageType.String:
            val = p.AsString()
        elif st == DB.StorageType.Integer:
            val = p.AsInteger()
        elif st == DB.StorageType.Double:
            val = p.AsDouble()
        elif st == DB.StorageType.ElementId:
            eid = p.AsElementId()
            val = get_id_val(eid) if (eid and eid != DB.ElementId.InvalidElementId) else None

        if val is not None:
            param_data.append({
                "name": defn.Name,
                "storage_type": st,
                "value": val,
            })

    return param_data, workset_id


def restore_instance_parameters(new_elem, param_data, workset_id):
    if workset_id is not None:
        try:
            ws_p = new_elem.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            if ws_p and not ws_p.IsReadOnly:
                ws_p.Set(int(workset_id))
        except Exception:
            pass

    restored_count = 0
    for item in param_data:
        p_name = item["name"]
        st = item["storage_type"]
        val = item["value"]

        p = new_elem.LookupParameter(p_name)
        if not p or p.IsReadOnly or is_ignored_param(p):
            continue

        try:
            if st == DB.StorageType.String:
                p.Set(val if val is not None else "")
                restored_count += 1
            elif st == DB.StorageType.Integer:
                p.Set(int(val))
                restored_count += 1
            elif st == DB.StorageType.Double:
                p.Set(float(val))
                restored_count += 1
            elif st == DB.StorageType.ElementId:
                if val is not None and val != -1:
                    p.Set(make_element_id(val))
                    restored_count += 1
        except Exception:
            pass

    return restored_count


def align_instance_z_to_target_min_z(doc, inst, target_min_z):
    """ปรับระดับ Z ของ new_elem ให้ bbox.Min.Z ตรงกับ target_min_z พร้อมตรวจยืนยันหลัง Regenerate"""
    tol_ft = 0.5 * MM_TO_FEET
    bb = inst.get_BoundingBox(None)
    if not bb:
        return False

    dz = target_min_z - bb.Min.Z
    if abs(dz) <= tol_ft:
        return True

    for bip in ELEVATION_BIPS:
        p = inst.get_Parameter(bip)
        if not p or p.IsReadOnly or p.StorageType != DB.StorageType.Double:
            continue
        orig_val = p.AsDouble()
        try:
            p.Set(orig_val + dz)
            doc.Regenerate()
            bb2 = inst.get_BoundingBox(None)
            if bb2:
                rem = target_min_z - bb2.Min.Z
                if abs(rem) <= tol_ft:
                    return True
                if abs(rem) < abs(dz) * 0.5:
                    p.Set(p.AsDouble() + rem)
                    doc.Regenerate()
                    bb3 = inst.get_BoundingBox(None)
                    if bb3 and abs(target_min_z - bb3.Min.Z) <= tol_ft:
                        return True
            p.Set(orig_val)
            doc.Regenerate()
        except Exception:
            try:
                p.Set(orig_val)
                doc.Regenerate()
            except Exception:
                pass

    bb_fb = inst.get_BoundingBox(None)
    if bb_fb:
        rem_fb = target_min_z - bb_fb.Min.Z
        if abs(rem_fb) > tol_ft:
            try:
                DB.ElementTransformUtils.MoveElement(doc, inst.Id, DB.XYZ(0.0, 0.0, rem_fb))
                doc.Regenerate()
            except Exception:
                pass
        bb_end = inst.get_BoundingBox(None)
        if bb_end and abs(target_min_z - bb_end.Min.Z) <= (1.0 * MM_TO_FEET):
            return True
    return False


def run_unhost(doc, scope_code="ACTIVE_VIEW", dry_run=True):
    targets, stats = collect_target_spacer_blocks(doc, scope_code)
    ref_level = get_reference_level(doc)

    if not ref_level:
        forms.alert(u"ไม่พบ Level ในโปรเจกต์", title=u"Error", exitscript=True)

    if not targets:
        forms.alert(
            u"ไม่พบ Spacer Blocks ที่ติด Host (Duct/Element) ในขอบเขตที่เลือก\n\n"
            u"• ข้าม Line-Based: {} ชิ้น\n"
            u"• ข้าม Nested (อยู่ใน Line-Based): {} ชิ้น\n"
            u"• วางอิสระ / อยู่บน Level แล้ว: {} ชิ้น".format(
                stats["skipped_line_based"],
                stats["skipped_nested"],
                stats["already_ok"]
            ),
            title=u"Unhost Spacer Blocks"
        )
        return

    output.print_md(u"# Auto Unhost Spacer Blocks (v2.0 - 3D Verified)")
    output.print_md(u"**Mode:** `{}` | **Scope:** `{}`".format(
        "DRY RUN (Simulation)" if dry_run else "LIVE COMMIT", scope_code
    ))
    output.print_md(u"**Target Reference Level:** `{}` (Elevation: `{:.2f} mm`)".format(
        ref_level.Name, ref_level.Elevation * FEET_TO_MM
    ))
    output.print_md(u"**Target Elements Found:** `{}`".format(len(targets)))
    output.print_md(u"*(Skipped Line-Based: {}, Skipped Nested: {}, Already Unhosted/On Level: {})*".format(
        stats["skipped_line_based"], stats["skipped_nested"], stats["already_ok"]
    ))

    t = DB.Transaction(doc, "Auto Unhost Spacer Blocks (3D Verified)")
    t.Start()

    success_count = 0
    skipped_tilted = 0
    skipped_drift = 0
    max_bb_dev_mm = 0.0
    table_data = []
    skipped_rows = []
    verified_orig_ids = []
    verified_new_ids = []

    try:
        with forms.ProgressBar(title="Unhosting Spacer Blocks ({value} of {max_value})", cancellable=True) as pb:
            for idx, orig_elem in enumerate(targets):
                if pb.cancelled:
                    t.RollBack()
                    output.print_md(u"### Operation Cancelled by User.")
                    return

                orig_eid = orig_elem.Id
                orig_id = get_id_val(orig_eid)
                sym = orig_elem.Symbol
                type_param = sym.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME) if sym else None
                type_name = type_param.AsString() if type_param and type_param.AsString() else (sym.Name if sym else "Unknown")

                loc_point = orig_elem.Location
                if not isinstance(loc_point, DB.LocationPoint):
                    pb.update_progress(idx + 1, len(targets))
                    continue

                orig_pt = loc_point.Point
                orig_tr = orig_elem.GetTransform()
                orig_bb = orig_elem.get_BoundingBox(None)
                if not orig_bb:
                    skipped_drift += 1
                    skipped_rows.append([output.linkify(orig_eid), type_name, "No BoundingBox"])
                    pb.update_progress(idx + 1, len(targets))
                    continue

                # Guard 1: ข้ามชิ้นที่ Host อยู่บนผิวเอียง/แนวตั้ง/กลับหัว (BasisZ ไม่ชี้ขึ้นตรง)
                if orig_tr.BasisZ.Z < 0.99:
                    skipped_tilted += 1
                    skipped_rows.append([
                        output.linkify(orig_eid), type_name,
                        "Tilted/Vertical Host Face (BasisZ.Z={:.3f}) - Kept Original".format(orig_tr.BasisZ.Z)
                    ])
                    pb.update_progress(idx + 1, len(targets))
                    continue

                orig_host = orig_elem.Host
                host_info = "None"
                if orig_host:
                    host_cat = orig_host.Category.Name if orig_host.Category else type(orig_host).__name__
                    host_info = u"{}: {}".format(host_cat, output.linkify(orig_host.Id))

                orig_hand_flip = bool(orig_elem.HandFlipped)
                orig_face_flip = bool(orig_elem.FacingFlipped)
                orig_bb_ctr = (orig_bb.Min + orig_bb.Max) * 0.5
                orig_yaw = math.atan2(orig_tr.BasisX.Y, orig_tr.BasisX.X)

                param_data, workset_id = snapshot_instance_parameters(orig_elem)

                if not sym.IsActive:
                    sym.Activate()
                    doc.Regenerate()

                # 1. สร้างตัวใหม่บน ref_level ที่ Z = ref_level.Elevation (clean)
                new_elem = doc.Create.NewFamilyInstance(
                    DB.XYZ(orig_pt.X, orig_pt.Y, ref_level.Elevation),
                    sym,
                    ref_level,
                    DB.Structure.StructuralType.NonStructural
                )
                doc.Regenerate()

                # 2. คืนค่า Parameters ที่ปลอดภัย (ไม่ยุ่ง Offset/Elevation/Level) แล้ว Regenerate ก่อนจัดพิกัด!
                restored_params = restore_instance_parameters(new_elem, param_data, workset_id)
                doc.Regenerate()

                # 3. ซิงก์สถานะ Flip
                try:
                    if new_elem.CanFlipHand and bool(new_elem.HandFlipped) != orig_hand_flip:
                        new_elem.flipHand()
                    if new_elem.CanFlipFacing and bool(new_elem.FacingFlipped) != orig_face_flip:
                        new_elem.flipFacing()
                    doc.Regenerate()
                except Exception:
                    pass

                # 4. หมุนให้ BasisX ตรงกับของเดิมเป๊ะ รอบ Location.Point ของตัวใหม่
                new_tr = new_elem.GetTransform()
                new_yaw = math.atan2(new_tr.BasisX.Y, new_tr.BasisX.X)
                delta_rot = (orig_yaw - new_yaw + math.pi) % (2.0 * math.pi) - math.pi
                if abs(delta_rot) > 1e-5:
                    rot_pt = new_elem.Location.Point if isinstance(new_elem.Location, DB.LocationPoint) else orig_pt
                    axis = DB.Line.CreateBound(rot_pt, rot_pt + DB.XYZ.BasisZ)
                    DB.ElementTransformUtils.RotateElement(doc, new_elem.Id, axis, delta_rot)
                    doc.Regenerate()

                # 5. จัดศูนย์กลาง XY ของ 3D BoundingBox ให้ทับตัวเดิมเป๊ะ
                new_bb = new_elem.get_BoundingBox(None)
                if new_bb:
                    new_ctr = (new_bb.Min + new_bb.Max) * 0.5
                    dx = orig_bb_ctr.X - new_ctr.X
                    dy = orig_bb_ctr.Y - new_ctr.Y
                    if math.hypot(dx, dy) > (0.2 * MM_TO_FEET):
                        DB.ElementTransformUtils.MoveElement(doc, new_elem.Id, DB.XYZ(dx, dy, 0.0))
                        doc.Regenerate()

                # 6. จัดระดับ Z (Min.Z) ให้ทับตัวเดิมเป๊ะ พร้อมตรวจหลัง Regenerate
                align_instance_z_to_target_min_z(doc, new_elem, orig_bb.Min.Z)
                doc.Regenerate()

                # 7. STRICT 3D BOUNDING-BOX GATE (ตรวจหลัง Regenerate รอบสุดท้าย!)
                final_bb = new_elem.get_BoundingBox(None)
                if not final_bb:
                    doc.Delete(new_elem.Id)
                    skipped_drift += 1
                    skipped_rows.append([output.linkify(orig_eid), type_name, "New BoundingBox missing - Kept Original"])
                    pb.update_progress(idx + 1, len(targets))
                    continue

                min_dev_mm = orig_bb.Min.DistanceTo(final_bb.Min) * FEET_TO_MM
                max_dev_mm = orig_bb.Max.DistanceTo(final_bb.Max) * FEET_TO_MM
                bb_dev_mm = max(min_dev_mm, max_dev_mm)

                if bb_dev_mm >= 1.0:
                    # ปลอดภัย 100%: ลบตัวใหม่ทิ้ง เก็บตัวเดิมไว้! ไม่ยอมให้หวีเด้งออกนอกดักเด็ดขาด
                    doc.Delete(new_elem.Id)
                    skipped_drift += 1
                    skipped_rows.append([
                        output.linkify(orig_eid), type_name,
                        "3D BBox Drift {:.2f} mm (>= 1.0 mm) - Reverted & Kept Original".format(bb_dev_mm)
                    ])
                    pb.update_progress(idx + 1, len(targets))
                    continue

                if bb_dev_mm > max_bb_dev_mm:
                    max_bb_dev_mm = bb_dev_mm

                new_eid = new_elem.Id
                if dry_run:
                    orig_cell = output.linkify(orig_eid)
                    new_cell = "(Simulation)"
                    verified_orig_ids.append(orig_eid)
                else:
                    orig_cell = str(orig_id)
                    new_cell = output.linkify(new_eid)
                    verified_new_ids.append(new_eid)
                    doc.Delete(orig_eid)

                table_data.append([
                    orig_cell,
                    new_cell,
                    type_name,
                    host_info,
                    "{:.1f}, {:.1f}, {:.1f}".format(
                        orig_bb_ctr.X * FEET_TO_MM,
                        orig_bb_ctr.Y * FEET_TO_MM,
                        orig_bb.Min.Z * FEET_TO_MM
                    ),
                    "{:.3f} mm".format(bb_dev_mm),
                    str(restored_params),
                ])
                success_count += 1
                pb.update_progress(idx + 1, len(targets))

        if dry_run:
            t.RollBack()
            output.print_md(u"### [SUCCESS] Dry Run Completed: {} / {} verified (Skipped Tilted: {}, Skipped Drift: {}).".format(
                success_count, len(targets), skipped_tilted, skipped_drift
            ))
            output.print_md(u"> Model was rolled back. No changes were committed to Revit.")
        else:
            t.Commit()
            output.print_md(u"### [SUCCESS] Live Execution Completed: {} / {} unhosted & committed (Skipped Tilted: {}, Skipped Drift: {}).".format(
                success_count, len(targets), skipped_tilted, skipped_drift
            ))
            output.print_md(u"> Recorded in 1 Transaction `Auto Unhost Spacer Blocks (3D Verified)` (กด Ctrl+Z ย้อนกลับได้ทันที).")

        output.print_md(u"**Max 3D BoundingBox Corner Deviation:** `{:.3f} mm` *(Strict Gate: < 1.000 mm)*".format(max_bb_dev_mm))

        # Auto-select & provide 1-click Select All / Zoom links so user can inspect immediately in Revit
        active_ids = verified_orig_ids if dry_run else verified_new_ids
        if active_ids:
            try:
                id_col = List[DB.ElementId]()
                for eid in active_ids:
                    id_col.Add(eid)
                uidoc.Selection.SetElementIds(id_col)
            except Exception:
                pass

            batch_size = 80
            link_buttons = []
            for start_i in range(0, len(active_ids), batch_size):
                chunk = active_ids[start_i:start_i + batch_size]
                if len(active_ids) <= batch_size:
                    lbl = u"เลือกทั้งหมด {} ชิ้นใน Revit".format(len(chunk))
                else:
                    lbl = u"เลือกชุด {}-{}".format(start_i + 1, start_i + len(chunk))
                link_buttons.append(output.linkify(chunk, title=lbl))

            output.print_md(
                u"**🔍 ดูในโมเดล Revit ทันที:** {} *(คลิกตัวเลข ID เพื่อเลือก / คลิกไอคอนแว่นขยายเพื่อซูม หรือกด **BX** ใน Revit เพื่อเปิด 3D Selection Box)*".format(
                    u" | ".join(link_buttons)
                )
            )

        if table_data:
            output.print_table(
                table_data=table_data[:200],
                columns=["Original ID", "New ID", "Type Name", "Former Host", "3D Pos (X, Y, BotZ) mm", "Max 3D BBox Dev", "Params Restored"]
            )
            if len(table_data) > 200:
                output.print_md(u"*(แสดงตัวอย่าง 200 รายการแรกจากทั้งหมด {} รายการ)*".format(len(table_data)))

        if skipped_rows:
            output.print_md(u"### ⚠️ Skipped Elements (Kept Original Untouched)")
            output.print_table(
                table_data=skipped_rows[:100],
                columns=["Original ID", "Type Name", "Reason"]
            )

    except Exception as exc:
        if t.HasStarted():
            t.RollBack()
        output.print_md(u"### [ERROR] Operation Failed and was Rolled Back!")
        output.print_md(u"```\n{}\n```".format(traceback.format_exc()))
        forms.alert(str(exc), title=u"Error During Unhost")


def run_unhost_workflow():
    pre_sel = list(uidoc.Selection.GetElementIds())
    scope_opts = []
    if pre_sel:
        scope_opts.append(u"🎯 เฉพาะชิ้นงานที่เลือกไว้ ({} ชิ้น)".format(len(pre_sel)))
    scope_opts.append(u"👁️ Active View ปัจจุบัน (แนะนำ)")
    scope_opts.append(u"🌐 ทั้งโครงการ (Entire Project)")

    picked_scope = forms.CommandSwitchWindow.show(
        scope_opts,
        message=u"เลือกขอบเขตสำหรับการ Unhost Spacer Blocks:"
    )
    if picked_scope:
        if picked_scope.startswith(u"🎯"):
            s_code = "SELECTED"
        elif picked_scope.startswith(u"👁️"):
            s_code = "ACTIVE_VIEW"
        else:
            s_code = "ENTIRE_PROJECT"

        mode_choice = forms.CommandSwitchWindow.show(
            [u"🧪 Dry Run (จำลองและตรวจ 3D BBox ก่อน - ไม่แก้โมเดล)", u"🚀 Live Execution (รันจริงและ Commit)"],
            message=u"เลือกโหมดการทำงานสำหรับ Unhost Spacer Blocks:"
        )
        if mode_choice:
            is_dry = u"Dry Run" in mode_choice
            run_unhost(doc, scope_code=s_code, dry_run=is_dry)


if __name__ == "__main__":
    run_unhost_workflow()
