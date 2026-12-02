# -*- coding: utf-8 -*-
"""
Auto Obstacle-Avoidance Duct Bank Router (P13 / PyMole)
- Pick Start & End Manholes (Electrical Equipment)
- Scan obstacles in Active Model + Loaded Revit Links (Pipes, Framing, Foundations, Ducts, Trays, Generic)
- 3-Tier Evaluation (<= Max Angle, e.g. 22.5 deg):
    1. Shallowest Vertical Drop (Min Cover)
    2. Horizontal Bypass (Left/Right <= Max Angle) keeping Manholes shallow
    3. Shallowest Feasible Entry Elevation (จ่อเข้าที่ระดับตื้นสุดเท่าที่จะทำได้ เพื่อให้บ่อตื้นที่สุด)
- Live 2D Longitudinal (S-Z) + Plan (S-Lat) Preview Canvas
- Creates Rectangular Duct segments + Elbows + Conduits + Spacers via duct_bank_engine
"""

import os
import math
import heapq
import traceback

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Xml")

import System
from System.IO import StringReader
from System.Xml import XmlReader
from System.Windows import Thickness, Point
from System.Windows.Markup import XamlReader
from System.Windows.Controls import Canvas, TextBlock
from System.Windows.Shapes import Line as WpfLine, Rectangle as WpfRect, Polygon as WpfPolygon
from System.Windows.Media import Brushes, SolidColorBrush, Color as WpfColor, DoubleCollection

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

import duct_bank_engine as eng

MM_TO_FT = 1.0 / 304.8
FT_TO_MM = 304.8


class ManholeSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        try:
            return (
                elem is not None
                and elem.Category is not None
                and eng.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_ElectricalEquipment)
            )
        except Exception:
            return False

    def AllowReference(self, ref, pt):
        return False


def _wpf_brush(r, g, b, a=255):
    br = SolidColorBrush(WpfColor.FromArgb(a, r, g, b))
    br.Freeze()
    return br


def _get_mh_name(mh):
    for pname in ("CNT_Number", "Mark"):
        p = mh.LookupParameter(pname)
        if p and p.HasValue:
            s = (p.AsString() or u"").strip()
            if s:
                return s
    return u"MH#{}".format(eng.get_id_val(mh.Id))


def _get_mh_geom(doc, mh):
    """Return center XYZ, top_z_mm, bot_z_mm, and bounding box corners."""
    loc = mh.Location
    pt = loc.Point if hasattr(loc, "Point") else None
    bb = mh.get_BoundingBox(None)
    if pt is None and bb is not None:
        pt = (bb.Min + bb.Max) * 0.5
    if bb is not None:
        top_z_mm = bb.Max.Z * FT_TO_MM
        bot_z_mm = bb.Min.Z * FT_TO_MM
    else:
        top_z_mm = pt.Z * FT_TO_MM
        bot_z_mm = top_z_mm - 1500.0
    return pt, top_z_mm, bot_z_mm, bb


def _project_bb_to_corridor(bb, trf, origin, u, v):
    """Project transformed BoundingBoxXYZ 8 corners onto (s_mm, lat_mm, z_mm)."""
    mn, mx = bb.Min, bb.Max
    xs = (mn.X, mx.X)
    ys = (mn.Y, mx.Y)
    zs = (mn.Z, mx.Z)
    s_min = 1e12
    s_max = -1e12
    l_min = 1e12
    l_max = -1e12
    z_min = 1e12
    z_max = -1e12
    for x in xs:
        for y in ys:
            for z in zs:
                p = DB.XYZ(x, y, z)
                if trf is not None:
                    p = trf.OfPoint(p)
                d = p - origin
                s = (d.X * u.X + d.Y * u.Y) * FT_TO_MM
                lat = (d.X * v.X + d.Y * v.Y) * FT_TO_MM
                zm = p.Z * FT_TO_MM
                if s < s_min: s_min = s
                if s > s_max: s_max = s
                if lat < l_min: l_min = lat
                if lat > l_max: l_max = lat
                if zm < z_min: z_min = zm
                if zm > z_max: z_max = zm
    return s_min, s_max, l_min, l_max, z_min, z_max


def _wall_offset_along_u(mh, origin, u, v):
    """Find outer wall coordinate along u (distance from MH center to face toward corridor)."""
    bb = mh.get_BoundingBox(None)
    if bb is None:
        return 500.0
    # Use CNT_Length / CNT_Width if available for tighter wall face, else BB
    p_len = mh.LookupParameter("CNT_Length")
    p_wid = mh.LookupParameter("CNT_Width")
    if p_len and p_wid and p_len.HasValue and p_wid.HasValue:
        trf = mh.GetTransform()
        lx = trf.BasisX
        ly = trf.BasisY
        hl = p_len.AsDouble() * FT_TO_MM * 0.5
        hw = p_wid.AsDouble() * FT_TO_MM * 0.5
        p_wt = mh.LookupParameter("Wall_Thk")
        wt = (p_wt.AsDouble() * FT_TO_MM) if (p_wt and p_wt.HasValue) else 150.0
        half_u = abs(lx.X * u.X + lx.Y * u.Y) * (hl + wt) + abs(ly.X * u.X + ly.Y * u.Y) * (hw + wt)
        if half_u > 100.0:
            return half_u
    s_min, s_max, _, _, _, _ = _project_bb_to_corridor(bb, None, origin, u, v)
    return max(abs(s_min), abs(s_max))


def _extract_curve_obstacle(el, trf, origin, u, v):
    """Tighter projection for linear MEPCurve / Framing so diagonal pipes don't inflate."""
    lc = el.Location
    if not isinstance(lc, DB.LocationCurve) or lc.Curve is None:
        return None
    p0 = lc.Curve.GetEndPoint(0)
    p1 = lc.Curve.GetEndPoint(1)
    if trf is not None:
        p0 = trf.OfPoint(p0)
        p1 = trf.OfPoint(p1)
    # Radius / half-size
    rad_mm = 100.0
    for bip in (
        DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER,
        DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM,
        DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM,
    ):
        p = el.get_Parameter(bip)
        if p and p.HasValue and p.AsDouble() > 0:
            rad_mm = p.AsDouble() * FT_TO_MM * 0.5
            break
    else:
        pw = el.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM) or el.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
        ph = el.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM) or el.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM)
        if pw and ph and pw.HasValue and ph.HasValue:
            rad_mm = max(pw.AsDouble(), ph.AsDouble()) * FT_TO_MM * 0.5

    d0 = p0 - origin
    d1 = p1 - origin
    s0 = (d0.X * u.X + d0.Y * u.Y) * FT_TO_MM
    s1 = (d1.X * u.X + d1.Y * u.Y) * FT_TO_MM
    l0 = (d0.X * v.X + d0.Y * v.Y) * FT_TO_MM
    l1 = (d1.X * v.X + d1.Y * v.Y) * FT_TO_MM
    z0 = p0.Z * FT_TO_MM
    z1 = p1.Z * FT_TO_MM

    # Sample 5 points along segment if it crosses corridor laterally so crossing pipe has tight s-span
    s_min = min(s0, s1) - rad_mm
    s_max = max(s0, s1) + rad_mm
    l_min = min(l0, l1) - rad_mm
    l_max = max(l0, l1) + rad_mm
    z_min = min(z0, z1) - rad_mm
    z_max = max(z0, z1) + rad_mm
    return {
        "kind": "segment",
        "s0": s0, "l0": l0, "z0": z0,
        "s1": s1, "l1": l1, "z1": z1,
        "rad": rad_mm,
        "s_min": s_min, "s_max": s_max,
        "l_min": l_min, "l_max": l_max,
        "z_min": z_min, "z_max": z_max,
    }


def _segment_intersects_box(obs, s_a, s_b, lat_c, half_w, z_c, half_h, clr_mm):
    """Exact check if obstacle (segment or AABB) overlaps a duct envelope at [s_a, s_b] centered at (lat_c, z_c)."""
    exp_w = half_w + clr_mm
    exp_h = half_h + clr_mm
    if obs["s_max"] < s_a - clr_mm or obs["s_min"] > s_b + clr_mm:
        return False
    if obs["l_max"] < lat_c - exp_w or obs["l_min"] > lat_c + exp_w:
        return False
    if obs["z_max"] < z_c - exp_h or obs["z_min"] > z_c + exp_h:
        return False

    if obs.get("kind") != "segment":
        return True

    # For diagonal/sloped segments, sample 9 sub-points along the segment and check if any falls in expanded box
    s0, l0, z0 = obs["s0"], obs["l0"], obs["z0"]
    s1, l1, z1 = obs["s1"], obs["l1"], obs["z1"]
    r = obs["rad"]
    for k in range(9):
        t = k / 8.0
        sk = s0 + (s1 - s0) * t
        lk = l0 + (l1 - l0) * t
        zk = z0 + (z1 - z0) * t
        if (s_a - clr_mm - r) <= sk <= (s_b + clr_mm + r):
            if abs(lk - lat_c) <= (exp_w + r) and abs(zk - z_c) <= (exp_h + r):
                return True
    return False


def scan_corridor_obstacles(
    doc, mh_start, mh_end, duct_w_mm, duct_h_mm,
    include_links=True,
    inc_pipes=True, inc_struct=True, inc_mep=True, inc_generic=False,
    corridor_half_lat_mm=4000.0
):
    """Scan active doc + loaded Revit Links for obstacles inside corridor between mh_start and mh_end."""
    p_start, top_s, bot_s, _ = _get_mh_geom(doc, mh_start)
    p_end, top_e, bot_e, _ = _get_mh_geom(doc, mh_end)

    dx = p_end.X - p_start.X
    dy = p_end.Y - p_start.Y
    dist_xy_mm = math.hypot(dx, dy) * FT_TO_MM
    if dist_xy_mm < 200.0:
        raise ValueError(u"บ่อต้นทางและปลายทางอยู่ใกล้กันเกินไป")

    u = DB.XYZ(dx, dy, 0.0).Normalize()
    v = DB.XYZ(-u.Y, u.X, 0.0)
    origin = DB.XYZ(p_start.X, p_start.Y, 0.0)

    off_s = _wall_offset_along_u(mh_start, p_start, u, v)
    off_e = _wall_offset_along_u(mh_end, p_end, u, v)
    s_start = off_s
    s_end = max(s_start + 300.0, dist_xy_mm - off_e)

    cats = []
    if inc_pipes:
        cats.extend([DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_PipeFitting])
    if inc_struct:
        cats.extend([
            DB.BuiltInCategory.OST_StructuralFraming,
            DB.BuiltInCategory.OST_StructuralFoundation,
            DB.BuiltInCategory.OST_StructuralColumns,
        ])
    if inc_mep:
        cats.extend([
            DB.BuiltInCategory.OST_DuctCurves,
            DB.BuiltInCategory.OST_CableTray,
            DB.BuiltInCategory.OST_Conduit,
        ])
    if inc_generic:
        cats.append(DB.BuiltInCategory.OST_GenericModel)

    excluded_ids = set([eng.get_id_val(mh_start.Id), eng.get_id_val(mh_end.Id)])
    obstacles = []
    loaded_links = []
    unloaded_links = []

    def _collect_from_doc(target_doc, trf, source_label, is_link):
        if not cats:
            return
        cat_list = System.Collections.Generic.List[DB.BuiltInCategory]()
        for c in cats:
            cat_list.Add(c)
        mfilter = DB.ElementMulticategoryFilter(cat_list)
        els = DB.FilteredElementCollector(target_doc).WherePasses(mfilter).WhereElementIsNotElementType().ToElements()
        for el in els:
            if not is_link and eng.get_id_val(el.Id) in excluded_ids:
                continue
            # Skip tiny fittings or elements without BB
            obs = _extract_curve_obstacle(el, trf, origin, u, v)
            if obs is None:
                bb = el.get_BoundingBox(None)
                if bb is None:
                    continue
                s0, s1, l0, l1, z0, z1 = _project_bb_to_corridor(bb, trf, origin, u, v)
                obs = {
                    "kind": "box",
                    "s_min": s0, "s_max": s1,
                    "l_min": l0, "l_max": l1,
                    "z_min": z0, "z_max": z1,
                }
            # Corridor filter
            if obs["s_max"] < s_start - 300.0 or obs["s_min"] > s_end + 300.0:
                continue
            if obs["l_max"] < -corridor_half_lat_mm or obs["l_min"] > corridor_half_lat_mm:
                continue
            cat_name = el.Category.Name if el.Category else u"Object"
            obs["label"] = u"{} ({})".format(cat_name, source_label)
            obs["is_link"] = is_link
            obstacles.append(obs)

    _collect_from_doc(doc, None, u"Model", False)

    if include_links:
        for li in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance).ToElements():
            ldoc = li.GetLinkDocument()
            if ldoc is None:
                unloaded_links.append(li.Name)
                continue
            loaded_links.append(ldoc.Title)
            _collect_from_doc(ldoc, li.GetTotalTransform(), ldoc.Title, True)

    return {
        "origin": origin,
        "u": u,
        "v": v,
        "s_start": s_start,
        "s_end": s_end,
        "dist_xy_mm": dist_xy_mm,
        "mh_start_top_z": top_s,
        "mh_start_bot_z": bot_s,
        "mh_end_top_z": top_e,
        "mh_end_bot_z": bot_e,
        "obstacles": obstacles,
        "loaded_links": loaded_links,
        "unloaded_links": unloaded_links,
    }


def _has_collision_segment(obstacles, s_a, z_a, s_b, z_b, lat_a, lat_b, half_w, half_h, clr_mm):
    """Check if linear duct segment (s_a,lat_a,z_a)->(s_b,lat_b,z_b) hits any obstacle."""
    dist = abs(s_b - s_a)
    steps = max(2, int(math.ceil(dist / 150.0)))
    for k in range(steps + 1):
        t = k / float(steps)
        sk = s_a + (s_b - s_a) * t
        lk = lat_a + (lat_b - lat_a) * t
        zk = z_a + (z_b - z_a) * t
        for obs in obstacles:
            if _segment_intersects_box(obs, sk - 50.0, sk + 50.0, lk, half_w, zk, half_h, clr_mm):
                return True
    return False


def _solve_sz_astar(
    obstacles, s_start, s_end, entry_z_start, entry_z_end,
    max_center_z, min_center_z, max_tan, stub_mm,
    lat_mm, half_w, half_h, clr_mm
):
    """
    2D A* in (s, z) at fixed lateral offset lat_mm.
    Returns list of (s, lat, z) waypoints or None.
    """
    span = s_end - s_start
    if span < 200.0:
        return None
    ds = 150.0 if span <= 25000.0 else 250.0
    dz_step = 25.0
    if max_tan * ds < dz_step:
        dz_step = max(5.0, math.floor((max_tan * ds) * 0.8))
    max_dz_per_ds = max_tan * ds

    # Build s-grid including stub boundaries
    s_pts = [s_start]
    stub_s = min(s_start + stub_mm, s_start + span * 0.25)
    stub_e = max(s_end - stub_mm, s_end - span * 0.25)
    cur = s_start + ds
    while cur < s_end - 1.0:
        s_pts.append(cur)
        cur += ds
    s_pts.append(s_end)
    n_s = len(s_pts)

    # Discretize Z levels from min_center_z to max_center_z
    z_top_q = round(max_center_z / dz_step) * dz_step
    z_bot_q = round(min_center_z / dz_step) * dz_step
    z_vals = []
    zv = z_top_q
    while zv >= z_bot_q - 1e-6:
        z_vals.append(zv)
        zv -= dz_step
    if not z_vals:
        return None
    n_z = len(z_vals)

    # Find nearest z indices for entry_z_start and entry_z_end
    def _nearest_z_idx(target_z):
        best_i = 0
        best_d = 1e12
        for idx, val in enumerate(z_vals):
            d = abs(val - target_z)
            if d < best_d:
                best_d = d
                best_i = idx
        return best_i

    iz_start = _nearest_z_idx(entry_z_start)
    iz_end = _nearest_z_idx(entry_z_end)

    # Pre-filter obstacles relevant to lat_mm
    rel_obs = [
        o for o in obstacles
        if not (o["l_max"] < lat_mm - (half_w + clr_mm) or o["l_min"] > lat_mm + (half_w + clr_mm))
    ]

    # Check start & end node validity
    if _has_collision_segment(rel_obs, s_start, z_vals[iz_start], s_start + 50.0, z_vals[iz_start], lat_mm, lat_mm, half_w, half_h, clr_mm):
        return None
    if _has_collision_segment(rel_obs, s_end - 50.0, z_vals[iz_end], s_end, z_vals[iz_end], lat_mm, lat_mm, half_w, half_h, clr_mm):
        return None

    max_k_dz = int(math.floor(max_dz_per_ds / dz_step + 1e-6))
    # Allowed dz steps: 0 (flat), +-1..max_k_dz
    dz_moves = [0]
    for k in range(1, max_k_dz + 1):
        dz_moves.append(k)
        dz_moves.append(-k)

    # State: (i_s, i_z, prev_dz_sign) -> cost
    start_state = (0, iz_start, 0)
    pq = [(0.0, 0.0, start_state)]
    best_cost = {start_state: 0.0}
    parent = {}

    goal_state = None
    while pq:
        f_cost, cost, state = heapq.heappop(pq)
        if cost > best_cost.get(state, 1e18):
            continue
        i_s, i_z, prev_dir = state
        if i_s == n_s - 1:
            if i_z == iz_end:
                goal_state = state
                break
            continue

        s_cur = s_pts[i_s]
        s_nxt = s_pts[i_s + 1]
        seg_ds = s_nxt - s_cur
        z_cur = z_vals[i_z]
        in_stub = (s_cur < stub_s - 1.0) or (s_nxt > stub_e + 1.0)

        for dk in dz_moves:
            if in_stub and dk != 0:
                continue
            j_z = i_z + dk
            if j_z < 0 or j_z >= n_z:
                continue
            z_nxt = z_vals[j_z]
            # Check slope angle strictly
            if abs(z_nxt - z_cur) > max_tan * seg_ds + 1e-3:
                continue
            # Heuristic reachability to iz_end
            rem_s = s_end - s_nxt
            if abs(z_vals[iz_end] - z_nxt) > max_tan * max(0.0, rem_s - (s_end - stub_e)) + 1e-3:
                continue
            if _has_collision_segment(rel_obs, s_cur, z_cur, s_nxt, z_nxt, lat_mm, lat_mm, half_w, half_h, clr_mm):
                continue

            cur_dir = 0 if dk == 0 else (1 if dk > 0 else -1)
            bend_pen = 350.0 if cur_dir != prev_dir else 0.0
            # Prefer shallower Z (smaller i_z is higher Z) + shorter length
            depth_pen = j_z * 6.0
            step_cost = math.hypot(seg_ds, z_nxt - z_cur) + bend_pen + depth_pen
            nxt_state = (i_s + 1, j_z, cur_dir)
            new_cost = cost + step_cost
            if new_cost < best_cost.get(nxt_state, 1e18):
                best_cost[nxt_state] = new_cost
                parent[nxt_state] = state
                h = math.hypot(s_end - s_nxt, z_vals[iz_end] - z_nxt)
                heapq.heappush(pq, (new_cost + h, new_cost, nxt_state))

    if goal_state is None:
        return None

    # Reconstruct & simplify collinear waypoints
    raw_pts = []
    cur = goal_state
    while cur is not None:
        i_s, i_z, _ = cur
        raw_pts.append((s_pts[i_s], lat_mm, z_vals[i_z]))
        cur = parent.get(cur)
    raw_pts.reverse()

    return _simplify_waypoints(raw_pts)


def _simplify_waypoints(pts):
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        p_prev = out[-1]
        p_cur = pts[i]
        p_nxt = pts[i + 1]
        v1 = (p_cur[0] - p_prev[0], p_cur[1] - p_prev[1], p_cur[2] - p_prev[2])
        v2 = (p_nxt[0] - p_cur[0], p_nxt[1] - p_cur[1], p_nxt[2] - p_cur[2])
        l1 = math.sqrt(v1[0]**2 + v1[1]**2 + v1[2]**2)
        l2 = math.sqrt(v2[0]**2 + v2[1]**2 + v2[2]**2)
        if l1 < 1e-6 or l2 < 1e-6:
            continue
        dot = (v1[0]*v2[0] + v1[1]*v2[1] + v1[2]*v2[2]) / (l1 * l2)
        if dot < 0.9998:
            out.append(p_cur)
    out.append(pts[-1])
    return out


def _solve_horizontal_bypass(
    obstacles, s_start, s_end, entry_z_start, entry_z_end,
    max_tan, stub_mm, half_w, half_h, clr_mm
):
    """
    Try horizontal bypass (Left/Right <= max_angle) keeping entry Z at shallowest depth.
    Returns (waypoints, lat_offset_mm) or (None, 0).
    """
    span = s_end - s_start
    stub_s = min(s_start + stub_mm, s_start + span * 0.25)
    stub_e = max(s_end - stub_mm, s_end - span * 0.25)
    z_mid = (entry_z_start + entry_z_end) * 0.5

    for mag in range(300, 3900, 300):
        for sign in (1.0, -1.0):
            lat = sign * mag
            ramp_s = abs(lat) / max_tan
            s_b1 = stub_s + ramp_s
            s_b2 = stub_e - ramp_s
            if s_b1 >= s_b2 - 100.0:
                continue
            pts = [
                (s_start, 0.0, entry_z_start),
                (stub_s, 0.0, entry_z_start),
                (s_b1, lat, z_mid),
                (s_b2, lat, z_mid),
                (stub_e, 0.0, entry_z_end),
                (s_end, 0.0, entry_z_end),
            ]
            ok = True
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                if _has_collision_segment(obstacles, a[0], a[2], b[0], b[2], a[1], b[1], half_w, half_h, clr_mm):
                    ok = False
                    break
            if ok:
                return _simplify_waypoints(pts), lat
    return None, 0.0


def solve_obstacle_route(
    corridor, duct_w_mm, duct_h_mm, min_cover_mm, max_angle_deg, clr_mm, stub_mm, mode="auto"
):
    """
    3-Tier Evaluation Solver:
      1. Shallowest Vertical Drop at Min Cover (<= max_angle_deg)
      2. Horizontal Bypass (Left/Right <= max_angle_deg) keeping Manholes at Min Cover
      3. Shallowest Feasible Entry Elevation (จ่อเข้าที่ระดับตื้นสุดเท่าที่จะทำได้ เพื่อให้บ่อตื้นที่สุด)
    """
    s_start = corridor["s_start"]
    s_end = corridor["s_end"]
    obstacles = corridor["obstacles"]
    ref_top_z = min(corridor["mh_start_top_z"], corridor["mh_end_top_z"])

    half_w = duct_w_mm * 0.5
    half_h = duct_h_mm * 0.5
    max_center_z = ref_top_z - min_cover_mm - half_h
    min_center_z = max_center_z - 3500.0
    max_tan = math.tan(math.radians(max_angle_deg))

    # Tier 1: Vertical Drop at shallowest Min Cover
    if mode in ("auto", "vertical"):
        pts = _solve_sz_astar(
            obstacles, s_start, s_end, max_center_z, max_center_z,
            max_center_z, min_center_z, max_tan, stub_mm,
            0.0, half_w, half_h, clr_mm
        )
        if pts:
            return {
                "ok": True,
                "tier": 1,
                "summary": u"✅ หลบแนวดิ่งสำเร็จ (มุม ≤ {:.1f}°) โดยคงความลึกตื้นสุด (Min Cover)".format(max_angle_deg),
                "waypoints": pts,
                "max_center_z": max_center_z,
                "drop_start_mm": 0.0,
                "drop_end_mm": 0.0,
            }

    # Tier 2: Horizontal Bypass at shallowest Min Cover
    if mode in ("auto", "horizontal"):
        pts, lat = _solve_horizontal_bypass(
            obstacles, s_start, s_end, max_center_z, max_center_z,
            max_tan, stub_mm, half_w, half_h, clr_mm
        )
        if pts:
            side_txt = u"ซ้าย" if lat > 0 else u"ขวา"
            return {
                "ok": True,
                "tier": 2,
                "summary": u"✅ เบี่ยงแนวราบ ({} {:.0f} mm, มุม ≤ {:.1f}°) เพื่อรักษาบ่อให้ตื้นที่สุด".format(side_txt, abs(lat), max_angle_deg),
                "waypoints": pts,
                "max_center_z": max_center_z,
                "drop_start_mm": 0.0,
                "drop_end_mm": 0.0,
            }

    # Tier 3: Shallowest Feasible Entry Elevation (drop entry Z in 50 mm steps until clear)
    for drop_sum in range(50, 3550, 50):
        # Try symmetric or one-sided shallowest drops
        candidates = [(drop_sum, 0), (0, drop_sum)]
        if drop_sum >= 100 and drop_sum % 100 == 0:
            candidates.insert(0, (drop_sum // 2, drop_sum // 2))
        for ds_mm, de_mm in candidates:
            ez_s = max_center_z - ds_mm
            ez_e = max_center_z - de_mm
            if mode in ("auto", "vertical"):
                pts = _solve_sz_astar(
                    obstacles, s_start, s_end, ez_s, ez_e,
                    max_center_z, min_center_z, max_tan, stub_mm,
                    0.0, half_w, half_h, clr_mm
                )
                if pts:
                    return {
                        "ok": True,
                        "tier": 3,
                        "summary": u"⚠️ สิ่งกีดขวางชิดหน้าบ่อ — จ่อเข้าที่ระดับตื้นสุดที่ทำได้ (ต้นทางลด -{:.0f} mm, ปลายทางลด -{:.0f} mm)".format(ds_mm, de_mm),
                        "waypoints": pts,
                        "max_center_z": max_center_z,
                        "drop_start_mm": float(ds_mm),
                        "drop_end_mm": float(de_mm),
                    }
            if mode in ("auto", "horizontal"):
                pts, lat = _solve_horizontal_bypass(
                    obstacles, s_start, s_end, ez_s, ez_e,
                    max_tan, stub_mm, half_w, half_h, clr_mm
                )
                if pts:
                    return {
                        "ok": True,
                        "tier": 3,
                        "summary": u"⚠️ สิ่งกีดขวางชิดหน้าบ่อ — เบี่ยงราบ + จ่อเข้าที่ระดับตื้นสุด (ต้นทางลด -{:.0f} mm, ปลายทางลด -{:.0f} mm)".format(ds_mm, de_mm),
                        "waypoints": pts,
                        "max_center_z": max_center_z,
                        "drop_start_mm": float(ds_mm),
                        "drop_end_mm": float(de_mm),
                    }

    return {
        "ok": False,
        "tier": 0,
        "summary": u"❌ ไม่พบเส้นทางที่หลบพ้นในระยะ 3.5 m (สิ่งกีดขวางปิดเต็มหน้าบ่อ/ระยะทาง)",
        "waypoints": [(s_start, 0.0, max_center_z), (s_end, 0.0, max_center_z)],
        "max_center_z": max_center_z,
        "drop_start_mm": 0.0,
        "drop_end_mm": 0.0,
    }


def _waypoints_to_world_xyz(corridor, waypoints):
    origin = corridor["origin"]
    u = corridor["u"]
    v = corridor["v"]
    pts = []
    for s_mm, lat_mm, z_mm in waypoints:
        p = origin + u * (s_mm * MM_TO_FT) + v * (lat_mm * MM_TO_FT) + DB.XYZ(0, 0, z_mm * MM_TO_FT)
        pts.append(p)
    return pts


def create_duct_bank_from_route(doc, corridor, route_res, cfg, cfg_cache):
    """Create Rectangular Duct segments + Elbows + Conduits + Spacers along route waypoints."""
    world_pts = _waypoints_to_world_xyz(corridor, route_res["waypoints"])
    if len(world_pts) < 2:
        raise ValueError(u"เส้นทางต้องมีอย่างน้อย 2 จุด")

    rt_cache = eng.build_runtime_cache(doc, cfg_cache, include_child_map=False)
    sys_code = cfg.get("system_code") or eng.get_sorted_system_codes(cfg_cache["systems"])[0]
    w_mm = float(cfg.get("duct_w_mm", 450))
    h_mm = float(cfg.get("duct_h_mm", 350))

    # Find DuctType & MechanicalSystemType
    duct_type = None
    for dt in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.DuctType).ToElements():
        if dt.Shape == DB.ConnectorProfileType.Rectangular:
            duct_type = dt
            break
    if duct_type is None:
        raise ValueError(u"ไม่พบ Rectangular DuctType ในโปรเจกต์")

    sys_type = None
    for st in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.MechanicalSystemType).ToElements():
        sys_type = st
        break
    if sys_type is None:
        raise ValueError(u"ไม่พบ MechanicalSystemType ในโปรเจกต์")

    lvl = DB.FilteredElementCollector(doc).OfClass(DB.Level).FirstElement()
    lvl_id = lvl.Id if lvl else DB.ElementId.InvalidElementId

    # Workset for system
    ws_id_int = eng.find_workset_for_system(sys_code, rt_cache["worksets"], cfg_cache["systems"])

    created_ducts = []
    for i in range(len(world_pts) - 1):
        p0, p1 = world_pts[i], world_pts[i + 1]
        if p0.DistanceTo(p1) < 0.05:
            continue
        d = DB.Mechanical.Duct.Create(doc, sys_type.Id, duct_type.Id, lvl_id, p0, p1)
        pw = d.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        ph = d.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if pw and not pw.IsReadOnly:
            pw.Set(w_mm * MM_TO_FT)
        if ph and not ph.IsReadOnly:
            ph.Set(h_mm * MM_TO_FT)
        if ws_id_int is not None:
            eng.set_element_workset(d, ws_id_int)
        created_ducts.append(d)

    doc.Regenerate()

    # Connect Duct Elbows at bends
    for i in range(len(created_ducts) - 1):
        da, db_el = created_ducts[i], created_ducts[i + 1]
        try:
            best_pair = None
            best_dist = 0.2
            for ca in da.ConnectorManager.Connectors:
                for cb in db_el.ConnectorManager.Connectors:
                    dist = ca.Origin.DistanceTo(cb.Origin)
                    if dist < best_dist:
                        best_dist = dist
                        best_pair = (ca, cb)
            if best_pair:
                doc.Create.NewElbowFitting(best_pair[0], best_pair[1])
        except Exception:
            pass

    doc.Regenerate()

    # Generate Conduits & Spacers via duct_bank_engine
    duct_results = []
    for d in created_ducts:
        res = eng.generate_duct_bank_for_duct(doc, d, cfg, cfg_cache, rt_cache)
        if not res["errors"]:
            duct_results.append((d, res))
    if duct_results and cfg_cache["spacer_settings"].get("auto_connect_bends", True):
        eng.connect_conduits_at_duct_bends(doc, duct_results, cfg_cache, rt_cache)

    return created_ducts


AUTOROUTE_XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="PyMole Auto-Route Duct Bank (Obstacle Avoidance &lt;= 22.5 deg)"
        Width="1060" Height="740"
        WindowStartupLocation="CenterScreen"
        Background="#0F172A" Foreground="#E2E8F0">
    <Grid Margin="16">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <!-- Header -->
        <Grid Grid.Row="0" Margin="0,0,0,12">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <StackPanel>
                <TextBlock Text="🧭 Auto-Route Duct Bank — หลบสิ่งกีดขวางอัตโนมัติ (Active Model + Revit Links)"
                           FontSize="17" FontWeight="Bold" Foreground="#38BDF8"/>
                <TextBlock x:Name="lblManholes" Text="Start -> End Manhole" FontSize="12" Foreground="#94A3B8" Margin="0,3,0,0"/>
            </StackPanel>
            <Button x:Name="btnRepick" Grid.Column="1" Content="🎯 เลือกบ่อใหม่" Height="30" Padding="12,0"
                    Background="#334155" Foreground="#F8FAFC" BorderThickness="0" Cursor="Hand"/>
        </Grid>

        <!-- Controls -->
        <Border Grid.Row="1" Background="#1E293B" CornerRadius="8" Padding="12" BorderBrush="#334155" BorderThickness="1" Margin="0,0,0,12">
            <Grid>
                <Grid.RowDefinitions>
                    <RowDefinition Height="Auto"/>
                    <RowDefinition Height="Auto"/>
                </Grid.RowDefinitions>
                <WrapPanel Grid.Row="0" Orientation="Horizontal" Margin="0,0,0,8">
                    <StackPanel Orientation="Horizontal" Margin="0,0,16,4">
                        <TextBlock Text="Profile:" VerticalAlignment="Center" Margin="0,0,6,0" Foreground="#CBD5E1"/>
                        <ComboBox x:Name="cmbProfile" Width="280" Height="26" Foreground="#0F172A"/>
                    </StackPanel>
                    <StackPanel Orientation="Horizontal" Margin="0,0,16,4">
                        <TextBlock Text="Min Cover (mm):" VerticalAlignment="Center" Margin="0,0,6,0" Foreground="#CBD5E1"/>
                        <TextBox x:Name="txtMinCover" Text="600" Width="55" Height="26" Padding="4,2" Background="#0F172A" Foreground="#F8FAFC" BorderBrush="#475569"/>
                    </StackPanel>
                    <StackPanel Orientation="Horizontal" Margin="0,0,16,4">
                        <TextBlock Text="Max Angle (°):" VerticalAlignment="Center" Margin="0,0,6,0" Foreground="#CBD5E1"/>
                        <TextBox x:Name="txtMaxAngle" Text="22.5" Width="50" Height="26" Padding="4,2" Background="#0F172A" Foreground="#F8FAFC" BorderBrush="#475569"/>
                    </StackPanel>
                    <StackPanel Orientation="Horizontal" Margin="0,0,16,4">
                        <TextBlock Text="Clearance (mm):" VerticalAlignment="Center" Margin="0,0,6,0" Foreground="#CBD5E1"/>
                        <TextBox x:Name="txtClearance" Text="150" Width="50" Height="26" Padding="4,2" Background="#0F172A" Foreground="#F8FAFC" BorderBrush="#475569"/>
                    </StackPanel>
                    <StackPanel Orientation="Horizontal" Margin="0,0,12,4">
                        <TextBlock Text="Stub (mm):" VerticalAlignment="Center" Margin="0,0,6,0" Foreground="#CBD5E1"/>
                        <TextBox x:Name="txtStub" Text="300" Width="50" Height="26" Padding="4,2" Background="#0F172A" Foreground="#F8FAFC" BorderBrush="#475569"/>
                    </StackPanel>
                    <Button x:Name="btnSolve" Content="🔄 คำนวณเส้นทาง" Height="26" Padding="12,0"
                            Background="#0284C7" Foreground="White" FontWeight="Bold" BorderThickness="0" Cursor="Hand"/>
                </WrapPanel>

                <WrapPanel Grid.Row="1" Orientation="Horizontal">
                    <CheckBox x:Name="chkLinks" IsChecked="True" Content="รวม Revit Links" Foreground="#38BDF8" Margin="0,0,16,0" VerticalAlignment="Center"/>
                    <CheckBox x:Name="chkPipes" IsChecked="True" Content="Pipes / Fittings" Foreground="#E2E8F0" Margin="0,0,14,0" VerticalAlignment="Center"/>
                    <CheckBox x:Name="chkStruct" IsChecked="True" Content="Structural (คาน/ฐานราก)" Foreground="#E2E8F0" Margin="0,0,14,0" VerticalAlignment="Center"/>
                    <CheckBox x:Name="chkMep" IsChecked="True" Content="Ducts / Trays / Conduits" Foreground="#E2E8F0" Margin="0,0,14,0" VerticalAlignment="Center"/>
                    <CheckBox x:Name="chkGeneric" IsChecked="False" Content="Generic Models" Foreground="#E2E8F0" Margin="0,0,16,0" VerticalAlignment="Center"/>
                    <ComboBox x:Name="cmbMode" Width="260" Height="24" Foreground="#0F172A" SelectedIndex="0">
                        <ComboBoxItem Content="Auto (มุดดิ่ง -> เบี่ยงราบ -> จ่อตื้นสุด)"/>
                        <ComboBoxItem Content="Vertical Only (มุดแนวดิ่งอย่างเดียว)"/>
                        <ComboBoxItem Content="Horizontal Only (เบี่ยงแนวราบอย่างเดียว)"/>
                    </ComboBox>
                </WrapPanel>
            </Grid>
        </Border>

        <!-- 2D Preview Canvas -->
        <Border Grid.Row="2" Background="#090F1D" CornerRadius="8" BorderBrush="#334155" BorderThickness="1" Padding="6">
            <Grid>
                <Grid.RowDefinitions>
                    <RowDefinition Height="Auto"/>
                    <RowDefinition Height="*"/>
                </Grid.RowDefinitions>
                <TextBlock x:Name="lblRouteStatus" Grid.Row="0" Margin="8,4,8,6" FontSize="12.5" FontWeight="SemiBold" Foreground="#FBBF24" TextWrapping="Wrap"/>
                <Canvas x:Name="previewCanvas" Grid.Row="1" ClipToBounds="True" Background="#090F1D"/>
            </Grid>
        </Border>

        <!-- Footer -->
        <Grid Grid.Row="3" Margin="0,12,0,0">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <TextBlock x:Name="lblLinkInfo" Grid.Column="0" VerticalAlignment="Center" FontSize="11" Foreground="#94A3B8" TextWrapping="Wrap"/>
            <StackPanel Grid.Column="1" Orientation="Horizontal">
                <Button x:Name="btnCancel" Content="ปิด" Width="85" Height="32" Margin="0,0,10,0" Background="#334155" Foreground="#E2E8F0" BorderThickness="0"/>
                <Button x:Name="btnCreate" Content="🚀 สร้าง Duct Bank ตามแนวนี้" Height="32" Padding="16,0"
                        Background="#16A34A" Foreground="White" FontWeight="Bold" BorderThickness="0" Cursor="Hand"/>
            </StackPanel>
        </Grid>
    </Grid>
</Window>
"""


def _draw_autoroute_preview(canvas, corridor, route_res, duct_w_mm, duct_h_mm, min_cover_mm):
    canvas.Children.Clear()
    cw = canvas.ActualWidth if canvas.ActualWidth > 100 else 980.0
    ch = canvas.ActualHeight if canvas.ActualHeight > 100 else 430.0

    # Split canvas: Top 68% = Side View (S-Z), Bottom 32% = Plan View (S-Lat)
    side_top = 18.0
    side_h = ch * 0.64
    plan_top = side_top + side_h + 26.0
    plan_h = max(80.0, ch - plan_top - 16.0)
    margin_x = 52.0
    plot_w = max(200.0, cw - margin_x * 2)

    s_start = corridor["s_start"]
    s_end = corridor["s_end"]
    s_min_view = -300.0
    s_max_view = corridor["dist_xy_mm"] + 300.0
    s_span = max(1000.0, s_max_view - s_min_view)

    ref_top_z = max(corridor["mh_start_top_z"], corridor["mh_end_top_z"])
    min_z_view = min(
        corridor["mh_start_bot_z"],
        corridor["mh_end_bot_z"],
        min(wp[2] for wp in route_res["waypoints"]) - duct_h_mm - 300.0,
    )
    max_z_view = ref_top_z + 250.0
    z_span = max(1000.0, max_z_view - min_z_view)

    def sx(s_mm):
        return margin_x + ((s_mm - s_min_view) / s_span) * plot_w

    def sy_z(z_mm):
        return side_top + ((max_z_view - z_mm) / z_span) * side_h

    def sy_lat(lat_mm):
        max_lat = 3600.0
        mid_y = plan_top + plan_h * 0.5
        return mid_y - (lat_mm / max_lat) * (plan_h * 0.45)

    def add_line(x1, y1, x2, y2, brush, thick=1.0, dashed=False):
        ln = WpfLine()
        ln.X1, ln.Y1, ln.X2, ln.Y2 = x1, y1, x2, y2
        ln.Stroke = brush
        ln.StrokeThickness = thick
        if dashed:
            dc = DoubleCollection()
            dc.Add(5.0)
            dc.Add(4.0)
            ln.StrokeDashArray = dc
        canvas.Children.Add(ln)

    def add_rect(x, y, w, h, fill_br, stroke_br, thick=1.0):
        rc = WpfRect()
        rc.Width = max(2.0, w)
        rc.Height = max(2.0, h)
        rc.Fill = fill_br
        rc.Stroke = stroke_br
        rc.StrokeThickness = thick
        Canvas.SetLeft(rc, x)
        Canvas.SetTop(rc, y)
        canvas.Children.Add(rc)

    def add_text(x, y, txt, brush, size=10.5):
        tb = TextBlock()
        tb.Text = txt
        tb.Foreground = brush
        tb.FontSize = size
        Canvas.SetLeft(tb, x)
        Canvas.SetTop(tb, y)
        canvas.Children.Add(tb)

    # Labels & Divider
    add_text(10, 2, u"SIDE VIEW (S - Z)", _wpf_brush(148, 163, 184), 10)
    add_text(10, plan_top - 18, u"PLAN VIEW (S - Lateral Left/Right)", _wpf_brush(148, 163, 184), 10)
    add_line(margin_x, plan_top - 10, margin_x + plot_w, plan_top - 10, _wpf_brush(51, 65, 85), 1.0)

    # Min Cover Line
    cover_z = min(corridor["mh_start_top_z"], corridor["mh_end_top_z"]) - min_cover_mm
    add_line(margin_x, sy_z(ref_top_z), margin_x + plot_w, sy_z(ref_top_z), _wpf_brush(100, 116, 139), 1.0, True)
    add_line(margin_x, sy_z(cover_z), margin_x + plot_w, sy_z(cover_z), _wpf_brush(245, 158, 11), 1.0, True)
    add_text(margin_x + 4, sy_z(cover_z) - 14, u"Min Cover (-{:.0f} mm)".format(min_cover_mm), _wpf_brush(245, 158, 11), 9.5)

    # Manholes in Side View
    add_rect(sx(-300), sy_z(corridor["mh_start_top_z"]), sx(s_start) - sx(-300), sy_z(corridor["mh_start_bot_z"]) - sy_z(corridor["mh_start_top_z"]), _wpf_brush(30, 58, 138, 120), _wpf_brush(96, 165, 250), 1.5)
    add_rect(sx(s_end), sy_z(corridor["mh_end_top_z"]), sx(corridor["dist_xy_mm"] + 300) - sx(s_end), sy_z(corridor["mh_end_bot_z"]) - sy_z(corridor["mh_end_top_z"]), _wpf_brush(30, 58, 138, 120), _wpf_brush(96, 165, 250), 1.5)

    # Obstacles
    for obs in corridor["obstacles"]:
        fill = _wpf_brush(168, 85, 247, 130) if obs.get("is_link") else _wpf_brush(249, 115, 22, 130)
        stroke = _wpf_brush(216, 180, 254) if obs.get("is_link") else _wpf_brush(253, 186, 116)
        ox1, ox2 = sx(obs["s_min"]), sx(obs["s_max"])
        oz1, oz2 = sy_z(obs["z_max"]), sy_z(obs["z_min"])
        # Side view only if within +/- 1500 mm lateral
        if obs["l_max"] >= -1500 and obs["l_min"] <= 1500:
            add_rect(ox1, oz1, ox2 - ox1, oz2 - oz1, fill, stroke, 1.0)
        # Plan view
        ol1, ol2 = sy_lat(obs["l_max"]), sy_lat(obs["l_min"])
        add_rect(ox1, ol1, ox2 - ox1, ol2 - ol1, fill, stroke, 1.0)

    # Plan centerline
    add_line(sx(s_start), sy_lat(0), sx(s_end), sy_lat(0), _wpf_brush(71, 85, 105), 1.0, True)

    # Route Waypoints (Side + Plan)
    wps = route_res["waypoints"]
    route_br = _wpf_brush(34, 197, 94) if route_res["ok"] else _wpf_brush(239, 68, 68)
    for i in range(len(wps) - 1):
        a, b = wps[i], wps[i + 1]
        add_line(sx(a[0]), sy_z(a[2]), sx(b[0]), sy_z(b[2]), route_br, 3.0)
        add_line(sx(a[0]), sy_lat(a[1]), sx(b[0]), sy_lat(b[1]), route_br, 3.0)
        ds = abs(b[0] - a[0])
        dz = abs(b[2] - a[2])
        dl = abs(b[1] - a[1])
        if ds > 10.0 and (dz > 5.0 or dl > 5.0):
            ang = math.degrees(math.atan2(max(dz, dl), ds))
            add_text((sx(a[0]) + sx(b[0])) * 0.5 - 12, (sy_z(a[2]) + sy_z(b[2])) * 0.5 - 16, u"{:.1f}°".format(ang), _wpf_brush(134, 239, 172), 10)


def _pick_two_manholes(uidoc):
    sel_filter = ManholeSelectionFilter()
    try:
        r1 = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, sel_filter, u"เลือกบ่อต้นทาง (Start Manhole)")
        r2 = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, sel_filter, u"เลือกบ่อปลายทาง (End Manhole)")
    except OperationCanceledException:
        return None, None
    doc = uidoc.Document
    return doc.GetElement(r1.ElementId), doc.GetElement(r2.ElementId)


def run_autoroute_workflow(cfg_cache):
    doc = revit.doc
    uidoc = revit.uidoc

    mh_start, mh_end = _pick_two_manholes(uidoc)
    if mh_start is None or mh_end is None or eng.get_id_val(mh_start.Id) == eng.get_id_val(mh_end.Id):
        return

    reader = XmlReader.Create(StringReader(AUTOROUTE_XAML))
    win = XamlReader.Load(reader)

    lbl_manholes = win.FindName("lblManholes")
    btn_repick = win.FindName("btnRepick")
    cmb_profile = win.FindName("cmbProfile")
    txt_min_cover = win.FindName("txtMinCover")
    txt_max_angle = win.FindName("txtMaxAngle")
    txt_clr = win.FindName("txtClearance")
    txt_stub = win.FindName("txtStub")
    btn_solve = win.FindName("btnSolve")
    chk_links = win.FindName("chkLinks")
    chk_pipes = win.FindName("chkPipes")
    chk_struct = win.FindName("chkStruct")
    chk_mep = win.FindName("chkMep")
    chk_generic = win.FindName("chkGeneric")
    cmb_mode = win.FindName("cmbMode")
    lbl_status = win.FindName("lblRouteStatus")
    preview_canvas = win.FindName("previewCanvas")
    lbl_links = win.FindName("lblLinkInfo")
    btn_cancel = win.FindName("btnCancel")
    btn_create = win.FindName("btnCreate")

    prof_map = {}
    for t in cfg_cache.get("types", []):
        label = u"{} ({}x{} mm)".format(t.get("type_name", ""), int(t.get("duct_w_mm", 0)), int(t.get("duct_h_mm", 0)))
        cmb_profile.Items.Add(label)
        prof_map[label] = t
    if cmb_profile.Items.Count > 0:
        cmb_profile.SelectedIndex = 0

    state = {"corridor": None, "route": None, "cfg": None, "mh_s": mh_start, "mh_e": mh_end, "create": False}

    def _fval(tb, default):
        try:
            return float(tb.Text.strip())
        except Exception:
            return default

    def _solve_and_draw(sender=None, args=None):
        cfg = prof_map.get(cmb_profile.SelectedItem)
        if not cfg:
            return
        w_mm = float(cfg.get("duct_w_mm", 450))
        h_mm = float(cfg.get("duct_h_mm", 350))
        min_cov = _fval(txt_min_cover, 600.0)
        max_ang = max(1.0, min(45.0, _fval(txt_max_angle, 22.5)))
        clr_mm = max(0.0, _fval(txt_clr, 150.0))
        stub_mm = max(0.0, _fval(txt_stub, 300.0))
        mode_idx = cmb_mode.SelectedIndex
        mode = "auto" if mode_idx == 0 else ("vertical" if mode_idx == 1 else "horizontal")

        corridor = scan_corridor_obstacles(
            doc, state["mh_s"], state["mh_e"], w_mm, h_mm,
            include_links=bool(chk_links.IsChecked),
            inc_pipes=bool(chk_pipes.IsChecked),
            inc_struct=bool(chk_struct.IsChecked),
            inc_mep=bool(chk_mep.IsChecked),
            inc_generic=bool(chk_generic.IsChecked),
        )
        route_res = solve_obstacle_route(corridor, w_mm, h_mm, min_cov, max_ang, clr_mm, stub_mm, mode=mode)
        state["corridor"] = corridor
        state["route"] = route_res
        state["cfg"] = cfg

        lbl_manholes.Text = u"{}  ➜  {}   (ระยะระหว่างผนังบ่อ: {:.0f} mm | สิ่งกีดขวางในแนว: {} ชิ้น)".format(
            _get_mh_name(state["mh_s"]), _get_mh_name(state["mh_e"]),
            corridor["s_end"] - corridor["s_start"], len(corridor["obstacles"])
        )
        lbl_status.Text = route_res["summary"]
        lbl_status.Foreground = _wpf_brush(74, 222, 128) if route_res["tier"] in (1, 2) else (_wpf_brush(251, 191, 36) if route_res["ok"] else _wpf_brush(248, 113, 113))

        link_msg = u"Links ที่โหลด: {}".format(len(corridor["loaded_links"]))
        if corridor["unloaded_links"]:
            link_msg += u" | ⚠️ Unloaded Links ({}): {}".format(len(corridor["unloaded_links"]), u", ".join(corridor["unloaded_links"][:3]))
        lbl_links.Text = link_msg

        _draw_autoroute_preview(preview_canvas, corridor, route_res, w_mm, h_mm, min_cov)

    def _on_repick(s, e):
        win.Hide()
        ns, ne = _pick_two_manholes(uidoc)
        if ns is not None and ne is not None and eng.get_id_val(ns.Id) != eng.get_id_val(ne.Id):
            state["mh_s"] = ns
            state["mh_e"] = ne
        win.Show()
        _solve_and_draw()

    def _on_create(s, e):
        if state["route"] and state["route"]["ok"]:
            state["create"] = True
            win.Close()
        else:
            forms.alert(u"ยังไม่พบเส้นทางที่หลบพ้นสิ่งกีดขวาง ลองปรับ Min Cover / Clearance / Mode ก่อนครับ", title=u"No Valid Route")

    btn_solve.Click += _solve_and_draw
    btn_repick.Click += _on_repick
    btn_cancel.Click += lambda s, e: win.Close()
    btn_create.Click += _on_create
    win.Loaded += _solve_and_draw
    preview_canvas.SizeChanged += _solve_and_draw

    win.ShowDialog()
    if not state["create"]:
        return

    t = DB.Transaction(doc, "PyMole Auto-Route Duct Bank")
    t.Start()
    try:
        ducts = create_duct_bank_from_route(doc, state["corridor"], state["route"], state["cfg"], cfg_cache)
        t.Commit()
        forms.alert(
            u"สร้าง Duct Bank หลบสิ่งกีดขวางสำเร็จ!\n\n"
            u"• จำนวนท่อน Duct Bank: {} ท่อน\n"
            u"• ผลการประเมิน: {}".format(len(ducts), state["route"]["summary"]),
            title=u"Auto-Route Complete"
        )
    except Exception as ex:
        if t.HasStarted():
            t.RollBack()
        forms.alert(u"สร้าง Duct Bank ไม่สำเร็จ:\n{}\n\n{}".format(eng.unicode_safe(ex), traceback.format_exc()), title=u"Auto-Route Error")
