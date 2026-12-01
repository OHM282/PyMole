# -*- coding: utf-8 -*-
"""
Re-check All Duct Banks - Engine v3.0
pyRevit PushButton Script for Underground Infrastructure Automation
Author: Permpong Taweekun (P13)
Target: Autodesk Revit (IronPython 2.7 / Python 3 - Revit 2020 to 2026+)
"""

__title__ = "Re-check All\nDuct Banks"
__author__ = "Permpong Taweekun (P13)"
__doc__ = """ตรวจสอบและอัปเดต Duct Banks อัตโนมัติด้วย Engine v3
- เลือกขอบเขตได้: Active View / ชิ้นงานที่เลือก / ทั้งโครงการ
- เลือกกรองระบบได้: เฉพาะ LV & ELV / ทุกระบบ (7+ ระบบ) / หรือระบุระบบเฉพาะ
- ล้างท่อและหวีเดิมครบทุกหมวด (รวม Electrical Equipment) + คงคอนฟิกเดิมจาก Tag
- วางท่ออ้างอิง Vbot และวางหวีชิดก้น Duct (Bottom-Flush) บน ROAD LEVEL พร้อมสืบทอด CNT Parameters
"""

import os
import sys
import traceback

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = SCRIPT_DIR
if ENGINE_DIR not in sys.path:
    sys.path.insert(0, ENGINE_DIR)

from pyrevit import revit, DB, forms, script

import duct_bank_engine as eng
try:
    reload(eng)
except NameError:
    import importlib
    importlib.reload(eng)

doc = revit.doc
uidoc = revit.uidoc


def collect_ducts_by_scope(scope_choice):
    if scope_choice == "SELECTED":
        ducts = []
        for eid in uidoc.Selection.GetElementIds():
            el = doc.GetElement(eid)
            if eng.is_duct(el):
                ducts.append(el)
        return ducts

    if scope_choice == "ACTIVE_VIEW" and doc.ActiveView:
        all_ducts = (
            DB.FilteredElementCollector(doc, doc.ActiveView.Id)
            .OfCategory(DB.BuiltInCategory.OST_DuctCurves)
            .WhereElementIsNotElementType()
            .ToElements()
        )
    else:
        all_ducts = (
            DB.FilteredElementCollector(doc)
            .OfCategory(DB.BuiltInCategory.OST_DuctCurves)
            .WhereElementIsNotElementType()
            .ToElements()
        )
    return [d for d in all_ducts if eng.is_duct(d)]


def main():
    try:
        try:
            cfg_cache = eng.load_config_database(ENGINE_DIR)
        except Exception as ex:
            forms.alert(eng.unicode_safe(ex), title=u"Configuration Error", exitscript=True)
            return

        # 1. เลือกขอบเขตการสแกน (Active View / Selected / Entire Project)
        pre_sel_ducts = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds() if eng.is_duct(doc.GetElement(eid))]
        scope_opts = []
        if pre_sel_ducts:
            scope_opts.append(u"🎯 เฉพาะ Duct ที่เลือกไว้ ({} ชิ้น)".format(len(pre_sel_ducts)))
        scope_opts.append(u"👁️ Active View ปัจจุบัน (แนะนำ - เร็วและปลอดภัย)")
        scope_opts.append(u"🌐 ทั้งโครงการ (Entire Project)")

        picked_scope = forms.CommandSwitchWindow.show(
            scope_opts,
            message=u"เลือกขอบเขตสำหรับการ Re-check Duct Banks:"
        )
        if not picked_scope:
            return

        if picked_scope.startswith(u"🎯"):
            scope_code = "SELECTED"
        elif picked_scope.startswith(u"👁️"):
            scope_code = "ACTIVE_VIEW"
        else:
            scope_code = "ENTIRE_PROJECT"

        rectangular_ducts = collect_ducts_by_scope(scope_code)
        if not rectangular_ducts:
            forms.alert(u"ไม่พบ Rectangular Duct ในขอบเขตที่เลือก", title=u"ไม่พบข้อมูล")
            return

        # 2. เลือกระบบที่ต้องการประมวลผล
        sys_opts = [
            u"⚡ เฉพาะระบบ LV และ ELV",
            u"🌐 ทุกระบบทั้งหมด ({})".format(u", ".join(eng.get_sorted_system_codes(cfg_cache["systems"]))),
        ]
        for sc in eng.get_sorted_system_codes(cfg_cache["systems"]):
            sys_opts.append(u"🔹 เฉพาะระบบ {}".format(sc))

        picked_sys = forms.CommandSwitchWindow.show(
            sys_opts,
            message=u"พบ Duct {} ท่อ — เลือกระบบที่ต้องการ Re-check:".format(len(rectangular_ducts))
        )
        if not picked_sys:
            return

        allowed_systems = None
        if picked_sys.startswith(u"⚡"):
            allowed_systems = set(["LV", "ELV"])
        elif picked_sys.startswith(u"🔹"):
            allowed_systems = set([picked_sys.replace(u"🔹 เฉพาะระบบ ", u"").strip()])

        # 3. Pre-cache ข้อมูลโปรเจกต์ครั้งเดียว
        runtime_cache = eng.build_runtime_cache(doc, cfg_cache, include_child_map=True)
        child_map = runtime_cache["child_map"]
        saved_cfg_map = runtime_cache["saved_cfg_map"]
        worksets = runtime_cache["worksets"]
        systems_dict = cfg_cache["systems"]

        ducts_to_process = []
        for duct in rectangular_ducts:
            sc = eng.detect_duct_system(doc, duct, worksets, systems_dict)
            if allowed_systems is not None and sc not in allowed_systems:
                continue

            guid = duct.UniqueId
            has_children = guid in child_map
            saved_name = saved_cfg_map.get(guid)
            matched_cfg = eng.auto_match_duct_config(
                doc, duct, cfg_cache, system_code=sc, saved_cfg_name=saved_name
            )
            if has_children or matched_cfg:
                ducts_to_process.append((duct, matched_cfg, child_map.get(guid, []), sc))

        if not ducts_to_process:
            forms.alert(
                u"ไม่พบ Duct Bank ที่ตรงตามเงื่อนไขและระบบที่เลือก (สแกนทั้งหมด {} ท่อ)".format(len(rectangular_ducts)),
                title=u"พร้อมใช้งาน"
            )
            return

        confirm_msg = (
            u"พบ Rectangular Duct ที่เข้าเงื่อนไขทั้งหมด {} ชิ้น\n"
            u"(มีชิ้นงานเดิมผูกอยู่ {} ชิ้น)\n\n"
            u"ต้องการเริ่มอัปเดตด้วย Engine v3 หรือไม่?\n"
            u"• ล้างชิ้นงานเดิมครบทุกหมวด (รวม Electrical Equipment Spacer Block)\n"
            u"• วางท่ออ้างอิง Vbot + หวีฐานชิดก้น Duct (Bottom-Flush) บน ROAD LEVEL\n"
            u"• ปรับ Workset / Conduit Type / CNT Parameters อัตโนมัติตามแต่ละระบบ"
        ).format(
            len(ducts_to_process),
            sum(len(c) for _, _, c, _ in ducts_to_process)
        )
        if not forms.alert(confirm_msg, title=u"ยืนยันการ Re-check All Duct Banks (v3)", ok=False, yes=True, no=True):
            return

        output = script.get_output()
        output.print_md(u"# 🔄 **Re-check All Duct Banks Audit & Sync Report (Engine v3)**")
        output.print_md(u"---")
        output.print_md(u"กำลังประมวลผล Duct Bank ทั้งหมด **{}** ชิ้น...\n".format(len(ducts_to_process)))

        tg = DB.TransactionGroup(doc, "Re-check All Duct Banks (v3)")
        tg.Start()

        upd = None
        try:
            import duct_bank_updater as upd
            upd.suspend_updater()
        except Exception:
            upd = None

        success_count = 0
        error_count = 0
        total_conduits_all = 0
        total_fittings_all = 0
        total_spacers_all = 0
        total_purged_all = 0
        duct_results = []
        cancelled = False

        try:
            with forms.ProgressBar(title=u"Re-check Duct Banks ({value} / {max_value})", cancellable=True) as pb:
                for idx, (duct, matched_cfg, old_child_ids, sc) in enumerate(ducts_to_process, start=1):
                    if pb.cancelled:
                        cancelled = True
                        break

                    duct_id = eng.get_id_val(duct)
                    duct_link = output.linkify(duct.Id)
                    duct_type_name = eng.get_duct_type_name(doc, duct)

                    if not matched_cfg:
                        output.print_md(u"⚠️ **รายการที่ {} [{}]** : Type `'{}'` ไม่ตรงกับ Profile ใดๆ (ล้างชิ้นงานเดิมออกแล้ว)".format(
                            idx, duct_link, duct_type_name
                        ))
                        if old_child_ids:
                            with DB.Transaction(doc, "Purge Orphan Children - ID {}".format(duct_id)) as t_p:
                                t_p.Start()
                                purged = eng.purge_children_by_ids(doc, old_child_ids)
                                t_p.Commit()
                                total_purged_all += purged
                        pb.update_progress(idx, len(ducts_to_process))
                        continue

                    with DB.Transaction(doc, "Recheck Duct Bank - ID {}".format(duct_id)) as t:
                        t.Start()
                        try:
                            res = eng.generate_duct_bank_for_duct(
                                doc, duct, matched_cfg, cfg_cache, runtime_cache,
                                existing_child_ids=old_child_ids
                            )
                            if res["errors"]:
                                t.RollBack()
                                error_count += 1
                                output.print_md(u"❌ **รายการที่ {} [{}]** : เกิดข้อผิดพลาด: {}".format(
                                    idx, duct_link, u"; ".join(res["errors"])
                                ))
                            else:
                                t.Commit()
                                success_count += 1
                                total_conduits_all += res["conduits"]
                                total_spacers_all += res["spacers"]
                                total_purged_all += res["purged"]
                                duct_results.append((duct, res))

                                ws_label = u" [{}]".format(res["workset_name"]) if res["workset_name"] else u""
                                warn_label = u" ⚠️({})".format(u"; ".join(list(set(res["warnings"]))[:2])) if res["warnings"] else u""
                                output.print_md(u"✓ **#{} [{}]** | `{}` (`{}`){} ➜ Conduits: **{}**, Spacers: **{}** (Purged: {}){}".format(
                                    idx, duct_link, duct_type_name, matched_cfg.get("code", u"-"),
                                    ws_label, res["conduits"], res["spacers"], res["purged"], warn_label
                                ))
                        except Exception as ex_d:
                            t.RollBack()
                            error_count += 1
                            output.print_md(u"❌ **รายการที่ {} [{}]** : Exception: {}".format(idx, duct_link, eng.unicode_safe(ex_d)))

                    pb.update_progress(idx, len(ducts_to_process))

            if cancelled:
                tg.RollBack()
                output.print_md(u"### ⚠️ ยกเลิกการทำงานโดยผู้ใช้ (Rollback เรียบร้อย)")
                return

            # เชื่อมต่อข้อต่อโค้ง / ข้อต่อตรง Conduits ข้ามจุดหักงอและจุดเปลี่ยนสโลปอัตโนมัติ (ตาม Settings)
            if duct_results and cfg_cache["spacer_settings"].get("auto_connect_bends", True):
                with DB.Transaction(doc, "Connect Conduit Bends") as t_fit:
                    t_fit.Start()
                    try:
                        fit_res = eng.connect_conduits_at_duct_bends(doc, duct_results, cfg_cache, runtime_cache)
                        t_fit.Commit()
                        total_fittings_all = fit_res.get("created", 0)
                        if fit_res.get("warnings"):
                            for w in fit_res["warnings"]:
                                output.print_md(u"⚠️ {}".format(w))
                    except Exception as ex_fit:
                        t_fit.RollBack()
                        output.print_md(u"⚠️ เชื่อมต่อข้อต่อโค้งบางจุดไม่สำเร็จ: {}".format(eng.unicode_safe(ex_fit)))

            tg.Assimilate()
            if upd is not None:
                try:
                    if upd.is_autofollow_enabled(doc):
                        upd.rebuild_doc_cache(doc, eng=eng)
                except Exception:
                    pass

        except Exception as ex_tg:
            tg.RollBack()
            forms.alert(u"Re-check ล้มเหลว:\n{}".format(eng.unicode_safe(ex_tg)), title=u"Re-check Error", exitscript=True)
            return
        finally:
            if upd is not None:
                try:
                    upd.resume_updater()
                except Exception:
                    pass

        output.print_md(u"\n---")
        output.print_md(u"## 📊 **สรุปภาพรวมการ Re-check (Engine v3)**")
        output.print_md(u"| หัวข้อ | จำนวน |")
        output.print_md(u"| :--- | :--- |")
        output.print_md(u"| สแกน Rectangular Ducts ในขอบเขต | **{}** ท่อ |".format(len(rectangular_ducts)))
        output.print_md(u"| Duct Banks ที่ประมวลผล | **{}** ชิ้น |".format(len(ducts_to_process)))
        output.print_md(u"| อัปเดตสำเร็จ | **{}** ชิ้น |".format(success_count))
        output.print_md(u"| ข้อผิดพลาด | **{}** |".format(error_count))
        output.print_md(u"| ชิ้นงานเดิมที่ถูกล้างออก (Purged) | **{}** ชิ้น |".format(total_purged_all))
        output.print_md(u"| ท่อ Conduits ใหม่ | **{}** เส้น |".format(total_conduits_all))
        output.print_md(u"| ข้อต่อโค้ง/ต่อตรง Conduits ใหม่ | **{}** ชิ้น |".format(total_fittings_all))
        output.print_md(u"| Concrete Spacers ใหม่ | **{}** ชิ้น |".format(total_spacers_all))

    except Exception as ex_all:
        forms.alert(
            u"เกิดข้อผิดพลาดไม่คาดคิด:\n{}\n\nTraceback:\n{}".format(
                eng.unicode_safe(ex_all), traceback.format_exc()
            ),
            title=u"Fatal Error"
        )


if __name__ == "__main__":
    main()
