# -*- coding: utf-8 -*-
"""
P13 Duct Bank Real-Time Auto-Follow Updater (Revit IUpdater / DMU)
- ขยับ / เปลี่ยนระดับ Duct -> เลื่อน Conduits + Spacers ตามทันที (< 5ms) รักษา ID และพารามิเตอร์ครบ
- ยืด / หด / หมุน / เปลี่ยนสโลป / เปลี่ยนขนาด WxH -> คำนวณและสร้างท่อ + หวี + ข้อต่อโค้งใหม่ให้ทันที
- ลบ Duct -> ลบท่อและหวีลูกออกตามไม่ให้ค้างลอย
- ลงทะเบียนแบบ isOptional=True -> เพื่อนร่วมทีมที่ไม่มี P13 เปิดไฟล์ได้ปกติ ไม่มี Pop-up เตือน!
Compatible with IronPython 2.7 & CPython 3 on Autodesk Revit 2020 - 2026+
"""

import os
import sys
import math

import clr
clr.AddReference("System")
import System
from System.Collections.Generic import List

from pyrevit import DB, HOST_APP

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

UPDATER_GUID_STR = "9F4A2C7E-6B1D-4E83-A5D2-3C8F71E4B902"
APPDOMAIN_STATE_KEY = "P13_DUCTBANK_AUTOFOLLOW_STATE_V1"


def _get_shared_state():
    """เก็บ State ร่วมใน AppDomain เพื่อแชร์ระหว่าง IUpdater ที่รันค้างอยู่กับปุ่ม pyRevit ทุกครั้งที่กด"""
    st = System.AppDomain.CurrentDomain.GetData(APPDOMAIN_STATE_KEY)
    if st is None:
        st = {
            "suspend_depth": 0,
            "docs": {},
        }
        System.AppDomain.CurrentDomain.SetData(APPDOMAIN_STATE_KEY, st)
    return st


def _doc_key(doc):
    try:
        return doc.PathName or doc.Title or str(doc.GetHashCode())
    except Exception:
        return "default"


def _get_doc_cache(doc):
    st = _get_shared_state()
    dk = _doc_key(doc)
    if dk not in st["docs"]:
        st["docs"][dk] = {
            "initialized": False,
            "uid_to_children": {},   # duct_uid -> list[int element_id_val]
            "uid_to_cfg": {},        # duct_uid -> saved_cfg_name
            "id_to_uid": {},         # duct_id_val -> duct_uid
            "uid_to_geom": {},       # duct_uid -> (p0_tuple, p1_tuple, w_mm, h_mm)
        }
    return st["docs"][dk]


def suspend_updater():
    st = _get_shared_state()
    st["suspend_depth"] = int(st.get("suspend_depth", 0)) + 1


def resume_updater():
    st = _get_shared_state()
    st["suspend_depth"] = max(0, int(st.get("suspend_depth", 0)) - 1)


def is_suspended():
    st = _get_shared_state()
    return int(st.get("suspend_depth", 0)) > 0


def _capture_duct_geom(duct, eng):
    try:
        loc = duct.Location
        if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
            return None
        p0 = loc.Curve.GetEndPoint(0)
        p1 = loc.Curve.GetEndPoint(1)
        w_mm, h_mm = eng.get_duct_dimensions_mm(duct)
        return (
            (p0.X, p0.Y, p0.Z),
            (p1.X, p1.Y, p1.Z),
            int(w_mm),
            int(h_mm),
        )
    except Exception:
        return None


def rebuild_doc_cache(doc, eng=None):
    """สแกนความสัมพันธ์ Duct แม่ -> ชิ้นลูก + พิกัดปัจจุบันเก็บไว้ในแคชความเร็วสูง"""
    if eng is None:
        import duct_bank_engine as eng

    dcache = _get_doc_cache(doc)
    child_map, saved_cfg_map = eng.index_all_child_elements(doc)

    uid_to_children = {}
    for uid, eids in child_map.items():
        uid_to_children[uid] = [eng.get_id_val(eid) for eid in eids]

    id_to_uid = {}
    uid_to_geom = {}
    ducts = (
        DB.FilteredElementCollector(doc)
        .OfCategory(DB.BuiltInCategory.OST_DuctCurves)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    for d in ducts:
        uid = d.UniqueId
        if uid in uid_to_children:
            did = eng.get_id_val(d.Id)
            id_to_uid[did] = uid
            g = _capture_duct_geom(d, eng)
            if g:
                uid_to_geom[uid] = g

    dcache["uid_to_children"] = uid_to_children
    dcache["uid_to_cfg"] = dict(saved_cfg_map)
    dcache["id_to_uid"] = id_to_uid
    dcache["uid_to_geom"] = uid_to_geom
    dcache["initialized"] = True
    return len(uid_to_children)


def record_generated_duct(doc, duct, child_ids, cfg_name=None, eng=None):
    """อัปเดตแคชทันทีหลังจาก Generate / Re-check เพื่อให้ Auto-Follow รู้จัก Duct ที่เพิ่งสร้าง"""
    if eng is None:
        import duct_bank_engine as eng
    dcache = _get_doc_cache(doc)
    uid = duct.UniqueId
    did = eng.get_id_val(duct.Id)
    dcache["id_to_uid"][did] = uid
    if child_ids is not None:
        dcache["uid_to_children"][uid] = [eng.get_id_val(cid) for cid in child_ids]
    if cfg_name:
        dcache["uid_to_cfg"][uid] = cfg_name
    g = _capture_duct_geom(duct, eng)
    if g:
        dcache["uid_to_geom"][uid] = g


def _make_eid(val):
    try:
        return DB.ElementId(System.Int64(val))
    except Exception:
        return DB.ElementId(int(val))


def get_updater_id():
    return DB.UpdaterId(HOST_APP.addin_id, System.Guid(UPDATER_GUID_STR))


class P13DuctBankAutoFollowUpdater(DB.IUpdater):
    def __init__(self, updater_id):
        self._updater_id = updater_id

    def GetUpdaterId(self):
        return self._updater_id

    def GetUpdaterName(self):
        return "P13 Duct Bank Real-Time Auto-Follow"

    def GetAdditionalInformation(self):
        return "Automatically moves or updates Duct Bank conduits and spacers when parent Duct changes (Optional Updater)."

    def GetChangePriority(self):
        return DB.ChangePriority.MEPFixtures

    def Execute(self, data):
        if is_suspended():
            return

        try:
            doc = data.GetDocument()
            if doc is None or doc.IsFamilyDocument:
                return

            deleted_ids = list(data.GetDeletedElementIds())
            modified_ids = list(data.GetModifiedElementIds())
            if not deleted_ids and not modified_ids:
                return

            if SCRIPT_DIR not in sys.path:
                sys.path.insert(0, SCRIPT_DIR)
            import duct_bank_engine as eng

            dcache = _get_doc_cache(doc)
            rebuilt_this_turn = False
            if not dcache.get("initialized"):
                rebuild_doc_cache(doc, eng=eng)
                rebuilt_this_turn = True

            uid_to_children = dcache["uid_to_children"]
            id_to_uid = dcache["id_to_uid"]
            uid_to_geom = dcache["uid_to_geom"]
            uid_to_cfg = dcache["uid_to_cfg"]

            # 1. จัดการ Duct ที่ถูกลบ -> ลบท่อและหวีลูกออกตาม
            for del_eid in deleted_ids:
                did = eng.get_id_val(del_eid)
                uid = id_to_uid.pop(did, None)
                if not uid:
                    continue
                c_id_vals = uid_to_children.pop(uid, [])
                uid_to_geom.pop(uid, None)
                uid_to_cfg.pop(uid, None)
                if c_id_vals:
                    eids = [_make_eid(v) for v in c_id_vals]
                    eng.purge_children_by_ids(doc, eids)

            if not modified_ids:
                return

            # 2. จัดการ Duct ที่ถูกขยับ / เปลี่ยนระดับ / ยืด-หด / หมุน / เปลี่ยนขนาด
            ducts_need_regen = []
            for mod_eid in modified_ids:
                duct = doc.GetElement(mod_eid)
                if duct is None or not eng.is_duct(duct):
                    continue
                uid = duct.UniqueId
                c_id_vals = uid_to_children.get(uid)
                if not c_id_vals and not rebuilt_this_turn:
                    rebuild_doc_cache(doc, eng=eng)
                    rebuilt_this_turn = True
                    uid_to_children = dcache["uid_to_children"]
                    id_to_uid = dcache["id_to_uid"]
                    uid_to_geom = dcache["uid_to_geom"]
                    uid_to_cfg = dcache["uid_to_cfg"]
                    c_id_vals = uid_to_children.get(uid)
                if not c_id_vals:
                    continue

                new_g = _capture_duct_geom(duct, eng)
                if not new_g:
                    continue

                valid_eids = []
                for v in c_id_vals:
                    eid = _make_eid(v)
                    if doc.GetElement(eid) is not None:
                        valid_eids.append(eid)

                if not valid_eids and not rebuilt_this_turn:
                    rebuild_doc_cache(doc, eng=eng)
                    rebuilt_this_turn = True
                    uid_to_children = dcache["uid_to_children"]
                    c_id_vals = uid_to_children.get(uid, [])
                    for v in c_id_vals:
                        eid = _make_eid(v)
                        if doc.GetElement(eid) is not None:
                            valid_eids.append(eid)

                if not valid_eids:
                    uid_to_children.pop(uid, None)
                    continue

                old_g = uid_to_geom.get(uid)
                if old_g is None:
                    ducts_need_regen.append((duct, valid_eids, new_g))
                    continue

                op0 = DB.XYZ(old_g[0][0], old_g[0][1], old_g[0][2])
                op1 = DB.XYZ(old_g[1][0], old_g[1][1], old_g[1][2])
                np0 = DB.XYZ(new_g[0][0], new_g[0][1], new_g[0][2])
                np1 = DB.XYZ(new_g[1][0], new_g[1][1], new_g[1][2])
                ow, oh = old_g[2], old_g[3]
                nw, nh = new_g[2], new_g[3]

                old_vec = op1 - op0
                new_vec = np1 - np0
                old_len = old_vec.GetLength()
                new_len = new_vec.GetLength()
                if old_len < 1e-4 or new_len < 1e-4:
                    continue

                # เช็กว่าเป็นการขยับ/เปลี่ยนระดับล้วน ๆ (Pure Translation) หรือไม่
                dir_dot = old_vec.Normalize().DotProduct(new_vec.Normalize())
                same_len = abs(new_len - old_len) <= (10.0 * eng.MM_TO_FEET)
                same_dim = (abs(nw - ow) <= 5 and abs(nh - oh) <= 5)

                if dir_dot > 0.99995 and same_len and same_dim:
                    delta = np0 - op0
                    if delta.GetLength() > (0.5 * eng.MM_TO_FEET):
                        # เลื่อน Conduits + Spacers ไปด้วยกันทันที (ถ้าหวี Host อยู่บน Duct สโลปจะตาม Duct เองอยู่แล้ว ข้ามไม่เลื่อนซ้ำ!)
                        move_col = List[DB.ElementId]()
                        duct_id_int = eng.get_id_val(duct.Id)
                        for eid in valid_eids:
                            el = doc.GetElement(eid)
                            if el is None:
                                continue
                            if isinstance(el, DB.FamilyInstance) and el.Host is not None:
                                if eng.get_id_val(el.Host.Id) == duct_id_int:
                                    continue
                            move_col.Add(eid)
                        if move_col.Count > 0:
                            DB.ElementTransformUtils.MoveElements(doc, move_col, delta)
                    uid_to_geom[uid] = new_g
                else:
                    # มีการยืด/หด/หมุน/เปลี่ยนสโลป/เปลี่ยนขนาด -> สั่ง Regenerate ใหม่ให้เป๊ะ!
                    ducts_need_regen.append((duct, valid_eids, new_g))

            # 3. Regenerate Duct ที่เปลี่ยนความยาว/มุม/ขนาด
            if ducts_need_regen:
                cfg_cache = eng.load_config_database(SCRIPT_DIR)
                rt_cache = eng.build_runtime_cache(doc, cfg_cache, include_child_map=False)
                duct_results = []
                suspend_updater()
                try:
                    for duct, valid_eids, new_g in ducts_need_regen:
                        uid = duct.UniqueId
                        sc = eng.detect_duct_system(doc, duct, rt_cache["worksets"], cfg_cache["systems"])
                        matched_cfg = eng.auto_match_duct_config(
                            doc, duct, cfg_cache, system_code=sc, saved_cfg_name=uid_to_cfg.get(uid)
                        )
                        if not matched_cfg:
                            continue
                        res = eng.generate_duct_bank_for_duct(
                            doc, duct, matched_cfg, cfg_cache, rt_cache, existing_child_ids=valid_eids
                        )
                        if not res["errors"]:
                            duct_results.append((duct, res))
                            uid_to_geom[uid] = new_g
                            uid_to_cfg[uid] = matched_cfg.get("type_name", u"")
                    if duct_results and cfg_cache["spacer_settings"].get("auto_connect_bends", True):
                        eng.connect_conduits_at_duct_bends(doc, duct_results, cfg_cache, rt_cache)
                    rebuild_doc_cache(doc, eng=eng)
                finally:
                    resume_updater()
        except Exception as ex_upd:
            # ห้ามโยน Exception หลุดออกไปขัดขวางการทำงานปกติของ Revit!
            try:
                import traceback
                _get_doc_cache(doc)["last_error"] = traceback.format_exc()
            except Exception:
                pass


def is_autofollow_enabled(doc):
    try:
        uid = get_updater_id()
        if not DB.UpdaterRegistry.IsUpdaterRegistered(uid, doc):
            return False
        return bool(DB.UpdaterRegistry.IsUpdaterEnabled(uid))
    except Exception:
        return False


def enable_autofollow(doc):
    """เปิดใช้งาน Real-Time Auto-Follow (ลงทะเบียนแบบ isOptional=True เฉพาะ Document นี้)"""
    st = _get_shared_state()
    st["suspend_depth"] = 0
    uid = get_updater_id()
    try:
        if DB.UpdaterRegistry.IsUpdaterRegistered(uid, doc):
            DB.UpdaterRegistry.UnregisterUpdater(uid, doc)
    except Exception:
        pass

    updater = P13DuctBankAutoFollowUpdater(uid)
    DB.UpdaterRegistry.RegisterUpdater(updater, doc, True)
    cat_filter = DB.ElementCategoryFilter(DB.BuiltInCategory.OST_DuctCurves)
    DB.UpdaterRegistry.AddTrigger(uid, doc, cat_filter, DB.Element.GetChangeTypeAny())
    DB.UpdaterRegistry.AddTrigger(uid, doc, cat_filter, DB.Element.GetChangeTypeElementDeletion())
    count = rebuild_doc_cache(doc)
    return count


def disable_autofollow(doc):
    """ปิดใช้งาน Real-Time Auto-Follow"""
    uid = get_updater_id()
    try:
        if DB.UpdaterRegistry.IsUpdaterRegistered(uid, doc):
            DB.UpdaterRegistry.DisableUpdater(uid)
            DB.UpdaterRegistry.UnregisterUpdater(uid, doc)
    except Exception:
        try:
            DB.UpdaterRegistry.DisableUpdater(uid)
        except Exception:
            pass
    return True
