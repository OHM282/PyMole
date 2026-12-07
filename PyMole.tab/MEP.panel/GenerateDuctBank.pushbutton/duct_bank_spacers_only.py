# -*- coding: utf-8 -*-
"""
Spacers-Only Generator (สร้างเฉพาะหวี) — P13 / PyMole
Supports BOTH:
  1. Straight Rectangular Ducts (DB.Mechanical.Duct) -> preserves existing Conduits, places Spacers only
  2. Curved / 3D Paths (ModelCurve / DetailCurve / DirectShape Curved 3D Duct Bank) -> places Zero-Twist Spacers along curve
"""

import math
import traceback

from System.Collections.Generic import List
from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

import duct_bank_engine as eng

MM_TO_FT = 1.0 / 304.8
FT_TO_MM = 304.8


class SpacerTargetSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        if elem is None:
            return False
        if eng.is_duct(elem):
            return True
        if isinstance(elem, DB.CurveElement):
            return True
        if isinstance(elem, DB.DirectShape):
            return True
        return False

    def AllowReference(self, ref, pt):
        return False


def _extract_centerline_from_directshape(ds):
    """
    Reconstruct 3D centerline points and (w_mm, h_mm) from a swept/lofted DirectShape solid
    by tracing its corner vertices from start cap to end cap.
    """
    opts = DB.Options()
    solids = []
    for g in ds.get_Geometry(opts):
        if isinstance(g, DB.Solid) and g.Volume > 0:
            solids.append(g)
    if not solids:
        return None, None, None
    sol = max(solids, key=lambda s: s.Volume)

    # Find end-cap faces: PlanarFaces with 4 edges whose area is much smaller than side faces
    rect_caps = []
    for f in sol.Faces:
        if isinstance(f, DB.PlanarFace):
            loops = f.GetEdgesAsCurveLoops()
            if loops.Count == 1 and loops[0].NumberOfCurves() == 4:
                rect_caps.append((f.Area, f))
    rect_caps.sort(key=lambda x: x[0])

    # Estimate W x H from smallest cap face
    w_mm, h_mm = 810.0, 560.0
    start_center = None
    if len(rect_caps) >= 2:
        cap0 = rect_caps[0][1]
        bb_pts = []
        for c in cap0.GetEdgesAsCurveLoops()[0]:
            bb_pts.append(c.GetEndPoint(0))
        if len(bb_pts) == 4:
            e0 = bb_pts[0].DistanceTo(bb_pts[1]) * FT_TO_MM
            e1 = bb_pts[1].DistanceTo(bb_pts[2]) * FT_TO_MM
            w_mm = max(e0, e1)
            h_mm = min(e0, e1)
            start_center = (bb_pts[0] + bb_pts[1] + bb_pts[2] + bb_pts[3]) * 0.25

    # Group all edges that are NOT cross-section ring edges (i.e. longitudinal edges)
    # Cross-section ring edges connect 4 corners in a loop; longitudinal edges connect station i to station i+1.
    # Collect all vertices grouped by clusters within 5mm, or walk face-by-face from cap0!
    if len(rect_caps) >= 2:
        cap0 = rect_caps[0][1]
        cap1 = rect_caps[1][1]
        # Walk from cap0 edges along adjacent faces? Even simpler:
        # Collect all vertices of all faces, cluster into 4-vertex cross-section rings by proximity?
        # On a lofted solid with N stations, every station ring has 4 vertices in a plane!
        # Find longitudinal edge chains starting from the 4 vertices of cap0:
        cap0_pts = [c.GetEndPoint(0) for c in cap0.GetEdgesAsCurveLoops()[0]]
        cap0_edge_keys = set()
        for c in cap0.GetEdgesAsCurveLoops()[0]:
            m = (c.GetEndPoint(0) + c.GetEndPoint(1)) * 0.5
            cap0_edge_keys.add((round(m.X, 4), round(m.Y, 4), round(m.Z, 4)))

        # Build adjacency: vertex_key -> list of (other_pt, edge_curve)
        def vkey(p):
            return (round(p.X, 4), round(p.Y, 4), round(p.Z, 4))

        # Collect all 4-vertex ring centers along the solid by BFS from cap0_pts using longitudinal edges
        adj = {}
        for edge in sol.Edges:
            crv = edge.AsCurve()
            p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
            mk = vkey((p0 + p1) * 0.5)
            if mk in cap0_edge_keys:
                continue
            # Also skip short cross-section edges whose length matches w_mm or h_mm AND lie on a planar ring?
            # Actually, longitudinal edges have length > 10mm and are NOT part of any 4-edge ring with cap0!
            adj.setdefault(vkey(p0), []).append((p1, crv))
            adj.setdefault(vkey(p1), []).append((p0, crv))

        # Trace 4 chains from cap0_pts, stepping only along edges roughly parallel to cap0.FaceNormal
        chains = [[p] for p in cap0_pts]
        visited_edges = set()
        cur_dirs = [-cap0.FaceNormal if cap0.FaceNormal.DotProduct(cap1.Origin - cap0.Origin) < 0 else cap0.FaceNormal] * 4
        for _ in range(200):
            moved = False
            for idx in range(4):
                cur_p = chains[idx][-1]
                best_nxt = None
                best_dot = 0.5
                for nxt_p, crv in adj.get(vkey(cur_p), []):
                    ek = vkey((cur_p + nxt_p) * 0.5)
                    if ek in visited_edges:
                        continue
                    dvec = (nxt_p - cur_p)
                    if dvec.GetLength() < 1e-4:
                        continue
                    dot = dvec.Normalize().DotProduct(cur_dirs[idx])
                    if dot > best_dot:
                        best_dot = dot
                        best_nxt = (nxt_p, ek, dvec.Normalize())
                if best_nxt is not None:
                    nxt_p, ek, ndir = best_nxt
                    visited_edges.add(ek)
                    chains[idx].append(nxt_p)
                    cur_dirs[idx] = ndir
                    moved = True
            if not moved:
                break

        min_len = min(len(ch) for ch in chains)
        if min_len >= 2:
            centers = []
            for k in range(min_len):
                c_pt = (chains[0][k] + chains[1][k] + chains[2][k] + chains[3][k]) * 0.25
                centers.append(c_pt)
            return centers, w_mm, h_mm

    return None, w_mm, h_mm


def _sample_polyline_frames(pts_list):
    """Compute cumulative arc lengths and upright frames (s_ft, pt, u_tan, v_lat, w_up)."""
    if len(pts_list) < 2:
        return [], 0.0
    cum = [0.0]
    for i in range(1, len(pts_list)):
        cum.append(cum[-1] + pts_list[i - 1].DistanceTo(pts_list[i]))
    total_len = cum[-1]
    return cum, total_len


def _eval_polyline_at_s(pts_list, cum, s_ft):
    if s_ft <= 0.0:
        u = (pts_list[1] - pts_list[0]).Normalize()
        pt = pts_list[0]
    elif s_ft >= cum[-1]:
        u = (pts_list[-1] - pts_list[-2]).Normalize()
        pt = pts_list[-1]
    else:
        idx = 0
        for i in range(len(cum) - 1):
            if cum[i] <= s_ft <= cum[i + 1]:
                idx = i
                break
        seg_len = max(1e-6, cum[idx + 1] - cum[idx])
        t = (s_ft - cum[idx]) / seg_len
        pt = pts_list[idx] + (pts_list[idx + 1] - pts_list[idx]) * t
        u = (pts_list[idx + 1] - pts_list[idx]).Normalize()

    v = DB.XYZ(-u.Y, u.X, 0.0)
    if v.GetLength() < 1e-6:
        v = DB.XYZ(0.0, 1.0, 0.0)
    else:
        v = v.Normalize()
    w = u.CrossProduct(v).Normalize()
    if w.Z < 0:
        w = -w
    return pt, u, v, w


def _place_curved_spacers(doc, elem, cfg, cfg_cache, rt_cache, pit_off_mm, max_sp_mm):
    """Place Spacers Only along a ModelCurve / DetailCurve / Curved DirectShape."""
    pts_list = None
    w_mm = float(cfg.get("w_mm") or cfg.get("duct_w_mm") or 810.0)
    h_mm = float(cfg.get("h_mm") or cfg.get("duct_h_mm") or 560.0)

    if isinstance(elem, DB.CurveElement):
        crv = elem.GeometryCurve
        n_samp = max(2, int(math.ceil(crv.Length * FT_TO_MM / 300.0)))
        pts_list = [crv.Evaluate(float(k) / n_samp, True) for k in range(n_samp + 1)]
    elif isinstance(elem, DB.DirectShape):
        pts_list, det_w, det_h = _extract_centerline_from_directshape(elem)
        if det_w and det_h:
            w_mm, h_mm = det_w, det_h

    if not pts_list or len(pts_list) < 2:
        return 0, u"ไม่สามารถอ่านแนวเส้นจากชิ้นงานที่เลือกได้"

    cum, total_ft = _sample_polyline_frames(pts_list)
    total_mm = total_ft * FT_TO_MM
    if total_mm < 50.0:
        return 0, u"ความยาวเส้นสั้นเกินไป"

    # Compute stations along curve
    stations_mm = []
    s0 = min(pit_off_mm, total_mm * 0.25)
    s1 = max(total_mm - pit_off_mm, total_mm * 0.75)
    if s1 <= s0 + 50.0:
        stations_mm = [total_mm * 0.5]
    else:
        span = s1 - s0
        n_div = max(1, int(math.ceil(span / max(max_sp_mm, 100.0))))
        step = span / float(n_div)
        for k in range(n_div + 1):
            stations_mm.append(s0 + k * step)

    conduit_specs = eng.expand_profile_conduits(cfg, w_mm, h_mm)
    spacer_settings = cfg_cache["spacer_settings"]
    thickness_mm = float(spacer_settings.get("default_thickness_mm", 100.0))
    w_inset = float(cfg.get("width_inset_mm", spacer_settings.get("default_width_inset_mm", 50.0)))
    t_inset = float(cfg.get("top_inset_mm", spacer_settings.get("default_top_inset_mm", 25.0)))
    align_z = eng.safe_lower(cfg.get("align_z", spacer_settings.get("align_z", "bottom_flush")))
    cut_holes = bool(spacer_settings.get("directshape_cut_holes", True))

    sys_code = cfg.get("system_code") or None
    ws_id = eng.find_workset_for_system(sys_code, rt_cache["worksets"], cfg_cache["systems"]) if sys_code else None

    placed = 0
    for smm in stations_mm:
        pt, u, v, w = _eval_polyline_at_s(pts_list, cum, smm * MM_TO_FT)

        # Build lightweight frame compatible with eng.create_directshape_spacer
        class _CurveFrame(object):
            pass

        fr = _CurveFrame()
        fr.tangent = u
        fr.u = v
        fr.v = w
        ds = eng.create_directshape_spacer(
            doc, pt, fr, w_mm, h_mm,
            thickness_mm=thickness_mm,
            conduit_specs=conduit_specs,
            cut_holes=cut_holes,
            width_inset_mm=w_inset,
            top_inset_mm=t_inset,
            align_z=align_z,
        )
        if ws_id:
            eng.set_element_workset(ds, ws_id)
        placed += 1

    return placed, u"วางหวีตามแนวโค้งสำเร็จ {} ชิ้น (ทุก @{:.0f} mm)".format(placed, max_sp_mm)


def run_spacers_only_workflow(cfg_cache, preselected=None):
    doc = revit.doc
    uidoc = revit.uidoc

    targets = list(preselected) if preselected else []
    if not targets:
        try:
            refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                SpacerTargetSelectionFilter(),
                u"เลือก Duct ตรง, เส้น Curve, หรือ Duct Bank โค้ง 3D ที่ต้องการวาง 'หวีอย่างเดียว' แล้วกด Finish"
            )
            targets = [doc.GetElement(r.ElementId) for r in refs]
        except OperationCanceledException:
            return

    if not targets:
        return

    # Pick Profile
    raw_types = cfg_cache.get("types", [])
    if not raw_types:
        forms.alert(u"ไม่พบ Profile ในคอนฟิก", title=u"Spacers Only")
        return

    display_map = {}
    labels = []
    for t in raw_types:
        lbl = u"{} — {}".format(t.get("type_name", u""), eng.get_profile_summary_badge(t))
        display_map[lbl] = t
        labels.append(lbl)

    picked_lbl = forms.SelectFromList.show(
        labels,
        title=u"เลือก Profile สำหรับสร้าง 'หวีอย่างเดียว' ({} ชิ้น)".format(len(targets)),
        button_name=u"🧱 สร้างหวีอย่างเดียว",
        multiselect=False,
    )
    if not picked_lbl:
        return
    cfg = display_map[picked_lbl]

    rt_cache = eng.build_runtime_cache(doc, cfg_cache, include_child_map=True)
    pit_off_mm, bend_off_mm, max_sp_mm = eng.resolve_spacer_spacing_rules(cfg, cfg.get("system_code"), cfg_cache)

    total_spacers = 0
    msgs = []
    t = DB.Transaction(doc, "PyMole Generate Spacers Only")
    t.Start()
    try:
        for el in targets:
            if eng.is_duct(el):
                res = eng.generate_duct_bank_for_duct(
                    doc, el, cfg, cfg_cache, rt_cache, spacers_only=True
                )
                total_spacers += res.get("spacers", 0)
                if res.get("errors"):
                    msgs.extend(res["errors"])
            else:
                cnt, msg = _place_curved_spacers(doc, el, cfg, cfg_cache, rt_cache, pit_off_mm, max_sp_mm)
                total_spacers += cnt
                msgs.append(msg)
        t.Commit()
    except Exception as ex:
        if t.HasStarted():
            t.RollBack()
        forms.alert(u"สร้างหวีไม่สำเร็จ:\n{}\n\n{}".format(eng.unicode_safe(ex), traceback.format_exc()), title=u"Spacers Only Error")
        return

    forms.alert(
        u"สร้างหวีอย่างเดียว (Spacers Only) สำเร็จ!\n\n"
        u"• เป้าหมายที่ประมวลผล: {} ชิ้น\n"
        u"• หวีที่สร้างใหม่: {} ชิ้น\n"
        u"• คงท่อ Conduit เดิมไว้ครบถ้วน".format(len(targets), total_spacers),
        title=u"Spacers Only Complete"
    )
