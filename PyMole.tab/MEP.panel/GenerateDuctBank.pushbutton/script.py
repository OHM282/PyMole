# -*- coding: utf-8 -*-
"""
Generate Duct Bank (Conduits + Spacers) - Engine v3.0
pyRevit PushButton Script for Underground Infrastructure Automation
Author: Permpong Taweekun (P13)
Target: Autodesk Revit (IronPython 2.7 / Python 3 - Revit 2020 to 2026+)
"""

__title__ = "Generate\nDuct Bank"
__author__ = "Permpong Taweekun (P13)"
__doc__ = """สร้างท่อร้อยสายไฟ (Conduits) และหวีรองท่อ (Spacers) อัตโนมัติครบทุกระบบ (LV, ELV, LT, ICT, MV-A/B, FIBER + Custom)
- คลิกปกติ (เลือก Duct ไว้แล้ว): สร้าง Duct Bank ทันที รองรับเลือกหลายขนาดพร้อมกัน
- คลิกปกติ (ยังไม่เลือก) หรือ Shift+Click: เปิดเมนูสร้าง / เรียนรู้แบบใหม่จากโมเดล (Learn) / Import-Export CSV / ตั้งค่า
"""

import os
import sys
import subprocess
import traceback

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

import duct_bank_engine as eng
try:
    reload(eng)
except NameError:
    import importlib
    importlib.reload(eng)

doc = revit.doc
uidoc = revit.uidoc


# ----------------------------------------------------------------------
# Selection Filter
# ----------------------------------------------------------------------
class DuctSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return eng.is_duct(elem)

    def AllowReference(self, ref, pt):
        return False


# ----------------------------------------------------------------------
# Profile Picker & Multi-Duct Auto-Match UI
# ----------------------------------------------------------------------
def pick_config_for_group(sample_duct, count_in_group, cfg_cache, system_code, title_prefix=u"เลือกรูปแบบ Duct Bank"):
    raw_types = cfg_cache.get("types", [])
    if not raw_types:
        forms.alert(u"ไม่พบข้อมูลแบบ Duct Bank ในไฟล์คอนฟิก", title=u"ข้อผิดพลาด")
        return None

    w_mm, h_mm = eng.get_duct_dimensions_mm(sample_duct)
    auto_cfg = eng.auto_match_duct_config(doc, sample_duct, cfg_cache, system_code=system_code)
    auto_name = auto_cfg.get("type_name") if auto_cfg else None

    display_map = {}
    recommended_keys = []
    other_keys = []

    for t in raw_types:
        t_name = t.get("type_name", u"")
        dim_ok, _ = eng._cfg_dims_match(t, w_mm, h_mm, tol=15)
        is_best = (auto_name is not None and t_name == auto_name)
        src_tag = u" [Custom]" if t.get("_source") == "custom" else (u" [Project]" if t.get("_source") == "project" else u"")

        if is_best:
            prefix = u"⭐ [แนะนำเป๊ะ {}x{}] ".format(w_mm, h_mm)
        elif dim_ok:
            prefix = u"✨ [ขนาดตรง {}x{}] ".format(w_mm, h_mm)
        else:
            prefix = u"📦 "

        badge = eng.get_profile_summary_badge(t)
        display_label = u"{}{}{} — {}".format(prefix, t_name, src_tag, badge)
        display_map[display_label] = t

        if is_best:
            recommended_keys.insert(0, display_label)
        elif dim_ok:
            recommended_keys.append(display_label)
        else:
            other_keys.append(display_label)

    all_options = recommended_keys + other_keys
    sys_title = u" [{}]".format(system_code) if system_code else u""

    selected_label = forms.SelectFromList.show(
        all_options,
        title=u"{}{} ({}x{} mm - {} ชิ้น)".format(title_prefix, sys_title, w_mm, h_mm, count_in_group),
        button_name=u"🚀 เริ่มสร้าง Duct Bank",
        multiselect=False
    )
    if not selected_label:
        return None
    return display_map.get(selected_label)


def resolve_configs_for_selected_ducts(target_ducts, cfg_cache, worksets):
    """รองรับเลือก Duct หลายขนาด/หลายระบบพร้อมกันในครั้งเดียว"""
    systems_dict = cfg_cache["systems"]
    groups = {}
    duct_sys_map = {}

    for d in target_ducts:
        sc = eng.detect_duct_system(doc, d, worksets, systems_dict)
        duct_sys_map[eng.get_id_val(d)] = sc
        w_mm, h_mm = eng.get_duct_dimensions_mm(d)
        dt_name = eng.get_duct_type_name(doc, d)
        gkey = (dt_name, w_mm, h_mm, sc or u"")
        if gkey not in groups:
            groups[gkey] = []
        groups[gkey].append(d)

    if len(groups) == 1:
        first_d = target_ducts[0]
        sc = duct_sys_map[eng.get_id_val(first_d)]
        selected_cfg = pick_config_for_group(first_d, len(target_ducts), cfg_cache, sc)
        if not selected_cfg:
            return None
        return [(d, selected_cfg) for d in target_ducts]

    # หลายขนาด/หลายประเภทปนกัน
    auto_pairs = []
    unmatched_groups = {}
    summary_lines = []

    for gkey, d_list in sorted(groups.items()):
        dt_name, w_mm, h_mm, sc = gkey
        matched_cfg = eng.auto_match_duct_config(doc, d_list[0], cfg_cache, system_code=sc or None)
        if matched_cfg:
            for d in d_list:
                auto_pairs.append((d, matched_cfg))
            summary_lines.append(u"  • {} ({}x{}, {} ชิ้น) ➜ {}".format(dt_name, w_mm, h_mm, len(d_list), matched_cfg.get("code", matched_cfg.get("type_name"))))
        else:
            unmatched_groups[gkey] = d_list
            summary_lines.append(u"  • {} ({}x{}, {} ชิ้น) ➜ (ยังไม่พบในคอนฟิก - จะถามให้เลือก)".format(dt_name, w_mm, h_mm, len(d_list)))

    opt_auto = u"🤖 จับคู่ขนาดอัตโนมัติแยกตาม Duct แต่ละแบบ ({} กลุ่ม, {} เส้น) [แนะนำ]".format(len(groups), len(target_ducts))
    opt_single = u"📦 เลือกรูปแบบเดียวใช้กับทุก Duct ที่เลือก ({} เส้น)".format(len(target_ducts))

    choice = forms.CommandSwitchWindow.show(
        [opt_auto, opt_single],
        message=u"พบ Duct หลายประเภท/ขนาดปนกัน:\n" + u"\n".join(summary_lines[:10])
    )
    if not choice:
        return None

    if choice == opt_single:
        first_d = target_ducts[0]
        sc = duct_sys_map[eng.get_id_val(first_d)]
        selected_cfg = pick_config_for_group(first_d, len(target_ducts), cfg_cache, sc)
        if not selected_cfg:
            return None
        return [(d, selected_cfg) for d in target_ducts]

    resolved = list(auto_pairs)
    for gkey, u_ducts in sorted(unmatched_groups.items()):
        dt_name, w_mm, h_mm, sc = gkey
        picked = pick_config_for_group(
            u_ducts[0], len(u_ducts), cfg_cache, sc or None,
            title_prefix=u"เลือกแบบสำหรับ {}".format(dt_name)
        )
        if not picked:
            return None
        for d in u_ducts:
            resolved.append((d, picked))
    return resolved


# ----------------------------------------------------------------------
# Workflow 1: Generate Duct Bank
# ----------------------------------------------------------------------
def run_generate_workflow(cfg_cache, preselected_ducts=None):
    target_ducts = list(preselected_ducts) if preselected_ducts else []

    if not target_ducts:
        try:
            picked_refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                DuctSelectionFilter(),
                "คลิกเลือก Rectangular Duct บนหน้าจอ แล้วกดปุ่ม Finish ด้านบน"
            )
            if picked_refs:
                target_ducts = [
                    doc.GetElement(r.ElementId)
                    for r in picked_refs
                    if eng.is_duct(doc.GetElement(r.ElementId))
                ]
        except OperationCanceledException:
            return
        except Exception as ex_pick:
            forms.alert(u"ยกเลิกการเลือกชิ้นงาน: {}".format(eng.unicode_safe(ex_pick)), title=u"แจ้งเตือน")
            return

    if not target_ducts:
        forms.alert(u"ไม่ได้เลือก Rectangular Duct ใดๆ", title=u"แจ้งเตือน")
        return

    worksets = eng.get_user_worksets_cache(doc)
    duct_cfg_pairs = resolve_configs_for_selected_ducts(target_ducts, cfg_cache, worksets)
    if not duct_cfg_pairs:
        return

    runtime_cache = eng.build_runtime_cache(doc, cfg_cache, include_child_map=True)

    tg = DB.TransactionGroup(doc, "Generate Duct Bank Elements")
    tg.Start()

    upd = None
    try:
        import duct_bank_updater as upd
        upd.suspend_updater()
    except Exception:
        upd = None

    success_count = 0
    total_conduits = 0
    total_spacers = 0
    total_fittings = 0
    total_purged = 0
    applied_worksets = set()
    applied_spacers = set()
    applied_types = set()
    applied_systems = set()
    applied_rules = set()
    applied_preserved = set()
    error_logs = []
    warning_logs = []
    duct_results = []
    cancelled = False

    try:
        with forms.ProgressBar(title=u"กำลังสร้าง Duct Bank ({value} / {max_value})", cancellable=True) as pb:
            for idx, (duct, selected_cfg) in enumerate(duct_cfg_pairs, start=1):
                if pb.cancelled:
                    cancelled = True
                    break

                duct_id = eng.get_id_val(duct)
                with DB.Transaction(doc, "Generate Duct Bank ID {}".format(duct_id)) as t:
                    t.Start()
                    try:
                        res = eng.generate_duct_bank_for_duct(doc, duct, selected_cfg, cfg_cache, runtime_cache)
                        if res["errors"]:
                            t.RollBack()
                            error_logs.append(u"Duct ID {}: {}".format(duct_id, u"; ".join(res["errors"])))
                        else:
                            t.Commit()
                            success_count += 1
                            total_conduits += res["conduits"]
                            total_spacers += res["spacers"]
                            total_purged += res["purged"]
                            duct_results.append((duct, res))
                            applied_types.add(selected_cfg.get("code") or selected_cfg.get("type_name", u""))
                            if res["workset_name"]:
                                applied_worksets.add(res["workset_name"])
                            if res["spacer_type"]:
                                applied_spacers.add(res["spacer_type"])
                            if res["system_code"]:
                                applied_systems.add(res["system_code"])
                            if res.get("spacer_rules_used"):
                                p_mm, b_mm, m_mm = res["spacer_rules_used"]
                                applied_rules.add(u"บ่อ {:.0f} / จุดหักงอ {:.0f} / @{:.0f} mm".format(p_mm, b_mm, m_mm))
                            if res.get("preserved_keys"):
                                applied_preserved.update(res["preserved_keys"])
                            if res["warnings"]:
                                warning_logs.extend(res["warnings"])
                    except Exception as ex_single:
                        t.RollBack()
                        error_logs.append(u"Duct ID {}: {}".format(duct_id, eng.unicode_safe(ex_single)))

                pb.update_progress(idx, len(duct_cfg_pairs))

        if cancelled:
            tg.RollBack()
            forms.alert(u"ยกเลิกการทำงานและคืนค่าโมเดลเรียบร้อยแล้ว", title=u"ยกเลิก")
            return

        # เชื่อมต่อข้อต่อโค้ง / ข้อต่อตรง Conduits ข้ามจุดหักงอและจุดเปลี่ยนสโลปอัตโนมัติ (ตาม Settings)
        if duct_results and cfg_cache["spacer_settings"].get("auto_connect_bends", True):
            with DB.Transaction(doc, "Connect Conduit Bends") as t_fit:
                t_fit.Start()
                try:
                    fit_res = eng.connect_conduits_at_duct_bends(doc, duct_results, cfg_cache, runtime_cache)
                    t_fit.Commit()
                    total_fittings = fit_res.get("created", 0)
                    if fit_res.get("warnings"):
                        warning_logs.extend(fit_res["warnings"])
                except Exception as ex_fit:
                    t_fit.RollBack()
                    warning_logs.append(u"เชื่อมต่อข้อต่อโค้งบางจุดไม่สำเร็จ: {}".format(eng.unicode_safe(ex_fit)))

        tg.Assimilate()
        if upd is not None:
            try:
                if upd.is_autofollow_enabled(doc):
                    upd.rebuild_doc_cache(doc, eng=eng)
            except Exception:
                pass

    except Exception as ex_group:
        tg.RollBack()
        forms.alert(u"เกิดข้อผิดพลาดในการประมวลผล:\n{}".format(eng.unicode_safe(ex_group)), title=u"Transaction Error")
        return
    finally:
        if upd is not None:
            try:
                upd.resume_updater()
            except Exception:
                pass

    if error_logs and success_count == 0:
        forms.alert(u"❌ ไม่สามารถสร้าง Duct Bank ได้:\n\n" + u"\n".join(error_logs[:5]), title=u"พบข้อผิดพลาด")
        return

    ws_summary = u", ".join(sorted(applied_worksets)) if applied_worksets else u"ตามโมเดลเดิม"
    sp_summary = u", ".join(sorted(applied_spacers)) if len(applied_spacers) <= 2 else u"{} รูปแบบ".format(len(applied_spacers))
    type_summary = u", ".join(sorted(applied_types)) if len(applied_types) <= 4 else u"{} รูปแบบ".format(len(applied_types))
    sys_summary = u", ".join(sorted(applied_systems)) if applied_systems else u"Auto"
    rule_summary = u" | ".join(sorted(applied_rules)) if applied_rules else u"-"
    param_summary = u", ".join(sorted(applied_preserved)[:6]) if applied_preserved else u"-"

    summary_text = (
        u"🎉 สร้าง Duct Bank สำเร็จเรียบร้อยแล้ว! (Engine v3)\n\n"
        u"• Duct ที่ประมวลผล: {} / {} ชิ้น\n"
        u"• ระบบที่ตรวจพบ: {}\n"
        u"• Profile ที่ใช้: {}\n"
        u"• ท่อ Conduits ที่สร้าง: {} เส้น\n"
        u"• ข้อต่อโค้ง/ต่อตรง Conduits: {} ชิ้น\n"
        u"• ตัวคั่น Concrete Spacers (หวี): {} ชิ้น\n"
        u"• ระยะหวีที่ใช้: {}\n"
        u"• รูปแบบหวี: {}\n"
        u"• Workset: {}\n"
        u"• พารามิเตอร์ที่ฝัง/คงไว้: {}\n"
        u"• ล้างชิ้นงานเดิมออก (Purged): {} ชิ้น\n"
    ).format(
        success_count,
        len(duct_cfg_pairs),
        sys_summary,
        type_summary,
        total_conduits,
        total_fittings,
        total_spacers,
        rule_summary,
        sp_summary,
        ws_summary,
        param_summary,
        total_purged
    )

    if warning_logs:
        unique_warns = list(set(warning_logs))
        summary_text += u"\n⚠️ ข้อควรตรวจสอบ:\n" + u"\n".join(unique_warns[:4])

    if error_logs:
        summary_text += u"\n❌ รายการที่ล้มเหลว ({}):\n".format(len(error_logs)) + u"\n".join(error_logs[:3])

    forms.alert(summary_text, title=u"สำเร็จ (Success)", ok=True)


# ----------------------------------------------------------------------
# Workflow 2: Learn New Profile From Sample Duct in Model
# ----------------------------------------------------------------------
def run_learn_from_sample(cfg_cache):
    forms.alert(
        u"คลิกเลือก Duct ตัวอย่าง 1 เส้น ที่มีท่อ Conduits (และหวีถ้ามี) อยู่ด้านใน\n"
        u"ระบบจะวัดพิกัดหน้าตัดทุกเส้น (Grid / Multi-Layer / Custom Coords) และบันทึกเป็น Profile ใหม่ให้อัตโนมัติ",
        title=u"🎓 Learn From Sample Duct"
    )

    try:
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            DuctSelectionFilter(),
            "คลิกเลือก Duct ตัวอย่าง 1 เส้นที่มี Conduits อยู่ด้านใน"
        )
    except OperationCanceledException:
        return
    except Exception as ex:
        forms.alert(u"ยกเลิกการเลือก: {}".format(eng.unicode_safe(ex)), title=u"แจ้งเตือน")
        return

    sample_duct = doc.GetElement(ref.ElementId)
    if not eng.is_duct(sample_duct):
        forms.alert(u"ชิ้นงานที่เลือกไม่ใช่ Rectangular Duct", title=u"แจ้งเตือน")
        return

    try:
        learned = eng.analyze_sample_duct(doc, sample_duct, cfg_cache)
    except Exception as ex:
        forms.alert(u"ไม่สามารถอ่านรูปแบบจาก Duct ตัวอย่างได้:\n{}".format(eng.unicode_safe(ex)), title=u"ไม่สำเร็จ")
        return

    prof = learned["profile"]
    badge = eng.get_profile_summary_badge(prof)

    # ให้ผู้ใช้ยืนยันหรือตั้งชื่อ Code ใหม่
    custom_code = forms.ask_for_string(
        default=prof["code"],
        prompt=u"ตรวจพบ {} | กล่อง {:.0f}x{:.0f}mm | โหมด '{}'\n{}\nSpacer: {}\n\nระบุรหัส Profile Code ที่ต้องการบันทึก:".format(
            learned["detected_system"] or u"New/Custom System",
            prof["width_mm"], prof["height_mm"],
            prof["layout_mode"],
            badge,
            prof["spacer_type"] or u"(ใช้ DirectShape / จับคู่อัตโนมัติ)"
        ),
        title=u"ตั้งรหัส Profile ใหม่"
    )
    if not custom_code:
        return

    prof["code"] = custom_code.strip()
    duct_tname = eng.get_duct_type_name(doc, sample_duct)
    prof["type_name"] = u"{} | {} ({:.0f}x{:.0f}mm)".format(
        prof["code"], duct_tname, prof["width_mm"], prof["height_mm"]
    )

    # ถ้าระบบยังไม่อยู่ในตาราง systems -> เสนอให้สร้าง System ใหม่ทันที!
    new_sys_code = None
    new_sys_rule = None
    if not learned["detected_system"]:
        sys_input = forms.ask_for_string(
            default=u"",
            prompt=u"Duct นี้มี Workset '{}' ซึ่งยังไม่อยู่ในตาราง Systems\nถ้าต้องการเพิ่มเป็นระบบใหม่ (เช่น SOLAR, HV, CCTV) ให้พิมพ์รหัสระบบ หรือเว้นว่างไว้เพื่อข้าม:".format(
                learned["detected_workset"] or u"-"
            ),
            title=u"เพิ่มระบบใหม่ (Optional)"
        )
        if sys_input and sys_input.strip():
            new_sys_code = sys_input.strip().upper()
            prof["systems"] = [new_sys_code]
            new_sys_rule = {
                "priority": 40,
                "keywords": [new_sys_code],
                "workset_preferred": [learned["detected_workset"]] if learned["detected_workset"] else [],
                "workset_keywords": [new_sys_code],
                "conduit_type": prof.get("conduit_type", u""),
                "conduit_type_without_duct": prof.get("conduit_type", u""),
                "conduit_type_keywords": [new_sys_code, "HDPE"],
                "spacer_tokens": [new_sys_code],
                "pit_offset_mm": prof["start_spacer_offset_mm"],
                "bend_offset_mm": prof["end_spacer_offset_mm"],
                "max_spacing_mm": prof["max_spacer_spacing_mm"],
                "align_parent_duct_workset": True,
            }

    saved_path, was_replaced = eng.upsert_custom_profile(prof, system_code=new_sys_code, system_rule=new_sys_rule)
    action_txt = u"อัปเดต Profile เดิม" if was_replaced else u"เพิ่ม Profile ใหม่"

    forms.alert(
        u"✅ {} สำเร็จแล้ว!\n\n"
        u"• Code: {}\n"
        u"• ชื่อแบบ: {}\n"
        u"• โหมดหน้าตัด: {} ({})\n"
        u"• Spacer: {} : {}\n"
        u"• ไฟล์ที่บันทึก: {}\n\n"
        u"สามารถนำไปใช้สร้างกับ Duct อื่นๆ และ RecheckAll ได้ทันทีครับ!".format(
            action_txt,
            prof["code"],
            prof["type_name"],
            prof["layout_mode"],
            badge,
            prof["spacer_family"],
            prof["spacer_type"] or u"Auto",
            saved_path
        ),
        title=u"บันทึก Custom Profile สำเร็จ"
    )


# ----------------------------------------------------------------------
# Workflow 3: Import / Export CSV (Excel)
# ----------------------------------------------------------------------
def run_csv_menu(cfg_cache):
    opt_exp = u"📤 ส่งออกตาราง Profile ทั้งหมดเป็นไฟล์ CSV (เปิดแก้ไขใน Excel ได้)"
    opt_imp = u"📥 นำเข้า Profile จากไฟล์ CSV (Excel) เข้าสู่ Custom Config"

    choice = forms.CommandSwitchWindow.show(
        [opt_exp, opt_imp],
        message=u"จัดการตาราง Duct Bank Profiles ผ่าน Excel / CSV (ปัจจุบันมี {} รูปแบบ):".format(len(cfg_cache["types"]))
    )
    if not choice:
        return

    if choice == opt_exp:
        save_path = forms.save_file(file_ext="csv", default_name="P13_DuctBank_Profiles.csv")
        if not save_path:
            return
        try:
            cnt = eng.export_profiles_to_csv(cfg_cache, save_path)
            forms.alert(
                u"✅ ส่งออกเรียบร้อย {} รูปแบบ!\n\nไฟล์: {}\n\nคุณสามารถเปิดแก้/เพิ่มแถวใหม่ใน Excel แล้วกด 'นำเข้า CSV' กลับมาได้ทันที".format(cnt, save_path),
                title=u"Export CSV สำเร็จ"
            )
        except Exception as ex:
            forms.alert(u"ส่งออกไม่สำเร็จ:\n{}".format(eng.unicode_safe(ex)), title=u"Error")
    else:
        csv_path = forms.pick_file(file_ext="csv", title=u"เลือกไฟล์ CSV ตาราง Duct Bank Profiles")
        if not csv_path:
            return
        try:
            added, updated, errs = eng.import_profiles_from_csv(csv_path)
            msg = u"✅ นำเข้าจาก CSV สำเร็จ!\n\n• เพิ่มใหม่: {} แบบ\n• อัปเดตเดิม: {} แบบ\n• บันทึกที่: {}".format(
                added, updated, eng.get_user_custom_config_path()
            )
            if errs:
                msg += u"\n\n⚠️ แถวที่ข้าม ({}):\n".format(len(errs)) + u"\n".join(errs[:5])
            forms.alert(msg, title=u"Import CSV สำเร็จ")
        except Exception as ex:
            forms.alert(u"นำเข้าไม่สำเร็จ:\n{}".format(eng.unicode_safe(ex)), title=u"Error")


# ----------------------------------------------------------------------
# Workflow 4: Settings & Profile Manager
# ----------------------------------------------------------------------
def run_settings_menu(cfg_cache):
    cur_mode = cfg_cache["spacer_settings"].get("placement_mode", "point_unhosted")
    cur_proj = cfg_cache.get("project_path") or u"(ยังไม่ตั้งค่า)"
    custom_raw = eng.load_custom_config_raw()
    custom_cnt = len(custom_raw.get("duct_bank_types", []))

    opt_mode = u"🔧 สลับโหมดการวางหวี (ปัจจุบัน: {})".format(cur_mode)
    opt_proj = u"🌐 เชื่อมต่อ Project Config JSON กลาง (ACC / Server)"
    opt_del = u"🗑️ ลบ Custom Profile ที่ไม่ใช้งาน (มีอยู่ {} แบบ)".format(custom_cnt)
    opt_open = u"📂 เปิดโฟลเดอร์ไฟล์ Config (%APPDATA%\\pyRevit\\P13)"
    opt_info = u"📋 ดูสรุปรายการระบบและไฟล์ Config ที่โหลดอยู่"

    choice = forms.CommandSwitchWindow.show(
        [opt_mode, opt_proj, opt_del, opt_open, opt_info],
        message=u"ตั้งค่า Duct Bank Engine v3 (Project Config: {}):".format(cur_proj)
    )
    if not choice:
        return

    if choice == opt_mode:
        m_pt = u"point_unhosted — วางหวีแยกชิ้นแบบ Unhosted บน ROAD LEVEL (แนะนำ - รองรับท่อสโลป 100%)"
        m_lb = u"line_based — วางผ่าน g-ELE_Spacer Block Line Base (ปรับ Offset/Max Spacing ใน Properties ได้, ท่อสโลปจะสลับไป Point อัตโนมัติ)"
        picked_m = forms.CommandSwitchWindow.show([m_pt, m_lb], message=u"เลือกโหมดการวางหวีเริ่มต้น:")
        if picked_m:
            new_mode = "line_based" if picked_m.startswith("line_based") else "point_unhosted"
            st = eng.load_user_settings()
            st["placement_mode"] = new_mode
            eng.save_user_settings(st)
            forms.alert(u"✅ เปลี่ยนโหมดวางหวีเป็น '{}' เรียบร้อยแล้ว".format(new_mode), title=u"บันทึกการตั้งค่า")

    elif choice == opt_proj:
        p_set = u"📁 เลือกไฟล์ Project Config JSON จาก Server / ACC"
        p_clr = u"🧹 ยกเลิกการเชื่อมต่อ Project Config (กลับไปใช้ Built-in + Custom)"
        pc = forms.CommandSwitchWindow.show([p_set, p_clr], message=u"Project Config ปัจจุบัน: {}".format(cur_proj))
        if pc == p_set:
            jpath = forms.pick_file(file_ext="json", title=u"เลือกไฟล์ duct_bank_config.json ของโครงการ")
            if jpath:
                st = eng.load_user_settings()
                st["project_config_path"] = jpath
                eng.save_user_settings(st)
                forms.alert(u"✅ เชื่อมต่อ Project Config เรียบร้อย:\n{}".format(jpath), title=u"สำเร็จ")
        elif pc == p_clr:
            st = eng.load_user_settings()
            st["project_config_path"] = ""
            eng.save_user_settings(st)
            forms.alert(u"✅ ยกเลิก Project Config แล้ว", title=u"สำเร็จ")

    elif choice == opt_del:
        c_list = custom_raw.get("duct_bank_types", [])
        if not c_list:
            forms.alert(u"ยังไม่มี Custom Profile ที่บันทึกไว้", title=u"แจ้งเตือน")
            return
        labels = [u"{} — {}".format(p.get("code", u""), p.get("type_name", u"")) for p in c_list]
        picked = forms.SelectFromList.show(labels, title=u"เลือก Custom Profile ที่ต้องการลบ", multiselect=True)
        if picked:
            removed = 0
            for lbl in picked:
                code_str = lbl.split(u" — ", 1)[0].strip()
                removed += eng.delete_custom_profile(code_str)
            forms.alert(u"🗑️ ลบ Custom Profile เรียบร้อย {} รายการ".format(removed), title=u"สำเร็จ")

    elif choice == opt_open:
        folder = eng.get_user_p13_dir()
        try:
            subprocess.Popen(["explorer", folder])
        except Exception:
            forms.alert(u"โฟลเดอร์ Config:\n{}".format(folder), title=u"Config Folder")

    elif choice == opt_info:
        sys_list = u", ".join(eng.get_sorted_system_codes(cfg_cache["systems"]))
        src_list = u"\n".join(u"  • {}".format(s) for s in cfg_cache["loaded_sources"])
        forms.alert(
            u"📦 P13 Duct Bank Engine v3.0\n\n"
            u"• จำนวน Profile ที่พร้อมใช้งาน: {} แบบ (Custom: {} แบบ)\n"
            u"• ระบบที่รองรับ ({}): {}\n"
            u"• โหมดวางหวีปัจจุบัน: {}\n"
            u"• Reference Level: {}\n\n"
            u"ไฟล์ Config ที่โหลด (Cascading):\n{}".format(
                len(cfg_cache["types"]),
                custom_cnt,
                len(cfg_cache["systems"]),
                sys_list,
                cur_mode,
                cfg_cache["spacer_settings"].get("reference_level_name", "ROAD LEVEL"),
                src_list
            ),
            title=u"ข้อมูล Engine v3"
        )


def open_visual_settings_ui(cfg_cache):
    """เปิดหน้าต่าง WPF Settings UI เพื่อตั้งค่าระยะหวี & ค่าพารามิเตอร์ที่ต้องฝัง"""
    try:
        import duct_bank_settings_ui as ui_mod
        try:
            reload(ui_mod)
        except NameError:
            import importlib
            importlib.reload(ui_mod)
        saved = ui_mod.show_settings_dialog(cfg_cache, eng)
        if saved:
            return eng.load_config_database(SCRIPT_DIR)
        return cfg_cache
    except Exception as ex_ui:
        forms.alert(
            u"ไม่สามารถเปิดหน้าต่างตั้งค่า WPF ได้:\n{}".format(eng.unicode_safe(ex_ui)),
            title=u"Settings UI Error"
        )
        return cfg_cache


def open_visual_profile_editor(cfg_cache):
    """เปิดหน้าต่าง Visual Profile Editor (พรีวิวหน้าตัด 2D สด ๆ)"""
    try:
        import duct_bank_profile_editor_ui as ed_mod
        try:
            reload(ed_mod)
        except NameError:
            import importlib
            importlib.reload(ed_mod)
        changed = ed_mod.show_profile_editor_dialog(cfg_cache, eng, SCRIPT_DIR)
        if changed:
            return eng.load_config_database(SCRIPT_DIR)
        return cfg_cache
    except Exception as ex_ed:
        forms.alert(
            u"ไม่สามารถเปิดหน้าต่าง Visual Profile Editor ได้:\n{}".format(eng.unicode_safe(ex_ed)),
            title=u"Profile Editor Error"
        )
        return cfg_cache


def toggle_autofollow_mode():
    """เปิด/ปิด Real-Time Auto-Follow (Revit IUpdater แบบ isOptional=True)"""
    try:
        import duct_bank_updater as upd
        try:
            reload(upd)
        except NameError:
            import importlib
            importlib.reload(upd)

        if upd.is_autofollow_enabled(doc):
            upd.disable_autofollow(doc)
            forms.alert(
                u"⚪ ปิดระบบ Real-Time Auto-Follow เรียบร้อยแล้ว\n\n"
                u"(สามารถกลับมาเปิดใหม่ได้ตลอดเวลาจากเมนู Duct Bank)",
                title=u"Auto-Follow: OFF"
            )
        else:
            tracked_cnt = upd.enable_autofollow(doc)
            forms.alert(
                u"🟢 เปิดระบบ Real-Time Auto-Follow เรียบร้อยแล้ว!\n\n"
                u"• กำลังติดตาม Duct Bank อยู่ทั้งหมด: {} เส้น\n"
                u"• ย้าย / เปลี่ยนระดับ Duct → ท่อ Conduits + หวีเลื่อนตามทันที\n"
                u"• ยืด / หด / หมุน / เปลี่ยนขนาด Duct → คำนวณท่อ หวี และข้อต่อใหม่ให้อัตโนมัติ\n"
                u"• ลบ Duct → ลบท่อและหวีลูกออกตามไม่ให้ค้างลอย\n"
                u"• ลงทะเบียนแบบ Optional (isOptional=True) เพื่อนในทีมเปิดไฟล์ได้ปกติไม่มีเตือน\n\n"
                u"💡 กด Ctrl+Z ทีเดียว ย้อนกลับพร้อมกันทั้ง Duct + ท่อ + หวี",
                title=u"Auto-Follow: ON"
            )
    except Exception as ex_af:
        forms.alert(
            u"ไม่สามารถสลับสถานะ Auto-Follow ได้:\n{}".format(eng.unicode_safe(ex_af)),
            title=u"Auto-Follow Error"
        )


def run_recheck_suite():
    try:
        import duct_bank_recheck as rc_mod
        try:
            reload(rc_mod)
        except NameError:
            import importlib
            importlib.reload(rc_mod)
        rc_mod.main()
    except Exception as ex_rc:
        forms.alert(u"Re-check ล้มเหลว:\n{}".format(eng.unicode_safe(ex_rc)), title=u"Re-check Error")


def run_unhost_suite():
    try:
        import duct_bank_unhost as uh_mod
        try:
            reload(uh_mod)
        except NameError:
            import importlib
            importlib.reload(uh_mod)
        uh_mod.run_unhost_workflow()
    except Exception as ex_uh:
        forms.alert(u"Unhost Spacer Blocks ล้มเหลว:\n{}".format(eng.unicode_safe(ex_uh)), title=u"Unhost Error")


def open_auto_section_tool(cfg_cache):
    """สร้างรูปตัด Duct Bank (Cross-Section 1:20 / Longitudinal 1:50) พร้อม Dim + Tag + Spot Elevation อัตโนมัติ"""
    try:
        import duct_bank_section_tool as sec_mod
        try:
            reload(sec_mod)
        except NameError:
            import importlib
            importlib.reload(sec_mod)
        sec_mod.run_auto_section_workflow(cfg_cache)
    except Exception as ex_sec:
        forms.alert(u"Auto Cross-Section ล้มเหลว:\n{}".format(eng.unicode_safe(ex_sec)), title=u"Auto Section Error")


def open_autoroute_tool(cfg_cache):
    """เดิน Duct Bank หลบสิ่งกีดขวางอัตโนมัติ (Active Model + Revit Links, มุม <= 22.5°)"""
    try:
        import duct_bank_autoroute as ar_mod
        try:
            reload(ar_mod)
        except NameError:
            import importlib
            importlib.reload(ar_mod)
        ar_mod.run_autoroute_workflow(cfg_cache)
    except Exception as ex_ar:
        forms.alert(u"Auto-Route ล้มเหลว:\n{}".format(eng.unicode_safe(ex_ar)), title=u"Auto-Route Error")


def open_spacers_only_tool(cfg_cache, preselected=None):
    """สร้างเฉพาะหวี (Spacers Only) รองรับทั้ง Duct ตรงปกติและแนวโค้ง 3D"""
    try:
        import duct_bank_spacers_only as sp_mod
        try:
            reload(sp_mod)
        except NameError:
            import importlib
            importlib.reload(sp_mod)
        sp_mod.run_spacers_only_workflow(cfg_cache, preselected=preselected)
    except Exception as ex_sp:
        forms.alert(u"Spacers Only ล้มเหลว:\n{}".format(eng.unicode_safe(ex_sp)), title=u"Spacers Only Error")


# ----------------------------------------------------------------------
# Main Entry Point (Unified Single-Button Duct Bank Suite)
# ----------------------------------------------------------------------
def main():
    try:
        try:
            cfg_cache = eng.load_config_database(SCRIPT_DIR)
        except Exception as ex:
            forms.alert(eng.unicode_safe(ex), title=u"ข้อผิดพลาดในการโหลดคอนฟิก", exitscript=True)
            return

        # ตรวจชิ้นงานที่เลือกไว้ล่วงหน้า (ยังคงส่งต่อไปยังคำสั่งที่ผู้ใช้เลือกจากเมนูได้ทันที)
        preselected = []
        sel_ids = uidoc.Selection.GetElementIds()
        if sel_ids:
            for eid in sel_ids:
                el = doc.GetElement(eid)
                if eng.is_duct(el):
                    preselected.append(el)

        # เช็กสถานะ Auto-Follow และค่าระยะหวีปัจจุบัน
        af_on = False
        try:
            import duct_bank_updater as upd_chk
            af_on = upd_chk.is_autofollow_enabled(doc)
        except Exception:
            af_on = False

        g_pit, g_bend, g_max = eng.resolve_spacer_spacing_rules(None, None, cfg_cache)

        # เปิดเมนูรวมทันทีทุกครั้งที่คลิกปุ่ม (ไม่ต้องกด Shift+Click)
        if preselected:
            opt_gen = u"🚀 สร้าง Duct Bank (ใช้ Duct ที่เลือกไว้ {} เส้น)".format(len(preselected))
        else:
            opt_gen = u"🚀 สร้าง Duct Bank (เลือก Duct บนหน้าจอ)"
        opt_recheck = u"🔄 Re-check All Duct Banks (ตรวจ/อัปเดตทั้ง View หรือทั้งโปรเจกต์)"
        if af_on:
            opt_af = u"🧲 Auto-Follow: 🟢 เปิดอยู่ (ขยับดักแล้วท่อ+หวีตามทันที — คลิกเพื่อปิด)"
        else:
            opt_af = u"🧲 Auto-Follow: ⚪ ปิดอยู่ (คลิกเพื่อเปิด — ขยับดักแล้วท่อ+หวีตามทันที)"
        opt_editor = u"📐 Visual Profile Editor — ออกแบบ/แก้หน้าตัด Duct Bank (พรีวิว 2D สด)"
        opt_section = u"✂️ Auto Cross-Section & Dimensioning — สร้างรูปตัด + ใส่ Dim/Tag/ระดับ อัตโนมัติ"
        opt_autoroute = u"🧭 Auto-Route Duct Bank — เดินดักหลบสิ่งกีดขวางอัตโนมัติ (ข้าม Link / ≤22.5°)"
        opt_spacers_only = u"🧱 Spacers Only — สร้างเฉพาะหวี (Duct ตรง / แนวโค้ง 3D)"
        opt_ui = u"⚙️ ตั้งค่าระยะหวี (@ / บ่อ / จุดหักงอ) & ค่าพารามิเตอร์ที่ต้องฝัง (Settings UI)"
        opt_unhost = u"🔓 Unhost Spacer Blocks — ปลดหวีเก่าไปวาง ROAD LEVEL (3D Verified)"
        opt_learn = u"🎓 Learn From Sample Duct — เรียนรู้แบบใหม่จากตัวอย่างในโมเดล"
        opt_csv = u"📊 นำเข้า / ส่งออก Excel (CSV) & จัดการ Project Config"

        action = forms.CommandSwitchWindow.show(
            [opt_gen, opt_spacers_only, opt_autoroute, opt_recheck, opt_af, opt_section, opt_editor, opt_ui, opt_unhost, opt_learn, opt_csv],
            message=u"P13 Duct Bank Suite v3.5 ({} แบบ / {} ระบบ | หวี: บ่อ {:.0f} / หักงอ {:.0f} / @{:.0f} mm)".format(
                len(cfg_cache["types"]), len(cfg_cache["systems"]), g_pit, g_bend, g_max
            )
        )
        if not action:
            return

        if action == opt_gen:
            run_generate_workflow(cfg_cache, preselected_ducts=preselected)
        elif action == opt_spacers_only:
            open_spacers_only_tool(cfg_cache, preselected=preselected)
        elif action == opt_autoroute:
            open_autoroute_tool(cfg_cache)
        elif action == opt_recheck:
            run_recheck_suite()
        elif action == opt_af:
            toggle_autofollow_mode()
        elif action == opt_section:
            open_auto_section_tool(cfg_cache)
        elif action == opt_editor:
            open_visual_profile_editor(cfg_cache)
        elif action == opt_ui:
            new_cfg = open_visual_settings_ui(cfg_cache)
            if preselected and new_cfg is not cfg_cache:
                if forms.alert(u"บันทึกการตั้งค่าแล้ว! ต้องการเริ่มสร้าง Duct Bank ให้ชิ้นงานที่เลือกไว้ ({} ชิ้น) ทันทีไหม?".format(len(preselected)), title=u"เริ่มสร้างทันที?", ok=False, yes=True, no=True):
                    run_generate_workflow(new_cfg, preselected_ducts=preselected)
        elif action == opt_unhost:
            run_unhost_suite()
        elif action == opt_learn:
            run_learn_from_sample(cfg_cache)
        elif action == opt_csv:
            c1 = u"📊 นำเข้า / ส่งออกตาราง Profile (Excel CSV)"
            c2 = u"🗂️ จัดการ Project Config JSON / ลบ Custom / ดูข้อมูลระบบ"
            sub = forms.CommandSwitchWindow.show([c1, c2], message=u"เลือกหัวข้อจัดการฐานข้อมูล Profile:")
            if sub == c1:
                run_csv_menu(cfg_cache)
            elif sub == c2:
                run_settings_menu(cfg_cache)

    except Exception as ex_all:
        forms.alert(
            u"เกิดข้อผิดพลาดไม่คาดคิด:\n{}\n\nTraceback:\n{}".format(
                eng.unicode_safe(ex_all), traceback.format_exc()
            ),
            title=u"Fatal Error"
        )


if __name__ == "__main__":
    main()
