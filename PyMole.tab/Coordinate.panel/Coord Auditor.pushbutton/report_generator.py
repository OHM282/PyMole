# -*- coding: utf-8 -*-
"""
PyMole Coord Auditor - Executive HTML Dashboard, CSV Exporter & Trend Tracker
=============================================================================
Generates:
  1. Self-contained Interactive HTML Dashboard (offline-ready, SVG charts, zone filter,
     expandable forensic rows, browser CSV export, day-over-day drift diff banner)
  2. UTF-8-BOM CSV report (opens cleanly in Microsoft Excel with Thai support)
  3. Rolling audit_history.json (last 60 runs for daily drift trend & "New Failures" diff)
  4. Optional Webhook notification (Microsoft Teams / Slack / Discord / Power Automate)

Compatible with: IronPython 2.7 & Python 3
"""
from __future__ import division, print_function, unicode_literals

import os
import io
import json
import math

try:
    from urllib.request import Request, urlopen
except ImportError:
    from urllib2 import Request, urlopen

from coord_audit_engine import (
    to_text,
    ensure_dir,
    now_iso,
    now_stamp,
    round_val,
    summarize_audit_results,
    _csv_escape,
)


# ==============================================================================
# 1. HTML ESCAPING & FORMATTERS
# ==============================================================================

def _html_escape(val):
    s = to_text(val)
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\"", "&quot;")
        .replace("'", "&#39;")
    )


def _fmt_num(val, decimals=3, signed=False, suffix=""):
    if val is None:
        return "-"
    try:
        fmt = "{0:+." + to_text(decimals) + "f}" if signed else "{0:." + to_text(decimals) + "f}"
        return fmt.format(float(val)) + suffix
    except Exception:
        return "-"


# ==============================================================================
# 2. ROLLING AUDIT HISTORY & DAY-OVER-DAY DIFF
# ==============================================================================

def _history_path(output_dir):
    return os.path.join(output_dir, "audit_history.json")


def load_audit_history(output_dir):
    path = _history_path(output_dir)
    if not os.path.exists(path):
        return []
    try:
        with io.open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def compute_diff_against_previous(results, history):
    """Compare current audit results against the most recent previous run in audit_history.json."""
    diff = {
        "has_previous": False,
        "previous_run_at": "",
        "newly_failed": [],
        "newly_fixed": [],
        "still_failing": [],
    }
    if not history:
        return diff

    prev = history[-1]
    prev_statuses = prev.get("model_statuses") or {}
    if not prev_statuses:
        return diff

    diff["has_previous"] = True
    diff["previous_run_at"] = prev.get("run_at", "")

    fail_set = ("FAIL_DRIFTED", "FAIL_DETACHED")
    for r in results:
        mid = to_text(r.get("model_id") or r.get("model_name", "")).lower()
        cur_st = r.get("status", "ERROR")
        prev_st = prev_statuses.get(mid)
        if not prev_st:
            if cur_st in fail_set:
                diff["newly_failed"].append({
                    "model_name": r.get("model_name", ""),
                    "zone": r.get("zone", ""),
                    "status": cur_st,
                    "prev_status": "NEW",
                    "issue_summary": r.get("issue_summary", ""),
                    "last_user": r.get("last_user", ""),
                })
            continue
        if cur_st in fail_set and prev_st not in fail_set:
            diff["newly_failed"].append({
                "model_name": r.get("model_name", ""),
                "zone": r.get("zone", ""),
                "status": cur_st,
                "prev_status": prev_st,
                "issue_summary": r.get("issue_summary", ""),
                "last_user": r.get("last_user", ""),
            })
        elif cur_st == "PASS" and prev_st in fail_set:
            diff["newly_fixed"].append({
                "model_name": r.get("model_name", ""),
                "zone": r.get("zone", ""),
                "prev_status": prev_st,
            })
        elif cur_st in fail_set and prev_st in fail_set:
            diff["still_failing"].append(r.get("model_name", ""))

    return diff


def append_audit_history(output_dir, run_payload, counts):
    """Append compact run summary to audit_history.json (keeps last 60 runs)."""
    ensure_dir(output_dir)
    history = load_audit_history(output_dir)
    model_statuses = {}
    for r in run_payload.get("results", []):
        mid = to_text(r.get("model_id") or r.get("model_name", "")).lower()
        model_statuses[mid] = r.get("status", "ERROR")

    entry = {
        "run_at": run_payload.get("run_at", now_iso()),
        "duration_seconds": run_payload.get("duration_seconds", 0.0),
        "total": counts.get("total", 0),
        "PASS": counts.get("PASS", 0),
        "WARN": counts.get("WARN", 0),
        "FAIL_DRIFTED": counts.get("FAIL_DRIFTED", 0),
        "FAIL_DETACHED": counts.get("FAIL_DETACHED", 0),
        "FAIL_TOTAL": counts.get("FAIL_TOTAL", 0),
        "ERROR": counts.get("ERROR", 0),
        "pass_rate": counts.get("pass_rate", 0.0),
        "model_statuses": model_statuses,
    }
    history.append(entry)
    if len(history) > 60:
        history = history[-60:]

    with io.open(_history_path(output_dir), "w", encoding="utf-8") as fp:
        json.dump(history, fp, indent=2, ensure_ascii=False)
    return history


# ==============================================================================
# 3. UTF-8-BOM CSV AUDIT REPORT
# ==============================================================================

AUDIT_CSV_HEADERS = [
    "Status", "ModelName", "Zone", "SourceType", "Region",
    "SiteName", "SiteCount", "MasterLinkStatus", "MasterLinkPinned", "MasterLinkName",
    "Delta_E_mm", "Delta_N_mm", "Delta_Z_mm", "Delta_Angle_deg", "DeltaSource",
    "Origin_E_m", "Origin_N_m", "Origin_Z_m", "TrueNorth_deg",
    "PBP_E_m", "PBP_N_m", "PBP_Z_m", "PBP_Angle_deg",
    "SP_E_m", "SP_N_m", "SP_Z_m", "SP_Clipped",
    "Geo_Lat", "Geo_Lon",
    "BaselineSource", "LastUser", "OpenSeconds", "AuditedAt",
    "IssueSummary", "ProjectGUID", "ModelGUID", "CentralPath",
]


def export_audit_csv(results, csv_path):
    """Write full forensic coordinate audit table to UTF-8-BOM CSV (Excel Thai friendly)."""
    ensure_dir(os.path.dirname(csv_path))
    with io.open(csv_path, "w", encoding="utf-8-sig", newline="") as fp:
        fp.write(",".join(AUDIT_CSV_HEADERS) + "\r\n")
        for r in results:
            row = [
                r.get("status", ""),
                r.get("model_name", ""),
                r.get("zone", ""),
                r.get("source_type", ""),
                r.get("region", ""),
                r.get("site_name", ""),
                r.get("site_count", ""),
                r.get("master_link_status", ""),
                "" if r.get("master_link_pinned") is None else ("TRUE" if r["master_link_pinned"] else "FALSE"),
                r.get("master_link_name", ""),
                "" if r.get("delta_ew_mm") is None else r["delta_ew_mm"],
                "" if r.get("delta_ns_mm") is None else r["delta_ns_mm"],
                "" if r.get("delta_elev_mm") is None else r["delta_elev_mm"],
                "" if r.get("delta_angle_deg") is None else r["delta_angle_deg"],
                r.get("delta_source", ""),
                "" if r.get("origin_ew_m") is None else r["origin_ew_m"],
                "" if r.get("origin_ns_m") is None else r["origin_ns_m"],
                "" if r.get("origin_elev_m") is None else r["origin_elev_m"],
                "" if r.get("true_north_deg") is None else r["true_north_deg"],
                "" if r.get("pbp_ew_m") is None else r["pbp_ew_m"],
                "" if r.get("pbp_ns_m") is None else r["pbp_ns_m"],
                "" if r.get("pbp_elev_m") is None else r["pbp_elev_m"],
                "" if r.get("pbp_angle_deg") is None else r["pbp_angle_deg"],
                "" if r.get("sp_ew_m") is None else r["sp_ew_m"],
                "" if r.get("sp_ns_m") is None else r["sp_ns_m"],
                "" if r.get("sp_elev_m") is None else r["sp_elev_m"],
                "" if r.get("sp_clipped") is None else ("TRUE" if r["sp_clipped"] else "FALSE"),
                "" if r.get("geo_lat") is None else r["geo_lat"],
                "" if r.get("geo_lon") is None else r["geo_lon"],
                r.get("baseline_source", ""),
                r.get("last_user", ""),
                r.get("open_seconds", ""),
                r.get("audited_at", ""),
                r.get("issue_summary", ""),
                r.get("project_guid", ""),
                r.get("model_guid", ""),
                r.get("central_path", ""),
            ]
            fp.write(",".join(_csv_escape(x) for x in row) + "\r\n")
    return csv_path


# ==============================================================================
# 4. INTERACTIVE SELF-CONTAINED HTML DASHBOARD
# ==============================================================================

def _build_donut_svg(counts):
    """Build crisp inline SVG Donut Chart (PASS / WARN / FAIL / ERROR)."""
    total = max(1, counts.get("total", 0))
    radius = 58.0
    circumference = 2.0 * math.pi * radius
    segments = [
        (counts.get("PASS", 0), "#16A34A"),
        (counts.get("WARN", 0), "#D97706"),
        (counts.get("FAIL_DRIFTED", 0), "#DC2626"),
        (counts.get("FAIL_DETACHED", 0), "#991B1B"),
        (counts.get("ERROR", 0), "#7C3AED"),
    ]
    circles = []
    offset = 0.0
    if counts.get("total", 0) == 0:
        circles.append(
            '<circle cx="75" cy="75" r="58" fill="none" stroke="#E2E8F0" stroke-width="18" />'
        )
    else:
        for val, color in segments:
            if val <= 0:
                continue
            seg_len = (float(val) / float(total)) * circumference
            circles.append(
                '<circle cx="75" cy="75" r="58" fill="none" stroke="{0}" stroke-width="18" '
                'stroke-dasharray="{1:.2f} {2:.2f}" stroke-dashoffset="{3:.2f}" '
                'transform="rotate(-90 75 75)" />'.format(color, seg_len, circumference - seg_len, -offset)
            )
            offset += seg_len

    pass_pct = counts.get("pass_rate", 0.0)
    pct_color = "#16A34A" if pass_pct >= 95.0 else ("#D97706" if pass_pct >= 80.0 else "#DC2626")

    return (
        '<svg viewBox="0 0 150 150" width="150" height="150" class="donut-svg">'
        '<circle cx="75" cy="75" r="58" fill="none" stroke="#F1F5F9" stroke-width="18" />'
        + "".join(circles)
        + '<text x="75" y="72" text-anchor="middle" font-size="22" font-weight="800" fill="{0}">{1:.1f}%</text>'.format(pct_color, pass_pct)
        + '<text x="75" y="92" text-anchor="middle" font-size="10" font-weight="700" fill="#64748B">HEALTHY</text>'
        + '</svg>'
    )


def _build_zone_bars_html(zone_list):
    if not zone_list:
        return '<div class="empty-note">No zone data yet.</div>'
    rows = []
    for z in zone_list:
        tot = max(1, z["total"])
        p_pct = (z["PASS"] * 100.0) / tot
        w_pct = (z["WARN"] * 100.0) / tot
        f_pct = (z["FAIL"] * 100.0) / tot
        e_pct = (z["ERROR"] * 100.0) / tot
        z_esc = _html_escape(z["zone"])
        rows.append(
            '<div class="zone-row" onclick="filterByZone(\'{0}\')" title="Click to filter table by Zone {0}">'
            '<div class="zone-meta">'
            '<span class="zone-name">{0}</span>'
            '<span class="zone-counts">'
            '<b style="color:#16A34A">{1}P</b> / '
            '<b style="color:#D97706">{2}W</b> / '
            '<b style="color:#DC2626">{3}F</b>'
            '{4}'
            ' <span class="muted">({5})</span>'
            '</span>'
            '</div>'
            '<div class="zone-bar">'
            '<div style="width:{6:.2f}%;background:#16A34A"></div>'
            '<div style="width:{7:.2f}%;background:#F59E0B"></div>'
            '<div style="width:{8:.2f}%;background:#DC2626"></div>'
            '<div style="width:{9:.2f}%;background:#7C3AED"></div>'
            '</div>'
            '</div>'.format(
                z_esc,
                z["PASS"],
                z["WARN"],
                z["FAIL"],
                (' / <b style="color:#7C3AED">{0}E</b>'.format(z["ERROR"]) if z["ERROR"] > 0 else ""),
                z["total"],
                p_pct, w_pct, f_pct, e_pct,
            )
        )
    return "\n".join(rows)


def _build_trend_html(history):
    if not history:
        return '<div class="empty-note">Run audits daily to see Pass Rate &amp; Failure trend history.</div>'
    recent = history[-12:]
    bars = []
    for h in recent:
        pr = float(h.get("pass_rate", 0.0))
        fails = int(h.get("FAIL_TOTAL", 0))
        run_label = to_text(h.get("run_at", ""))[5:16]  # MM-DD HH:MM
        color = "#16A34A" if fails == 0 else ("#F59E0B" if pr >= 85.0 else "#DC2626")
        bars.append(
            '<div class="trend-col" title="{0} | Pass: {1:.1f}% | Fail: {2} | Total: {3}">'
            '<div class="trend-val">{2}F</div>'
            '<div class="trend-track"><div class="trend-fill" style="height:{4:.1f}%;background:{5}"></div></div>'
            '<div class="trend-lbl">{6}</div>'
            '</div>'.format(
                _html_escape(h.get("run_at", "")),
                pr, fails, h.get("total", 0), max(6.0, pr), color, _html_escape(run_label[:5])
            )
        )
    return '<div class="trend-chart">' + "".join(bars) + '</div>'


def _build_diff_banner_html(diff):
    if not diff.get("has_previous"):
        return ""
    nf = diff.get("newly_failed") or []
    fx = diff.get("newly_fixed") or []
    prev_at = _html_escape(diff.get("previous_run_at", ""))

    if not nf and not fx:
        return (
            '<div class="diff-banner diff-ok">'
            '<strong>&#9989; No New Coordinate Failures</strong> since previous run ({0}).'
            '</div>'.format(prev_at)
        )

    parts = []
    if nf:
        items_html = "".join(
            '<li><b>{0}</b> [{1}] ({2}) &mdash; {3}{4}</li>'.format(
                _html_escape(x["model_name"]),
                _html_escape(x["zone"]),
                _html_escape(x["status"]),
                _html_escape(x["issue_summary"]),
                (" (Last User: " + _html_escape(x["last_user"]) + ")" if x.get("last_user") else ""),
            )
            for x in nf[:15]
        )
        more = "<li>...and {0} more</li>".format(len(nf) - 15) if len(nf) > 15 else ""
        parts.append(
            '<div class="diff-banner diff-danger">'
            '<strong>&#128680; ALERT: {0} Newly Broken Model(s)</strong> since previous run ({1}):'
            '<ul>{2}{3}</ul>'
            '</div>'.format(len(nf), prev_at, items_html, more)
        )
    if fx:
        names = ", ".join(_html_escape(x["model_name"]) for x in fx[:10])
        parts.append(
            '<div class="diff-banner diff-ok">'
            '<strong>&#127881; {0} Model(s) Recovered / Fixed</strong> since {1}: {2}'
            '</div>'.format(len(fx), prev_at, names)
        )
    return "\n".join(parts)


def generate_html_dashboard(run_payload, registry, html_path, history=None, diff=None):
    """Render full self-contained Interactive HTML Coordinate Health Dashboard."""
    ensure_dir(os.path.dirname(html_path))
    results = run_payload.get("results", [])
    counts, zone_list = summarize_audit_results(results)
    settings = registry.get("settings") or {}
    master_ref = registry.get("master_reference") or {}

    project_name = settings.get("project_name") or "Revit Cloud Project"
    run_at = run_payload.get("run_at", now_iso())
    duration = run_payload.get("duration_seconds", 0.0)
    suppressed = run_payload.get("suppressed_dialogs", 0)

    # Compact JSON embedded safely inside <script> for instant interactive filtering/sorting/CSV export
    slim_rows = []
    for r in results:
        c = dict(r)
        c.pop("snapshot", None)
        slim_rows.append(c)

    # Sort default: FAIL_DETACHED -> FAIL_DRIFTED -> ERROR -> WARN -> PASS
    order_map = {"FAIL_DETACHED": 0, "FAIL_DRIFTED": 1, "ERROR": 2, "WARN": 3, "PASS": 4}
    slim_rows.sort(key=lambda x: (order_map.get(x.get("status", "ERROR"), 9), to_text(x.get("zone", "")), to_text(x.get("model_name", "")).lower()))

    json_rows = json.dumps(slim_rows, ensure_ascii=False).replace("</", "<\\/")

    zone_options = "\n".join(
        '<option value="{0}">{0} ({1})</option>'.format(_html_escape(z["zone"]), z["total"])
        for z in zone_list
    )

    master_badge = "Master Ref: " + _html_escape(master_ref.get("model_name", "Not Captured"))
    if master_ref.get("origin_shared"):
        mo = master_ref["origin_shared"]
        master_badge += " | Site: {0} | Origin E={1}m N={2}m Z={3}m".format(
            _html_escape(master_ref.get("site_name", "-")),
            _fmt_num(mo.get("ew_m"), 3),
            _fmt_num(mo.get("ns_m"), 3),
            _fmt_num(mo.get("elev_m"), 3),
        )

    donut_svg = _build_donut_svg(counts)
    zone_bars_html = _build_zone_bars_html(zone_list)
    trend_html = _build_trend_html(history or [])
    diff_banner_html = _build_diff_banner_html(diff or {})

    html_doc = u"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>PyMole Coordinate Health Dashboard - {project_name}</title>
<style>
  :root {{
    --navy:#1B365D; --navy-dark:#102441; --accent:#2980B9;
    --bg:#F1F5F9; --card:#FFFFFF; --border:#E2E8F0;
    --text:#0F172A; --muted:#64748B;
    --pass:#16A34A; --pass-bg:#F0FDF4; --pass-bd:#BBF7D0;
    --warn:#D97706; --warn-bg:#FFFBEB; --warn-bd:#FDE68A;
    --fail:#DC2626; --fail-bg:#FEF2F2; --fail-bd:#FECACA;
    --det:#991B1B;  --det-bg:#FEE2E2;  --det-bd:#FCA5A5;
    --err:#7C3AED;  --err-bg:#FAF5FF;  --err-bd:#E9D5FF;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:20px; background:var(--bg); color:var(--text); font-family:'Segoe UI',Tahoma,sans-serif; font-size:13px; }}
  .container {{ max-width:1540px; margin:0 auto; }}
  .header {{
    background:linear-gradient(135deg, var(--navy) 0%, var(--navy-dark) 100%);
    color:#fff; border-radius:10px; padding:18px 24px; margin-bottom:16px;
    display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;
    box-shadow:0 4px 14px rgba(15,23,42,0.12);
  }}
  .brand-row {{ display:flex; align-items:center; gap:10px; }}
  .pill-tag {{ background:var(--accent); color:#fff; font-weight:800; font-size:11px; padding:3px 9px; border-radius:4px; letter-spacing:0.5px; }}
  .header h1 {{ margin:0; font-size:20px; font-weight:700; }}
  .header-sub {{ color:#CBD5E1; font-size:12px; margin-top:4px; }}
  .header-meta {{ text-align:right; font-size:12px; color:#E2E8F0; line-height:1.6; }}
  .diff-banner {{ border-radius:8px; padding:12px 16px; margin-bottom:14px; font-size:12.5px; border:1px solid; }}
  .diff-danger {{ background:var(--fail-bg); border-color:var(--fail-bd); color:#991B1B; }}
  .diff-ok {{ background:var(--pass-bg); border-color:var(--pass-bd); color:#166534; }}
  .diff-banner ul {{ margin:6px 0 0 18px; padding:0; }}
  .diff-banner li {{ margin-bottom:3px; }}

  .kpi-grid {{ display:grid; grid-template-columns:repeat(6, 1fr); gap:12px; margin-bottom:16px; }}
  @media (max-width:1100px) {{ .kpi-grid {{ grid-template-columns:repeat(3, 1fr); }} }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:8px; padding:14px 16px; cursor:pointer; transition:transform .12s, box-shadow .12s; }}
  .kpi:hover {{ transform:translateY(-2px); box-shadow:0 6px 16px rgba(15,23,42,0.08); }}
  .kpi-lbl {{ font-size:10.5px; font-weight:700; text-transform:uppercase; color:var(--muted); letter-spacing:0.4px; }}
  .kpi-val {{ font-size:26px; font-weight:800; margin:4px 0 2px; }}
  .kpi-sub {{ font-size:11px; color:var(--muted); }}
  .kpi.pass {{ background:var(--pass-bg); border-color:var(--pass-bd); }} .kpi.pass .kpi-val, .kpi.pass .kpi-lbl {{ color:var(--pass); }}
  .kpi.drift {{ background:var(--fail-bg); border-color:var(--fail-bd); }} .kpi.drift .kpi-val, .kpi.drift .kpi-lbl {{ color:var(--fail); }}
  .kpi.det {{ background:var(--det-bg); border-color:var(--det-bd); }} .kpi.det .kpi-val, .kpi.det .kpi-lbl {{ color:var(--det); }}
  .kpi.warn {{ background:var(--warn-bg); border-color:var(--warn-bd); }} .kpi.warn .kpi-val, .kpi.warn .kpi-lbl {{ color:var(--warn); }}
  .kpi.err {{ background:var(--err-bg); border-color:var(--err-bd); }} .kpi.err .kpi-val, .kpi.err .kpi-lbl {{ color:var(--err); }}

  .analytics-grid {{ display:grid; grid-template-columns:280px 1fr 340px; gap:14px; margin-bottom:16px; }}
  @media (max-width:1150px) {{ .analytics-grid {{ grid-template-columns:1fr; }} }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:8px; padding:16px; }}
  .card-title {{ font-size:12px; font-weight:800; color:var(--navy); text-transform:uppercase; letter-spacing:0.4px; margin:0 0 12px; display:flex; justify-content:space-between; align-items:center; }}
  .donut-wrap {{ display:flex; flex-direction:column; align-items:center; gap:10px; }}
  .legend {{ display:flex; flex-wrap:wrap; justify-content:center; gap:8px 12px; font-size:11px; color:#334155; }}
  .dot {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:4px; }}

  .zone-list {{ max-height:205px; overflow-y:auto; padding-right:4px; }}
  .zone-row {{ margin-bottom:10px; cursor:pointer; padding:4px 6px; border-radius:6px; }}
  .zone-row:hover {{ background:#F8FAFC; }}
  .zone-meta {{ display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px; }}
  .zone-name {{ font-weight:700; color:var(--navy); }}
  .zone-bar {{ height:10px; background:#E2E8F0; border-radius:999px; overflow:hidden; display:flex; }}
  .muted {{ color:var(--muted); }}

  .trend-chart {{ display:flex; align-items:flex-end; gap:8px; height:175px; padding-top:10px; }}
  .trend-col {{ flex:1; display:flex; flex-direction:column; align-items:center; height:100%; min-width:20px; }}
  .trend-val {{ font-size:10px; font-weight:700; color:#475569; margin-bottom:4px; }}
  .trend-track {{ flex:1; width:100%; max-width:24px; background:#F1F5F9; border-radius:4px; display:flex; align-items:flex-end; overflow:hidden; }}
  .trend-fill {{ width:100%; border-radius:4px 4px 0 0; }}
  .trend-lbl {{ font-size:9.5px; color:#64748B; margin-top:4px; }}
  .empty-note {{ color:var(--muted); font-size:12px; padding:20px 8px; text-align:center; }}

  .toolbar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; margin-bottom:12px; }}
  .pills {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .pill {{ border:1px solid #CBD5E1; background:#F8FAFC; color:#334155; padding:6px 12px; border-radius:999px; font-size:12px; font-weight:600; cursor:pointer; }}
  .pill.active {{ background:var(--navy); color:#fff; border-color:var(--navy); }}
  .controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; }}
  input[type=text], select {{ padding:6px 10px; border:1px solid #CBD5E1; border-radius:6px; font-size:12px; background:#fff; }}
  input[type=text] {{ min-width:220px; }}
  .btn {{ background:var(--navy); color:#fff; border:none; padding:7px 14px; border-radius:6px; font-size:12px; font-weight:600; cursor:pointer; }}
  .btn:hover {{ background:#24477A; }}

  .table-wrap {{ overflow-x:auto; border:1px solid var(--border); border-radius:8px; background:#fff; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; }}
  thead th {{ background:#F8FAFC; color:#334155; font-weight:700; text-align:left; padding:10px 9px; border-bottom:2px solid var(--border); white-space:nowrap; cursor:pointer; user-select:none; }}
  thead th:hover {{ background:#EEF2F6; }}
  tbody tr.data-row {{ border-bottom:1px solid #F1F5F9; cursor:pointer; }}
  tbody tr.data-row:hover {{ background:#F8FAFC !important; }}
  tbody tr.row-FAIL_DETACHED {{ background:#FEF2F2; }}
  tbody tr.row-FAIL_DRIFTED {{ background:#FFF5F5; }}
  tbody tr.row-WARN {{ background:#FFFDF5; }}
  tbody tr.row-ERROR {{ background:#FAF5FF; }}
  td {{ padding:8px 9px; vertical-align:middle; }}
  .num {{ text-align:right; font-family:Consolas,monospace; white-space:nowrap; }}
  .delta-bad {{ color:#DC2626; font-weight:800; }}
  .delta-ok {{ color:#16A34A; }}

  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:10.5px; font-weight:800; white-space:nowrap; }}
  .b-PASS {{ background:#DCFCE7; color:#166534; }}
  .b-WARN {{ background:#FEF3C7; color:#92400E; }}
  .b-FAIL_DRIFTED {{ background:#FEE2E2; color:#B91C1C; }}
  .b-FAIL_DETACHED {{ background:#991B1B; color:#FFFFFF; }}
  .b-ERROR {{ background:#EDE9FE; color:#6D28D9; }}
  .b-LINK-OK {{ background:#E0F2FE; color:#0369A1; }}
  .b-LINK-BAD {{ background:#FEE2E2; color:#991B1B; }}
  .b-LINK-WARN {{ background:#FEF3C7; color:#92400E; }}

  tr.detail-row {{ display:none; background:#F8FAFC; }}
  tr.detail-row.open {{ display:table-row; }}
  .detail-box {{ padding:12px 16px; display:grid; grid-template-columns:repeat(3, 1fr); gap:12px; border-bottom:2px solid #CBD5E1; }}
  @media (max-width:900px) {{ .detail-box {{ grid-template-columns:1fr; }} }}
  .detail-card {{ background:#fff; border:1px solid #E2E8F0; border-radius:6px; padding:10px 12px; font-size:11.5px; line-height:1.65; }}
  .detail-card h4 {{ margin:0 0 6px; font-size:11px; text-transform:uppercase; color:var(--navy); border-bottom:1px solid #F1F5F9; padding-bottom:4px; }}
  .footer {{ text-align:center; color:var(--muted); font-size:11px; margin-top:18px; }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div>
      <div class="brand-row">
        <span class="pill-tag">PYMOLE COORD AUDITOR</span>
        <h1>{project_name} &mdash; Shared Coordinates Health Dashboard</h1>
      </div>
      <div class="header-sub">{master_badge}</div>
    </div>
    <div class="header-meta">
      <div><strong>Audited At:</strong> {run_at}</div>
      <div><strong>Duration:</strong> {duration:.1f}s &nbsp;|&nbsp; <strong>Tolerance:</strong> &plusmn;{pos_tol}mm / &plusmn;{ang_tol}&deg; &nbsp;|&nbsp; <strong>Dialogs Suppressed:</strong> {suppressed}</div>
    </div>
  </div>

  {diff_banner_html}

  <div class="kpi-grid">
    <div class="kpi" onclick="setStatusFilter('ALL')">
      <div class="kpi-lbl">Total Audited</div>
      <div class="kpi-val">{kpi_total}</div>
      <div class="kpi-sub">โมเดลที่ตรวจสอบทั้งหมด</div>
    </div>
    <div class="kpi pass" onclick="setStatusFilter('PASS')">
      <div class="kpi-lbl">PASS (ตรงมาตรฐาน)</div>
      <div class="kpi-val">{kpi_pass}</div>
      <div class="kpi-sub">{kpi_pass_rate:.1f}% ผ่านเกณฑ์ทั้งหมด</div>
    </div>
    <div class="kpi det" onclick="setStatusFilter('FAIL_DETACHED')">
      <div class="kpi-lbl">FAIL - DETACHED</div>
      <div class="kpi-val">{kpi_det}</div>
      <div class="kpi-sub">Shared หลุด / ผิด Site</div>
    </div>
    <div class="kpi drift" onclick="setStatusFilter('FAIL_DRIFTED')">
      <div class="kpi-lbl">FAIL - DRIFTED</div>
      <div class="kpi-val">{kpi_drift}</div>
      <div class="kpi-sub">พิกัด / มุมคลาดเคลื่อน</div>
    </div>
    <div class="kpi warn" onclick="setStatusFilter('WARN')">
      <div class="kpi-lbl">WARNING</div>
      <div class="kpi-val">{kpi_warn}</div>
      <div class="kpi-sub">Unpinned / Multiple Sites</div>
    </div>
    <div class="kpi err" onclick="setStatusFilter('ERROR')">
      <div class="kpi-lbl">OPEN ERROR</div>
      <div class="kpi-val">{kpi_err}</div>
      <div class="kpi-sub">เปิดไฟล์ไม่ได้ / สิทธิ์ไม่ครบ</div>
    </div>
  </div>

  <div class="analytics-grid">
    <div class="card">
      <div class="card-title">Overall Coordinate Health</div>
      <div class="donut-wrap">
        {donut_svg}
        <div class="legend">
          <span><i class="dot" style="background:#16A34A"></i>Pass ({kpi_pass})</span>
          <span><i class="dot" style="background:#D97706"></i>Warn ({kpi_warn})</span>
          <span><i class="dot" style="background:#DC2626"></i>Drifted ({kpi_drift})</span>
          <span><i class="dot" style="background:#991B1B"></i>Detached ({kpi_det})</span>
          <span><i class="dot" style="background:#7C3AED"></i>Error ({kpi_err})</span>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>Zone / Building Breakdown</span><span style="font-size:10px;color:#64748B;font-weight:500">คลิกชื่อโซนเพื่อกรองตาราง</span></div>
      <div class="zone-list">{zone_bars_html}</div>
    </div>
    <div class="card">
      <div class="card-title"><span>Daily Audit Trend</span><span style="font-size:10px;color:#64748B;font-weight:500">ล่าสุด 12 รอบ</span></div>
      {trend_html}
    </div>
  </div>

  <div class="card">
    <div class="toolbar">
      <div class="pills" id="statusPills">
        <button class="pill active" data-st="ALL" onclick="setStatusFilter('ALL')">All ({kpi_total})</button>
        <button class="pill" data-st="FAIL_ONLY" onclick="setStatusFilter('FAIL_ONLY')">Fail Only ({kpi_fail_total})</button>
        <button class="pill" data-st="FAIL_DETACHED" onclick="setStatusFilter('FAIL_DETACHED')">Detached ({kpi_det})</button>
        <button class="pill" data-st="FAIL_DRIFTED" onclick="setStatusFilter('FAIL_DRIFTED')">Drifted ({kpi_drift})</button>
        <button class="pill" data-st="WARN" onclick="setStatusFilter('WARN')">Warn ({kpi_warn})</button>
        <button class="pill" data-st="PASS" onclick="setStatusFilter('PASS')">Pass ({kpi_pass})</button>
        <button class="pill" data-st="ERROR" onclick="setStatusFilter('ERROR')">Error ({kpi_err})</button>
      </div>
      <div class="controls">
        <select id="zoneSelect" onchange="renderTable()">
          <option value="ALL">All Zones</option>
          {zone_options}
        </select>
        <input type="text" id="searchBox" placeholder="ค้นหาชื่อไฟล์, Site, User, ปัญหา..." oninput="renderTable()" />
        <button class="btn" onclick="downloadFilteredCsv()">Export Filtered CSV</button>
      </div>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th onclick="sortBy('status')">Status</th>
            <th onclick="sortBy('model_name')">Model Name</th>
            <th onclick="sortBy('zone')">Zone</th>
            <th onclick="sortBy('site_name')">Active Site</th>
            <th onclick="sortBy('master_link_status')">Master Link</th>
            <th class="num" onclick="sortBy('delta_ew_mm')">&Delta;E (mm)</th>
            <th class="num" onclick="sortBy('delta_ns_mm')">&Delta;N (mm)</th>
            <th class="num" onclick="sortBy('delta_elev_mm')">&Delta;Z (mm)</th>
            <th class="num" onclick="sortBy('delta_angle_deg')">&Delta;Angle (&deg;)</th>
            <th onclick="sortBy('last_user')">Last User</th>
            <th onclick="sortBy('issue_summary')">Diagnostics / Issues</th>
          </tr>
        </thead>
        <tbody id="auditTbody"></tbody>
      </table>
    </div>
    <div id="rowCounter" style="margin-top:8px;font-size:11.5px;color:#64748B"></div>
  </div>

  <div class="footer">Generated by PyMole Coord Auditor &bull; Click any row to inspect PBP / Survey Point / Master Transform / GUID forensic details</div>
</div>

<script>
const AUDIT_DATA = {json_rows};
const POS_TOL = {pos_tol};
const ELEV_TOL = {elev_tol};
const ANG_TOL = {ang_tol};

let currentStatus = 'ALL';
let currentSort = {{ key: null, asc: true }};

function esc(v) {{
  if (v === null || v === undefined) return '-';
  return String(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}

function fmtNum(v, dec, signed) {{
  if (v === null || v === undefined || isNaN(v)) return '-';
  const n = Number(v);
  const s = n.toFixed(dec);
  return (signed && n > 0 ? '+' : '') + s;
}}

function setStatusFilter(st) {{
  currentStatus = st;
  document.querySelectorAll('#statusPills .pill').forEach(btn => {{
    btn.classList.toggle('active', btn.dataset.st === st);
  }});
  renderTable();
}}

function filterByZone(z) {{
  document.getElementById('zoneSelect').value = z;
  renderTable();
}}

function sortBy(key) {{
  if (currentSort.key === key) currentSort.asc = !currentSort.asc;
  else {{ currentSort.key = key; currentSort.asc = true; }}
  renderTable();
}}

function getFilteredRows() {{
  const zone = document.getElementById('zoneSelect').value;
  const q = document.getElementById('searchBox').value.trim().toLowerCase();
  let rows = AUDIT_DATA.filter(r => {{
    if (currentStatus === 'FAIL_ONLY') {{
      if (r.status !== 'FAIL_DRIFTED' && r.status !== 'FAIL_DETACHED') return false;
    }} else if (currentStatus !== 'ALL' && r.status !== currentStatus) {{
      return false;
    }}
    if (zone !== 'ALL' && r.zone !== zone) return false;
    if (q) {{
      const hay = [r.model_name, r.zone, r.site_name, r.last_user, r.issue_summary, r.master_link_status, r.central_path].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  if (currentSort.key) {{
    const k = currentSort.key;
    const dir = currentSort.asc ? 1 : -1;
    rows = rows.slice().sort((a, b) => {{
      const va = a[k], vb = b[k];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * dir;
      return String(va).localeCompare(String(vb)) * dir;
    }});
  }}
  return rows;
}}

function deltaClass(val, tol) {{
  if (val === null || val === undefined) return '';
  return Math.abs(Number(val)) > tol ? 'delta-bad' : 'delta-ok';
}}

function linkBadge(r) {{
  const s = r.master_link_status || '-';
  let cls = 'b-LINK-OK';
  if (s === 'NOT_SHARED' || s === 'DRIFTED' || s === 'ERROR') cls = 'b-LINK-BAD';
  else if (s === 'NOT_LINKED' || r.master_link_pinned === false) cls = 'b-LINK-WARN';
  const pinTxt = r.master_link_pinned === true ? ' [Pin]' : (r.master_link_pinned === false ? ' [UNPIN]' : '');
  return '<span class="badge ' + cls + '">' + esc(s) + pinTxt + '</span>';
}}

function toggleDetail(idx) {{
  const el = document.getElementById('det-' + idx);
  if (el) el.classList.toggle('open');
}}

function renderTable() {{
  const rows = getFilteredRows();
  const tbody = document.getElementById('auditTbody');
  let html = '';
  rows.forEach((r, idx) => {{
    html += '<tr class="data-row row-' + esc(r.status) + '" onclick="toggleDetail(' + idx + ')">'
      + '<td><span class="badge b-' + esc(r.status) + '">' + esc(r.status) + '</span></td>'
      + '<td><strong>' + esc(r.model_name) + '</strong></td>'
      + '<td>' + esc(r.zone) + '</td>'
      + '<td>' + esc(r.site_name) + (r.site_count > 1 ? ' <span class="muted">(' + r.site_count + ')</span>' : '') + '</td>'
      + '<td>' + linkBadge(r) + '</td>'
      + '<td class="num ' + deltaClass(r.delta_ew_mm, POS_TOL) + '">' + fmtNum(r.delta_ew_mm, 1, true) + '</td>'
      + '<td class="num ' + deltaClass(r.delta_ns_mm, POS_TOL) + '">' + fmtNum(r.delta_ns_mm, 1, true) + '</td>'
      + '<td class="num ' + deltaClass(r.delta_elev_mm, ELEV_TOL) + '">' + fmtNum(r.delta_elev_mm, 1, true) + '</td>'
      + '<td class="num ' + deltaClass(r.delta_angle_deg, ANG_TOL) + '">' + fmtNum(r.delta_angle_deg, 4, true) + '</td>'
      + '<td>' + esc(r.last_user || '-') + '</td>'
      + '<td>' + esc(r.issue_summary) + '</td>'
      + '</tr>';

    html += '<tr class="detail-row" id="det-' + idx + '"><td colspan="11">'
      + '<div class="detail-box">'
      + '<div class="detail-card"><h4>Shared Origin &amp; PBP (Meters)</h4>'
      + '<div><b>Origin E/W:</b> ' + fmtNum(r.origin_ew_m, 4) + ' m &nbsp;|&nbsp; <b>N/S:</b> ' + fmtNum(r.origin_ns_m, 4) + ' m</div>'
      + '<div><b>Origin Elev:</b> ' + fmtNum(r.origin_elev_m, 4) + ' m &nbsp;|&nbsp; <b>True North:</b> ' + fmtNum(r.true_north_deg, 4) + '&deg;</div>'
      + '<div><b>PBP E/W:</b> ' + fmtNum(r.pbp_ew_m, 4) + ' m &nbsp;|&nbsp; <b>N/S:</b> ' + fmtNum(r.pbp_ns_m, 4) + ' m &nbsp;|&nbsp; <b>Elev:</b> ' + fmtNum(r.pbp_elev_m, 4) + ' m</div>'
      + '<div><b>Baseline Source:</b> ' + esc(r.baseline_source) + ' &nbsp;|&nbsp; <b>Delta Source:</b> ' + esc(r.delta_source || '-') + '</div>'
      + '</div>'
      + '<div class="detail-card"><h4>Survey Point &amp; Master Link</h4>'
      + '<div><b>SP E/W:</b> ' + fmtNum(r.sp_ew_m, 4) + ' m &nbsp;|&nbsp; <b>N/S:</b> ' + fmtNum(r.sp_ns_m, 4) + ' m &nbsp;|&nbsp; <b>Elev:</b> ' + fmtNum(r.sp_elev_m, 4) + ' m</div>'
      + '<div><b>SP Clipped:</b> ' + esc(r.sp_clipped) + ' &nbsp;|&nbsp; <b>Geo:</b> ' + fmtNum(r.geo_lat, 5) + ', ' + fmtNum(r.geo_lon, 5) + '</div>'
      + '<div><b>Master Link:</b> ' + esc(r.master_link_name || '-') + '</div>'
      + '<div><b>Open Duration:</b> ' + fmtNum(r.open_seconds, 2) + ' sec &nbsp;|&nbsp; <b>Audited:</b> ' + esc(r.audited_at) + '</div>'
      + '</div>'
      + '<div class="detail-card"><h4>Cloud Metadata &amp; Diagnostics</h4>'
      + '<div><b>Source:</b> ' + esc(r.source_type) + ' (' + esc(r.region || '-') + ')</div>'
      + '<div><b>Project GUID:</b> <span style="font-family:Consolas,monospace;font-size:10.5px">' + esc(r.project_guid || '-') + '</span></div>'
      + '<div><b>Model GUID:</b> <span style="font-family:Consolas,monospace;font-size:10.5px">' + esc(r.model_guid || '-') + '</span></div>'
      + '<div><b>Central Path:</b> ' + esc(r.central_path || '-') + '</div>'
      + '</div>'
      + '</div></td></tr>';
  }});
  tbody.innerHTML = html || '<tr><td colspan="11" style="text-align:center;padding:24px;color:#64748B">No matching models.</td></tr>';
  document.getElementById('rowCounter').textContent = 'Showing ' + rows.length + ' of ' + AUDIT_DATA.length + ' audited models.';
}}

function downloadFilteredCsv() {{
  const rows = getFilteredRows();
  const cols = ['status','model_name','zone','site_name','master_link_status','master_link_pinned','delta_ew_mm','delta_ns_mm','delta_elev_mm','delta_angle_deg','origin_ew_m','origin_ns_m','origin_elev_m','true_north_deg','sp_ew_m','sp_ns_m','sp_elev_m','last_user','issue_summary','project_guid','model_guid'];
  const lines = [cols.join(',')];
  rows.forEach(r => {{
    lines.push(cols.map(c => {{
      const s = r[c] === null || r[c] === undefined ? '' : String(r[c]);
      return /[,"\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }}).join(','));
  }});
  const blob = new Blob(['\uFEFF' + lines.join('\r\n')], {{ type: 'text/csv;charset=utf-8;' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'PyMole_CoordAudit_Filtered.csv';
  a.click();
}}

renderTable();
</script>
</body>
</html>
""".format(
        project_name=_html_escape(project_name),
        master_badge=master_badge,
        run_at=_html_escape(run_at),
        duration=float(duration),
        pos_tol=settings.get("pos_tolerance_mm", 1.0),
        elev_tol=settings.get("elev_tolerance_mm", 1.0),
        ang_tol=settings.get("angle_tolerance_deg", 0.001),
        suppressed=suppressed,
        diff_banner_html=diff_banner_html,
        kpi_total=counts["total"],
        kpi_pass=counts["PASS"],
        kpi_pass_rate=counts["pass_rate"],
        kpi_det=counts["FAIL_DETACHED"],
        kpi_drift=counts["FAIL_DRIFTED"],
        kpi_fail_total=counts["FAIL_TOTAL"],
        kpi_warn=counts["WARN"],
        kpi_err=counts["ERROR"],
        donut_svg=donut_svg,
        zone_bars_html=zone_bars_html,
        trend_html=trend_html,
        zone_options=zone_options,
        json_rows=json_rows,
    )

    with io.open(html_path, "w", encoding="utf-8") as fp:
        fp.write(html_doc)
    return html_path


# ==============================================================================
# 5. OPTIONAL WEBHOOK NOTIFIER (Teams / Slack / Discord / Power Automate)
# ==============================================================================

def send_webhook_notification(webhook_url, run_payload, counts, diff, html_path):
    """Send concise summary alert to Microsoft Teams / Slack / Discord webhook if configured."""
    url = to_text(webhook_url).strip()
    if not url:
        return False, "No webhook configured"

    nf = (diff or {}).get("newly_failed") or []
    status_emoji = "GREEN" if counts["FAIL_TOTAL"] == 0 else "RED"
    lines = [
        "[PyMole Coord Auditor] Audit Completed ({0})".format(run_payload.get("run_at", "")),
        "Total: {0} | PASS: {1} ({2:.1f}%) | DRIFTED: {3} | DETACHED: {4} | WARN: {5} | ERR: {6}".format(
            counts["total"], counts["PASS"], counts["pass_rate"],
            counts["FAIL_DRIFTED"], counts["FAIL_DETACHED"], counts["WARN"], counts["ERROR"]
        ),
    ]
    if nf:
        lines.append("NEW FAILURES SINCE LAST RUN ({0}):".format(len(nf)))
        for item in nf[:8]:
            lines.append("- {0} [{1}]: {2}".format(item["model_name"], item["zone"], item["issue_summary"]))
    lines.append("Dashboard: {0}".format(html_path))
    summary_text = "\n".join(lines)

    # Compatible with Teams MessageCard, Slack ("text"), and Discord ("content")
    payload = {
        "text": summary_text,
        "content": summary_text,
        "title": "PyMole Coordinate Audit Report [{0}]".format(status_emoji),
        "themeColor": "16A34A" if counts["FAIL_TOTAL"] == 0 else "DC2626",
    }
    try:
        body = json.dumps(payload).encode("utf-8")
        req = Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
        resp = urlopen(req, timeout=15)
        code = getattr(resp, "status", None) or getattr(resp, "getcode", lambda: 200)()
        return True, "HTTP {0}".format(code)
    except Exception as ex:
        return False, to_text(ex)


# ==============================================================================
# 6. ONE-CALL PUBLISH PIPELINE (HTML + Latest HTML + CSV + History + Webhook)
# ==============================================================================

def publish_audit_reports(run_payload, registry, save_history=True, trigger_webhook=False):
    """Generate timestamped HTML + latest_dashboard.html + CSV + audit_history.json (+ optional Webhook)."""
    settings = registry.get("settings") or {}
    out_dir = ensure_dir(settings.get("output_dir") or os.path.join(os.path.expanduser("~"), "Documents", "PyMole_CoordAuditor", "Reports"))
    results = run_payload.get("results", [])
    counts, _ = summarize_audit_results(results)

    prev_history = load_audit_history(out_dir)
    diff = compute_diff_against_previous(results, prev_history)

    stamp = now_stamp()
    html_path = os.path.join(out_dir, "CoordAudit_{0}.html".format(stamp))
    latest_html_path = os.path.join(out_dir, "latest_dashboard.html")
    csv_path = os.path.join(out_dir, "CoordAudit_{0}.csv".format(stamp))
    latest_csv_path = os.path.join(out_dir, "latest_audit.csv")

    if save_history and len(results) > 0:
        history = append_audit_history(out_dir, run_payload, counts)
    else:
        history = prev_history

    generate_html_dashboard(run_payload, registry, html_path, history=history, diff=diff)
    generate_html_dashboard(run_payload, registry, latest_html_path, history=history, diff=diff)
    export_audit_csv(results, csv_path)
    export_audit_csv(results, latest_csv_path)

    webhook_res = None
    if trigger_webhook and settings.get("webhook_url"):
        webhook_res = send_webhook_notification(settings["webhook_url"], run_payload, counts, diff, latest_html_path)

    return {
        "html_path": html_path,
        "latest_html_path": latest_html_path,
        "csv_path": csv_path,
        "latest_csv_path": latest_csv_path,
        "counts": counts,
        "diff": diff,
        "webhook": webhook_res,
    }
