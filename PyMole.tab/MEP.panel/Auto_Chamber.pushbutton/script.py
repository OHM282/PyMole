# -*- coding: utf-8 -*-
"""
P13 Auto Chamber - Automated Electrical Chamber Opening, Depth & SCD Sync
=========================================================================
Scans Conduits around Instance-Driven Electrical Chambers (P13_ELE_Chamber_Auto),
clusters openings on each side (Main + Extra), calculates required Inside Depth
from bottom clearance, updates embedded parametric Void cuts, and populates
all Schedule (SCD) parameters automatically.
"""
from __future__ import print_function, division, unicode_literals

import os
import math
import codecs
import traceback

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

import System
from System.Collections.Generic import List
from System.Collections.ObjectModel import ObservableCollection
from System.Windows.Markup import XamlReader
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import Brushes, BrushConverter

from Autodesk.Revit.DB import *  # noqa
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import revit, DB, UI, forms, script

__title__ = "Auto\nChamber"
__author__ = "Permpong Taweekun (P13)"

MM_TO_FT = 1.0 / 304.8
FT_TO_MM = 304.8
OPEN_FORMS = []

_bc = BrushConverter()

def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent

BRUSH_OK_BG   = make_brush("#DCFCE7")
BRUSH_OK_FG   = make_brush("#16A34A")
BRUSH_UPD_BG  = make_brush("#DBEAFE")
BRUSH_UPD_FG  = make_brush("#1D4ED8")
BRUSH_WARN_BG = make_brush("#FEF3C7")
BRUSH_WARN_FG = make_brush("#D97706")

# Standard profile catalog: (cols, rows, dia_mm, pitch_x_mm, pitch_z_mm, code)
PROFILE_CATALOG = [
    (1, 1, 50,  0,   0,   "D5"),
    (2, 1, 50,  100, 0,   "D9"),
    (2, 1, 50,  150, 0,   "D21"),
    (3, 1, 50,  100, 0,   "D12"),
    (2, 1, 110, 250, 0,   "D3"),
    (3, 1, 110, 150, 0,   "D20"),
    (2, 2, 110, 250, 250, "D17"),
    (3, 2, 110, 250, 250, "D2"),
    (3, 2, 110, 150, 150, "D4"),
    (2, 3, 110, 250, 250, "D1"),
    (2, 3, 110, 150, 150, "D26"),
]

def get_id_val(eid):
    if eid is None:
        return -1
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)

def make_elem_id(val):
    try:
        return ElementId(System.Int64(val))
    except Exception:
        return ElementId(System.Int32(val))

def get_param(elem, name):
    p = elem.LookupParameter(name)
    if p is not None:
        return p
    tid = elem.GetTypeId()
    if tid and tid != ElementId.InvalidElementId:
        sym = elem.Document.GetElement(tid)
        if sym:
            return sym.LookupParameter(name)
    return None

def get_double_mm(elem, name, default=0.0):
    p = get_param(elem, name)
    if p and p.HasValue and p.StorageType == StorageType.Double:
        return p.AsDouble() * FT_TO_MM
    return default

def get_str(elem, name, default=""):
    p = get_param(elem, name)
    if p and p.HasValue and p.StorageType == StorageType.String:
        return p.AsString() or default
    return default

def set_param_val(elem, name, val):
    p = elem.LookupParameter(name)
    if p is None or p.IsReadOnly:
        return False
    if p.StorageType == StorageType.Double:
        p.Set(float(val))
    elif p.StorageType == StorageType.Integer:
        p.Set(int(val))
    elif p.StorageType == StorageType.String:
        p.Set(unicode(val) if "unicode" in dir(__builtins__) else str(val))
    return True

def match_profile_code(cols, rows, dia_mm, pitch_x, pitch_z):
    best_code = None
    best_score = 999999.0
    for c, r, d, px, pz, code in PROFILE_CATALOG:
        if c == cols and r == rows and abs(d - dia_mm) <= 15:
            score = 0.0
            if cols > 1 and px > 0:
                score += abs(px - pitch_x)
            if rows > 1 and pz > 0:
                score += abs(pz - pitch_z)
            if score < 40.0 and score < best_score:
                best_score = score
                best_code = code
    if best_code:
        return best_code
    return "%dx%d-Ø%d" % (cols, rows, int(round(dia_mm)))

def cluster_conduits(items):
    """Cluster conduits on a single wall face by proximity and diameter."""
    if not items:
        return []
    visited = [False] * len(items)
    clusters = []
    for i in range(len(items)):
        if visited[i]:
            continue
        queue = [i]
        visited[i] = True
        grp = []
        while queue:
            idx = queue.pop(0)
            cur = items[idx]
            grp.append(cur)
            for j in range(len(items)):
                if visited[j]:
                    continue
                nxt = items[j]
                if abs(cur["dia_mm"] - nxt["dia_mm"]) > 20.0:
                    continue
                if math.hypot(cur["lat_mm"] - nxt["lat_mm"], cur["z_mm"] - nxt["z_mm"]) <= 420.0:
                    visited[j] = True
                    queue.append(j)
        clusters.append(grp)

    def group_1d_centers(vals, tol=15.0):
        svals = sorted(vals)
        groups = [[svals[0]]]
        for v in svals[1:]:
            if v - groups[-1][-1] <= tol:
                groups[-1].append(v)
            else:
                groups.append([v])
        return [sum(g) / float(len(g)) for g in groups]

    def summarize(grp):
        lats = group_1d_centers([x["lat_mm"] for x in grp])
        zs   = group_1d_centers([x["z_mm"] for x in grp])
        cols = max(1, len(lats))
        rows = max(1, len(zs))
        dia_mm = max(x["dia_mm"] for x in grp)
        pitch_x = (lats[-1] - lats[0]) / (cols - 1) if cols > 1 else 0.0
        pitch_z = (zs[-1] - zs[0]) / (rows - 1) if rows > 1 else 0.0
        code = match_profile_code(cols, rows, dia_mm, pitch_x, pitch_z)
        lat_min = min(x["lat_mm"] for x in grp)
        lat_max = max(x["lat_mm"] for x in grp)
        z_min   = zs[0]
        z_max   = zs[-1]
        return {
            "count": len(grp),
            "cols": cols,
            "rows": rows,
            "dia_mm": dia_mm,
            "pitch_x_mm": pitch_x if cols > 1 else 150.0,
            "pitch_z_mm": pitch_z if rows > 1 else 150.0,
            "code": code,
            "lat_min": lat_min,
            "lat_max": lat_max,
            "lat_center": (lats[0] + lats[-1]) / 2.0,
            "z_min_center": z_min,
            "z_max_center": z_max,
            "z_mid_center": (z_min + z_max) / 2.0,
            "z_bot": z_min - dia_mm / 2.0,
            "z_top": z_max + dia_mm / 2.0,
            "span_w": (lat_max - lat_min) + dia_mm,
            "span_h": (z_max - z_min) + dia_mm,
        }

    summaries = [summarize(g) for g in clusters]
    # Primary cluster first (most conduits / largest diameter), Extra second
    summaries.sort(key=lambda s: (-s["count"], -s["dia_mm"], s["z_min_center"]))
    return summaries

class ChamberPlanRow(object):
    def __init__(self, elem, plan_data):
        self.Element = elem
        self.ElementIdInt = get_id_val(elem.Id)
        self.Plan = plan_data
        self.Number = plan_data["number"]
        self.SystemName = plan_data["system"]
        self.OldDepthStr = "%d mm" % int(round(plan_data["old_depth_mm"]))
        self.NewDepthStr = "%d mm" % int(round(plan_data["new_depth_mm"]))
        self.BottomClearStr = "%d mm" % int(round(plan_data["actual_bot_clear_mm"])) if plan_data["has_conduits"] else "-"
        self.Side1Summary = plan_data["side_summaries"][1]
        self.Side2Summary = plan_data["side_summaries"][2]
        self.Side3Summary = plan_data["side_summaries"][3]
        self.Side4Summary = plan_data["side_summaries"][4]
        self.StatusText = plan_data["status"]
        if plan_data["status"] == "TOP WARNING":
            self.StatusBg = BRUSH_WARN_BG
            self.StatusFg = BRUSH_WARN_FG
        elif plan_data["status"] == "SYNC NEEDED":
            self.StatusBg = BRUSH_UPD_BG
            self.StatusFg = BRUSH_UPD_FG
        else:
            self.StatusBg = BRUSH_OK_BG
            self.StatusFg = BRUSH_OK_FG

def is_conduit_end_free(conduit, pt_world):
    cm = getattr(conduit, "ConnectorManager", None)
    if cm is None:
        return True
    for conn in cm.Connectors:
        if conn.Origin.DistanceTo(pt_world) < 0.02:
            return not conn.IsConnected
    return True

def analyze_chambers(doc, min_clear_mm, step_mm, tol_mm, pad_mm, min_depth_mm=950.0):
    # Cache per TypeId so we don't call LookupParameter on 40k+ spacer blocks
    type_cache = {}
    chambers = []
    for el in FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType():
        tid = get_id_val(el.GetTypeId())
        is_ch = type_cache.get(tid)
        if is_ch is None:
            is_ch = (el.LookupParameter("S1_Active") is not None and el.LookupParameter("CNT_Inside Depth") is not None)
            type_cache[tid] = is_ch
        if is_ch:
            chambers.append(el)

    if not chambers:
        return []

    # Use native C++ BoundingBoxIntersectsFilter to fetch only Conduits near chambers (skips 40k+ unrelated conduits)
    pad_ft = (max(300.0, tol_mm + 500.0)) * MM_TO_FT
    ch_bounds = {}
    bbox_filters = List[ElementFilter]()
    use_bbox_filter = (len(chambers) <= 150)
    for ch in chambers:
        cid = get_id_val(ch.Id)
        bb = ch.get_BoundingBox(None)
        if bb is not None:
            mn = XYZ(bb.Min.X - pad_ft, bb.Min.Y - pad_ft, bb.Min.Z - pad_ft)
            mx = XYZ(bb.Max.X + pad_ft, bb.Max.Y + pad_ft, bb.Max.Z + pad_ft)
        else:
            pt = ch.Location.Point
            mn = XYZ(pt.X - 10.0, pt.Y - 10.0, pt.Z - 15.0)
            mx = XYZ(pt.X + 10.0, pt.Y + 10.0, pt.Z + 5.0)
        ch_bounds[cid] = (mn.X, mx.X, mn.Y, mx.Y, mn.Z, mx.Z)
        if use_bbox_filter:
            bbox_filters.Add(BoundingBoxIntersectsFilter(Outline(mn, mx)))

    cond_col = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Conduit).WhereElementIsNotElementType()
    if use_bbox_filter and bbox_filters.Count == 1:
        cond_col = cond_col.WherePasses(bbox_filters[0])
    elif use_bbox_filter and bbox_filters.Count > 1:
        cond_col = cond_col.WherePasses(LogicalOrFilter(bbox_filters))

    conduit_data = []
    for c in cond_col:
        lc = c.Location
        if not hasattr(lc, "Curve") or lc.Curve is None:
            continue
        crv = lc.Curve
        p0 = crv.GetEndPoint(0)
        p1 = crv.GetEndPoint(1)
        dp = c.get_Parameter(BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
        dia_mm = dp.AsDouble() * FT_TO_MM if dp and dp.HasValue else 50.0
        minx = p0.X if p0.X < p1.X else p1.X
        maxx = p1.X if p0.X < p1.X else p0.X
        miny = p0.Y if p0.Y < p1.Y else p1.Y
        maxy = p1.Y if p0.Y < p1.Y else p0.Y
        minz = p0.Z if p0.Z < p1.Z else p1.Z
        maxz = p1.Z if p0.Z < p1.Z else p0.Z
        conduit_data.append((c, p0, p1, dia_mm, isinstance(crv, Line), minx, maxx, miny, maxy, minz, maxz))

    rows = []
    for ch in chambers:
        cid = get_id_val(ch.Id)
        cminx, cmaxx, cminy, cmaxy, cminz, cmaxz = ch_bounds[cid]
        trf = ch.GetTransform()
        inv = trf.Inverse
        L_mm  = get_double_mm(ch, "CNT_Length", 1350.0)
        W_mm  = get_double_mm(ch, "CNT_Width", 900.0)
        WT_mm = get_double_mm(ch, "Wall_Thk", 200.0)
        TS_mm = get_double_mm(ch, "Top_Slab_Thk", 200.0)
        old_depth_mm = get_double_mm(ch, "CNT_Inside Depth", 1000.0)
        top_z_mm = ch.Location.Point.Z * FT_TO_MM

        hl = L_mm / 2.0
        hw = W_mm / 2.0
        side_hits = {1: [], 2: [], 3: [], 4: []}
        conduit_exts = []
        side_ext_counts = {1: 0, 2: 0, 3: 0, 4: 0}

        for c_elem, p0, p1, dia_mm, is_line, minx, maxx, miny, maxy, minz, maxz in conduit_data:
            if maxx < cminx or minx > cmaxx or maxy < cminy or miny > cmaxy or maxz < cminz or minz > cmaxz:
                continue
            lp0 = inv.OfPoint(p0)
            lp1 = inv.OfPoint(p1)
            v = lp1 - lp0
            vlen = v.GetLength()
            if vlen < 1e-6:
                continue
            vdir = v / vlen

            # Check whichever endpoint is closer to chamber origin
            d0 = math.hypot(lp0.X, lp0.Y)
            d1 = math.hypot(lp1.X, lp1.Y)
            near_idx = 0 if d0 <= d1 else 1
            lp_near = lp0 if near_idx == 0 else lp1
            lp_far = lp1 if near_idx == 0 else lp0
            pt_world = p0 if near_idx == 0 else p1
            px_mm = lp_near.X * FT_TO_MM
            py_mm = lp_near.Y * FT_TO_MM

            hit_side = None
            axis = None
            target_mm = 0.0
            # Check each of the 4 walls in chamber local coords
            if abs(vdir.X) > 0.7:
                if (-hl - WT_mm - tol_mm) <= px_mm <= (-hl + tol_mm) and abs(py_mm) <= (hw + 100.0):
                    hit_side, axis, target_mm = 1, "X", -hl
                elif (hl - tol_mm) <= px_mm <= (hl + WT_mm + tol_mm) and abs(py_mm) <= (hw + 100.0):
                    hit_side, axis, target_mm = 3, "X", hl
            if hit_side is None and abs(vdir.Y) > 0.7:
                if (-hw - WT_mm - tol_mm) <= py_mm <= (-hw + tol_mm) and abs(px_mm) <= (hl + 100.0):
                    hit_side, axis, target_mm = 2, "Y", -hw
                elif (hw - tol_mm) <= py_mm <= (hw + WT_mm + tol_mm) and abs(px_mm) <= (hl + 100.0):
                    hit_side, axis, target_mm = 4, "Y", hw

            if hit_side is not None:
                inner_pt = lp_near
                if is_line:
                    dvec = lp_near - lp_far
                    denom = dvec.X if axis == "X" else dvec.Y
                    if abs(denom) > 1e-6:
                        target_ft = target_mm * MM_TO_FT
                        far_coord = lp_far.X if axis == "X" else lp_far.Y
                        t_param = (target_ft - far_coord) / denom
                        if t_param > 0.05:
                            cand_pt = lp_far + (dvec * t_param)
                            shift_mm = cand_pt.DistanceTo(lp_near) * FT_TO_MM
                            inner_pt = cand_pt
                            if shift_mm > 1.0 and is_conduit_end_free(c_elem, pt_world):
                                conduit_exts.append({
                                    "conduit": c_elem,
                                    "near_idx": near_idx,
                                    "new_pt_world": trf.OfPoint(cand_pt),
                                    "side": hit_side,
                                })
                                side_ext_counts[hit_side] += 1

                lat_mm = (inner_pt.Y if axis == "X" else inner_pt.X) * FT_TO_MM
                z_mm = inner_pt.Z * FT_TO_MM
                side_hits[hit_side].append({"lat_mm": lat_mm, "z_mm": z_mm, "dia_mm": dia_mm})

        side_clusters = {i: cluster_conduits(side_hits[i]) for i in range(1, 5)}
        all_clusters = [c for i in range(1, 5) for c in side_clusters[i]]

        has_conduits = len(all_clusters) > 0
        top_warn = False
        if has_conduits:
            min_bot_local_z = min(c["z_bot"] for c in all_clusters)
            max_top_local_z = max(c["z_top"] for c in all_clusters)
            # Local Z = 0 is top of chamber; inner top soffit = -TS_mm
            req_inner_floor_local_z = min_bot_local_z - min_clear_mm
            raw_depth = (-TS_mm) - req_inner_floor_local_z
            if raw_depth <= min_depth_mm:
                new_depth_mm = min_depth_mm
            elif step_mm > 1:
                new_depth_mm = min_depth_mm + math.ceil((raw_depth - min_depth_mm) / step_mm) * step_mm
            else:
                new_depth_mm = round(raw_depth)
            inner_floor_local_z = -TS_mm - new_depth_mm
            actual_bot_clear_mm = min_bot_local_z - inner_floor_local_z
            top_clear_mm = (-TS_mm) - max_top_local_z
            if top_clear_mm < 100.0:
                top_warn = True
        else:
            new_depth_mm = old_depth_mm
            inner_floor_local_z = -TS_mm - new_depth_mm
            actual_bot_clear_mm = 0.0

        # Build slot instructions & check diff
        slots = {}
        side_summaries = {}
        needs_update = abs(new_depth_mm - old_depth_mm) > 1.0

        # Compute positive inner-wall Offset matching PLAN/ELEVATION detail (never negative):
        #   (1, Main), (2, Extra), (3, Extra), (4, Main): measured from -half wall (In_Front / In_Left) -> half + lat_center
        #   (1, Extra), (2, Main), (3, Main), (4, Extra): measured from +half wall (In_Back / In_Right) -> half - lat_center
        from_neg_side = set([(1, False), (2, True), (3, True), (4, False)])

        for i in range(1, 5):
            cls = side_clusters[i]
            half_span = (W_mm / 2.0) if i in (1, 3) else (L_mm / 2.0)
            parts = []
            for slot_idx, is_ext in [(0, False), (1, True)]:
                tag = "S%d%s" % (i, "E" if is_ext else "")
                if slot_idx < len(cls):
                    cl = cls[slot_idx]
                    hole_dia = cl["dia_mm"] + pad_mm
                    lowest_center_from_floor = cl["z_min_center"] - inner_floor_local_z
                    if (i, is_ext) in from_neg_side:
                        pos_off = half_span + cl["lat_center"]
                    else:
                        pos_off = half_span - cl["lat_center"]
                    slots[(i, is_ext)] = {
                        "active": 1,
                        "code": cl["code"],
                        "cols": min(3, cl["cols"]),
                        "rows": min(2 if is_ext else 3, cl["rows"]),
                        "dia": hole_dia,
                        "pitch_x": cl["pitch_x_mm"],
                        "pitch_z": cl["pitch_z_mm"],
                        "conn_h": lowest_center_from_floor,
                        "offset": pos_off,
                    }
                    if not is_ext and i in (1, 3):
                        if abs(cl["lat_center"]) <= 1.0:
                            parts.append("%s (%dx%d) @%d" % (
                                cl["code"], cl["cols"], cl["rows"],
                                int(round(lowest_center_from_floor))))
                        else:
                            parts.append("%s (%dx%d) @%d (off %d!)" % (
                                cl["code"], cl["cols"], cl["rows"],
                                int(round(lowest_center_from_floor)), int(round(pos_off))))
                    else:
                        parts.append("%s (%dx%d) @%d (off %d)" % (
                            cl["code"], cl["cols"], cl["rows"],
                            int(round(lowest_center_from_floor)), int(round(pos_off))))
                else:
                    slots[(i, is_ext)] = {
                        "active": 0,
                        "code": "-",
                        "cols": 1,
                        "rows": 1,
                        "dia": 110.0,
                        "pitch_x": 250.0,
                        "pitch_z": 250.0,
                        "conn_h": 0.0,
                        "offset": 0.0,
                    }
                # Check diff against current element parameters
                s_info = slots[(i, is_ext)]
                p_act = get_param(ch, tag + "_Active")
                cur_act = p_act.AsInteger() if p_act else 0
                if cur_act != s_info["active"]:
                    needs_update = True
                elif s_info["active"] == 1:
                    cur_code = get_str(ch, "CNT_Connection %d Type%s" % (i, " Extra" if is_ext else ""), "-")
                    cur_h = get_double_mm(ch, "CNT_Connection %d%s" % (i, " Extra" if is_ext else ""), 0.0)
                    off_name = "CNT_Connection 4 offset Extra" if (i == 4 and is_ext) else ("CNT_Connection %d Offset%s" % (i, " Extra" if is_ext else ""))
                    cur_off = get_double_mm(ch, off_name, 0.0)
                    p_cols = get_param(ch, tag + "_Cols")
                    p_rows = get_param(ch, tag + "_Rows")
                    cur_cols = p_cols.AsInteger() if p_cols else 0
                    cur_rows = p_rows.AsInteger() if p_rows else 0
                    cur_dia = get_double_mm(ch, tag + "_Dia", 0.0)
                    cur_px = get_double_mm(ch, tag + "_Pitch_X", 0.0)
                    cur_pz = get_double_mm(ch, tag + "_Pitch_Z", 0.0)
                    if (cur_code != s_info["code"] or abs(cur_h - s_info["conn_h"]) > 1.0
                            or abs(cur_off - s_info["offset"]) > 1.0
                            or cur_cols != s_info["cols"] or cur_rows != s_info["rows"]
                            or abs(cur_dia - s_info["dia"]) > 1.0
                            or (s_info["cols"] > 1 and abs(cur_px - s_info["pitch_x"]) > 1.0)
                            or (s_info["rows"] > 1 and abs(cur_pz - s_info["pitch_z"]) > 1.0)):
                        needs_update = True

            sum_str = " + ".join(parts) if parts else "-"
            if side_ext_counts[i] > 0 and sum_str != "-":
                sum_str += " [Ext %d]" % side_ext_counts[i]
            side_summaries[i] = sum_str

        if conduit_exts:
            needs_update = True

        status = "TOP WARNING" if top_warn else ("SYNC NEEDED" if needs_update else "OK")
        plan_data = {
            "number": get_str(ch, "CNT_Number", str(get_id_val(ch.Id))),
            "system": get_str(ch, "CNT_System Type", ""),
            "old_depth_mm": old_depth_mm,
            "new_depth_mm": new_depth_mm,
            "has_conduits": has_conduits,
            "actual_bot_clear_mm": actual_bot_clear_mm,
            "slots": slots,
            "conduit_exts": conduit_exts,
            "needs_update": needs_update,
            "side_summaries": side_summaries,
            "status": status,
        }
        rows.append(ChamberPlanRow(ch, plan_data))

    rows.sort(key=lambda r: r.Number)
    return rows


def apply_chamber_updates(doc, rows, min_depth_mm=950.0, step_mm=250.0):
    """Apply chamber Void/Depth/SCD parameters (delta-only) and auto-extend Conduits to inner wall face."""
    conduit_updates = {}
    for r in rows:
        for ext in r.Plan.get("conduit_exts", []):
            c_el = ext["conduit"]
            cid = get_id_val(c_el.Id)
            if cid not in conduit_updates:
                conduit_updates[cid] = {"elem": c_el, "pts": {}}
            conduit_updates[cid]["pts"][ext["near_idx"]] = ext["new_pt_world"]

    ext_count = 0
    for info in conduit_updates.values():
        c_el = info["elem"]
        lc = c_el.Location
        if not hasattr(lc, "Curve") or lc.Curve is None:
            continue
        crv = lc.Curve
        p0 = info["pts"].get(0, crv.GetEndPoint(0))
        p1 = info["pts"].get(1, crv.GetEndPoint(1))
        if p0.DistanceTo(p1) > 0.05:
            lc.Curve = Line.CreateBound(p0, p1)
            ext_count += 1

    updated = 0
    for r in rows:
        p = r.Plan
        if not p.get("needs_update", True):
            continue
        ch = r.Element
        set_param_val(ch, "Min_Inside_Depth", min_depth_mm * MM_TO_FT)
        set_param_val(ch, "Depth_Step", step_mm * MM_TO_FT)
        set_param_val(ch, "Target_Inside_Depth", p["new_depth_mm"] * MM_TO_FT)
        set_param_val(ch, "CNT_Inside Depth", p["new_depth_mm"] * MM_TO_FT)
        for (i, is_ext), s in p["slots"].items():
            tag = "S%d%s" % (i, "E" if is_ext else "")
            suf = " Extra" if is_ext else ""
            p_cur_act = get_param(ch, tag + "_Active")
            cur_act = p_cur_act.AsInteger() if p_cur_act else -1
            if cur_act == 0 and s["active"] == 0 and get_str(ch, "CNT_Connection %d Type%s" % (i, suf), "-") == "-":
                continue
            set_param_val(ch, tag + "_Active", s["active"])
            set_param_val(ch, tag + "_Cols", s["cols"])
            set_param_val(ch, tag + "_Rows", s["rows"])
            set_param_val(ch, tag + "_Dia", s["dia"] * MM_TO_FT)
            set_param_val(ch, tag + "_Pitch_X", s["pitch_x"] * MM_TO_FT)
            set_param_val(ch, tag + "_Pitch_Z", s["pitch_z"] * MM_TO_FT)
            set_param_val(ch, "CNT_Connection %d Type%s" % (i, suf), s["code"])
            set_param_val(ch, "CNT_Connection %d%s" % (i, suf), s["conn_h"] * MM_TO_FT)
            off_name = "CNT_Connection 4 offset Extra" if (i == 4 and is_ext) else ("CNT_Connection %d Offset%s" % (i, suf))
            set_param_val(ch, off_name, s["offset"] * MM_TO_FT)
        updated += 1
    return updated, ext_count


class AutoChamberHandler(IExternalEventHandler):
    def __init__(self):
        self.action = None
        self.payload = None
        self.window = None

    def GetName(self):
        return "P13 Auto Chamber Event Handler"

    def Execute(self, uiapp):
        uidoc = uiapp.ActiveUIDocument
        if not uidoc:
            return
        doc = uidoc.Document
        try:
            if self.action == "FOCUS":
                eid = make_elem_id(self.payload)
                ids = List[ElementId]()
                ids.Add(eid)
                uidoc.Selection.SetElementIds(ids)
                uidoc.ShowElements(ids)
            elif self.action == "APPLY":
                rows = self.payload["rows"]
                min_d = self.payload.get("min_depth_mm", 950.0)
                step_d = self.payload.get("step_mm", 250.0)
                t = Transaction(doc, "P13 Auto Chamber: Extend Conduits, Update Void, Depth & SCD")
                t.Start()
                updated, ext_count = apply_chamber_updates(doc, rows, min_d, step_d)
                t.Commit()
                if self.window:
                    msg = "✅ อัปเดตบ่อ %d ตัว (Extend ท่อชนผิวใน %d เส้น), เจาะรูและ Sync SCD เรียบร้อยแล้ว!" % (updated, ext_count)
                    self.window.run_scan(msg)
            elif self.action == "SCD":
                import chamber_schedule_tool as scd_mod
                try:
                    reload(scd_mod)
                except NameError:
                    import importlib
                    importlib.reload(scd_mod)
                scd_mod.run_chamber_schedule_generator(doc, uidoc)
            elif self.action == "RESET":
                rows = self.payload["rows"]
                min_d = self.payload.get("min_depth_mm", 950.0)
                t = Transaction(doc, "P13 Auto Chamber: Reset Openings")
                t.Start()
                for r in rows:
                    ch = r.Element
                    set_param_val(ch, "Target_Inside_Depth", min_d * MM_TO_FT)
                    set_param_val(ch, "CNT_Inside Depth", min_d * MM_TO_FT)
                    for i in range(1, 5):
                        for is_ext in (False, True):
                            tag = "S%d%s" % (i, "E" if is_ext else "")
                            suf = " Extra" if is_ext else ""
                            set_param_val(ch, tag + "_Active", 0)
                            set_param_val(ch, tag + "_Cols", 1)
                            set_param_val(ch, tag + "_Rows", 1)
                            set_param_val(ch, "CNT_Connection %d Type%s" % (i, suf), "-")
                            set_param_val(ch, "CNT_Connection %d%s" % (i, suf), 0.0)
                            off_name = "CNT_Connection 4 offset Extra" if (i == 4 and is_ext) else ("CNT_Connection %d Offset%s" % (i, suf))
                            set_param_val(ch, off_name, 0.0)
                t.Commit()
                if self.window:
                    self.window.run_scan("🧹 รีเซ็ตรูและความลึกบ่อเป็นค่าเริ่มต้น (1000 mm / ปิดทุกรู) แล้ว")
        except Exception as ex:
            UI.TaskDialog.Show("P13 Auto Chamber Error", str(ex) + "\n" + traceback.format_exc())


class AutoChamberWindow(object):
    def __init__(self):
        xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
        with codecs.open(xaml_path, "r", "utf-8") as f:
            xaml_str = f.read()
        self.win = XamlReader.Parse(xaml_str)
        helper = WindowInteropHelper(self.win)
        helper.Owner = revit.HOST_APP.uiapp.MainWindowHandle

        self.handler = AutoChamberHandler()
        self.handler.window = self
        self.ext_event = ExternalEvent.Create(self.handler)

        self.lbl_doc_name = self.win.FindName("lbl_doc_name")
        self.txt_clearance_mm = self.win.FindName("txt_clearance_mm")
        self.txt_min_depth_mm = self.win.FindName("txt_min_depth_mm")
        self.cmb_step_mm = self.win.FindName("cmb_step_mm")
        self.txt_tol_mm = self.win.FindName("txt_tol_mm")
        self.txt_pad_mm = self.win.FindName("txt_pad_mm")
        self.btn_scan = self.win.FindName("btn_scan")
        self.btn_apply = self.win.FindName("btn_apply")
        self.btn_generate_scd = self.win.FindName("btn_generate_scd")
        self.btn_reset_voids = self.win.FindName("btn_reset_voids")
        self.dg_chambers = self.win.FindName("dg_chambers")
        self.lbl_kpi_total = self.win.FindName("lbl_kpi_total")
        self.lbl_kpi_update = self.win.FindName("lbl_kpi_update")
        self.lbl_kpi_warn = self.win.FindName("lbl_kpi_warn")
        self.lbl_kpi_ok = self.win.FindName("lbl_kpi_ok")
        self.lbl_status = self.win.FindName("lbl_status")

        self.lbl_doc_name.Text = revit.doc.Title
        self.rows = []

        self.btn_scan.Click += self.on_scan_click
        self.btn_apply.Click += self.on_apply_click
        if self.btn_generate_scd is not None:
            self.btn_generate_scd.Click += self.on_scd_click
        self.btn_reset_voids.Click += self.on_reset_click
        self.dg_chambers.MouseDoubleClick += self.on_row_double_click

        # Wire Focus buttons inside DataGrid via routed handler
        self.win.AddHandler(System.Windows.Controls.Primitives.ButtonBase.ClickEvent,
                            System.Windows.RoutedEventHandler(self.on_any_button_click))

        self.run_scan()

    def _get_float(self, tb, default):
        try:
            return float(tb.Text.strip())
        except Exception:
            return default

    def _get_step_mm(self):
        try:
            txt = (self.cmb_step_mm.Text or "").strip()
            if txt:
                return max(1.0, float(txt))
        except Exception:
            pass
        try:
            if self.cmb_step_mm.SelectedItem:
                return max(1.0, float(self.cmb_step_mm.SelectedItem.Content))
        except Exception:
            pass
        return 250.0

    def run_scan(self, custom_msg=None):
        min_clear = self._get_float(self.txt_clearance_mm, 300.0)
        min_depth = self._get_float(self.txt_min_depth_mm, 950.0) if self.txt_min_depth_mm is not None else 950.0
        step_mm = self._get_step_mm()
        tol_mm = self._get_float(self.txt_tol_mm, 50.0)
        pad_mm = self._get_float(self.txt_pad_mm, 50.0)

        self.rows = analyze_chambers(revit.doc, min_clear, step_mm, tol_mm, pad_mm, min_depth_mm=min_depth)
        col = ObservableCollection[object]()
        for r in self.rows:
            col.Add(r)
        self.dg_chambers.ItemsSource = col

        total = len(self.rows)
        upd = sum(1 for r in self.rows if r.StatusText == "SYNC NEEDED")
        warn = sum(1 for r in self.rows if r.StatusText == "TOP WARNING")
        ok = sum(1 for r in self.rows if r.StatusText == "OK")

        self.lbl_kpi_total.Text = str(total)
        self.lbl_kpi_update.Text = str(upd)
        self.lbl_kpi_warn.Text = str(warn)
        self.lbl_kpi_ok.Text = str(ok)

        if custom_msg:
            self.lbl_status.Text = custom_msg
        elif total == 0:
            self.lbl_status.Text = "ไม่พบบ่อ P13_ELE_Chamber_Auto ในไฟล์นี้ (ลองเปิด Sample_ELE_Chamber.rvt)"
        elif upd > 0:
            self.lbl_status.Text = "พบบ่อ %d ตัวที่ต้องอัปเดตรู/ความลึก/Schedule — กด Apply เพื่ออัปเดตอัตโนมัติ" % upd
        else:
            self.lbl_status.Text = "บ่อทั้งหมด %d ตัว Sync ตรงกับท่อและ Schedule แล้ว" % total

    def on_scan_click(self, sender, args):
        self.run_scan()

    def on_apply_click(self, sender, args):
        if not self.rows:
            return
        min_depth = self._get_float(self.txt_min_depth_mm, 950.0) if self.txt_min_depth_mm is not None else 950.0
        step_mm = self._get_step_mm()
        self.handler.action = "APPLY"
        self.handler.payload = {"rows": self.rows, "min_depth_mm": min_depth, "step_mm": step_mm}
        self.ext_event.Raise()

    def on_scd_click(self, sender, args):
        self.handler.action = "SCD"
        self.handler.payload = None
        self.ext_event.Raise()

    def on_reset_click(self, sender, args):
        if not self.rows:
            return
        min_depth = self._get_float(self.txt_min_depth_mm, 950.0) if self.txt_min_depth_mm is not None else 950.0
        self.handler.action = "RESET"
        self.handler.payload = {"rows": self.rows, "min_depth_mm": min_depth}
        self.ext_event.Raise()

    def on_row_double_click(self, sender, args):
        item = self.dg_chambers.SelectedItem
        if item:
            self.handler.action = "FOCUS"
            self.handler.payload = item.ElementIdInt
            self.ext_event.Raise()

    def on_any_button_click(self, sender, args):
        src = args.OriginalSource
        if isinstance(src, System.Windows.Controls.Button) and str(src.Content) == "Focus" and src.Tag is not None:
            self.handler.action = "FOCUS"
            self.handler.payload = int(src.Tag)
            self.ext_event.Raise()

    def show(self):
        self.win.Show()


if __name__ == "__main__":
    w = AutoChamberWindow()
    OPEN_FORMS.append(w)
    w.show()
