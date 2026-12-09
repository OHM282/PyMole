# -*- coding: utf-8 -*-
"""
PyMole Trench CAD Parser (IronPython 2.7 & Python 3 compatible)
===============================================================
Converts .dwg to .dxf via AutoCAD accoreconsole.exe (cached in %TEMP%)
or reads .dxf directly, then extracts precast trench wall panels
(100mm / 150mm / 200mm thickness, straight & 45-deg mitered corners,
blockout-split walls, and continuous outer-edge walls) along with
their nearest CAD MTEXT/TEXT panel marks (e.g., FCNT2AHVTRENCHL001).
"""
from __future__ import print_function, division, unicode_literals

import os
import re
import glob
import math
import codecs
import shutil
import tempfile
import collections

try:
    import clr
    try:
        clr.AddReference("System.Diagnostics.Process")
    except Exception:
        pass
    import System
    from System.Diagnostics import Process, ProcessStartInfo
    HAS_DOTNET = True
except Exception:
    import subprocess
    HAS_DOTNET = False


ACI_COLOR_LABELS = {
    None: "ByLayer (Yellow / CHB1A)",
    "2": "Color 2 (Yellow / CHB1A)",
    "200": "Color 200 (Purple / CHB2A)",
    "4": "Color 4 (Cyan / CHB3A)",
    "6": "Color 6 (Magenta)",
    "1": "Color 1 (Red)",
    "3": "Color 3 (Green)",
    "5": "Color 5 (Blue)",
    "7": "Color 7 (White)",
}

# Colors known to be non-precast background structure (e.g. gray cast-in-place headers)
EXCLUDED_COLORS = set(["252", "8", "9", "250", "251", "253", "254", "255"])


def find_accoreconsole():
    """Find installed AutoCAD accoreconsole.exe (newest version first)."""
    candidates = []
    for yr in ("2027", "2026", "2025", "2024", "2023", "2022", "2021"):
        p = os.path.join(
            r"C:\Program Files\Autodesk",
            "AutoCAD " + yr,
            "accoreconsole.exe"
        )
        if os.path.isfile(p):
            candidates.append(p)
    if not candidates:
        for p in glob.glob(r"C:\Program Files\Autodesk\AutoCAD*\accoreconsole.exe"):
            if os.path.isfile(p):
                candidates.append(p)
    return candidates[0] if candidates else None


def convert_dwg_to_dxf(dwg_path, force=False):
    """Convert .dwg to cached ASCII .dxf using AutoCAD accoreconsole.exe."""
    if not os.path.isfile(dwg_path):
        raise IOError("CAD file not found: " + dwg_path)

    ext = os.path.splitext(dwg_path)[1].lower()
    if ext == ".dxf":
        return dwg_path

    if ext != ".dwg":
        raise ValueError("Unsupported CAD format (expected .dwg or .dxf): " + ext)

    cache_dir = os.path.join(tempfile.gettempdir(), "PyMole_TrenchCAD_Cache")
    if not os.path.isdir(cache_dir):
        os.makedirs(cache_dir)

    st = os.stat(dwg_path)
    base = os.path.splitext(os.path.basename(dwg_path))[0]
    safe_base = re.sub(r"[^A-Za-z0-9_\-]+", "_", base)[:60]
    sig = "{0}_{1}_{2}".format(safe_base, int(st.st_size), int(st.st_mtime))
    dxf_out = os.path.join(cache_dir, sig + ".dxf")

    if (not force) and os.path.isfile(dxf_out) and os.path.getsize(dxf_out) > 1024:
        return dxf_out

    accore = find_accoreconsole()
    if not accore:
        raise RuntimeError(
            "ไม่พบ AutoCAD (accoreconsole.exe) ในเครื่อง\n"
            "กรุณา Save As ไฟล์ CAD เป็น .dxf (ASCII) ใน AutoCAD แล้วเลือกไฟล์ .dxf แทนครับ"
        )

    # Copy DWG to temp ASCII path so locked/Thai-path files never fail in accoreconsole
    tmp_dwg = os.path.join(cache_dir, sig + ".dwg")
    shutil.copy2(dwg_path, tmp_dwg)

    scr_path = os.path.join(cache_dir, sig + ".scr")
    scr_content = (
        "_DXFOUT\r\n"
        + dxf_out + "\r\n"
        + "_Version\r\n"
        + "2018\r\n"
        + "16\r\n"
        + "_QUIT\r\n"
        + "_Y\r\n"
    )
    with open(scr_path, "wb") as f:
        f.write(scr_content.encode("ascii", "ignore"))

    args = '/i "{0}" /s "{1}" /l en-US'.format(tmp_dwg, scr_path)
    if HAS_DOTNET:
        psi = ProcessStartInfo()
        psi.FileName = accore
        psi.Arguments = args
        psi.UseShellExecute = False
        psi.CreateNoWindow = True
        psi.RedirectStandardOutput = True
        psi.RedirectStandardError = True
        proc = Process.Start(psi)
        # Read asynchronously or wait with timeout (60s)
        proc.StandardOutput.ReadToEnd()
        proc.WaitForExit(60000)
        if not proc.HasExited:
            try:
                proc.Kill()
            except Exception:
                pass
    else:
        subprocess.call([accore, "/i", tmp_dwg, "/s", scr_path, "/l", "en-US"])

    # Clean up temp dwg copy & script
    for p in (tmp_dwg, scr_path):
        try:
            if os.path.isfile(p):
                os.remove(p)
        except Exception:
            pass

    if not (os.path.isfile(dxf_out) and os.path.getsize(dxf_out) > 1024):
        raise RuntimeError("แปลงไฟล์ .dwg เป็น .dxf ไม่สำเร็จ กรุณาลอง Save As เป็น .dxf จาก AutoCAD")

    return dxf_out


def strip_mtext(s):
    """Strip AutoCAD MTEXT formatting codes."""
    if not s:
        return ""
    s = re.sub(r"\\P", " ", s)
    s = re.sub(r"\\[A-Za-z][^;]*;", "", s)
    s = s.replace("{", "").replace("}", "")
    return s.strip()


def _iter_dxf_pairs(dxf_path):
    """Stream (group_code, value) pairs from ASCII DXF."""
    with codecs.open(dxf_path, "r", encoding="utf-8", errors="ignore") as f:
        while True:
            c = f.readline()
            if not c:
                break
            v = f.readline()
            if not v:
                break
            yield c.strip(), v.strip()


def parse_dxf_raw(dxf_path):
    """
    Parse ENTITIES section of DXF into:
      - lines: list of dicts {layer, color, truecolor, x1, y1, x2, y2}
      - texts: list of dicts {layer, text, x, y, type}
      - layer_colors: dict {layer_name: color_str}
      - line_layers: Counter of layers containing LINE/LWPOLYLINE
    """
    in_entities = False
    in_tables = False
    cur_ent = None
    cur_layer = None
    layer_colors = {}

    lines = []
    texts = []
    line_layers = collections.Counter()

    def _flush_ent(e):
        if not e:
            return
        et = e["type"]
        lay = e["layer"]
        if et == "LINE":
            if e["x1"] is not None and e["x2"] is not None:
                lines.append({
                    "layer": lay,
                    "color": e["color"],
                    "truecolor": e["truecolor"],
                    "x1": e["x1"], "y1": e["y1"],
                    "x2": e["x2"], "y2": e["y2"],
                })
                line_layers[lay] += 1
        elif et == "LWPOLYLINE":
            pts = e["pts"]
            n = len(pts)
            if n >= 2:
                closed = bool(e["flags"] & 1)
                cnt = n if closed else n - 1
                for i in range(cnt):
                    p1 = pts[i]
                    p2 = pts[(i + 1) % n]
                    lines.append({
                        "layer": lay,
                        "color": e["color"],
                        "truecolor": e["truecolor"],
                        "x1": p1[0], "y1": p1[1],
                        "x2": p2[0], "y2": p2[1],
                    })
                    line_layers[lay] += 1
        elif et in ("MTEXT", "TEXT"):
            txt = strip_mtext(e["text"])
            if txt and e["x1"] is not None:
                texts.append({
                    "layer": lay,
                    "text": txt,
                    "x": e["x1"],
                    "y": e["y1"],
                    "type": et,
                })

    it = _iter_dxf_pairs(dxf_path)
    for code, val in it:
        if code == "0" and val == "SECTION":
            try:
                _, v2 = next(it)
            except StopIteration:
                break
            if v2 == "ENTITIES":
                in_entities = True
            elif v2 == "TABLES":
                in_tables = True
            continue

        if code == "0" and val == "ENDSEC":
            if cur_ent:
                _flush_ent(cur_ent)
                cur_ent = None
            if cur_layer and "name" in cur_layer:
                layer_colors[cur_layer["name"]] = cur_layer.get("color", None)
                cur_layer = None
            in_entities = False
            in_tables = False
            continue

        if in_tables:
            if code == "0":
                if cur_layer and "name" in cur_layer:
                    layer_colors[cur_layer["name"]] = cur_layer.get("color", None)
                cur_layer = {} if val == "LAYER" else None
            elif cur_layer is not None:
                if code == "2":
                    cur_layer["name"] = val
                elif code == "62":
                    cur_layer["color"] = val
            continue

        if in_entities:
            if code == "0":
                if cur_ent:
                    _flush_ent(cur_ent)
                if val in ("LINE", "LWPOLYLINE", "MTEXT", "TEXT"):
                    cur_ent = {
                        "type": val, "layer": "0",
                        "color": None, "truecolor": None,
                        "x1": None, "y1": None,
                        "x2": None, "y2": None,
                        "pts": [], "flags": 0, "text": ""
                    }
                else:
                    cur_ent = None
            elif cur_ent is not None:
                if code == "8":
                    cur_ent["layer"] = val
                elif code == "62":
                    cur_ent["color"] = val
                elif code == "420":
                    cur_ent["truecolor"] = val
                elif code == "70":
                    try:
                        cur_ent["flags"] = int(val)
                    except ValueError:
                        pass
                elif code in ("1", "3"):
                    cur_ent["text"] += val
                elif code == "10":
                    fv = float(val)
                    if cur_ent["type"] == "LWPOLYLINE":
                        cur_ent["pts"].append([fv, 0.0])
                    elif cur_ent["x1"] is None:
                        cur_ent["x1"] = fv
                elif code == "20":
                    fv = float(val)
                    if cur_ent["type"] == "LWPOLYLINE":
                        if cur_ent["pts"]:
                            cur_ent["pts"][-1][1] = fv
                    elif cur_ent["y1"] is None:
                        cur_ent["y1"] = fv
                elif code == "11" and cur_ent["type"] == "LINE":
                    cur_ent["x2"] = float(val)
                elif code == "21" and cur_ent["type"] == "LINE":
                    cur_ent["y2"] = float(val)

    return {
        "lines": lines,
        "texts": texts,
        "layer_colors": layer_colors,
        "line_layers": line_layers,
    }


def _color_label(color_key):
    if color_key in ACI_COLOR_LABELS:
        return ACI_COLOR_LABELS[color_key]
    return "Color " + str(color_key)


def _point_to_seg_dist(px, py, x1, y1, x2, y2):
    dx = x2 - x1
    dy = y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-9:
        return math.hypot(px - x1, py - y1)
    u = ((px - x1) * dx + (py - y1) * dy) / l2
    if u < 0.0:
        u = 0.0
    elif u > 1.0:
        u = 1.0
    return math.hypot(px - (x1 + u * dx), py - (y1 + u * dy))


def _extract_panels_for_group(group_lines, color_key, max_panel_len=6800.0,
                              allowed_widths=(100.0, 150.0, 200.0), width_tol=6.0):
    """Pair parallel opposing wall faces into precast panel records."""
    segs = []
    long_refs = []
    for l in group_lines:
        dx = l["x2"] - l["x1"]
        dy = l["y2"] - l["y1"]
        L = math.hypot(dx, dy)
        if L < 105.0:
            continue
        ang = math.atan2(dy, dx)
        if ang < 0.0:
            ang += math.pi
        if ang >= math.pi - 1e-4:
            ang = 0.0
        ux = math.cos(ang)
        uy = math.sin(ang)
        nx = -uy
        ny = ux
        t1 = l["x1"] * ux + l["y1"] * uy
        t2 = l["x2"] * ux + l["y2"] * uy
        if t1 > t2:
            t1, t2 = t2, t1
        n_off = l["x1"] * nx + l["y1"] * ny
        s = {
            "ux": ux, "uy": uy, "nx": nx, "ny": ny,
            "ang": ang, "t1": t1, "t2": t2, "n": n_off, "L": L,
            "x1": l["x1"], "y1": l["y1"], "x2": l["x2"], "y2": l["y2"],
        }
        if L > max_panel_len:
            long_refs.append(s)
        else:
            segs.append(s)

    if not segs:
        return []

    # Deduplicate overlapping identical segments (in world coords via a's frame to avoid lever-arm drift!)
    dedup = []
    for s in segs:
        is_dup = False
        ux, uy, nx, ny = s["ux"], s["uy"], s["nx"], s["ny"]
        for d in dedup:
            if abs(s["ang"] - d["ang"]) >= 0.01:
                continue
            dn = abs(s["n"] - 0.5 * ((d["x1"] + d["x2"]) * nx + (d["y1"] + d["y2"]) * ny))
            if dn >= 1.0:
                continue
            dt1, dt2 = sorted([d["x1"] * ux + d["y1"] * uy, d["x2"] * ux + d["y2"] * uy])
            if abs(s["t1"] - dt1) < 1.0 and abs(s["t2"] - dt2) < 1.0:
                is_dup = True
                break
        if not is_dup:
            dedup.append(s)

    # Cluster collinear lines by (ang, perpendicular distance in ref's exact frame within 1.5mm)
    clusters = []
    for s in dedup:
        placed = False
        for cl in clusters:
            ref = cl[0]
            if abs(s["ang"] - ref["ang"]) < 0.01:
                sn_ref = 0.5 * ((s["x1"] + s["x2"]) * ref["nx"] + (s["y1"] + s["y2"]) * ref["ny"])
                if abs(sn_ref - ref["n"]) < 1.5:
                    cl.append(s)
                    placed = True
                    break
        if not placed:
            clusters.append([s])

    # Merge touching end-to-end collinear pieces (-2.0 <= gap <= 1.0mm) within each cluster.
    # Never swallow deeply overlapping segments (gap < -2.0), which can be background slab lines (e.g. R037)!
    merged = []
    for cl in clusters:
        ref = cl[0]
        ux, uy, nx, ny = ref["ux"], ref["uy"], ref["nx"], ref["ny"]
        # Normalize every item in cluster into ref's exact basis before sorting & merging
        cl_norm = []
        for s in cl:
            st1, st2 = sorted([s["x1"] * ux + s["y1"] * uy, s["x2"] * ux + s["y2"] * uy])
            sn = 0.5 * ((s["x1"] + s["x2"]) * nx + (s["y1"] + s["y2"]) * ny)
            ns = dict(s)
            ns["ux"], ns["uy"], ns["nx"], ns["ny"], ns["ang"] = ux, uy, nx, ny, ref["ang"]
            ns["t1"], ns["t2"], ns["n"], ns["L"] = st1, st2, sn, st2 - st1
            cl_norm.append(ns)
        cl_norm.sort(key=lambda s: (s["t1"], -s["L"]))
        cl_merged = []
        for s in cl_norm:
            if cl_merged:
                prev = cl_merged[-1]
                gap = s["t1"] - prev["t2"]
                if -2.0 <= gap <= 1.0:
                    new_t1 = min(prev["t1"], s["t1"])
                    new_t2 = max(prev["t2"], s["t2"])
                    if (new_t2 - new_t1) <= max_panel_len:
                        prev["t1"] = new_t1
                        prev["t2"] = new_t2
                        prev["L"] = new_t2 - new_t1
                        prev["x1"] = new_t1 * ux + prev["n"] * nx
                        prev["y1"] = new_t1 * uy + prev["n"] * ny
                        prev["x2"] = new_t2 * ux + prev["n"] * nx
                        prev["y2"] = new_t2 * uy + prev["n"] * ny
                        continue
            cl_merged.append(s)
        merged.extend(cl_merged)

    # Phase 1: score all candidate opposing face pairs (ALWAYS projecting b into a's EXACT frame!)
    pair_cands = []
    n_seg = len(merged)
    for i in range(n_seg):
        a = merged[i]
        ux, uy, nx, ny = a["ux"], a["uy"], a["nx"], a["ny"]
        for j in range(i + 1, n_seg):
            b = merged[j]
            if abs(a["ang"] - b["ang"]) > 0.015:
                continue
            b_n = 0.5 * ((b["x1"] + b["x2"]) * nx + (b["y1"] + b["y2"]) * ny)
            dn = abs(a["n"] - b_n)
            std_w = None
            for w in allowed_widths:
                if abs(dn - w) <= width_tol:
                    std_w = w
                    break
            if std_w is None:
                continue
            b_t1, b_t2 = sorted([b["x1"] * ux + b["y1"] * uy, b["x2"] * ux + b["y2"] * uy])
            ov = min(a["t2"], b_t2) - max(a["t1"], b_t1)
            if ov < 80.0:
                continue
            max_L = max(a["L"], b["L"])
            min_L = min(a["L"], b["L"])
            ratio = ov / max_L
            sub_ratio = ov / min_L
            if sub_ratio < 0.75:
                continue
            # Prefer full overlap (ratio >= 0.75), then thinner wall (100 over 200), then higher overlap
            score = (1 if ratio >= 0.75 else 0, -std_w, round(ratio, 3), ov)
            pair_cands.append((score, i, j, std_w))

    pair_cands.sort(key=lambda x: x[0], reverse=True)
    used = set()
    panels = []

    def _make_panel(ux, uy, nx, ny, ang, t_min, t_max, n_mid, std_w, long_nx=None, long_ny=None):
        p1x = t_min * ux + n_mid * nx
        p1y = t_min * uy + n_mid * ny
        p2x = t_max * ux + n_mid * nx
        p2y = t_max * uy + n_mid * ny
        ang_deg = round(math.degrees(ang), 2)
        ang_mod90 = ang_deg % 90.0
        is_diag = (5.0 < ang_mod90 < 85.0)
        return {
            "length_mm": round(t_max - t_min, 2),
            "width_mm": int(round(std_w)),
            "angle_rad": ang,
            "angle_deg": ang_deg,
            "is_diagonal": is_diag,
            "long_nx": long_nx,
            "long_ny": long_ny,
            "cx": 0.5 * (p1x + p2x),
            "cy": 0.5 * (p1y + p2y),
            "p1": (p1x, p1y),
            "p2": (p2x, p2y),
            "color": color_key,
            "color_label": _color_label(color_key),
            "mark": "",
            "mark_x": None,
            "mark_y": None,
            "mark_dist": None,
        }

    for score, i, j, std_w in pair_cands:
        if i in used or j in used:
            continue
        # Always use the LONGER face's exact basis (ux, uy, nx, ny) and re-project the shorter face into it!
        if merged[i]["L"] >= merged[j]["L"]:
            a, b = merged[i], merged[j]
        else:
            a, b = merged[j], merged[i]
        ux, uy, nx, ny = a["ux"], a["uy"], a["nx"], a["ny"]
        b_t1, b_t2 = sorted([b["x1"] * ux + b["y1"] * uy, b["x2"] * ux + b["y2"] * uy])
        b_n = 0.5 * ((b["x1"] + b["x2"]) * nx + (b["y1"] + b["y2"]) * ny)

        t_min = min(a["t1"], b_t1)
        t_max = max(a["t2"], b_t2)
        used.add(i)
        used.add(j)
        # Absorb split segments along either face (e.g. opposite side of a 250mm blockout)
        for k in range(n_seg):
            if k in used:
                continue
            c = merged[k]
            if abs(c["ang"] - a["ang"]) > 0.015:
                continue
            c_n = 0.5 * ((c["x1"] + c["x2"]) * nx + (c["y1"] + c["y2"]) * ny)
            if abs(c_n - a["n"]) < 2.0 or abs(c_n - b_n) < 2.0:
                c_t1, c_t2 = sorted([c["x1"] * ux + c["y1"] * uy, c["x2"] * ux + c["y2"] * uy])
                if c_t1 >= t_min - 5.0 and c_t2 <= t_max + 5.0:
                    used.add(k)
        # Determine which opposing face is longer (critical for 45-deg mitered trapezoid corners)
        long_nx = None
        long_ny = None
        if abs(a["L"] - b["L"]) > 15.0:
            sgn = 1.0 if a["n"] > b_n else -1.0
            long_nx = sgn * nx
            long_ny = sgn * ny
        n_mid = 0.5 * (a["n"] + b_n)
        panels.append(_make_panel(
            ux, uy, nx, ny, a["ang"], t_min, t_max, n_mid, std_w,
            long_nx=long_nx, long_ny=long_ny
        ))

    # Phase 2: pair remaining segments against continuous outer/inner reference lines (> max_panel_len)
    for i in range(n_seg):
        if i in used:
            continue
        a = merged[i]
        if a["L"] < 300.0:
            continue
        ux, uy, nx, ny = a["ux"], a["uy"], a["nx"], a["ny"]
        best = None
        for r in long_refs:
            if abs(a["ang"] - r["ang"]) > 0.015:
                continue
            r_n = 0.5 * ((r["x1"] + r["x2"]) * nx + (r["y1"] + r["y2"]) * ny)
            dn = abs(a["n"] - r_n)
            std_w = None
            for w in allowed_widths:
                if abs(dn - w) <= width_tol:
                    std_w = w
                    break
            if std_w is None:
                continue
            r_t1, r_t2 = sorted([r["x1"] * ux + r["y1"] * uy, r["x2"] * ux + r["y2"] * uy])
            ov = min(a["t2"], r_t2) - max(a["t1"], r_t1)
            if ov / a["L"] >= 0.85:
                if best is None or std_w < best[0]:
                    best = (std_w, r_n)
        if best:
            std_w, r_n = best
            used.add(i)
            n_mid = 0.5 * (a["n"] + r_n)
            panels.append(_make_panel(ux, uy, nx, ny, a["ang"], a["t1"], a["t2"], n_mid, std_w))

    return panels


def _is_panel_mark_text(txt):
    """Identify precast panel mark strings (e.g. FCNT2AHVTRENCHL001, excludes titles/notes)."""
    u = txt.upper().strip()
    if len(u) < 4 or len(u) > 40:
        return False
    if " " in u:
        return False
    if "TRENCH" in u or "PRECAST" in u or "PC" in u or re.match(r"^[A-Z]{2,}[0-9]+[A-Z0-9\-_]+$", u):
        return True
    return False


def extract_trench_panels_from_cad(cad_path, target_layer=None, force_convert=False):
    """
    Full pipeline:
      1. Convert .dwg -> .dxf (cached) or read .dxf
      2. Auto-detect main precast layer (defaults to 'Part' if present, else layer with most lines)
      3. Group lines by color (excluding gray structural colors) and extract panels
      4. Assign nearest CAD MTEXT/TEXT panel mark (1-to-1 greedy nearest assignment)
    Returns dict:
      {
        "dxf_path": str,
        "layer_used": str,
        "available_layers": list of (layer, count),
        "zones": list of (color_key, color_label, count),
        "panels": list of panel dicts,
        "total_marks": int,
        "matched_marks": int,
      }
    """
    dxf_path = convert_dwg_to_dxf(cad_path, force=force_convert)
    raw = parse_dxf_raw(dxf_path)

    line_layers = raw["line_layers"]
    avail_layers = sorted(line_layers.items(), key=lambda kv: -kv[1])

    layer_used = target_layer
    if not layer_used:
        # Prefer "Part" (Tekla/CAD export standard), otherwise layer with most lines
        for lay, _ in avail_layers:
            if lay.lower() == "part":
                layer_used = lay
                break
        if not layer_used and avail_layers:
            layer_used = avail_layers[0][0]

    # Group lines on layer_used by entity color
    by_color = collections.defaultdict(list)
    for l in raw["lines"]:
        if layer_used and l["layer"] != layer_used:
            continue
        col = l["color"]
        if col in EXCLUDED_COLORS:
            continue
        by_color[col].append(l)

    all_panels = []
    zone_counts = []
    for col, grp_lines in sorted(by_color.items(), key=lambda kv: -len(kv[1])):
        ps = _extract_panels_for_group(grp_lines, col)
        if ps:
            all_panels.extend(ps)
            zone_counts.append((col, _color_label(col), len(ps)))

    # Collect candidate panel mark texts
    marks = []
    for t in raw["texts"]:
        if _is_panel_mark_text(t["text"]):
            marks.append(t)

    # Assign nearest CAD MTEXT/TEXT panel marks (1-to-1 greedy), then re-stitch
    # any precast panel split into two halves by a 50-265mm cable blockout / sleeve opening!
    def _assign_marks(panels_list):
        for p in panels_list:
            p["mark"] = ""
            p["mark_x"] = None
            p["mark_y"] = None
            p["mark_dist"] = None
        pairs = []
        for mi, m in enumerate(marks):
            mx, my = m["x"], m["y"]
            for pi, p in enumerate(panels_list):
                if abs(mx - p["cx"]) > p["length_mm"] * 0.6 + 1000.0:
                    continue
                if abs(my - p["cy"]) > p["length_mm"] * 0.6 + 1000.0:
                    continue
                d = _point_to_seg_dist(mx, my, p["p1"][0], p["p1"][1], p["p2"][0], p["p2"][1])
                if d <= 850.0:
                    pairs.append((d, mi, pi))
        pairs.sort(key=lambda x: x[0])
        used_m = set()
        used_p = set()
        for d, mi, pi in pairs:
            if mi in used_m or pi in used_p:
                continue
            used_m.add(mi)
            used_p.add(pi)
            m = marks[mi]
            p = panels_list[pi]
            p["mark"] = m["text"]
            p["mark_x"] = m["x"]
            p["mark_y"] = m["y"]
            p["mark_dist"] = round(d, 1)
        return len(used_p)

    _assign_marks(all_panels)

    # Re-stitch collinear same-color, same-width panels separated by a blockout/sleeve gap (50..265mm)
    # when combined length <= 6400mm and at least one half has no distinct Mark of its own.
    stitched = True
    while stitched:
        stitched = False
        best_merge = None
        n_p = len(all_panels)
        for i in range(n_p):
            a = all_panels[i]
            ux = math.cos(a["angle_rad"])
            uy = math.sin(a["angle_rad"])
            nx = -uy
            ny = ux
            na = a["cx"] * nx + a["cy"] * ny
            ta1, ta2 = sorted([a["p1"][0] * ux + a["p1"][1] * uy, a["p2"][0] * ux + a["p2"][1] * uy])
            for j in range(i + 1, n_p):
                b = all_panels[j]
                if a["color"] != b["color"] or a["width_mm"] != b["width_mm"]:
                    continue
                if abs(a["angle_rad"] - b["angle_rad"]) > 0.015:
                    continue
                # Never merge two panels that BOTH already have their own distinct CAD mark
                if a["mark"] and b["mark"]:
                    continue
                nb = b["cx"] * nx + b["cy"] * ny
                if abs(na - nb) > 4.0:
                    continue
                tb1, tb2 = sorted([b["p1"][0] * ux + b["p1"][1] * uy, b["p2"][0] * ux + b["p2"][1] * uy])
                gap = max(tb1 - ta2, ta1 - tb2)
                if not (45.0 <= gap <= 265.0):
                    continue
                t_min = min(ta1, tb1)
                t_max = max(ta2, tb2)
                comb_len = t_max - t_min
                if comb_len > 6400.0:
                    continue
                # Prefer merging gaps closest to standard 250mm blockout or 60mm sleeve
                if best_merge is None or gap < best_merge[0]:
                    best_merge = (gap, i, j, ux, uy, nx, ny, 0.5 * (na + nb), t_min, t_max)
        if best_merge is not None:
            gap, i, j, ux, uy, nx, ny, n_mid, t_min, t_max = best_merge
            a = all_panels[i]
            b = all_panels[j]
            p1x = t_min * ux + n_mid * nx
            p1y = t_min * uy + n_mid * ny
            p2x = t_max * ux + n_mid * nx
            p2y = t_max * uy + n_mid * ny
            a["p1"] = (p1x, p1y)
            a["p2"] = (p2x, p2y)
            a["cx"] = 0.5 * (p1x + p2x)
            a["cy"] = 0.5 * (p1y + p2y)
            a["length_mm"] = round(t_max - t_min, 2)
            if (not a["mark"]) and b["mark"]:
                a["mark"] = b["mark"]
                a["mark_x"] = b["mark_x"]
                a["mark_y"] = b["mark_y"]
                a["mark_dist"] = b["mark_dist"]
            all_panels.pop(j)
            stitched = True

    # Re-run mark assignment once after stitching so every stitched panel gets its exact mark
    matched_marks = _assign_marks(all_panels)

    # Short-Stub & Blockout-Bridge Extension Pass:
    # 1) Recovers opposing short stubs (25..105mm) touching an end (gap <= 2mm, e.g. R002: 6011.3+88.7=6100)
    #    OR separated by a 45..265mm blockout gap (e.g. L031: 4314.8+250+55.2=4620).
    # 2) Recovers single-face extensions (25..300mm) bridged by a col=None blockout line (100..265mm)
    #    at a panel end (e.g. L056: 5783.0 + 125.0 + 144.5 = 6052.5).
    short_by_color = collections.defaultdict(list)
    ext_by_color = collections.defaultdict(list)
    bridge_lines = []
    for l in raw["lines"]:
        if layer_used and l["layer"] != layer_used:
            continue
        col = l["color"]
        if col in EXCLUDED_COLORS:
            continue
        dx = l["x2"] - l["x1"]
        dy = l["y2"] - l["y1"]
        L = math.hypot(dx, dy)
        if L < 25.0 or L > 320.0:
            continue
        ang = math.atan2(dy, dx)
        if ang < 0.0:
            ang += math.pi
        if ang >= math.pi - 1e-4:
            ang = 0.0
        ux = math.cos(ang)
        uy = math.sin(ang)
        nx = -uy
        ny = ux
        t1, t2 = sorted([l["x1"] * ux + l["y1"] * uy, l["x2"] * ux + l["y2"] * uy])
        n_off = l["x1"] * nx + l["y1"] * ny
        rec_s = {"ang": ang, "t1": t1, "t2": t2, "n": n_off, "L": L}
        if 25.0 <= L < 105.0:
            short_by_color[col].append(rec_s)
        if 25.0 <= L <= 300.0:
            ext_by_color[col].append(rec_s)
        if col is None and 100.0 <= L <= 265.0:
            bridge_lines.append(rec_s)

    def _is_range_blocked(idx_self, ang, ux, uy, nx, ny, n_mid, r_t1, r_t2):
        for j, o in enumerate(all_panels):
            if j == idx_self or abs(o["angle_rad"] - ang) > 0.015:
                continue
            on = o["cx"] * nx + o["cy"] * ny
            if abs(on - n_mid) <= 50.0:
                ot1, ot2 = sorted([o["p1"][0] * ux + o["p1"][1] * uy, o["p2"][0] * ux + o["p2"][1] * uy])
                if ot2 > r_t1 + 5.0 and ot1 < r_t2 - 5.0:
                    return True
        return False

    for idx_p, p in enumerate(all_panels):
        ux = math.cos(p["angle_rad"])
        uy = math.sin(p["angle_rad"])
        nx = -uy
        ny = ux
        n_mid = p["cx"] * nx + p["cy"] * ny
        hw = 0.5 * p["width_mm"]
        n_face1 = n_mid + hw
        n_face2 = n_mid - hw
        tp1, tp2 = sorted([p["p1"][0] * ux + p["p1"][1] * uy, p["p2"][0] * ux + p["p2"][1] * uy])
        changed = False

        # Pass A: Opposing short stubs (25..105mm) on BOTH faces (touching <=2mm OR across 45..265mm blockout)
        cands_s = short_by_color.get(p["color"])
        if cands_s:
            f1_stubs = []
            f2_stubs = []
            for s in cands_s:
                if abs(s["ang"] - p["angle_rad"]) > 0.015:
                    continue
                if abs(s["n"] - n_face1) <= 3.0:
                    f1_stubs.append(s)
                elif abs(s["n"] - n_face2) <= 3.0:
                    f2_stubs.append(s)
            if f1_stubs and f2_stubs:
                for s1 in f1_stubs:
                    has_opp = any(abs(s1["t1"] - s2["t1"]) <= 3.0 and abs(s1["t2"] - s2["t2"]) <= 3.0 for s2 in f2_stubs)
                    if not has_opp:
                        continue
                    gap_left = tp1 - s1["t2"]
                    gap_right = s1["t1"] - tp2
                    if ((-2.0 <= gap_left <= 2.0) or (45.0 <= gap_left <= 265.0)) and (tp2 - s1["t1"]) <= 6400.0:
                        if not _is_range_blocked(idx_p, p["angle_rad"], ux, uy, nx, ny, n_mid, s1["t1"], tp1):
                            tp1 = s1["t1"]
                            changed = True
                    elif ((-2.0 <= gap_right <= 2.0) or (45.0 <= gap_right <= 265.0)) and (s1["t2"] - tp1) <= 6400.0:
                        if not _is_range_blocked(idx_p, p["angle_rad"], ux, uy, nx, ny, n_mid, tp2, s1["t2"]):
                            tp2 = s1["t2"]
                            changed = True

        # Pass B: col=None blockout bridge line touching tp1 or tp2 + collinear same-color extension past it
        cands_e = ext_by_color.get(p["color"])
        if p["color"] is not None and cands_e and bridge_lines:
            for br in bridge_lines:
                if abs(br["ang"] - p["angle_rad"]) > 0.015:
                    continue
                if not (abs(br["n"] - n_face1) <= 3.0 or abs(br["n"] - n_face2) <= 3.0):
                    continue
                # Bridge touching left end (tp1)
                if abs(br["t2"] - tp1) <= 2.5:
                    for ex in cands_e:
                        if abs(ex["ang"] - p["angle_rad"]) > 0.015 or abs(ex["n"] - br["n"]) > 3.0:
                            continue
                        if abs(ex["t2"] - br["t1"]) <= 2.5 and (tp2 - ex["t1"]) <= 6400.0:
                            if not _is_range_blocked(idx_p, p["angle_rad"], ux, uy, nx, ny, n_mid, ex["t1"], tp1):
                                tp1 = ex["t1"]
                                changed = True
                                break
                # Bridge touching right end (tp2)
                elif abs(br["t1"] - tp2) <= 2.5:
                    for ex in cands_e:
                        if abs(ex["ang"] - p["angle_rad"]) > 0.015 or abs(ex["n"] - br["n"]) > 3.0:
                            continue
                        if abs(ex["t1"] - br["t2"]) <= 2.5 and (ex["t2"] - tp1) <= 6400.0:
                            if not _is_range_blocked(idx_p, p["angle_rad"], ux, uy, nx, ny, n_mid, tp2, ex["t2"]):
                                tp2 = ex["t2"]
                                changed = True
                                break

        if changed:
            p1x = tp1 * ux + n_mid * nx
            p1y = tp1 * uy + n_mid * ny
            p2x = tp2 * ux + n_mid * nx
            p2y = tp2 * uy + n_mid * ny
            p["p1"] = (p1x, p1y)
            p["p2"] = (p2x, p2y)
            p["cx"] = 0.5 * (p1x + p2x)
            p["cy"] = 0.5 * (p1y + p2y)
            p["length_mm"] = round(tp2 - tp1, 2)

    # Recompute zone counts after stitching
    z_map = collections.OrderedDict()
    for p in all_panels:
        ck = p["color"]
        if ck not in z_map:
            z_map[ck] = [p["color_label"], 0]
        z_map[ck][1] += 1
    zone_counts = [(ck, v[0], v[1]) for ck, v in sorted(z_map.items(), key=lambda kv: -kv[1][1])]

    # Sort panels neatly by mark (marks first, then coordinates)
    all_panels.sort(key=lambda p: (0 if p["mark"] else 1, p["mark"], round(p["cx"]), round(p["cy"])))

    return {
        "dxf_path": dxf_path,
        "layer_used": layer_used or "",
        "available_layers": avail_layers,
        "zones": zone_counts,
        "panels": all_panels,
        "total_marks": len(marks),
        "matched_marks": matched_marks,
    }


def round_length_mm(length_mm, step_mm):
    """Round panel length to nearest step_mm (e.g., 10mm -> 1129.22 becomes 1130)."""
    step = float(step_mm)
    if step <= 0:
        return int(round(length_mm))
    return int(round(length_mm / step) * step)
