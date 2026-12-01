# -*- coding: utf-8 -*-
"""
P13 Duct Bank — Auto Cross-Section (1:20) & Longitudinal Enlarged Section (1:50)
Calibrated directly to CHB-SDT-ELE real production drawings (e.g. ELV-Section Zone-3 - 3.1):
- Section ViewFamilyTypes: ELV-LV-Lighting / ICT-TELECOM / MV System - Section / ELE-FIBER
- System Enlarged View Templates: PS-Section Enlarged (ELV/LV/Lighting), WS-Section Enlarged (ICT/FIBER), MV SECTION VIEW
- Cross-Section (1:20): Overall WxH (CNT-Standard) + Edge-Center-Edge Cover/Pitch chains + Center Marks + Tags + Spot Elevations
- Longitudinal Enlarged Section (1:50):
    * Auto-traces entire continuous Duct Run (Manhole-to-Manhole, including horizontal + sloped segments)
    * Horizontal non-rotating Duct Description tags (g-ANO_Duct Tag) with crisp 90-degree orthogonal elbow leaders
    * B.O.D tags & leaderless Spot Elevations (Section-Triangle Arrow Fill) on horizontal spans only
    * Manhole / Chamber tags (g-ANO_Electrical ChamberTag) + Top/Bottom Spot Elevations (leaderless)
    * Crossing Duct Bank detection & tagging (B.O.D + downward 90-degree L-leader Description)
    * 2-row bottom horizontal Chain Dimensions (segment-by-segment + total Manhole-to-Manhole span)
Compatible with IronPython 2.7 & CPython 3 on Autodesk Revit 2020 - 2026+
"""

import os
import sys
import math
import traceback

import clr
clr.AddReference("System")
from System.Collections.Generic import List

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import duct_bank_engine as eng

FEET_TO_MM = 304.8
MM_TO_FEET = 1.0 / 304.8


class DuctPickFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return eng.is_duct(elem)

    def AllowReference(self, ref, pt):
        return False


def _safe_type_name(el):
    if el is None:
        return u""
    try:
        p = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p and p.AsString():
            return p.AsString()
    except Exception:
        pass
    try:
        return el.Name or u""
    except Exception:
        return u""


def _resolve_section_vft(doc, system_code):
    """หา ViewFamilyType (Section) ให้ตรงระบบตามมาตรฐานโครงการ CHB-SDT-ELE"""
    vfts = [
        v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType).ToElements()
        if v.ViewFamily == DB.ViewFamily.Section
    ]
    if not vfts:
        return None

    sc = eng.safe_upper(system_code or u"")
    pref_map = {
        "LV": ["ELV-LV-LIGHTING", "LV", "SECTION"],
        "ELV": ["ELV-LV-LIGHTING", "ELV", "SECTION"],
        "LT": ["ELV-LV-LIGHTING", "LIGHTING", "SECTION"],
        "ICT": ["ICT-TELECOM", "ICT", "SECTION"],
        "MV-A": ["MV SYSTEM - SECTION", "MV", "SECTION"],
        "MV-B": ["MV SYSTEM - SECTION", "MV", "SECTION"],
        "FIBER": ["ELE-FIBER", "FIBER", "SECTION"],
    }
    prefs = pref_map.get(sc, ["ELV-LV-LIGHTING", "SECTION"])

    for kw in prefs:
        for v in vfts:
            nm = eng.safe_upper(_safe_type_name(v))
            if kw in nm and "CHECK" not in nm and "CHEK" not in nm and "TEMP" not in nm:
                return v
    return vfts[0]


def _get_element_phase_token(doc, elem):
    """อ่าน Phase Created ของ Duct เพื่อจับคู่ View Template (Phase 1 -> CHB1A, Phase 2 -> CHB2A, Phase 3 -> CHB3A) กันสีซีด Halftone!"""
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
        if p:
            ph_name = u""
            try:
                ph_el = doc.GetElement(p.AsElementId())
                if ph_el and ph_el.Name:
                    ph_name = eng.safe_lower(ph_el.Name)
            except Exception:
                pass
            if not ph_name:
                ph_name = eng.safe_lower(p.AsValueString() or u"")
            if "3" in ph_name:
                return "chb3a"
            if "2" in ph_name:
                return "chb2a"
            if "1" in ph_name:
                return "chb1a"
    except Exception:
        pass
    return "chb1a"


def _resolve_recommended_template(doc, system_code, mode, phase_token=None):
    """หา View Template มาตรฐานของโครงการที่ตรงทั้งระบบ (System) และ Phase (CHB1A/2A/3A) เพื่อไม่ให้โดน Filter Halftone สีซีด!"""
    vts = [
        v for v in DB.FilteredElementCollector(doc).OfClass(DB.View).ToElements()
        if v.IsTemplate and v.ViewType == DB.ViewType.Section
    ]
    if not vts:
        return None

    sc = eng.safe_upper(system_code or u"")
    pt = eng.safe_lower(phase_token or "chb1a")
    if mode == "cross":
        prefs = ["p13-cnt_trench section", "cnt_trench section", "trench section"]
    else:
        sys_key_map = {
            "ELV": ["(elv system)", "elv"],
            "LV": ["(lv system)", "lv"],
            "LT": ["(lighting system)", "lighting"],
            "ICT": ["(ict system)", "ict"],
            "FIBER": ["(fiber system)", "fiber"],
            "MV-A": ["mv section view", "mv supply a", "mv duct bank"],
            "MV-B": ["mv section view", "mv duct bank"],
        }
        sys_keys = sys_key_map.get(sc, ["(elv system)", "section enlarged"])

        # อันดับ 1: ตรงทั้ง System + Phase Token (เช่น ELV + CHB3A -> THP-Section Enlarged (ELV System)-CHB3A!)
        for sk in sys_keys:
            for vt in vts:
                nl = eng.safe_lower(vt.Name or u"")
                if sk in nl and pt in nl and "callout" not in nl and "xxx" not in nl and "working" not in nl:
                    return vt

        # อันดับ 2: ตรง System โดยไม่จำกัด Phase
        prefs = []
        for sk in sys_keys:
            prefs.append(sk)

    for p in prefs:
        for vt in vts:
            nl = eng.safe_lower(vt.Name or u"")
            if nl == p:
                return vt
    for p in prefs:
        for vt in vts:
            nl = eng.safe_lower(vt.Name or u"")
            if p in nl and "callout" not in nl and "xxx" not in nl and "working" not in nl:
                return vt
    return None


def _resolve_dim_type(doc, preferred_names):
    dts = list(DB.FilteredElementCollector(doc).OfClass(DB.DimensionType).ToElements())
    for pref in preferred_names:
        pl = eng.safe_lower(pref)
        for dt in dts:
            if "linear" not in eng.safe_lower(str(dt.StyleType)):
                continue
            if eng.safe_lower(_safe_type_name(dt)) == pl:
                return dt
    for pref in preferred_names:
        pl = eng.safe_lower(pref)
        for dt in dts:
            if "linear" not in eng.safe_lower(str(dt.StyleType)):
                continue
            if pl in eng.safe_lower(_safe_type_name(dt)):
                return dt
    return None


def _resolve_spot_type(doc, preferred_names, style_kw="spotelevation"):
    dts = list(DB.FilteredElementCollector(doc).OfClass(DB.DimensionType).ToElements())
    for pref in preferred_names:
        pl = eng.safe_lower(pref)
        for dt in dts:
            if style_kw not in eng.safe_lower(str(dt.StyleType)):
                continue
            if eng.safe_lower(_safe_type_name(dt)) == pl:
                return dt
    for pref in preferred_names:
        pl = eng.safe_lower(pref)
        for dt in dts:
            if style_kw not in eng.safe_lower(str(dt.StyleType)):
                continue
            if pl in eng.safe_lower(_safe_type_name(dt)):
                return dt
    return None


def _resolve_tag_symbol(doc, bic, fam_keywords, type_keywords, avoid_family_tokens=None):
    """หา Tag FamilySymbol โดยให้คะแนน Exact Family Name สูงกว่า Substring (เช่น g-ANO_Duct Tag ชนะ g-ANO_Duct Tag-Rotage)"""
    syms = list(
        DB.FilteredElementCollector(doc)
        .OfCategory(bic)
        .WhereElementIsElementType()
        .ToElements()
    )
    if not syms:
        return None
    avoid_l = [eng.safe_lower(x) for x in (avoid_family_tokens or [])]
    best = None
    best_sc = -1000
    for s in syms:
        fn, tn = eng.get_symbol_names(s)
        fl = eng.safe_lower(fn)
        tl = eng.safe_lower(tn)
        sc = 0
        for idx, fk in enumerate(fam_keywords):
            fkl = eng.safe_lower(fk)
            if fl == fkl:
                sc += 120 - idx * 10
                break
            elif fkl in fl:
                sc += 60 - idx * 10
                break
        for av in avoid_l:
            if av in fl:
                sc -= 50
        for idx, tk in enumerate(type_keywords):
            tkl = eng.safe_lower(tk)
            if tl == tkl:
                sc += 100 - idx * 10
                break
            elif tkl in tl:
                sc += 50 - idx * 5
                break
        if sc > best_sc:
            best_sc = sc
            best = s
    return best if best_sc > 0 else syms[0]


def _resolve_line_style(doc, preferred_keywords, skip_bracketed=False):
    """หา GraphicsStyle ของเส้น DetailCurve (เช่น CENTERLINE, Invisible, Thin)"""
    try:
        lines_cat = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
        if not lines_cat:
            return None
        subs = list(lines_cat.SubCategories)
        for kw in preferred_keywords:
            kwl = eng.safe_lower(kw)
            for sub in subs:
                nm = eng.safe_lower(sub.Name or u"")
                if skip_bracketed and nm.startswith("<"):
                    continue
                if nm == kwl or kwl in nm:
                    gs = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
                    if gs:
                        return gs
    except Exception:
        pass
    return None


def _make_unique_view_name(doc, base_name):
    existing = set()
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View).ToElements():
        try:
            existing.add(v.Name)
        except Exception:
            pass
    clean = base_name
    for ch in u"\\:{}[]|;<>?`~":
        clean = clean.replace(ch, u"-")
    if clean not in existing:
        return clean
    idx = 2
    while u"{} ({})".format(clean, idx) in existing:
        idx += 1
    return u"{} ({})".format(clean, idx)


def _find_duct_section_faces(duct, right_dir, up_dir, view=None):
    """ดึง PlanarFace ด้านซ้าย/ขวา/ล่าง/บน ของ Rectangular Duct พร้อม Reference สำหรับใส่ Dimension"""
    def _collect_from_opts(use_view):
        opts = DB.Options()
        opts.ComputeReferences = True
        if use_view and view is not None:
            opts.View = view
        else:
            opts.DetailLevel = DB.ViewDetailLevel.Fine
        geom = duct.get_Geometry(opts)
        if not geom:
            return []
        found = []

        def scan(ge):
            for gobj in ge:
                if isinstance(gobj, DB.Solid) and gobj.Volume > 1e-6:
                    for f in gobj.Faces:
                        if isinstance(f, DB.PlanarFace) and f.Reference is not None:
                            found.append(f)
                elif isinstance(gobj, DB.GeometryInstance):
                    sub = gobj.GetInstanceGeometry()
                    if sub:
                        scan(sub)

        scan(geom)
        return found

    faces = _collect_from_opts(use_view=False)
    if not faces and view is not None:
        faces = _collect_from_opts(use_view=True)
    if not faces:
        return {}

    best = {}
    for key, target_dir in [
        ("left", -right_dir),
        ("right", right_dir),
        ("bottom", -up_dir),
        ("top", up_dir),
    ]:
        cand = None
        cand_key = None
        for pf in faces:
            dot = pf.FaceNormal.DotProduct(target_dir)
            if dot > 0.80:
                proj = pf.Origin.DotProduct(target_dir)
                k = (round(proj, 3), pf.Area)
                if cand_key is None or k > cand_key:
                    cand_key = k
                    cand = pf
        if cand is not None:
            best[key] = cand
    return best


def _find_element_top_bottom_faces(elem, up_dir):
    """ดึง PlanarFace ด้านบนและพื้นล่างหลักของบ่อพัก (Manhole/Chamber) พร้อม Reference
    เลือกผิวพื้นที่ใหญ่สุดใกล้ขอบบนและขอบล่างหลัก (ข้ามหลุม Sump เล็ก ๆ ตรงกลางบ่อ เพื่อให้วาง T. และ B. ติด 100%!)
    """
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.DetailLevel = DB.ViewDetailLevel.Fine
    geom = elem.get_Geometry(opts)
    if not geom:
        return {}
    top_cands = []
    bot_cands = []

    def scan(ge):
        for gobj in ge:
            if isinstance(gobj, DB.Solid) and gobj.Volume > 1e-6:
                for f in gobj.Faces:
                    if isinstance(f, DB.PlanarFace) and f.Reference is not None and f.Area > 1.0:
                        dot = f.FaceNormal.DotProduct(up_dir)
                        if dot > 0.90:
                            top_cands.append((f.Origin.DotProduct(up_dir), f.Area, f))
                        elif dot < -0.90:
                            bot_cands.append((f.Origin.DotProduct(up_dir), f.Area, f))
            elif isinstance(gobj, DB.GeometryInstance):
                sub = gobj.GetInstanceGeometry()
                if sub:
                    scan(sub)

    scan(geom)
    res = {}
    if top_cands:
        # เอาผิวบนสุดที่พื้นที่ใหญ่ (>= 4 sq ft ถ้ามี, ไม่งั้นเอาบนสุด)
        big_top = [x for x in top_cands if x[1] >= 4.0]
        pool_t = big_top if big_top else top_cands
        pool_t.sort(key=lambda x: (round(x[0], 2), x[1]), reverse=True)
        res["top"] = pool_t[0][2]

    if bot_cands:
        # พื้นล่างหลักของบ่อพักจะมีพื้นที่ใหญ่ (>= 6 sq ft) ในขณะที่หลุม sump เล็กกว่า (~2.7 sq ft)
        big_bot = [x for x in bot_cands if x[1] >= 6.0]
        pool_b = big_bot if big_bot else bot_cands
        pool_b.sort(key=lambda x: (round(x[0], 2), -x[1]))
        res["bottom"] = pool_b[0][2]
    return res


def _find_manhole_top_bottom_edges(mh, right_dir, view=None):
    """สแกน solid.Edges ของบ่อพักโดยใช้ opts.View = sec_view (เพื่อให้ตรงกับ Detail Level ของ View Template เช่น Medium!)
    คืน dict {"top": (edge_ref, pt), "bottom": (edge_ref, pt)}
    """
    mh_tr = mh.GetTransform() if isinstance(mh, DB.FamilyInstance) else None
    mh_bb = mh.get_BoundingBox(None)
    mh_center = (mh_bb.Min + mh_bb.Max) * 0.5 if mh_bb else DB.XYZ.Zero

    def _collect_edges(use_view):
        opts = DB.Options()
        opts.ComputeReferences = True
        if use_view and view is not None:
            opts.View = view
        else:
            opts.DetailLevel = DB.ViewDetailLevel.Fine
        geom = mh.get_Geometry(opts)
        if not geom:
            return []
        found = []

        def scan(ge, acc_tr=None):
            for gobj in ge:
                if isinstance(gobj, DB.Solid) and gobj.Volume > 1e-6:
                    for e in gobj.Edges:
                        if e.Reference is None:
                            continue
                        try:
                            c = e.AsCurve()
                        except Exception:
                            continue
                        if not isinstance(c, DB.Line):
                            continue
                        p0, p1 = c.GetEndPoint(0), c.GetEndPoint(1)
                        if acc_tr is not None:
                            p0 = acc_tr.OfPoint(p0)
                            p1 = acc_tr.OfPoint(p1)
                        elif mh_bb is not None and p0.DistanceTo(mh_center) > 20.0 and mh_tr is not None:
                            p0 = mh_tr.OfPoint(p0)
                            p1 = mh_tr.OfPoint(p1)
                        dv = p1 - p0
                        elen = dv.GetLength()
                        if elen > 1.5 and abs(p1.Z - p0.Z) < 0.02 and abs(dv.Normalize().DotProduct(right_dir)) > 0.90:
                            found.append((p0.Z, elen, e.Reference, p0, p1))
                elif isinstance(gobj, DB.GeometryInstance):
                    # ใช้ GetSymbolGeometry() เพื่อให้ได้ Stable Reference ของ FamilyInstance (ไม่หลุดไป 0,0,0!)
                    sub = gobj.GetSymbolGeometry()
                    if sub:
                        inst_tr = gobj.Transform
                        next_tr = acc_tr.Multiply(inst_tr) if (acc_tr is not None and inst_tr is not None) else (inst_tr or acc_tr)
                        scan(sub, next_tr)

        scan(geom, None)
        return found

    # ใช้ Fine model geometry ก่อน (ได้พิกัด World และ Edge :26:LINEAR เป๊ะ 100%)
    horiz_edges = _collect_edges(use_view=False)
    if not horiz_edges and view is not None:
        horiz_edges = _collect_edges(use_view=True)
    if not horiz_edges:
        return {}

    def _pt_on_seg(p0, p1, frac):
        if (p1 - p0).DotProduct(right_dir) < 0:
            return p1 + ((p0 - p1) * frac)
        return p0 + ((p1 - p0) * frac)

    res = {}
    # ขอบบนสุด (ความยาวมากสุดที่ระดับบนสุด)
    top_sorted = sorted(horiz_edges, key=lambda x: (round(x[0], 2), x[1]), reverse=True)
    res["top"] = (top_sorted[0][2], _pt_on_seg(top_sorted[0][3], top_sorted[0][4], 0.72))

    # ขอบล่างหลักของบ่อ (เลือกเส้นยาว >= 2.2 ft เพื่อข้ามหลุม Sump ~1.64 ft ถ้ามี)
    main_bot = [x for x in horiz_edges if x[1] >= 2.2]
    bot_pool = main_bot if main_bot else horiz_edges
    bot_sorted = sorted(bot_pool, key=lambda x: (round(x[0], 2), -x[1]))
    res["bottom"] = (bot_sorted[0][2], _pt_on_seg(bot_sorted[0][3], bot_sorted[0][4], 0.76))
    return res


def _get_manhole_center_plane_ref(mh, right_dir):
    """ดึง Center Reference Plane จริงของบ่อพักที่ตั้งฉากกับ right_dir เพื่อให้ CNT-Standard ลากเส้นประ Center 6mm + Open Dot อัตโนมัติ!"""
    if not isinstance(mh, DB.FamilyInstance):
        return None
    try:
        tr = mh.GetTransform()
        # CenterLeftRight ตั้งฉากกับ BasisX ของ Family, CenterFrontBack ตั้งฉากกับ BasisY ของ Family
        dot_x = abs(tr.BasisX.DotProduct(right_dir))
        dot_y = abs(tr.BasisY.DotProduct(right_dir))
        order = (
            [DB.FamilyInstanceReferenceType.CenterLeftRight, DB.FamilyInstanceReferenceType.CenterFrontBack]
            if dot_x >= dot_y else
            [DB.FamilyInstanceReferenceType.CenterFrontBack, DB.FamilyInstanceReferenceType.CenterLeftRight]
        )
        for rtype in order:
            refs = list(mh.GetReferences(rtype))
            if refs:
                return refs[0]
    except Exception:
        pass
    return None


def _resolve_solid_black_filled_region_type(doc):
    for frt in DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType).ToElements():
        nm = eng.safe_lower(_safe_type_name(frt))
        if nm in ("solid black", "solid fill -black", "solid fill - black"):
            return frt
    for frt in DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType).ToElements():
        nm = eng.safe_lower(_safe_type_name(frt))
        if "black" in nm and "solid" in nm:
            return frt
    return None


def _resolve_slope_text_note_type(doc):
    tnts = list(DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType).ToElements())
    for pref in ("2.5mm arial", "2.5 mm arial", "2.0mm arial", "arial"):
        for t in tnts:
            nm = eng.safe_lower(_safe_type_name(t))
            if nm == pref:
                return t
    for t in tnts:
        nm = eng.safe_lower(_safe_type_name(t))
        if "2.5" in nm and "arial" in nm and "bold" not in nm and "red" not in nm and "blue" not in nm and "opaque" not in nm and "fill" not in nm:
            return t
    return tnts[0] if tnts else None


def _create_slope_arrow_annotation(doc, sec_view, p_start_2d, p_end_2d, duct_h_ft, right_dir, up_dir):
    """วาดสัญลักษณ์สโลป (ลูกศรชี้ลงทางลาด + หัวลูกศร Solid Black + องศา เช่น '13°' หมุนขนานแนวสโลป) ให้เหมือนแบบมาตรฐาน CHB-SDT-ELE!"""
    dx_v = p_end_2d - p_start_2d
    dx = dx_v.DotProduct(right_dir)
    dy = dx_v.DotProduct(up_dir)
    span = math.sqrt(dx * dx + dy * dy)
    if span < (800.0 * MM_TO_FEET) or abs(dx) < 1e-4:
        return False

    deg_val = abs(math.degrees(math.atan2(dy, abs(dx))))
    deg_int = int(round(deg_val))
    if deg_int < 1:
        return False

    # ทิศลูกศรชี้ลงทางลาด (downhill) เหมือนรูปตัวอย่าง 10° ← และ 13° →
    if dy <= 0:
        down_dir = ((right_dir * dx) + (up_dir * dy)).Normalize()
    else:
        down_dir = (-(right_dir * dx) - (up_dir * dy)).Normalize()

    # เวกเตอร์ตั้งฉากชี้ขึ้นเหนือผิวบนของท่อสโลป
    v_dir = sec_view.ViewDirection
    perp = v_dir.CrossProduct(down_dir).Normalize()
    if perp.DotProduct(up_dir) < 0:
        perp = -perp

    mid_slope = _project_to_view_plane(sec_view, (p_start_2d + p_end_2d) * 0.5)
    # วางเหนือผิวบนท่อสโลป 320mm
    arrow_center = mid_slope + (perp * (duct_h_ft * 0.5 + 320.0 * MM_TO_FEET))

    # ความยาวลูกศรปรับตาม Scale (ที่ 1:50 ยาว ~1100mm)
    sc_fac = max(float(sec_view.Scale or 50) / 50.0, 0.5)
    shaft_len = 1150.0 * MM_TO_FEET * sc_fac
    head_len = 300.0 * MM_TO_FEET * sc_fac
    head_half_w = 95.0 * MM_TO_FEET * sc_fac

    p_tail = arrow_center - (down_dir * (shaft_len * 0.5))
    p_tip = arrow_center + (down_dir * (shaft_len * 0.5))
    p_base = p_tip - (down_dir * head_len)

    created_any = False
    thin_style = _resolve_line_style(doc, ["thin lines", "thin", "medium"], skip_bracketed=True)

    # 1. ก้านลูกศร
    try:
        dc = doc.Create.NewDetailCurve(sec_view, DB.Line.CreateBound(p_tail, p_tip))
        if dc and thin_style is not None:
            try:
                dc.LineStyle = thin_style
            except Exception:
                pass
        created_any = True
    except Exception:
        pass

    # 2. หัวลูกศรสามเหลี่ยมสีดำทึบ (FilledRegion Solid Black)
    frt = _resolve_solid_black_filled_region_type(doc)
    p_w1 = p_base + (perp * head_half_w)
    p_w2 = p_base - (perp * head_half_w)
    if frt is not None:
        try:
            loop = DB.CurveLoop()
            loop.Append(DB.Line.CreateBound(p_tip, p_w1))
            loop.Append(DB.Line.CreateBound(p_w1, p_w2))
            loop.Append(DB.Line.CreateBound(p_w2, p_tip))
            loops = List[DB.CurveLoop]()
            loops.Add(loop)
            DB.FilledRegion.Create(doc, frt.Id, sec_view.Id, loops)
            created_any = True
        except Exception:
            # fallback เส้นหัวลูกศร
            try:
                doc.Create.NewDetailCurve(sec_view, DB.Line.CreateBound(p_tip, p_w1))
                doc.Create.NewDetailCurve(sec_view, DB.Line.CreateBound(p_tip, p_w2))
            except Exception:
                pass

    # 3. ตัวเลของศา (เช่น 13°) หมุนขนานสโลปและหันหัวอ่านได้เสมอ
    tnt = _resolve_slope_text_note_type(doc)
    if tnt is not None:
        try:
            # เวกเตอร์อ่านข้อความจากซ้ายไปขวาตามแนวสโลป (right_dir · read_dir >= 0 เสมอ เพื่อไม่ให้ตัวเลขกลับหัว!)
            read_dir = down_dir if down_dir.DotProduct(right_dir) >= 0 else -down_dir
            rot_angle = math.atan2(read_dir.DotProduct(up_dir), read_dir.DotProduct(right_dir))
            txt_pos = arrow_center + (perp * (280.0 * MM_TO_FEET * sc_fac)) - (read_dir * (180.0 * MM_TO_FEET * sc_fac))
            t_opts = DB.TextNoteOptions(tnt.Id)
            t_opts.HorizontalAlignment = DB.HorizontalTextAlignment.Center
            t_opts.Rotation = rot_angle
            DB.TextNote.Create(doc, sec_view.Id, txt_pos, u"{}\u00b0".format(deg_int), t_opts)
            created_any = True
        except Exception:
            pass

    return created_any


def _find_conduits_inside_duct(doc, duct, frame, w_mm, h_mm):
    """หา Conduits ทั้งหมดที่อยู่ภายใน Duct เส้นนี้"""
    bb = duct.get_BoundingBox(None)
    if not bb:
        return []
    pad = DB.XYZ(0.25, 0.25, 0.25)
    outline = DB.Outline(bb.Min - pad, bb.Max + pad)
    nearby = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Electrical.Conduit)
        .WherePasses(DB.BoundingBoxIntersectsFilter(outline))
        .WhereElementIsNotElementType()
        .ToElements()
    )
    half_w = (w_mm * 0.5 * MM_TO_FEET) + 0.1
    half_h = (h_mm * 0.5 * MM_TO_FEET) + 0.1
    p0 = frame.p0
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
        lu = rel.DotProduct(frame.u)
        lv = rel.DotProduct(frame.v)
        if abs(lu) <= half_w and abs(lv) <= half_h:
            found.append((c, lu, lv))
    return found


def _project_to_view_plane(sec_view, pt):
    v_orig = sec_view.Origin
    v_dir = sec_view.ViewDirection
    dist_n = (pt - v_orig).DotProduct(v_dir)
    return pt - (v_dir * dist_n)


def _create_conduit_crosshair_refs(doc, sec_view, center_on_plane, right_dir, up_dir, mark_half_ft, line_style=None):
    """สร้างเส้น Center Mark (+) เล็ก ๆ ตรงศูนย์กลางหน้าตัดท่อ Conduit บน ViewSection"""
    v_ref = None
    h_ref = None
    try:
        c_pt = _project_to_view_plane(sec_view, center_on_plane)
        ln_v = DB.Line.CreateBound(c_pt - (up_dir * mark_half_ft), c_pt + (up_dir * mark_half_ft))
        dc_v = doc.Create.NewDetailCurve(sec_view, ln_v)
        if dc_v:
            if line_style is not None:
                try:
                    dc_v.LineStyle = line_style
                except Exception:
                    pass
            v_ref = dc_v.GeometryCurve.Reference

        ln_h = DB.Line.CreateBound(c_pt - (right_dir * mark_half_ft), c_pt + (right_dir * mark_half_ft))
        dc_h = doc.Create.NewDetailCurve(sec_view, ln_h)
        if dc_h:
            if line_style is not None:
                try:
                    dc_h.LineStyle = line_style
                except Exception:
                    pass
            h_ref = dc_h.GeometryCurve.Reference
    except Exception:
        pass
    return v_ref, h_ref


def _create_invisible_vertical_tick_ref(doc, sec_view, anchor_pt, up_dir, inv_style=None):
    """สร้างเส้นอ้างอิงแนวตั้งแบบ Invisible สั้น 10mm ที่ตำแหน่งจุดหัก/ศูนย์กลางบ่อ เพื่อปัก Chain Dimension ด้านล่างอย่างแม่นยำ 100%"""
    try:
        p = _project_to_view_plane(sec_view, anchor_pt)
        half = 10.0 * MM_TO_FEET
        ln = DB.Line.CreateBound(p - (up_dir * half), p + (up_dir * half))
        dc = doc.Create.NewDetailCurve(sec_view, ln)
        if dc:
            if inv_style is not None:
                try:
                    dc.LineStyle = inv_style
                except Exception:
                    pass
            return dc.GeometryCurve.Reference
    except Exception:
        pass
    return None


def _create_invisible_horiz_tick_ref(doc, sec_view, anchor_pt, right_dir, inv_style=None):
    """สร้างเส้นอ้างอิงแนวนอนแบบ Invisible สั้น 10mm ที่ระดับขอบบน/ล่างหน้าตัดท่อสโลป (กัน Revit ฟ้อง Invalid Dimension Reference ตอน Commit!)"""
    try:
        p = _project_to_view_plane(sec_view, anchor_pt)
        half = 10.0 * MM_TO_FEET
        ln = DB.Line.CreateBound(p - (right_dir * half), p + (right_dir * half))
        dc = doc.Create.NewDetailCurve(sec_view, ln)
        if dc:
            if inv_style is not None:
                try:
                    dc.LineStyle = inv_style
                except Exception:
                    pass
            return dc.GeometryCurve.Reference
    except Exception:
        pass
    return None


class _SectionFailuresPreprocessor(DB.IFailuresPreprocessor):
    """ป้องกัน Dialog Error ค้างตอน Commit โดยลบเฉพาะ Warning และแก้ไข Reference ที่หลุดอัตโนมัติ"""
    def PreprocessFailures(self, failures_accessor):
        try:
            for fm in list(failures_accessor.GetFailureMessages()):
                sev = fm.GetSeverity()
                if sev == DB.FailureSeverity.Warning:
                    failures_accessor.DeleteWarning(fm)
                elif sev == DB.FailureSeverity.Error:
                    try:
                        if fm.HasResolutions():
                            failures_accessor.ResolveFailure(fm)
                        else:
                            failures_accessor.DeleteElements(fm.GetFailingElementIds())
                    except Exception:
                        pass
        except Exception:
            pass
        return DB.FailureProcessingResult.Continue


def _create_tag_with_elbow(doc, view, elem, tag_sym, head_pt, add_leader=True, attach_pt=None, elbow_pt=None):
    """สร้าง IndependentTag พร้อมจัด Leader หักฉาก 90° (LeaderEnd + LeaderElbow + TagHeadPosition) ให้ตรงมาตรฐาน CHB-SDT-ELE"""
    ref = DB.Reference(elem)
    tag = None
    try:
        tag = DB.IndependentTag.Create(
            doc,
            tag_sym.Id if tag_sym else DB.ElementId.InvalidElementId,
            view.Id,
            ref,
            bool(add_leader),
            DB.TagOrientation.Horizontal,
            head_pt
        )
    except Exception:
        try:
            tag = DB.IndependentTag.Create(
                doc,
                view.Id,
                ref,
                bool(add_leader),
                DB.TagMode.TM_ADDBY_CATEGORY,
                DB.TagOrientation.Horizontal,
                head_pt
            )
            if tag and tag_sym:
                try:
                    tag.ChangeTypeId(tag_sym.Id)
                except Exception:
                    pass
        except Exception:
            return None

    if tag is not None and add_leader and (attach_pt is not None or elbow_pt is not None):
        try:
            tag.LeaderEndCondition = DB.LeaderEndCondition.Free
        except Exception:
            pass
        if attach_pt is not None:
            try:
                tag.SetLeaderEnd(ref, _project_to_view_plane(view, attach_pt))
            except Exception:
                try:
                    tag.LeaderEnd = _project_to_view_plane(view, attach_pt)
                except Exception:
                    pass
        if elbow_pt is not None:
            try:
                tag.SetLeaderElbow(ref, _project_to_view_plane(view, elbow_pt))
            except Exception:
                try:
                    tag.LeaderElbow = _project_to_view_plane(view, elbow_pt)
                except Exception:
                    pass
        try:
            tag.TagHeadPosition = _project_to_view_plane(view, head_pt)
        except Exception:
            pass
    return tag


def _create_spot_elev_clean(doc, sec_view, face_obj, orig_pt, spot_type, has_leader=False, offset_dir=None):
    """สร้าง Spot Elevation แบบนั่งบนผิวตรง ๆ (hasLeader=False เหมือนแบบ CHB-SDT-ELE!) ไม่มีหางลากทับตัวท่อ
    - กรณี offset_dir ชี้ลงล่าง (Bottom Spot เช่น B. -1.350 ใต้บ่อพัก):
      ใช้เทคนิคสร้างด้วย hasLeader=True (bend/end อยู่ด้านล่าง) -> ChangeTypeId -> ปิด Leader=0 + จัด TextPosition ด้านล่าง
      เพื่อให้สามเหลี่ยมพลิกหงายชี้ขึ้น (▲) อยู่ใต้ขอบล่างของบ่อเหมือนแบบจริง 100%!
    """
    try:
        face_ref = face_obj.Reference if isinstance(face_obj, DB.Face) else face_obj
        pt_on_face = orig_pt
        if isinstance(face_obj, DB.PlanarFace):
            nrm = face_obj.FaceNormal
            dist = (orig_pt - face_obj.Origin).DotProduct(nrm)
            pt_on_face = orig_pt - (nrm * dist)
            try:
                ir = face_obj.Project(pt_on_face)
                if ir is not None and ir.XYZPoint is not None:
                    pt_on_face = ir.XYZPoint
            except Exception:
                pass
        if offset_dir is None:
            offset_dir = sec_view.UpDirection

        is_bottom_flip = (not has_leader) and (offset_dir.DotProduct(sec_view.UpDirection) < -0.5)
        sc_fac = max(float(sec_view.Scale or 50) / 50.0, 0.4)

        if is_bottom_flip:
            bend_pt = pt_on_face + (offset_dir * (240.0 * MM_TO_FEET * sc_fac))
            end_pt = bend_pt + (sec_view.RightDirection * (240.0 * MM_TO_FEET * sc_fac))
            sp = doc.Create.NewSpotElevation(sec_view, face_ref, pt_on_face, bend_pt, end_pt, pt_on_face, True)
            if sp:
                if spot_type is not None:
                    try:
                        sp.ChangeTypeId(spot_type.Id)
                    except Exception:
                        pass
                doc.Regenerate()
                try:
                    p_ldr = sp.get_Parameter(DB.BuiltInParameter.SPOT_DIM_LEADER)
                    if p_ldr and not p_ldr.IsReadOnly:
                        p_ldr.Set(0)
                except Exception:
                    pass
                try:
                    # วางข้อความใต้ฐานสามเหลี่ยมและเยื้องขวาไม่ให้ทับสามเหลี่ยม (ตรงตามรูปตัวอย่าง B. +3.767!)
                    sp.TextPosition = pt_on_face + (offset_dir * (350.0 * MM_TO_FEET * sc_fac)) + (sec_view.RightDirection * (560.0 * MM_TO_FEET * sc_fac))
                except Exception:
                    pass
            return sp

        bend_pt = pt_on_face + (offset_dir * (180.0 * MM_TO_FEET))
        end_pt = bend_pt + (sec_view.RightDirection * (180.0 * MM_TO_FEET))
        sp = doc.Create.NewSpotElevation(sec_view, face_ref, pt_on_face, bend_pt, end_pt, pt_on_face, bool(has_leader))
        if sp:
            if spot_type is not None:
                try:
                    sp.ChangeTypeId(spot_type.Id)
                except Exception:
                    pass
            try:
                p_ldr = sp.get_Parameter(DB.BuiltInParameter.SPOT_DIM_LEADER)
                if p_ldr and not p_ldr.IsReadOnly:
                    p_ldr.Set(1 if has_leader else 0)
            except Exception:
                pass
        return sp
    except Exception:
        return None


def _is_manhole_equipment(el):
    """คัดกรองเฉพาะบ่อพักจริง (Manhole / Chamber / Handhole / Pit) ไม่รวม Spacer Block หรือ Nested Family"""
    if el is None or el.Category is None:
        return False
    cid = eng.get_id_val(el.Category.Id)
    if cid != int(DB.BuiltInCategory.OST_ElectricalEquipment):
        return False
    # ตัด Nested sub-component ออก (เช่น ฝาบ่อ/บันไดที่ซ้อนอยู่ใน Family)
    if isinstance(el, DB.FamilyInstance):
        try:
            if el.SuperComponent is not None:
                return False
        except Exception:
            pass
    # ตรวจชื่อ Family / Type: ตัด Spacer Block ออก และเช็กคำว่า Chamber / Manhole / Pit / Handhole
    fn, tn = u"", u""
    try:
        sym = el.Symbol
        if sym is not None:
            fn, tn = eng.get_symbol_names(sym)
    except Exception:
        pass
    full_l = eng.safe_lower(u"{} {}".format(fn, tn))
    if any(bad in full_l for bad in ("spacer", "roxtec", "void", "collar", "bell", "ladder", "ground")):
        return False
    bb = el.get_BoundingBox(None)
    if not bb:
        return False
    dx = (bb.Max.X - bb.Min.X) * FEET_TO_MM
    dy = (bb.Max.Y - bb.Min.Y) * FEET_TO_MM
    dz = (bb.Max.Z - bb.Min.Z) * FEET_TO_MM
    if any(ok in full_l for ok in ("chamber", "manhole", "handhole", "pit", "mh", "hh", "drawpit", "pullbox")):
        return dx >= 350.0 and dy >= 350.0 and dz >= 400.0
    return dx >= 650.0 and dy >= 650.0 and dz >= 800.0


def _trace_collinear_duct_run(doc, seed_ducts):
    """ไล่ตามแนว Duct Bank ต่อเนื่องทั้งเส้น (Manhole-to-Manhole) ตามแกนระนาบเดียวกัน
    รวมทั้งช่วงแนวราบ + ช่วงสโลป + ข้อต่อหักแนวดิ่ง และตรวจจับบ่อพัก (Manhole/Chamber) หัว-ท้ายอัตโนมัติ!
    """
    first_d = seed_ducts[0]
    loc0 = first_d.Location
    p0, p1 = loc0.Curve.GetEndPoint(0), loc0.Curve.GetEndPoint(1)
    ref_horiz = DB.XYZ(p1.X - p0.X, p1.Y - p0.Y, 0.0)
    if ref_horiz.GetLength() < 1e-4:
        ref_horiz = DB.XYZ.BasisX
    else:
        ref_horiz = ref_horiz.Normalize()

    # ให้ right_dir ชี้ไปทางบวกที่อ่านง่าย (ซ้ายไปขวาในแปลน: X บวก หรือ Y บวกถ้าวิ่งเหนือ-ใต้)
    if abs(ref_horiz.X) >= abs(ref_horiz.Y):
        if ref_horiz.X < 0:
            ref_horiz = -ref_horiz
    else:
        if ref_horiz.Y < 0:
            ref_horiz = -ref_horiz

    visited_ids = set()
    queue = []
    run_ducts = []
    run_fittings = []
    run_manholes = {}

    for sd in seed_ducts:
        sid = eng.get_id_val(sd)
        if sid not in visited_ids:
            visited_ids.add(sid)
            queue.append(sd)
            run_ducts.append(sd)

    def _get_connected_elems(el):
        conns = None
        try:
            if hasattr(el, "ConnectorManager") and el.ConnectorManager:
                conns = el.ConnectorManager.Connectors
            elif hasattr(el, "MEPModel") and el.MEPModel and el.MEPModel.ConnectorManager:
                conns = el.MEPModel.ConnectorManager.Connectors
        except Exception:
            return []
        res = []
        if not conns:
            return res
        eid = eng.get_id_val(el)
        for c in conns:
            try:
                if not c.IsConnected:
                    continue
                for ref_c in c.AllRefs:
                    owner = ref_c.Owner
                    if owner is not None and eng.get_id_val(owner) != eid:
                        res.append(owner)
            except Exception:
                pass
        return res

    # BFS ไล่เชื่อมต่อไปทั้ง 2 ฝั่ง (จำกัดสูงสุด 30 ชิ้นกันหลุดยาวเกินไป)
    steps = 0
    while queue and steps < 60:
        cur = queue.pop(0)
        steps += 1
        for nb in _get_connected_elems(cur):
            nb_id = eng.get_id_val(nb)
            if nb_id in visited_ids:
                continue
            if eng.is_duct(nb):
                nloc = nb.Location
                if not isinstance(nloc, DB.LocationCurve) or not nloc.Curve:
                    continue
                np0, np1 = nloc.Curve.GetEndPoint(0), nloc.Curve.GetEndPoint(1)
                nh = DB.XYZ(np1.X - np0.X, np1.Y - np0.Y, 0.0)
                if nh.GetLength() < 1e-4:
                    continue
                nh = nh.Normalize()
                # ต้องอยู่ในแนวแปลนเดียวกัน (เบี่ยงไม่เกิน ~25°)
                if abs(nh.DotProduct(ref_horiz)) >= 0.90:
                    visited_ids.add(nb_id)
                    run_ducts.append(nb)
                    queue.append(nb)
            elif nb.Category and eng.get_id_val(nb.Category.Id) == int(DB.BuiltInCategory.OST_DuctFitting):
                visited_ids.add(nb_id)
                run_fittings.append(nb)
                queue.append(nb)
            elif _is_manhole_equipment(nb):
                visited_ids.add(nb_id)
                run_manholes[nb_id] = nb

    # ตรวจหาบ่อพัก (Manhole / Chamber) ที่ปลายแนว Duct ด้วย Spatial BoundingBox (เผื่อ Duct ไม่ได้เสียบ Connector กับบ่อโดยตรง)
    all_pts = []
    for d in run_ducts:
        c = d.Location.Curve
        all_pts.append(c.GetEndPoint(0))
        all_pts.append(c.GetEndPoint(1))

    if all_pts:
        xs = [pt.X for pt in all_pts]
        ys = [pt.Y for pt in all_pts]
        zs = [pt.Z for pt in all_pts]
        pad = DB.XYZ(6.0, 6.0, 6.0)
        outline = DB.Outline(DB.XYZ(min(xs), min(ys), min(zs)) - pad, DB.XYZ(max(xs), max(ys), max(zs)) + pad)
        eqs = (
            DB.FilteredElementCollector(doc)
            .OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment)
            .WherePasses(DB.BoundingBoxIntersectsFilter(outline))
            .WhereElementIsNotElementType()
            .ToElements()
        )
        # หาปลายเปิดของแนว (endpoint ที่ใกล้ผิวบ่อพักในระยะ <= 1200 mm)
        for eq in eqs:
            eq_id = eng.get_id_val(eq)
            if eq_id in run_manholes or not _is_manhole_equipment(eq):
                continue
            ebb = eq.get_BoundingBox(None)
            if not ebb:
                continue
            ec = (ebb.Min + ebb.Max) * 0.5
            # เช็กว่าจุดศูนย์กลางบ่ออยู่ใกล้แนวเส้นตรงของ run (ระยะขวาง <= 1.2m) และอยู่ใกล้ปลายใดปลายหนึ่งของ run_ducts
            perp_dir = ref_horiz.CrossProduct(DB.XYZ.BasisZ).Normalize()
            ref_origin = all_pts[0]
            lat_dist = abs((ec - ref_origin).DotProduct(perp_dir))
            if lat_dist > (1200.0 * MM_TO_FEET):
                continue
            # เช็กว่าสัมผัสหรือห่างจาก BoundingBox บ่อไม่เกิน 1000mm
            tol = 1000.0 * MM_TO_FEET
            for pt in all_pts:
                if (ebb.Min.X - tol <= pt.X <= ebb.Max.X + tol and
                        ebb.Min.Y - tol <= pt.Y <= ebb.Max.Y + tol and
                        ebb.Min.Z - tol <= pt.Z <= ebb.Max.Z + tol):
                    run_manholes[eq_id] = eq
                    break

    return {
        "right_dir": ref_horiz,
        "ducts": run_ducts,
        "fittings": run_fittings,
        "manholes": list(run_manholes.values()),
    }


def create_duct_bank_cross_section(doc, duct, cfg_cache, mode="cross", scale=20, apply_template_id=None, seed_ducts=None, vft_id=None, coarser_scale=100, flip_side=False):
    """
    สร้างรูปตัด Duct Bank:
    - mode == "cross": รูปตัดขวางหน้าตัด 1:20 (W×H + Edge-Center-Edge Cover/Pitch + Center Marks + Tags + Spot Elevations)
    - mode == "long":  รูปตัดตามแนวยาว Enlarged Section 1:50 แบบมาตรฐาน CHB-SDT-ELE:
      * Cut Plane อยู่ด้านข้างนอกขอบท่อและบ่อพักเสมอ (ไม่ผ่ากลางท่อ -> สี Projection ออกเต็ม 100%!)
      * รองรับเลือก Section Type (vft_id), Hide at scales coarser than (coarser_scale), และ Flip Side 180° (flip_side)
      * เติม Title on Sheet / PS_View Comments / CNT_Phase ตามมาตรฐานโครงการ
    """
    loc = duct.Location
    if not isinstance(loc, DB.LocationCurve) or not loc.Curve:
        raise ValueError(u"Duct ที่เลือกไม่มี LocationCurve")

    p0, p1 = loc.Curve.GetEndPoint(0), loc.Curve.GetEndPoint(1)
    frame = eng.DuctCoordinateFrame(p0, p1, duct=duct)
    w_mm, h_mm = eng.get_duct_dimensions_mm(duct)
    w_ft = w_mm * MM_TO_FEET
    h_ft = h_mm * MM_TO_FEET
    mid_pt = (p0 + p1) * 0.5

    worksets = eng.get_user_worksets_cache(doc)
    sys_code = eng.detect_duct_system(doc, duct, worksets, cfg_cache["systems"]) or u"ELE"
    phase_tok = _get_element_phase_token(doc, duct)

    vft = None
    if vft_id is not None and vft_id != DB.ElementId.InvalidElementId:
        vft = doc.GetElement(vft_id)
    if vft is None:
        vft = _resolve_section_vft(doc, sys_code)
    if not vft:
        raise RuntimeError(u"ไม่พบ ViewFamilyType ประเภท Section ในโปรเจกต์")

    # Resolve project standard Dimension Types, Tags, and Spot Elevation Types
    dim_std = _resolve_dim_type(doc, ["CNT-Standard (Opaque)", "CNT-Standard (Fixed - Opaque)", "Arrow - 2.5mm Arial"])
    dim_fixed = _resolve_dim_type(doc, ["CNT-Standard (Fixed - Opaque)", "CNT-Standard (Opaque)"])
    dim_ece = _resolve_dim_type(doc, ["CNT-Edge-Center-Edge (Opaque)", "CNT-Center-Center (Opaque)", "CNT-Standard (Opaque)"])

    # ใช้ g-ANO_Duct Tag (ไม่เอียงตามสโลป!) เป็นอันดับ 1 เสมอ
    tag_duct_desc_r = _resolve_tag_symbol(
        doc, DB.BuiltInCategory.OST_DuctTags,
        ["g-ano_duct tag", "duct tag"],
        ["duct description (right)", "duct description"],
        avoid_family_tokens=["rotage"]
    )
    tag_duct_desc_l = _resolve_tag_symbol(
        doc, DB.BuiltInCategory.OST_DuctTags,
        ["g-ano_duct tag", "duct tag"],
        ["duct description (left)", "duct description (right)"],
        avoid_family_tokens=["rotage"]
    )
    tag_duct_bod = _resolve_tag_symbol(
        doc, DB.BuiltInCategory.OST_DuctTags,
        ["g-ano_duct tag", "duct tag"],
        ["b.o.d"],
        avoid_family_tokens=["rotage"]
    )
    tag_cond = _resolve_tag_symbol(
        doc, DB.BuiltInCategory.OST_ConduitTags,
        ["g-ano_conduit tag", "conduit tag"],
        ["abb + size + description (right)", "abb + size + description", "standard (right)"]
    )
    tag_cond_tb = _resolve_tag_symbol(
        doc, DB.BuiltInCategory.OST_ConduitTags,
        ["g-ano_conduit tag", "conduit tag"],
        ["top + bottom", "abb + size + description + bot (left)", "top+bottom"]
    )

    # Chamber / Manhole Tag ตามระบบ
    sc_up = eng.safe_upper(sys_code)
    if sc_up in ("ICT", "FIBER"):
        mh_fam_kw = ["g-ano_electrical chamber-keck ict tag", "g-ano_electrical chambertag", "chamber"]
        mh_typ_kw = ["chamber with keck ict", "elv-lv chamber (dot)"]
    elif sc_up in ("MV-A", "MV-B"):
        mh_fam_kw = ["g-ano_mv chamber-keck tag", "g-ano_electrical chambertag", "chamber"]
        mh_typ_kw = ["chamber with keck", "elv-lv chamber (dot)"]
    else:
        mh_fam_kw = ["g-ano_electrical chambertag", "g-ano_electrical chamber-keck tag", "chamber"]
        mh_typ_kw = ["elv-lv chamber (dot)", "chamber with keck"]
    tag_chamber = _resolve_tag_symbol(doc, DB.BuiltInCategory.OST_ElectricalEquipmentTags, mh_fam_kw, mh_typ_kw)

    spot_mid_t = _resolve_spot_type(doc, ["Section-Triangle (Arrow Fill)", "Section-Triangle Top (Arrow Fill)"], "spotelevation")
    spot_top_t = _resolve_spot_type(doc, ["Section-Triangle Top (Arrow Fill)", "Section-Triangle (Arrow Fill)"], "spotelevation")
    spot_bot_t = _resolve_spot_type(doc, ["Section-Triangle Bottom (Arrow Fill)", "Section-Triangle (Arrow Fill)"], "spotelevation")

    tr = DB.Transform.Identity
    box = DB.BoundingBoxXYZ()
    up_dir = DB.XYZ.BasisZ
    run_info = None

    if mode == "cross":
        horiz_t = DB.XYZ(frame.tangent.X, frame.tangent.Y, 0.0)
        if horiz_t.GetLength() < 1e-4:
            horiz_t = DB.XYZ.BasisX
        else:
            horiz_t = horiz_t.Normalize()
        view_dir = horiz_t
        right_dir = view_dir.CrossProduct(up_dir).Normalize()

        tr.Origin = mid_pt
        tr.BasisX = right_dir
        tr.BasisY = up_dir
        tr.BasisZ = -view_dir

        pad_x = max(w_ft * 0.85, 850.0 * MM_TO_FEET)
        pad_y_bot = max(h_ft * 0.75, 700.0 * MM_TO_FEET)
        pad_y_top = max(h_ft * 0.85, 850.0 * MM_TO_FEET)
        depth_ft = min(max(frame.length * 0.25, 600.0 * MM_TO_FEET), 2200.0 * MM_TO_FEET)

        box.Transform = tr
        box.Min = DB.XYZ(-(w_ft * 0.5 + pad_x), -(h_ft * 0.5 + pad_y_bot), -depth_ft)
        box.Max = DB.XYZ(w_ft * 0.5 + pad_x, h_ft * 0.5 + pad_y_top, 0.0)
    else:
        # Longitudinal Enlarged Section (1:50): ไล่แนวต่อเนื่องทั้ง Run (Manhole-to-Manhole!)
        seeds = list(seed_ducts) if seed_ducts else [duct]
        run_info = _trace_collinear_duct_run(doc, seeds)
        right_dir = -run_info["right_dir"] if flip_side else run_info["right_dir"]
        # ใน Revit ViewSection: BasisX = Right, BasisY = Up, BasisZ = ViewDirection (ชี้เข้าหาผู้ดู)
        # มองจาก Cut Plane (Z = 0) ลึกเข้าไปในทิศ -BasisZ (ไปจนถึง Z = -back_depth)
        # ดังนั้นขยับ Origin ไปทาง +BasisZ (ด้านหน้าของบ่อและท่อ) จะทำให้ Cut Plane อยู่ด้านข้างนอกขอบท่อเสมอ (ไม่ผ่ากลางท่อ -> สี Projection ออกเต็ม 100%!)
        basis_z = right_dir.CrossProduct(up_dir).Normalize()

        # คำนวณกรอบครอบคลุมทุก Duct + Manhole ในแนว Run
        # แยก duct_z_vals ออกมาจาก mh เพื่อวาง Cut Plane + Far Clip ให้ชิดขอบข้างตัวท่อ Duct เหมือน Section 1.3!
        ref_o = mid_pt
        x_vals = []
        y_vals = []
        duct_z_vals = []

        for rd in run_info["ducts"]:
            rbb = rd.get_BoundingBox(None)
            if rbb:
                for cx in (rbb.Min.X, rbb.Max.X):
                    for cy in (rbb.Min.Y, rbb.Max.Y):
                        for cz in (rbb.Min.Z, rbb.Max.Z):
                            rel = DB.XYZ(cx, cy, cz) - ref_o
                            x_vals.append(rel.DotProduct(right_dir))
                            y_vals.append(rel.DotProduct(up_dir))
                            duct_z_vals.append(rel.DotProduct(basis_z))

        for mh in run_info["manholes"]:
            mbb = mh.get_BoundingBox(None)
            if mbb:
                for cx in (mbb.Min.X, mbb.Max.X):
                    for cy in (mbb.Min.Y, mbb.Max.Y):
                        for cz in (mbb.Min.Z, mbb.Max.Z):
                            rel = DB.XYZ(cx, cy, cz) - ref_o
                            x_vals.append(rel.DotProduct(right_dir))
                            y_vals.append(rel.DotProduct(up_dir))

        min_x, max_x = min(x_vals), max(x_vals)
        min_y, max_y = min(y_vals), max(y_vals)
        min_dz, max_dz = min(duct_z_vals), max(duct_z_vals)
        mid_x = (min_x + max_x) * 0.5
        mid_y = (min_y + max_y) * 0.5

        tr.BasisX = right_dir
        tr.BasisY = up_dir
        tr.BasisZ = basis_z

        half_span_x = (max_x - min_x) * 0.5
        half_span_y = (max_y - min_y) * 0.5
        pad_x = 2200.0 * MM_TO_FEET
        pad_y_top = 3200.0 * MM_TO_FEET   # เผื่อที่สำหรับ Tag ด้านบน + Chamber Tag
        pad_y_bot = 3200.0 * MM_TO_FEET   # เผื่อที่สำหรับ B.O.D + ท่อตัดขวาง + Chain Dim 2 แถว

        # วาง Cut Plane ชิดขอบหน้าของตัวท่อ Duct (+80mm) และมองลึกเลยขอบหลังของตัวท่อแค่ (+250mm)
        # เพื่อให้เส้นตัด Section และ Far Clip กระชับชิดตัวท่อเหมือน Section 1.3 เป๊ะ (ไม่ผ่ากลางท่อ -> สีออกเต็ม 100%!)
        front_clear = 80.0 * MM_TO_FEET
        back_clear = 250.0 * MM_TO_FEET
        cut_plane_z = max_dz + front_clear
        back_depth = (cut_plane_z - min_dz) + back_clear

        tr.Origin = ref_o + (right_dir * mid_x) + (up_dir * mid_y) + (basis_z * cut_plane_z)
        box.Transform = tr
        box.Min = DB.XYZ(-(half_span_x + pad_x), -(half_span_y + pad_y_bot), -back_depth)
        box.Max = DB.XYZ(half_span_x + pad_x, half_span_y + pad_y_top, 0.0)

    sec_view = DB.ViewSection.CreateSection(doc, vft.Id, box)
    short_code = eng.auto_match_duct_config(doc, duct, cfg_cache, system_code=sys_code)
    code_lbl = short_code.get("code") if short_code else u"{}x{}".format(w_mm, h_mm)
    mode_lbl = u"XSEC" if mode == "cross" else u"ENLARGED"
    sec_view.Name = _make_unique_view_name(doc, u"{}-{}-{}-ID{}".format(sys_code, mode_lbl, code_lbl, eng.get_id_val(duct)))

    if apply_template_id is not None and apply_template_id != DB.ElementId.InvalidElementId:
        try:
            sec_view.ViewTemplateId = apply_template_id
        except Exception:
            pass
    # ตั้ง Scale เสมอ (เพราะ View Template ของโครงการปลดติ๊ก View Scale ไว้ ทำให้ถ้าไม่ตั้งจะค้าง 1:100!)
    try:
        sec_view.Scale = int(scale)
    except Exception:
        pass
    if apply_template_id is None or apply_template_id == DB.ElementId.InvalidElementId:
        try:
            sec_view.DetailLevel = DB.ViewDetailLevel.Fine
        except Exception:
            pass
    # ตั้ง Phase ของ View ให้ตรงกับ Duct (กัน View ใหม่ไปอยู่ Phase อื่น)
    try:
        p_dph = duct.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
        p_vph = sec_view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE)
        if p_dph and p_vph and not p_vph.IsReadOnly:
            p_vph.Set(p_dph.AsElementId())
    except Exception:
        pass

    # ตั้ง Hide at scales coarser than (เช่น 1:100 เหมือน 3.1C เพื่อไม่ให้ไปโผล่รกในแปลนรวม 1:500/1:1000)
    if coarser_scale and int(coarser_scale) > 0:
        try:
            p_cs = sec_view.get_Parameter(DB.BuiltInParameter.SECTION_COARSER_SCALE_PULLDOWN_METRIC)
            if p_cs and not p_cs.IsReadOnly:
                p_cs.Set(int(coarser_scale))
        except Exception:
            pass

    # เติม Metadata มาตรฐาน CHB-SDT-ELE (Title on Sheet, PS_View Comments, CNT_Phase)
    try:
        sys_title_map = {
            "ELV": u"ELV SYSTEM",
            "LV": u"LV SYSTEM",
            "LT": u"LIGHTING SYSTEM",
            "ICT": u"ICT SYSTEM",
            "FIBER": u"FIBER SYSTEM",
            "MV-A": u"MV SYSTEM",
            "MV-B": u"MV SYSTEM",
        }
        sys_lbl = sys_title_map.get(eng.safe_upper(sys_code), u"{} SYSTEM".format(eng.safe_upper(sys_code)))
        tos = u"{} ENLARGED SECTION".format(sys_lbl) if mode == "long" else u"{} DUCT BANK CROSS-SECTION".format(sys_lbl)
        p_tos = sec_view.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
        if p_tos and not p_tos.IsReadOnly:
            p_tos.Set(tos)
        p_vc = sec_view.LookupParameter("PS_View Comments")
        if p_vc and not p_vc.IsReadOnly:
            p_vc.Set(u"{} Enlarged Section".format(eng.safe_upper(sys_code)) if mode == "long" else u"{} Cross-Section".format(eng.safe_upper(sys_code)))
        p_cp = sec_view.LookupParameter("CNT_Phase")
        if p_cp and not p_cp.IsReadOnly and phase_tok:
            p_cp.Set(phase_tok.upper())
    except Exception:
        pass

    doc.Regenerate()

    stats = {
        "view": sec_view,
        "view_name": sec_view.Name,
        "dims_created": 0,
        "tags_created": 0,
        "spots_created": 0,
        "run_ducts_count": len(run_info["ducts"]) if run_info else 1,
        "manholes_count": len(run_info["manholes"]) if run_info else 0,
        "crossing_count": 0,
        "warnings": [],
    }

    # ==================================================================
    # MODE 1: CROSS-SECTION (1:20)
    # ==================================================================
    if mode == "cross":
        faces = _find_duct_section_faces(duct, right_dir, up_dir, view=sec_view)
        conduits_info = _find_conduits_inside_duct(doc, duct, frame, w_mm, h_mm)

        def pt_on_sec(rx, ry):
            return mid_pt + (right_dir * rx) + (up_dir * ry)

        # 1A. Overall Width Dimension (ด้านบนกล่อง Duct)
        if "left" in faces and "right" in faces:
            try:
                ref_arr = DB.ReferenceArray()
                ref_arr.Append(faces["left"].Reference)
                ref_arr.Append(faces["right"].Reference)
                dim_y = (h_ft * 0.5) + (180.0 * MM_TO_FEET)
                dline = DB.Line.CreateBound(pt_on_sec(-w_ft * 0.5, dim_y), pt_on_sec(w_ft * 0.5, dim_y))
                dm = doc.Create.NewDimension(sec_view, dline, ref_arr, dim_std) if dim_std else doc.Create.NewDimension(sec_view, dline, ref_arr)
                if dm:
                    stats["dims_created"] += 1
            except Exception as ex_dw:
                stats["warnings"].append(u"Dim Width: {}".format(eng.unicode_safe(ex_dw)))

        # 1B. Overall Height Dimension (ด้านซ้ายกล่อง Duct)
        # หมายเหตุสำคัญ: ถ้าเป็นท่อสโลป ผิว top/bottom จะเอียงไม่ตั้งฉากกับระนาบ Section แนวดิ่ง
        # Revit จะฟ้อง "One or more dimension references are or have become invalid" ตอน Commit!
        # จึงต้องตรวจ |FaceNormal · view_dir| < 1e-3 ถ้าเอียงให้ใช้ Invisible horiz tick ที่ระยะตัดจริงแทน
        inv_style_x = _resolve_line_style(doc, ["invisible", "<invisible lines>", "thin"])
        cos_slope = abs(frame.tangent.DotProduct(horiz_t))
        h_cut_ft = (h_ft / cos_slope) if cos_slope > 0.2 else h_ft

        top_ref_y = None
        bot_ref_y = None
        if "top" in faces and abs(faces["top"].FaceNormal.DotProduct(view_dir)) < 1e-3:
            top_ref_y = faces["top"].Reference
        else:
            top_ref_y = _create_invisible_horiz_tick_ref(doc, sec_view, pt_on_sec(0.0, h_cut_ft * 0.5), right_dir, inv_style=inv_style_x)

        if "bottom" in faces and abs(faces["bottom"].FaceNormal.DotProduct(view_dir)) < 1e-3:
            bot_ref_y = faces["bottom"].Reference
        else:
            bot_ref_y = _create_invisible_horiz_tick_ref(doc, sec_view, pt_on_sec(0.0, -h_cut_ft * 0.5), right_dir, inv_style=inv_style_x)

        if bot_ref_y is not None and top_ref_y is not None:
            try:
                ref_arr = DB.ReferenceArray()
                ref_arr.Append(bot_ref_y)
                ref_arr.Append(top_ref_y)
                dim_x = -(w_ft * 0.5) - (180.0 * MM_TO_FEET)
                dline = DB.Line.CreateBound(pt_on_sec(dim_x, -h_cut_ft * 0.5), pt_on_sec(dim_x, h_cut_ft * 0.5))
                dm = doc.Create.NewDimension(sec_view, dline, ref_arr, dim_std) if dim_std else doc.Create.NewDimension(sec_view, dline, ref_arr)
                if dm:
                    stats["dims_created"] += 1
            except Exception as ex_dh:
                stats["warnings"].append(u"Dim Height: {}".format(eng.unicode_safe(ex_dh)))

        # 1C. Center Mark (+) กลางท่อ Conduit ทุกเส้น + Edge-Center-Edge X & Y
        cl_style = _resolve_line_style(doc, ["centerline", "center", "thin"], skip_bracketed=True)
        conduit_crosshairs = []
        for c_el, _, _ in conduits_info:
            cloc = c_el.Location
            if not isinstance(cloc, DB.LocationCurve) or not cloc.Curve:
                continue
            cp0, cp1 = cloc.Curve.GetEndPoint(0), cloc.Curve.GetEndPoint(1)
            c_vec = cp1 - cp0
            denom = c_vec.DotProduct(view_dir)
            if abs(denom) > 1e-6:
                t_hit = (mid_pt - cp0).DotProduct(view_dir) / denom
                hit_pt = cp0 + (c_vec * t_hit)
            else:
                hit_pt = (cp0 + cp1) * 0.5
            rx = (hit_pt - mid_pt).DotProduct(right_dir)
            ry = (hit_pt - mid_pt).DotProduct(up_dir)
            od_ft = 110.0 * MM_TO_FEET
            try:
                p_dia = c_el.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM) or c_el.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
                if p_dia and p_dia.AsDouble() > 0.01:
                    od_ft = p_dia.AsDouble()
            except Exception:
                pass
            mark_half = max(od_ft * 0.35, 30.0 * MM_TO_FEET)
            v_ref, h_ref = _create_conduit_crosshair_refs(doc, sec_view, pt_on_sec(rx, ry), right_dir, up_dir, mark_half, line_style=cl_style)
            conduit_crosshairs.append((c_el, rx, ry, v_ref, h_ref))

        if "left" in faces and "right" in faces and conduit_crosshairs:
            try:
                col_reps = []
                for _, rx, _, v_ref, _ in conduit_crosshairs:
                    if v_ref is None:
                        continue
                    dup_c = False
                    for ex_rx, _ in col_reps:
                        if abs(rx - ex_rx) < (25.0 * MM_TO_FEET):
                            dup_c = True
                            break
                    if not dup_c:
                        col_reps.append((rx, v_ref))
                col_reps.sort(key=lambda x: x[0])
                ref_arr = DB.ReferenceArray()
                ref_arr.Append(faces["left"].Reference)
                for _, v_ref in col_reps:
                    ref_arr.Append(v_ref)
                ref_arr.Append(faces["right"].Reference)
                if col_reps:
                    dim_y = -(h_ft * 0.5) - (180.0 * MM_TO_FEET)
                    dline = DB.Line.CreateBound(pt_on_sec(-w_ft * 0.5, dim_y), pt_on_sec(w_ft * 0.5, dim_y))
                    dm = doc.Create.NewDimension(sec_view, dline, ref_arr, dim_ece) if dim_ece else doc.Create.NewDimension(sec_view, dline, ref_arr)
                    if dm:
                        stats["dims_created"] += 1
            except Exception as ex_dx:
                stats["warnings"].append(u"Dim Pitch X: {}".format(eng.unicode_safe(ex_dx)))

        if bot_ref_y is not None and top_ref_y is not None and conduit_crosshairs:
            try:
                row_reps = []
                for _, _, ry, _, h_ref in conduit_crosshairs:
                    if h_ref is None:
                        continue
                    dup_r = False
                    for ex_ry, _ in row_reps:
                        if abs(ry - ex_ry) < (25.0 * MM_TO_FEET):
                            dup_r = True
                            break
                    if not dup_r:
                        row_reps.append((ry, h_ref))
                row_reps.sort(key=lambda x: x[0])
                ref_arr = DB.ReferenceArray()
                ref_arr.Append(bot_ref_y)
                for _, h_ref in row_reps:
                    ref_arr.Append(h_ref)
                ref_arr.Append(top_ref_y)
                if row_reps:
                    dim_x = (w_ft * 0.5) + (180.0 * MM_TO_FEET)
                    dline = DB.Line.CreateBound(pt_on_sec(dim_x, -h_cut_ft * 0.5), pt_on_sec(dim_x, h_cut_ft * 0.5))
                    dm = doc.Create.NewDimension(sec_view, dline, ref_arr, dim_ece) if dim_ece else doc.Create.NewDimension(sec_view, dline, ref_arr)
                    if dm:
                        stats["dims_created"] += 1
            except Exception as ex_dy:
                stats["warnings"].append(u"Dim Pitch Y: {}".format(eng.unicode_safe(ex_dy)))

        # 1D. Leaderless Spot Elevations (Top & Bottom)
        if "top" in faces:
            sp_t = _create_spot_elev_clean(doc, sec_view, faces["top"], pt_on_sec(0.0, h_ft * 0.5), spot_top_t, has_leader=False, offset_dir=up_dir)
            if sp_t:
                stats["spots_created"] += 1
        if "bottom" in faces:
            sp_b = _create_spot_elev_clean(doc, sec_view, faces["bottom"], pt_on_sec(0.0, -h_ft * 0.5), spot_bot_t, has_leader=False, offset_dir=-up_dir)
            if sp_b:
                stats["spots_created"] += 1

        # 1E. Tags (90° L-Leader Duct Desc, B.O.D, Conduit)
        if tag_duct_desc_r:
            att = pt_on_sec(w_ft * 0.25, h_ft * 0.5)
            elb = pt_on_sec(w_ft * 0.25, h_ft * 0.5 + 420.0 * MM_TO_FEET)
            hd = pt_on_sec(w_ft * 0.5 + 320.0 * MM_TO_FEET, h_ft * 0.5 + 420.0 * MM_TO_FEET)
            t_desc = _create_tag_with_elbow(doc, sec_view, duct, tag_duct_desc_r, hd, add_leader=True, attach_pt=att, elbow_pt=elb)
            if t_desc:
                stats["tags_created"] += 1

        if tag_duct_bod:
            t_bod = _create_tag_with_elbow(doc, sec_view, duct, tag_duct_bod, pt_on_sec(0.0, -(h_ft * 0.5) - (420.0 * MM_TO_FEET)), add_leader=False)
            if t_bod:
                stats["tags_created"] += 1

        if tag_cond and conduits_info:
            top_right_c = max(
                conduits_info,
                key=lambda x: ((x[0].Location.Curve.GetEndPoint(0) + x[0].Location.Curve.GetEndPoint(1)) * 0.5 - mid_pt).DotProduct(up_dir)
                + ((x[0].Location.Curve.GetEndPoint(0) + x[0].Location.Curve.GetEndPoint(1)) * 0.5 - mid_pt).DotProduct(right_dir)
            )[0]
            c_mid = (top_right_c.Location.Curve.GetEndPoint(0) + top_right_c.Location.Curve.GetEndPoint(1)) * 0.5
            att_c = pt_on_sec((c_mid - mid_pt).DotProduct(right_dir), (c_mid - mid_pt).DotProduct(up_dir))
            elb_c = pt_on_sec(w_ft * 0.5 + 260.0 * MM_TO_FEET, (c_mid - mid_pt).DotProduct(up_dir))
            hd_c = pt_on_sec(w_ft * 0.5 + 480.0 * MM_TO_FEET, (c_mid - mid_pt).DotProduct(up_dir))
            t_c = _create_tag_with_elbow(doc, sec_view, top_right_c, tag_cond, hd_c, add_leader=True, attach_pt=att_c, elbow_pt=elb_c)
            if t_c:
                stats["tags_created"] += 1

        return stats

    # ==================================================================
    # MODE 2: LONGITUDINAL ENLARGED SECTION (1:50 — มาตรฐาน CHB-SDT-ELE!)
    # ==================================================================
    v_orig = sec_view.Origin
    # ซิงก์ right_dir / up_dir จาก sec_view จริง 100% เพื่อไม่ให้ซ้าย-ขวากลับด้าน
    right_dir = sec_view.RightDirection
    up_dir = sec_view.UpDirection

    def pt_xy(x_val, y_val):
        return v_orig + (right_dir * x_val) + (up_dir * y_val)

    def to_xy(pt3):
        rel = pt3 - v_orig
        return rel.DotProduct(right_dir), rel.DotProduct(up_dir)

    # จัดเรียง Duct ตามแนวซ้าย -> ขวา พร้อมแยกท่อนแนวราบ vs ท่อนสโลป
    duct_entries = []
    max_top_y = -1e9
    min_bot_y = 1e9

    for rd in run_info["ducts"]:
        rloc = rd.Location
        if not isinstance(rloc, DB.LocationCurve) or not rloc.Curve:
            continue
        rp0, rp1 = rloc.Curve.GetEndPoint(0), rloc.Curve.GetEndPoint(1)
        x0, y0 = to_xy(rp0)
        x1, y1 = to_xy(rp1)
        if x1 < x0:
            rp0, rp1 = rp1, rp0
            x0, y0, x1, y1 = x1, y1, x0, y0
        _, rh_mm = eng.get_duct_dimensions_mm(rd)
        rh_ft = rh_mm * MM_TO_FEET
        span_x = abs(x1 - x0)
        dz = abs(y1 - y0)
        is_horiz = (span_x > 1e-4) and ((dz / span_x) < 0.015)
        mid_x_d = (x0 + x1) * 0.5
        mid_y_d = (y0 + y1) * 0.5
        top_y_d = max(y0, y1) + rh_ft * 0.5
        bot_y_d = min(y0, y1) - rh_ft * 0.5
        if top_y_d > max_top_y:
            max_top_y = top_y_d
        if bot_y_d < min_bot_y:
            min_bot_y = bot_y_d
        duct_entries.append({
            "duct": rd,
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "mid_x": mid_x_d, "mid_y": mid_y_d,
            "h_ft": rh_ft, "span_x": span_x,
            "is_horiz": is_horiz,
        })
    duct_entries.sort(key=lambda e: e["mid_x"])

    # ข้อมูลบ่อพัก (Manholes / Chambers) เรียงจากซ้ายไปขวา
    mh_entries = []
    for mh in run_info["manholes"]:
        mbb = mh.get_BoundingBox(None)
        if not mbb:
            continue
        mc = (mbb.Min + mbb.Max) * 0.5
        mx, _ = to_xy(mc)
        _, m_top_y = to_xy(DB.XYZ(mc.X, mc.Y, mbb.Max.Z))
        _, m_bot_y = to_xy(DB.XYZ(mc.X, mc.Y, mbb.Min.Z))
        if m_top_y > max_top_y:
            max_top_y = m_top_y
        if m_bot_y < min_bot_y:
            min_bot_y = m_bot_y
        mh_entries.append({
            "mh": mh, "cx": mx,
            "top_y": m_top_y, "bot_y": m_bot_y,
            "bb": mbb, "center": mc,
        })
    mh_entries.sort(key=lambda m: m["cx"])

    # 2A. ระดับเพดานจัดเรียง Tag ด้านบนให้เป็นแถวสวยงามระดับเดียวกัน (เหมือนแบบ 3.1C!)
    y_tag_ceiling = max_top_y + (1350.0 * MM_TO_FEET)
    y_mh_tag = max_top_y + (1150.0 * MM_TO_FEET)

    # แท็ก Duct Bank เฉพาะช่วงแนวราบที่ยาวพอและไม่ชนกล่องบ่อพัก (ถ้าช่วงราบสั้นติดบ่อ ให้แท็กกลางท่อนยาวสุดแทน!)
    horiz_entries = [e for e in duct_entries if e["is_horiz"]]
    sloped_entries = [e for e in duct_entries if not e["is_horiz"]]
    desc_targets = []
    if horiz_entries:
        last_tag_x = -1e9
        for e in horiz_entries:
            # ต้องยาว >= 3200 mm ถึงจะมีที่ว่างพอไม่ซ้อนกล่องบ่อพัก
            if e["span_x"] >= (3200.0 * MM_TO_FEET) and (e["mid_x"] - last_tag_x) >= (4500.0 * MM_TO_FEET):
                desc_targets.append(e)
                last_tag_x = e["mid_x"]
    if not desc_targets and duct_entries:
        # ถ้าท่อนแนวราบสั้นติดบ่อหมด -> วางบนท่อนยาวสุด (กลางแนวโล่ง ห่างจากกล่องบ่อทั้ง 2 ฝั่ง!)
        desc_targets = [max(duct_entries, key=lambda x: x["span_x"])]

    # ใส่ Duct Description Tag (Leader ลากขึ้นตรง 90° แล้วหักฉากแนวนอนไปฝั่งที่ว่าง ไม่ชนกล่องบ่อพัก!)
    for e in desc_targets:
        if not tag_duct_desc_l and not tag_duct_desc_r:
            continue
        att_x = e["mid_x"]
        # ถ้าจุดปักใกล้บ่อพักให้ขยับหนีห่างจากบ่อ
        for m in mh_entries:
            if abs(att_x - m["cx"]) < (2400.0 * MM_TO_FEET):
                if att_x < m["cx"]:
                    att_x = max(e["x0"] + e["span_x"] * 0.25, m["cx"] - 2600.0 * MM_TO_FEET)
                else:
                    att_x = min(e["x0"] + e["span_x"] * 0.75, m["cx"] + 2600.0 * MM_TO_FEET)
        t_ratio = (att_x - e["x0"]) / e["span_x"] if e["span_x"] > 1e-4 else 0.5
        t_ratio = max(0.15, min(0.85, t_ratio))
        att_x = e["x0"] + e["span_x"] * t_ratio
        att_y = e["y0"] + (e["y1"] - e["y0"]) * t_ratio + (e["h_ft"] * 0.5)

        # เลือกหันหางไปซ้ายหรือขวาตามฝั่งที่ห่างจากบ่อพักมากกว่า
        dist_left_mh = min([abs((att_x - 1800.0 * MM_TO_FEET) - m["cx"]) for m in mh_entries] or [9999.0])
        dist_right_mh = min([abs((att_x + 1800.0 * MM_TO_FEET) - m["cx"]) for m in mh_entries] or [9999.0])
        go_right = (dist_right_mh >= dist_left_mh)

        att_pt = pt_xy(att_x, att_y)
        elb_pt = pt_xy(att_x, y_tag_ceiling)
        if go_right and tag_duct_desc_r:
            head_pt = pt_xy(att_x + (550.0 * MM_TO_FEET), y_tag_ceiling)
            use_sym = tag_duct_desc_r
        else:
            head_pt = pt_xy(att_x - (550.0 * MM_TO_FEET), y_tag_ceiling)
            use_sym = tag_duct_desc_l or tag_duct_desc_r

        tg = _create_tag_with_elbow(
            doc, sec_view, e["duct"], use_sym, head_pt,
            add_leader=True, attach_pt=att_pt, elbow_pt=elb_pt
        )
        if tg:
            stats["tags_created"] += 1

    # (ไม่วาดเส้น/ข้อความสโลปหลอก — Revit API ไม่มี NewSpotSlope จึงเปิดคำสั่ง Spot Slope จริงให้คลิกวางได้ทันทีเมื่อมีท่อสโลป)
    stats["slopes_created"] = 0
    stats["has_sloped_duct"] = bool(sloped_entries)

    # 2B. ใส่ B.O.D Tag (แนวนอนสีชมพูใต้ท้องท่อ) + Spot Elevation (สามเหลี่ยมสีดำนั่งบนหลังท่อ ไม่มีหาง!) เฉพาะช่วงแนวราบ!
    for e in horiz_entries:
        if e["span_x"] < (700.0 * MM_TO_FEET):
            continue
        if tag_duct_bod:
            bod_pt = pt_xy(e["mid_x"], e["mid_y"] - (e["h_ft"] * 0.5) - (260.0 * MM_TO_FEET))
            tb = _create_tag_with_elbow(doc, sec_view, e["duct"], tag_duct_bod, bod_pt, add_leader=False)
            if tb:
                stats["tags_created"] += 1

        faces_d = _find_duct_section_faces(e["duct"], right_dir, up_dir, view=sec_view)
        if "top" in faces_d:
            sp_x = e["mid_x"] + min(e["span_x"] * 0.15, 650.0 * MM_TO_FEET)
            d_mid_3d = (e["duct"].Location.Curve.GetEndPoint(0) + e["duct"].Location.Curve.GetEndPoint(1)) * 0.5
            orig_top = d_mid_3d + (right_dir * (sp_x - e["mid_x"])) + (up_dir * (e["h_ft"] * 0.5))
            sp = _create_spot_elev_clean(doc, sec_view, faces_d["top"], orig_top, spot_mid_t, has_leader=False, offset_dir=up_dir)
            if sp:
                stats["spots_created"] += 1

    # 2C. แท็กบ่อพัก (Manhole / Chamber) + Spot Elevation ฝาบน T. & พื้นล่าง B. (Leaderless เหมือนรูปที่ 5!)
    for m in mh_entries:
        mh = m["mh"]
        if tag_chamber:
            att_m = pt_xy(m["cx"], m["top_y"])
            elb_m = pt_xy(m["cx"], y_mh_tag - (250.0 * MM_TO_FEET))
            hd_m = pt_xy(m["cx"], y_mh_tag)
            tm = _create_tag_with_elbow(
                doc, sec_view, mh, tag_chamber, hd_m,
                add_leader=True, attach_pt=att_m, elbow_pt=elb_m
            )
            if tm:
                stats["tags_created"] += 1

        mh_edges = _find_manhole_top_bottom_edges(mh, right_dir, view=sec_view)
        if "top" in mh_edges:
            edge_ref_t, pt_t = mh_edges["top"]
            sp_mt = _create_spot_elev_clean(doc, sec_view, edge_ref_t, pt_t, spot_top_t, has_leader=False, offset_dir=up_dir)
            if sp_mt:
                stats["spots_created"] += 1
        if "bottom" in mh_edges:
            edge_ref_b, pt_b = mh_edges["bottom"]
            sp_mb = _create_spot_elev_clean(doc, sec_view, edge_ref_b, pt_b, spot_bot_t, has_leader=False, offset_dir=-up_dir)
            if sp_mb:
                stats["spots_created"] += 1

    # 2D. ตรวจจับ & แท็กท่อตัดขวาง (Crossing Duct Banks) ที่เห็นเป็นหน้าตัดสี่เหลี่ยมในรูปตัดแนวยาว!
    run_duct_ids = set(eng.get_id_val(e["duct"]) for e in duct_entries)
    vis_ducts = DB.FilteredElementCollector(doc, sec_view.Id).OfCategory(DB.BuiltInCategory.OST_DuctCurves).WhereElementIsNotElementType().ToElements()
    crossing_entries = []
    for vd in vis_ducts:
        vid = eng.get_id_val(vd)
        if vid in run_duct_ids:
            continue
        vloc = vd.Location
        if not isinstance(vloc, DB.LocationCurve) or not vloc.Curve:
            continue
        vp0, vp1 = vloc.Curve.GetEndPoint(0), vloc.Curve.GetEndPoint(1)
        vh = DB.XYZ(vp1.X - vp0.X, vp1.Y - vp0.Y, 0.0)
        if vh.GetLength() < 1e-4:
            continue
        vh = vh.Normalize()
        # ท่อวิ่งตัดขวางแนวรูปตัด (มุมใกล้ตั้งฉากกับ right_dir)
        if abs(vh.DotProduct(right_dir)) < 0.35:
            # หาจุดตัดจริงกับระนาบ sec_view
            c_vec = vp1 - vp0
            denom = c_vec.DotProduct(sec_view.ViewDirection)
            if abs(denom) > 1e-6:
                t_hit = (v_orig - vp0).DotProduct(sec_view.ViewDirection) / denom
                hit = vp0 + (c_vec * t_hit)
            else:
                hit = (vp0 + vp1) * 0.5
            cx, cy = to_xy(hit)
            _, ch_mm = eng.get_duct_dimensions_mm(vd)
            ch_ft = ch_mm * MM_TO_FEET
            if (cy - ch_ft * 0.5) < min_bot_y:
                min_bot_y = cy - ch_ft * 0.5
            crossing_entries.append((vd, cx, cy, ch_ft))

    crossing_entries.sort(key=lambda x: x[1])
    last_cross_x = -1e9
    for vd, cx, cy, ch_ft in crossing_entries:
        if (cx - last_cross_x) < (900.0 * MM_TO_FEET):
            continue
        last_cross_x = cx
        stats["crossing_count"] += 1
        if tag_duct_bod:
            tb = _create_tag_with_elbow(doc, sec_view, vd, tag_duct_bod, pt_xy(cx, cy - ch_ft * 0.5 - 220.0 * MM_TO_FEET), add_leader=False)
            if tb:
                stats["tags_created"] += 1
        if tag_duct_desc_r:
            att_cr = pt_xy(cx, cy - ch_ft * 0.5)
            elb_cr = pt_xy(cx, cy - ch_ft * 0.5 - 850.0 * MM_TO_FEET)
            hd_cr = pt_xy(cx + 500.0 * MM_TO_FEET, cy - ch_ft * 0.5 - 850.0 * MM_TO_FEET)
            tcr = _create_tag_with_elbow(doc, sec_view, vd, tag_duct_desc_r, hd_cr, add_leader=True, attach_pt=att_cr, elbow_pt=elb_cr)
            if tcr:
                stats["tags_created"] += 1

    # 2D-2. ตรวจจับ & แท็ก Conduit เดี่ยวที่อยู่นอก Duct (เช่น ท่อ 50mm ใต้ Duct ในรูปที่ 1) ด้วย g-ANO_Conduit Tag : Top + Bottom!
    if tag_cond_tb:
        # สร้างกรอบ BoundingBox ของ Duct ทุกตัวในแนว + crossing เพื่อกรอง Conduit ที่ซ่อนอยู่ข้างใน Duct ออก
        duct_boxes_xy = []
        for vd in vis_ducts:
            vloc = vd.Location
            if not isinstance(vloc, DB.LocationCurve) or not vloc.Curve:
                continue
            vp0, vp1 = vloc.Curve.GetEndPoint(0), vloc.Curve.GetEndPoint(1)
            _, vh_mm = eng.get_duct_dimensions_mm(vd)
            vw_mm, _ = eng.get_duct_dimensions_mm(vd)
            vx0, vy0 = to_xy(vp0)
            vx1, vy1 = to_xy(vp1)
            pad_d = (max(vh_mm, vw_mm) * 0.5 + 30.0) * MM_TO_FEET
            duct_boxes_xy.append((min(vx0, vx1) - pad_d, max(vx0, vx1) + pad_d, min(vy0, vy1) - pad_d, max(vy0, vy1) + pad_d))

        vis_conduits = DB.FilteredElementCollector(doc, sec_view.Id).OfClass(DB.Electrical.Conduit).WhereElementIsNotElementType().ToElements()
        tagged_cond_pts = []
        for vc in vis_conduits:
            cloc = vc.Location
            if not isinstance(cloc, DB.LocationCurve) or not cloc.Curve:
                continue
            cp0, cp1 = cloc.Curve.GetEndPoint(0), cloc.Curve.GetEndPoint(1)
            cmid = (cp0 + cp1) * 0.5
            cx, cy = to_xy(cmid)
            # ข้าม Conduit ที่อยู่ข้างในกล่อง Duct
            inside_any = False
            for bx0, bx1, by0, by1 in duct_boxes_xy:
                if bx0 <= cx <= bx1 and by0 <= cy <= by1:
                    inside_any = True
                    break
            if inside_any:
                continue
            # ข้าม Conduit ที่ซ้ำตำแหน่งใกล้กัน (< 400mm)
            near_prev = False
            for px, py in tagged_cond_pts:
                if abs(cx - px) < (400.0 * MM_TO_FEET) and abs(cy - py) < (250.0 * MM_TO_FEET):
                    near_prev = True
                    break
            if near_prev:
                continue
            tagged_cond_pts.append((cx, cy))
            if cy < min_bot_y:
                min_bot_y = cy
            att_c = pt_xy(cx, cy)
            hd_c = pt_xy(cx, cy - (420.0 * MM_TO_FEET))
            tc = _create_tag_with_elbow(doc, sec_view, vc, tag_cond_tb, hd_c, add_leader=True, attach_pt=att_c)
            if tc:
                stats["tags_created"] += 1

    # 2E. Chain Dimension แนวนอน 2 แถวด้านล่าง พร้อมเส้น Witness ยาวขึ้นไปชิด "มุมหักจริง" ของข้อต่อ Duct Fitting และ Centerline กลางบ่อ!
    # คำนวณจุดมุมหักจริง: หาก 2 ท่อนติดกัน (duct_entries[i], duct_entries[i+1]) ห่างกัน <= 800mm (มี Duct Fitting เชื่อม)
    # ให้หาจุดตัดของขอบล่าง 2 ท่อน (True Bend Corner Intersection!) แทนการใช้ปลาย Duct ดิบที่สั้นกว่ามุมหัก!
    break_nodes = []
    for m in mh_entries:
        break_nodes.append({
            "kind": "mh",
            "x": m["cx"],
            "y_ref": m["bot_y"],
            "mh": m["mh"],
        })

    def _bot_line_2d(entry):
        # เส้นขอบล่างของท่อในระนาบ (x, y) ของ ViewSection
        dx_d = entry["x1"] - entry["x0"]
        dy_d = entry["y1"] - entry["y0"]
        L = math.sqrt(dx_d * dx_d + dy_d * dy_d)
        if L < 1e-6:
            return (entry["x0"], entry["y0"] - entry["h_ft"] * 0.5, entry["x1"], entry["y1"] - entry["h_ft"] * 0.5)
        # normal ชี้ลง (ny < 0)
        nx = dy_d / L
        ny = -dx_d / L
        if ny > 0:
            nx, ny = -nx, -ny
        off = entry["h_ft"] * 0.5
        return (entry["x0"] + nx * off, entry["y0"] + ny * off, entry["x1"] + nx * off, entry["y1"] + ny * off)

    def _intersect_2d_lines(l1, l2):
        x1, y1, x2, y2 = l1
        x3, y3, x4, y4 = l2
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(den) < 1e-6:
            return None
        px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / den
        py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / den
        return (px, py)

    raw_bends = []
    for idx_e in range(len(duct_entries)):
        e = duct_entries[idx_e]
        if idx_e == 0:
            raw_bends.append((e["x0"], e["y0"] - e["h_ft"] * 0.5))
        if idx_e + 1 < len(duct_entries):
            e_next = duct_entries[idx_e + 1]
            gap_x = e_next["x0"] - e["x1"]
            if abs(gap_x) <= (900.0 * MM_TO_FEET):
                # หาจุดตัดจริงของขอบล่าง 2 ท่อนที่จุดหักงอ!
                inter = _intersect_2d_lines(_bot_line_2d(e), _bot_line_2d(e_next))
                mid_raw_x = (e["x1"] + e_next["x0"]) * 0.5
                if inter is not None and abs(inter[0] - mid_raw_x) <= (900.0 * MM_TO_FEET):
                    raw_bends.append(inter)
                else:
                    raw_bends.append((mid_raw_x, min(e["y1"] - e["h_ft"] * 0.5, e_next["y0"] - e_next["h_ft"] * 0.5)))
            else:
                raw_bends.append((e["x1"], e["y1"] - e["h_ft"] * 0.5))
                raw_bends.append((e_next["x0"], e_next["y0"] - e_next["h_ft"] * 0.5))
        else:
            raw_bends.append((e["x1"], e["y1"] - e["h_ft"] * 0.5))

    for xv, y_bot in sorted(raw_bends, key=lambda t: t[0]):
        # ข้ามปลายท่อที่เสียบเข้าในเขตบ่อพักแล้ว (ใช้ศูนย์กลางบ่อพักแทน เหมือนแบบ 3.1C!)
        near_mh = False
        for m in mh_entries:
            m_half = max(
                abs((m["bb"].Max - m["bb"].Min).DotProduct(right_dir)) * 0.5,
                600.0 * MM_TO_FEET
            ) + (350.0 * MM_TO_FEET)
            if abs(xv - m["cx"]) <= m_half:
                near_mh = True
                break
        if near_mh:
            continue
        dup_x = False
        for bn in break_nodes:
            if abs(xv - bn["x"]) < (250.0 * MM_TO_FEET):
                # เอา y_ref ที่ต่ำกว่า (ใต้ท้องจุดหักจริง)
                if y_bot < bn["y_ref"]:
                    bn["y_ref"] = y_bot
                dup_x = True
                break
        if not dup_x:
            break_nodes.append({
                "kind": "bend",
                "x": xv,
                "y_ref": y_bot,
                "mh": None,
            })

    break_nodes.sort(key=lambda b: b["x"])

    if len(break_nodes) >= 2:
        inv_style = _resolve_line_style(doc, ["invisible", "<invisible lines>", "thin"])
        y_dim1 = min_bot_y - (1350.0 * MM_TO_FEET)
        y_dim2 = min_bot_y - (1950.0 * MM_TO_FEET)

        # สร้าง Reference ที่ทำให้ Revit ลากเส้น Witness Line ยาวขึ้นไปชิดจุดหัก และเส้นประ Centerline + Open Dot ที่ศูนย์กลางบ่อ!
        anchor_refs = []
        for bn in break_nodes:
            xv = bn["x"]
            aref = None
            if bn["kind"] == "mh" and bn["mh"] is not None:
                # ใช้ Center Reference Plane จริงของบ่อพัก -> CNT-Standard (Opaque) จะลากเส้นประ Center 6mm + Open Dot 2mm ให้อัตโนมัติ!
                aref = _get_manhole_center_plane_ref(bn["mh"], right_dir)
            if aref is None:
                # วางจุดอ้างอิง Invisible ไว้ที่ระดับใต้ท้องจุดหักจริง (y_ref - 80mm) -> CNT-Standard (Gap to Element) จะลากเส้น Witness ขึ้นไปชิดจุดหักเป๊ะ!
                y_anchor = max(bn["y_ref"] - (80.0 * MM_TO_FEET), y_dim1 + (100.0 * MM_TO_FEET))
                aref = _create_invisible_vertical_tick_ref(doc, sec_view, pt_xy(xv, y_anchor), up_dir, inv_style=inv_style)
            if aref is not None:
                anchor_refs.append((xv, aref))

        # แถวบน: ระยะแต่ละช่วง (บ่อ -> จุดหักสโลป -> ... -> บ่อถัดไป)
        if len(anchor_refs) >= 2:
            try:
                ra_row1 = DB.ReferenceArray()
                for _, aref in anchor_refs:
                    ra_row1.Append(aref)
                dline1 = DB.Line.CreateBound(pt_xy(anchor_refs[0][0], y_dim1), pt_xy(anchor_refs[-1][0], y_dim1))
                dm1 = doc.Create.NewDimension(sec_view, dline1, ra_row1, dim_std) if dim_std else doc.Create.NewDimension(sec_view, dline1, ra_row1)
                if dm1:
                    stats["dims_created"] += 1
            except Exception as ex_d1:
                stats["warnings"].append(u"Chain Dim Row1: {}".format(eng.unicode_safe(ex_d1)))

        # แถวล่าง: ระยะรวมทั้งหมดระหว่างบ่อพักหัว-ท้าย (ถ้ามี >= 3 จุดแบ่ง)
        if len(anchor_refs) >= 3:
            try:
                ra_row2 = DB.ReferenceArray()
                ra_row2.Append(anchor_refs[0][1])
                ra_row2.Append(anchor_refs[-1][1])
                dline2 = DB.Line.CreateBound(pt_xy(anchor_refs[0][0], y_dim2), pt_xy(anchor_refs[-1][0], y_dim2))
                dm2 = doc.Create.NewDimension(sec_view, dline2, ra_row2, dim_fixed or dim_std) if (dim_fixed or dim_std) else doc.Create.NewDimension(sec_view, dline2, ra_row2)
                if dm2:
                    stats["dims_created"] += 1
            except Exception as ex_d2:
                stats["warnings"].append(u"Chain Dim Total: {}".format(eng.unicode_safe(ex_d2)))

    return stats


_SECTION_DIALOG_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="P13 Auto Section &amp; Dimensioning"
        Width="560" SizeToContent="Height"
        WindowStartupLocation="CenterScreen"
        ResizeMode="NoResize"
        Background="#F8FAFC"
        FontFamily="Segoe UI">
    <Grid Margin="0">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <!-- Header -->
        <Border Grid.Row="0" Background="#0F172A" Padding="18,14">
            <StackPanel>
                <TextBlock Text="Auto Duct Bank Section &amp; Dimensioning"
                           Foreground="#FFFFFF" FontSize="15" FontWeight="SemiBold"/>
                <TextBlock x:Name="TxtSubtitle"
                           Text="Detecting Duct Bank..."
                           Foreground="#94A3B8" FontSize="12" Margin="0,3,0,0"/>
            </StackPanel>
        </Border>

        <!-- Body -->
        <StackPanel Grid.Row="1" Margin="18,14,18,10">
            <!-- 1. Mode -->
            <TextBlock Text="1. รูปแบบรูปตัด (Section Mode)" FontWeight="SemiBold" Foreground="#0F172A" FontSize="12.5" Margin="0,0,0,6"/>
            <Border Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="6" Padding="10,8" Margin="0,0,0,12">
                <StackPanel>
                    <RadioButton x:Name="RbLong" IsChecked="True" Margin="0,0,0,6"
                                 Content="Enlarged Longitudinal Section (1:50 — ตัดด้านข้างนอกขอบท่อ ไม่ผ่ากลาง + Tag/บ่อ/สโลป/Chain Dim)"/>
                    <RadioButton x:Name="RbCross"
                                 Content="Cross-Section (1:20 — รูปตัดขวางหน้าตัด WxH + Edge-Center-Edge Cover/Pitch + Tag)"/>
                </StackPanel>
            </Border>

            <!-- 2. Section Type (ViewFamilyType) -->
            <TextBlock Text="2. ชนิด Section Head / Type (ควบคุมการแสดงผลในแปลน)" FontWeight="SemiBold" Foreground="#0F172A" FontSize="12.5" Margin="0,0,0,4"/>
            <ComboBox x:Name="CmbSectionType" Height="30" Padding="8,4" Margin="0,0,0,12" FontSize="12.5"/>

            <!-- 3. View Template -->
            <TextBlock Text="3. View Template (แนะนำตรงระบบ + Phase เพื่อให้สีออกเข้มไม่ซีด)" FontWeight="SemiBold" Foreground="#0F172A" FontSize="12.5" Margin="0,0,0,4"/>
            <ComboBox x:Name="CmbTemplate" Height="30" Padding="8,4" Margin="0,0,0,12" FontSize="12.5"/>

            <!-- 4. Hide at scales coarser than & Side Cut Direction -->
            <Grid Margin="0,0,0,8">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="12"/>
                    <ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <StackPanel Grid.Column="0">
                    <TextBlock Text="4. Hide at scales coarser than" FontWeight="SemiBold" Foreground="#0F172A" FontSize="12.5" Margin="0,0,0,4"/>
                    <ComboBox x:Name="CmbCoarserScale" Height="30" Padding="8,4" FontSize="12.5"/>
                </StackPanel>
                <StackPanel Grid.Column="2">
                    <TextBlock Text="5. ด้านที่มอง (ตัดนอกขอบท่อเสมอ)" FontWeight="SemiBold" Foreground="#0F172A" FontSize="12.5" Margin="0,0,0,4"/>
                    <ComboBox x:Name="CmbSide" Height="30" Padding="8,4" FontSize="12.5"/>
                </StackPanel>
            </Grid>

            <Border Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="5" Padding="10,7" Margin="0,4,0,0">
                <TextBlock x:Name="TxtHint" TextWrapping="Wrap" Foreground="#1E40AF" FontSize="11.5"
                           Text="ระบบจะวางแนวตัด (Cut Plane) ห่างออกด้านข้างนอกขอบท่อและบ่อพัก 350mm เสมอ ไม่ผ่ากลางท่อ เพื่อให้สีระบบ (Projection Surface) ออกเต็ม 100% เหมือนแบบจริง"/>
            </Border>
        </StackPanel>

        <!-- Footer -->
        <Border Grid.Row="2" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="0,1,0,0" Padding="18,10">
            <StackPanel Orientation="Horizontal" HorizontalAlignment="Right">
                <Button x:Name="BtnCancel" Content="ยกเลิก" Width="90" Height="32" Margin="0,0,8,0"
                        Background="#FFFFFF" BorderBrush="#CBD5E1" Foreground="#334155" FontWeight="SemiBold"/>
                <Button x:Name="BtnCreate" Content="สร้างรูปตัดทันที" Width="140" Height="32"
                        Background="#0284C7" BorderBrush="#0284C7" Foreground="#FFFFFF" FontWeight="SemiBold"/>
            </StackPanel>
        </Border>
    </Grid>
</Window>
"""


def _show_auto_section_dialog(doc, target_duct, sys_code, phase_tok):
    """เปิดหน้าต่าง WPF เดียวจบสำหรับตั้งค่า Section Mode, Section Type, View Template, Hide at scales, และด้านที่มอง"""
    import clr
    clr.AddReference("PresentationFramework")
    clr.AddReference("PresentationCore")
    clr.AddReference("WindowsBase")
    from System.Windows.Markup import XamlReader

    win = XamlReader.Parse(_SECTION_DIALOG_XAML)
    txt_sub = win.FindName("TxtSubtitle")
    rb_long = win.FindName("RbLong")
    rb_cross = win.FindName("RbCross")
    cmb_vft = win.FindName("CmbSectionType")
    cmb_tpl = win.FindName("CmbTemplate")
    cmb_cs = win.FindName("CmbCoarserScale")
    cmb_side = win.FindName("CmbSide")
    btn_ok = win.FindName("BtnCreate")
    btn_cancel = win.FindName("BtnCancel")

    w_mm, h_mm = eng.get_duct_dimensions_mm(target_duct)
    txt_sub.Text = u"Duct ID {}  |  ขนาด {}x{} mm  |  ระบบ: {}  |  Phase: {}".format(
        eng.get_id_val(target_duct), w_mm, h_mm, sys_code, phase_tok.upper()
    )

    # Populate ALL Section ViewFamilyTypes in project (recommended first!)
    all_vfts = [
        v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType).ToElements()
        if v.ViewFamily == DB.ViewFamily.Section
    ]
    rec_vft = _resolve_section_vft(doc, sys_code)
    rec_vft_id = eng.get_id_val(rec_vft) if rec_vft else -1

    vft_entries = []
    if rec_vft is not None:
        vft_entries.append((u"⭐ {}  [แนะนำตรงระบบ {}]".format(_safe_type_name(rec_vft), sys_code), rec_vft.Id))
    for v in sorted(all_vfts, key=lambda x: _safe_type_name(x).lower()):
        if eng.get_id_val(v) == rec_vft_id:
            continue
        nm = _safe_type_name(v)
        tag_note = u"  (เช็กงาน / ไม่โผล่ในแปลนส่งแบบ)" if ("temp" in nm.lower() or "check" in nm.lower() or "chek" in nm.lower()) else u""
        vft_entries.append((u"{}{}".format(nm, tag_note), v.Id))

    for lbl, _ in vft_entries:
        cmb_vft.Items.Add(lbl)
    if vft_entries:
        cmb_vft.SelectedIndex = 0

    # Populate View Templates (dynamically updates default when switching Long <-> Cross!)
    all_sec_tpls = sorted(
        [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View).ToElements()
         if v.IsTemplate and v.ViewType == DB.ViewType.Section],
        key=lambda x: (x.Name or u"").lower()
    )
    tpl_entries_holder = [[]]

    def _populate_templates(mode_code):
        cmb_tpl.Items.Clear()
        rec_vt = _resolve_recommended_template(doc, sys_code, mode_code, phase_token=phase_tok)
        rec_vt_id = eng.get_id_val(rec_vt) if rec_vt else -1
        entries = []
        if rec_vt is not None:
            entries.append((u"⭐ {}  [แนะนำ {}/{}]".format(rec_vt.Name, sys_code, phase_tok.upper()), rec_vt.Id))
        entries.append((u"(ไม่ใช้ View Template — ตั้ง Fine Detail พื้นฐาน)", None))
        for vt in all_sec_tpls:
            if eng.get_id_val(vt) == rec_vt_id:
                continue
            entries.append((u"{}  (1:{})".format(vt.Name, vt.Scale), vt.Id))
        tpl_entries_holder[0] = entries
        for lbl, _ in entries:
            cmb_tpl.Items.Add(lbl)
        cmb_tpl.SelectedIndex = 0

    _populate_templates("long")

    # Populate Hide at scales coarser than
    cs_entries = [
        (u"1 : 100  (แนะนำ — เหมือน 3.1C โผล่เฉพาะแปลนขยาย)", 100),
        (u"1 : 50", 50),
        (u"1 : 200", 200),
        (u"1 : 500", 500),
        (u"1 : 1000", 1000),
        (u"1 : 5000  (โผล่ทุกสเกล)", 5000),
    ]
    for lbl, _ in cs_entries:
        cmb_cs.Items.Add(lbl)
    cmb_cs.SelectedIndex = 0

    # Populate Side Cut Direction
    side_entries = [
        (u"ฝั่งปกติ (มองด้านข้างนอกขอบท่อ)", False),
        (u"สลับฝั่งมอง 180° (Flip Side)", True),
    ]
    for lbl, _ in side_entries:
        cmb_side.Items.Add(lbl)
    cmb_side.SelectedIndex = 0

    def _on_mode_changed(sender, args):
        is_cross = bool(rb_cross.IsChecked)
        _populate_templates("cross" if is_cross else "long")
        cmb_side.IsEnabled = not is_cross

    rb_long.Checked += _on_mode_changed
    rb_cross.Checked += _on_mode_changed

    result = [None]

    def _on_ok(sender, args):
        m_code = "cross" if bool(rb_cross.IsChecked) else "long"
        vft_idx = cmb_vft.SelectedIndex if cmb_vft.SelectedIndex >= 0 else 0
        tpl_idx = cmb_tpl.SelectedIndex if cmb_tpl.SelectedIndex >= 0 else 0
        cs_idx = cmb_cs.SelectedIndex if cmb_cs.SelectedIndex >= 0 else 0
        side_idx = cmb_side.SelectedIndex if cmb_side.SelectedIndex >= 0 else 0
        result[0] = {
            "mode": m_code,
            "scale": 20 if m_code == "cross" else 50,
            "vft_id": vft_entries[vft_idx][1] if vft_entries else None,
            "vft_name": vft_entries[vft_idx][0] if vft_entries else u"",
            "tpl_id": tpl_entries_holder[0][tpl_idx][1] if tpl_entries_holder[0] else None,
            "coarser_scale": cs_entries[cs_idx][1],
            "flip_side": side_entries[side_idx][1],
        }
        win.DialogResult = True
        win.Close()

    def _on_cancel(sender, args):
        win.DialogResult = False
        win.Close()

    btn_ok.Click += _on_ok
    btn_cancel.Click += _on_cancel
    win.ShowDialog()
    return result[0]


def run_auto_section_workflow(cfg_cache):
    doc = revit.doc
    uidoc = revit.uidoc

    # 1. รับ Duct ที่เลือกไว้ หรือให้คลิกเลือก 1 เส้น
    sel_ducts = [
        doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()
        if eng.is_duct(doc.GetElement(eid))
    ]
    if not sel_ducts:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                DuctPickFilter(),
                "คลิกเลือก Duct 1 เส้น (ถ้ารูปตัดแนวยาว ระบบจะไล่ตามแนวต่อเนื่องทั้งบ่อถึงบ่อให้อัตโนมัติ)"
            )
            if ref:
                el = doc.GetElement(ref.ElementId)
                if eng.is_duct(el):
                    sel_ducts = [el]
        except OperationCanceledException:
            return
        except Exception as ex_pick:
            forms.alert(u"ยกเลิกการเลือก: {}".format(eng.unicode_safe(ex_pick)), title=u"แจ้งเตือน")
            return

    if not sel_ducts:
        return

    target_duct = sel_ducts[0]
    worksets = eng.get_user_worksets_cache(doc)
    sys_code = eng.detect_duct_system(doc, target_duct, worksets, cfg_cache["systems"]) or u"ELE"
    phase_tok = _get_element_phase_token(doc, target_duct)

    # 2. เปิดหน้าต่าง WPF ตั้งค่ารูปตัด (เลือก Mode / Section Type / View Template / Hide at scales / Side)
    opts_ui = _show_auto_section_dialog(doc, target_duct, sys_code, phase_tok)
    if not opts_ui:
        return

    mode_code = opts_ui["mode"]
    scale_val = opts_ui["scale"]
    tpl_id = opts_ui["tpl_id"]
    vft_id = opts_ui["vft_id"]
    coarser_scale = opts_ui["coarser_scale"]
    flip_side = opts_ui["flip_side"]

    t = DB.Transaction(doc, "P13 Auto Duct Bank Section & Dimensioning")
    try:
        fopts = t.GetFailureHandlingOptions()
        fopts.SetFailuresPreprocessor(_SectionFailuresPreprocessor())
        t.SetFailureHandlingOptions(fopts)
    except Exception:
        pass
    t.Start()
    try:
        res = create_duct_bank_cross_section(
            doc, target_duct, cfg_cache,
            mode=mode_code, scale=scale_val, apply_template_id=tpl_id,
            seed_ducts=sel_ducts, vft_id=vft_id,
            coarser_scale=coarser_scale, flip_side=flip_side
        )
        t.Commit()
    except Exception as ex:
        t.RollBack()
        forms.alert(
            u"❌ สร้างรูปตัดไม่สำเร็จ:\n{}\n\n{}".format(eng.unicode_safe(ex), traceback.format_exc()),
            title=u"Auto Section Error"
        )
        return

    try:
        uidoc.ActiveView = res["view"]
    except Exception:
        pass

    if mode_code == "long":
        msg = (
            u"✅ สร้าง Enlarged Longitudinal Section (1:50) เรียบร้อยแล้ว!\n\n"
            u"• ชื่อ View: {}\n"
            u"• Section Type: {} (Hide coarser than 1:{})\n"
            u"• แนว Duct ที่ไล่เชื่อมอัตโนมัติ: {} ท่อน | บ่อพัก: {} บ่อ | ท่อตัดขวาง: {} จุด\n"
            u"• Chain Dimensions ด้านล่าง: {} แถว (มีเส้น Witness + Centerline กลางบ่อ)\n"
            u"• Tags (หักฉาก 90° / B.O.D / บ่อพัก / ท่อตัดขวาง): {} ตัว\n"
            u"• Spot Elevations (ท่อราบ + ฝา/พื้นบ่อ T./B.): {} ตัว\n"
        ).format(
            res["view_name"], opts_ui["vft_name"], coarser_scale,
            res["run_ducts_count"], res["manholes_count"],
            res["crossing_count"], res["dims_created"], res["tags_created"],
            res["spots_created"]
        )
    else:
        msg = (
            u"✅ สร้าง Cross-Section (1:20) เรียบร้อยแล้ว!\n\n"
            u"• ชื่อ View: {}\n"
            u"• Section Type: {} (Hide coarser than 1:{})\n"
            u"• Dimensions ที่สร้าง: {} เส้น (W×H + Edge-Center-Edge)\n"
            u"• Tags ที่สร้าง: {} ตัว (Duct / B.O.D / Conduit)\n"
            u"• Spot Elevations: {} ตัว\n"
        ).format(
            res["view_name"], opts_ui["vft_name"], coarser_scale,
            res["dims_created"], res["tags_created"], res["spots_created"]
        )

    if res["warnings"]:
        msg += u"\n⚠️ หมายเหตุ:\n" + u"\n".join(res["warnings"][:3])
    forms.alert(msg, title=u"Auto Section สำเร็จ")

    # ถ้าเป็นรูปตัดแนวยาวที่มีท่อสโลป -> เปิดคำสั่ง Spot Slope จริงของ Revit (Arrow With Tag) รอไว้ให้คลิกวางบนท่อสโลปได้ทันที!
    if mode_code == "long" and res.get("has_sloped_duct"):
        try:
            cmd_id = UI.RevitCommandId.LookupPostableCommandId(UI.PostableCommand.SpotSlope)
            if cmd_id is not None:
                uidoc.Application.PostCommand(cmd_id)
        except Exception:
            pass
