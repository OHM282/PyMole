# -*- coding: utf-8 -*-
"""
Workset KPI & Health Dashboard for pyRevit
Author: Antigravity & P13 Team
Compatible with IronPython 2.7 & CPython 3 in Autodesk Revit 2020-2026+
"""

__title__ = "Workset\nKPI"
__doc__ = "Analyze and display Workset Performance, Health, and BIM Compliance Dashboard."
__author__ = "Antigravity & P13"

import os
import sys
import json
import tempfile
import webbrowser
import traceback

from pyrevit import revit, DB, UI, forms, output

doc = revit.doc

def get_id_val(eid):
    """Safely get integer value from ElementId across all Revit versions."""
    try:
        return eid.Value
    except AttributeError:
        return eid.IntegerValue

def get_ws_id_val(ws_id):
    """Safely get integer value from WorksetId."""
    try:
        return ws_id.IntegerValue
    except AttributeError:
        return int(ws_id.Value)

def run_workset_kpi():
    if not doc.IsWorkshared:
        forms.alert("This model is not workshared.\nWorksets are not available in this document.", title="Workset KPI", exitscript=True)

    out = output.get_output()
    out.set_title("PyMole - Workset KPI Dashboard")
    out.set_width(950)
    out.set_height(750)

    # 1. Collect All User Worksets
    ws_collector = DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)
    user_worksets = list(ws_collector)
    
    ws_dict = {}
    for ws in user_worksets:
        ws_id_int = get_ws_id_val(ws.Id)
        ws_dict[ws_id_int] = {
            "id": ws_id_int,
            "name": ws.Name,
            "isOpen": ws.IsOpen,
            "isDefault": ws.IsDefaultWorkset,
            "total_count": 0,
            "count_3d": 0,
            "count_2d": 0,
            "count_link": 0,
            "count_cad": 0,
            "categories": {},
            "score": 100,
            "issues": [],
            "grade": "A",
            "recommendation": "Optimal & Healthy"
        }

    # 2. Collect and Tally Elements
    all_elements = DB.FilteredElementCollector(doc).WhereElementIsNotElementType().ToElements()
    total_model_elements = len(all_elements)

    # Annotation category IDs to classify 2D vs 3D
    annotation_cat_ids = set([
        int(DB.BuiltInCategory.OST_Lines),
        int(DB.BuiltInCategory.OST_DetailComponents),
        int(DB.BuiltInCategory.OST_TextNotes),
        int(DB.BuiltInCategory.OST_Dimensions),
        int(DB.BuiltInCategory.OST_SpotCoordinates),
        int(DB.BuiltInCategory.OST_SpotElevations),
        int(DB.BuiltInCategory.OST_GenericAnnotation),
        int(DB.BuiltInCategory.OST_RevisionClouds),
        int(DB.BuiltInCategory.OST_RevisionCloudTags)
    ])

    for el in all_elements:
        try:
            ws_id = get_ws_id_val(el.WorksetId)
            if ws_id not in ws_dict:
                continue
            
            ws_item = ws_dict[ws_id]
            ws_item["total_count"] += 1

            # Check if Link or CAD
            if isinstance(el, DB.RevitLinkInstance):
                ws_item["count_link"] += 1
                continue
            elif isinstance(el, DB.ImportInstance):
                ws_item["count_cad"] += 1
                continue

            # Check Category
            cat = el.Category
            if cat:
                cname = cat.Name
                ws_item["categories"][cname] = ws_item["categories"].get(cname, 0) + 1
                cat_id_int = get_id_val(cat.Id)
                if cat_id_int in annotation_cat_ids or cat.CategoryType == DB.CategoryType.Annotation:
                    ws_item["count_2d"] += 1
                else:
                    ws_item["count_3d"] += 1
            else:
                ws_item["count_2d"] += 1
        except:
            pass

    # 3. Analyze KPI & Calculate Health Scores
    workset_list = []
    total_worksets = len(ws_dict)
    empty_worksets = 0
    polluted_workset1_count = 0
    link_violations = 0
    heavy_worksets = 0

    for ws_id_int, item in ws_dict.items():
        name = item["name"]
        total = item["total_count"]
        links = item["count_link"]
        cads = item["count_cad"]
        c3d = item["count_3d"]
        c2d = item["count_2d"]
        
        pct = (float(total) / float(total_model_elements) * 100.0) if total_model_elements > 0 else 0.0
        item["percent"] = round(pct, 2)

        # Check Workset1
        if name.strip().lower() == "workset1":
            if total > 0:
                item["score"] -= min(50, int(total / 100) + 20)
                item["issues"].append("Workset1 has {} elements (Best Practice: 0 elements)".format(total))
                polluted_workset1_count = total

        # Check Link Worksets
        is_link_ws = ("*link" in name.lower()) or ("link" in name.lower() and "model" in name.lower())
        if is_link_ws:
            non_link_count = c3d + c2d
            if non_link_count > 50:
                item["score"] -= min(40, int(non_link_count / 100) + 15)
                item["issues"].append("Link Workset contaminated with {} regular elements".format(non_link_count))
                link_violations += 1
        else:
            if links > 0:
                item["score"] -= min(30, links * 10)
                item["issues"].append("Contains {} Revit Links (Should be in dedicated *LINKED MODEL_ workset)".format(links))
                link_violations += links

        # Check Empty Worksets
        if total == 0:
            empty_worksets += 1
            item["score"] = 75
            item["grade"] = "Empty"
            item["recommendation"] = "Empty workset (0 elements)"
            workset_list.append(item)
            continue

        # Check Overweight Worksets
        if total > 50000:
            item["score"] -= 30
            item["issues"].append("Critical density (> 50,000 elements)")
            heavy_worksets += 1
        elif total > 20000:
            item["score"] -= 15
            item["issues"].append("High element density (> 20,000 elements)")
            heavy_worksets += 1

        # Check CAD imports
        if cads > 0:
            item["score"] -= min(25, cads * 5)
            item["issues"].append("Contains {} CAD imports".format(cads))

        item["score"] = max(0, min(100, item["score"]))

        s = item["score"]
        if s >= 90:
            item["grade"] = "A"
            item["recommendation"] = "Optimal & Healthy"
        elif s >= 75:
            item["grade"] = "B"
            item["recommendation"] = "Acceptable performance"
        elif s >= 60:
            item["grade"] = "C"
            item["recommendation"] = "High density / Review recommended"
        elif s >= 45:
            item["grade"] = "D"
            item["recommendation"] = "Poor standards / Action required"
        else:
            item["grade"] = "F"
            item["recommendation"] = "Critical! Relocate misplaced elements"

        workset_list.append(item)

    workset_list.sort(key=lambda x: x["total_count"], reverse=True)

    avg_score = sum(w["score"] for w in workset_list) / float(len(workset_list)) if workset_list else 100.0
    overall_score = int(round(avg_score))
    
    if overall_score >= 88:
        overall_grade = "A"
        overall_status = "Excellent"
        overall_color = "#10b981"
    elif overall_score >= 75:
        overall_grade = "B"
        overall_status = "Good"
        overall_color = "#3b82f6"
    elif overall_score >= 60:
        overall_grade = "C"
        overall_status = "Needs Attention"
        overall_color = "#f59e0b"
    else:
        overall_grade = "D"
        overall_status = "Action Required"
        overall_color = "#ef4444"

    dashboard_data = {
        "doc_title": doc.Title,
        "total_elements": total_model_elements,
        "total_worksets": total_worksets,
        "empty_worksets": empty_worksets,
        "polluted_workset1_count": polluted_workset1_count,
        "link_violations": link_violations,
        "heavy_worksets": heavy_worksets,
        "overall_score": overall_score,
        "overall_grade": overall_grade,
        "overall_status": overall_status,
        "overall_color": overall_color,
        "top_worksets": [
            {"name": w["name"], "count": w["total_count"], "percent": w["percent"]}
            for w in workset_list[:10] if w["total_count"] > 0
        ],
        "worksets": workset_list
    }

    # 4. Generate the Complete Standalone HTML File
    # (Written directly to disk so modern browsers like Edge/Chrome render it natively with ZERO script errors)
    data_json_str = json.dumps(dashboard_data)

    html_code = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PyMole - Workset KPI Dashboard</title>
<style>
  :root {
    --bg-main: #0b0f19;
    --bg-card: #151d30;
    --bg-card-hover: #1e2942;
    --border: #25334d;
    --text-primary: #f8fafc;
    --text-secondary: #94a3b8;
    --text-muted: #64748b;
    --accent-blue: #38bdf8;
    --accent-emerald: #10b981;
    --accent-amber: #f59e0b;
    --accent-rose: #f43f5e;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { background: var(--bg-main); color: var(--text-primary); padding: 28px; line-height: 1.5; font-size: 13.5px; }
  .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 24px; padding-bottom: 16px; border-bottom: 1px solid var(--border); }
  .header h1 { font-size: 24px; font-weight: 800; color: #fff; display: flex; align-items: center; gap: 12px; }
  .badge { background: #3b82f620; color: #60a5fa; border: 1px solid #3b82f640; padding: 4px 10px; border-radius: 9999px; font-size: 12px; font-weight: 600; }
  .btn { background: #2563eb; color: #fff; border: none; padding: 8px 16px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; transition: all 0.2s; }
  .btn:hover { background: #1d4ed8; }

  /* KPI Grid */
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 24px; }
  .kpi-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
  .kpi-title { font-size: 11px; text-transform: uppercase; font-weight: 700; color: var(--text-muted); letter-spacing: 0.06em; margin-bottom: 6px; }
  .kpi-value-row { display: flex; align-items: baseline; gap: 10px; }
  .kpi-value { font-size: 30px; font-weight: 800; color: #fff; }
  .kpi-sub { font-size: 12px; color: var(--text-secondary); margin-top: 4px; }

  /* Grid 2 Columns */
  .section-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 24px; }
  @media (max-width: 900px) { .section-grid { grid-template-columns: 1fr; } }
  .panel { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; }
  .panel-title { font-size: 15px; font-weight: 700; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: center; color: #fff; }

  /* Bars */
  .bar-row { margin-bottom: 12px; }
  .bar-info { display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px; }
  .bar-name { font-weight: 600; color: var(--text-primary); max-width: 250px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .bar-count { color: var(--text-secondary); font-family: monospace; }
  .bar-track { background: #0b0f19; border-radius: 9999px; height: 8px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 9999px; background: linear-gradient(90deg, #38bdf8, #2563eb); }

  /* Controls */
  .controls-bar { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }
  .search-input { background: var(--bg-card); border: 1px solid var(--border); color: #fff; padding: 9px 16px; border-radius: 8px; font-size: 13px; width: 320px; outline: none; }
  .search-input:focus { border-color: var(--accent-blue); }
  .filter-tabs { display: flex; gap: 6px; }
  .tab-btn { background: var(--bg-card); border: 1px solid var(--border); color: var(--text-secondary); padding: 7px 14px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer; }
  .tab-btn.active, .tab-btn:hover { background: #25334d; color: #fff; border-color: #38bdf8; }

  /* Table */
  .table-container { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
  table { width: 100%; border-collapse: collapse; text-align: left; }
  th { background: #111827; padding: 12px 16px; font-size: 11px; font-weight: 700; color: var(--text-secondary); text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid var(--border); cursor: pointer; }
  th:hover { color: #fff; }
  td { padding: 12px 16px; border-bottom: 1px solid #1c2638; color: var(--text-primary); }
  tr:hover td { background: var(--bg-card-hover); }
  .badge-grade { display: inline-block; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 4px; text-align: center; }
  .grade-A { background: #10b98120; color: #34d399; border: 1px solid #10b98140; }
  .grade-B { background: #3b82f620; color: #60a5fa; border: 1px solid #3b82f640; }
  .grade-C { background: #f59e0b20; color: #fbbf24; border: 1px solid #f59e0b40; }
  .grade-D { background: #f9731620; color: #fb923c; border: 1px solid #f9731640; }
  .grade-F { background: #f43f5e20; color: #fb7185; border: 1px solid #f43f5e40; }
  .grade-Empty { background: #47556920; color: #94a3b8; border: 1px solid #47556940; }
  .issues-tag { font-size: 11px; color: #f87171; background: #450a0a40; padding: 2px 6px; border-radius: 4px; display: inline-block; margin-top: 3px; }
</style>
</head>
<body>

<div class="header">
  <div>
    <h1>⚡ PyMole - Workset KPI Dashboard <span class="badge" id="model-title"></span></h1>
    <p style="color: var(--text-secondary); font-size: 12px; margin-top: 4px;">Live BIM Standards & Performance Audit &bull; Active Revit Model</p>
  </div>
  <div>
    <button class="btn" onclick="exportCSV()">📥 Export to CSV / Excel</button>
  </div>
</div>

<div class="kpi-grid">
  <div class="kpi-card">
    <div class="kpi-title">Overall Health Score</div>
    <div class="kpi-value-row">
      <div class="kpi-value" id="overall-score"></div>
      <span class="badge-grade" id="overall-badge"></span>
    </div>
    <div class="kpi-sub" id="overall-status"></div>
  </div>

  <div class="kpi-card">
    <div class="kpi-title">Total Elements</div>
    <div class="kpi-value" id="total-elements"></div>
    <div class="kpi-sub">Across <span id="total-worksets"></span> User Worksets</div>
  </div>

  <div class="kpi-card">
    <div class="kpi-title">Workset1 Pollution</div>
    <div class="kpi-value" id="ws1-count"></div>
    <div class="kpi-sub" id="ws1-sub">Standard: 0 elements</div>
  </div>

  <div class="kpi-card">
    <div class="kpi-title">Link Placement Errors</div>
    <div class="kpi-value" id="link-violations"></div>
    <div class="kpi-sub">Links on non-link worksets</div>
  </div>

  <div class="kpi-card">
    <div class="kpi-title">Empty Worksets</div>
    <div class="kpi-value" id="empty-count"></div>
    <div class="kpi-sub">Ready to purge (0 elements)</div>
  </div>
</div>

<div class="section-grid">
  <div class="panel">
    <div class="panel-title">
      <span>🔥 Top 10 Heaviest Worksets</span>
      <span style="font-size: 12px; color: var(--text-secondary);">By element count</span>
    </div>
    <div id="top-bars-container"></div>
  </div>

  <div class="panel">
    <div class="panel-title">
      <span>💡 Performance Recommendations</span>
      <span style="font-size: 12px; color: var(--text-secondary);">BIM Best Practices</span>
    </div>
    <div style="display: flex; flex-direction: column; gap: 12px; font-size: 13px;">
      <div style="background: #151d3080; padding: 12px; border-radius: 8px; border-left: 4px solid #38bdf8;">
        <strong style="color: #38bdf8;">Open Model Acceleration:</strong>
        <p style="color: var(--text-secondary); margin-top: 4px;">Use <em>"Specify Worksets"</em> when opening. Keep large static reference worksets (like structural & architectural links) <strong>CLOSED by default</strong> to reduce load time by up to 60%.</p>
      </div>
      <div style="background: #151d3080; padding: 12px; border-radius: 8px; border-left: 4px solid #f59e0b;">
        <strong style="color: #fbbf24;">Workset1 Cleanliness:</strong>
        <p style="color: var(--text-secondary); margin-top: 4px;">Never place regular design elements into Workset1. Keep it clean so newly added items don't accidentally pollute shared views.</p>
      </div>
      <div style="background: #151d3080; padding: 12px; border-radius: 8px; border-left: 4px solid #10b981;">
        <strong style="color: #34d399;">Dedicated Link Isolation:</strong>
        <p style="color: var(--text-secondary); margin-top: 4px;">Ensure all 51 Revit Links and CADs are assigned exclusively to Worksets starting with <code>*LINKED MODEL_</code>.</p>
      </div>
    </div>
  </div>
</div>

<div class="controls-bar">
  <div class="filter-tabs">
    <button class="tab-btn active" onclick="filterTable('all', this)">All Worksets (<span id="tab-all-count">0</span>)</button>
    <button class="tab-btn" onclick="filterTable('warning', this)">Needs Attention (<span id="tab-warn-count">0</span>)</button>
    <button class="tab-btn" onclick="filterTable('empty', this)">Empty (<span id="tab-empty-count">0</span>)</button>
  </div>
  <input type="text" id="search-box" class="search-input" placeholder="🔍 Search workset or issue..." onkeyup="handleSearch()">
</div>

<div class="table-container">
  <table>
    <thead>
      <tr>
        <th onclick="sortTable(0)">Workset Name ⬍</th>
        <th onclick="sortTable(1)" style="text-align: right;">Total Elements ⬍</th>
        <th onclick="sortTable(2)" style="text-align: right;">% Share ⬍</th>
        <th onclick="sortTable(3)" style="text-align: right;">3D Models ⬍</th>
        <th onclick="sortTable(4)" style="text-align: right;">2D Drafting ⬍</th>
        <th onclick="sortTable(5)" style="text-align: right;">Links ⬍</th>
        <th onclick="sortTable(6)" style="text-align: center;">Grade ⬍</th>
        <th>Issues & Recommendations</th>
      </tr>
    </thead>
    <tbody id="workset-tbody"></tbody>
  </table>
</div>

<script>
  var rawData = """ + data_json_str + """;
  var currentFilter = 'all';
  var searchQuery = '';

  document.getElementById('model-title').textContent = rawData.doc_title;
  document.getElementById('overall-score').textContent = rawData.overall_score + '/100';
  document.getElementById('overall-badge').textContent = 'Grade ' + rawData.overall_grade;
  document.getElementById('overall-badge').className = 'badge-grade grade-' + rawData.overall_grade;
  document.getElementById('overall-status').textContent = rawData.overall_status;
  
  document.getElementById('total-elements').textContent = rawData.total_elements.toLocaleString();
  document.getElementById('total-worksets').textContent = rawData.total_worksets;
  
  var ws1Elem = document.getElementById('ws1-count');
  ws1Elem.textContent = rawData.polluted_workset1_count.toLocaleString();
  if (rawData.polluted_workset1_count > 0) {
    ws1Elem.style.color = '#f87171';
    document.getElementById('ws1-sub').textContent = '⚠️ Elements need relocation';
  } else {
    ws1Elem.style.color = '#34d399';
    document.getElementById('ws1-sub').textContent = '✅ Clean';
  }

  var linkViolationsElem = document.getElementById('link-violations');
  linkViolationsElem.textContent = rawData.link_violations.toLocaleString();
  if (rawData.link_violations > 0) linkViolationsElem.style.color = '#fbbf24';

  document.getElementById('empty-count').textContent = rawData.empty_worksets;
  document.getElementById('tab-all-count').textContent = rawData.worksets.length;
  
  var warnCount = rawData.worksets.filter(function(w){ return w.grade === 'C' || w.grade === 'D' || w.grade === 'F'; }).length;
  document.getElementById('tab-warn-count').textContent = warnCount;
  document.getElementById('tab-empty-count').textContent = rawData.empty_worksets;

  var topBarsContainer = document.getElementById('top-bars-container');
  var maxCount = rawData.top_worksets.length > 0 ? rawData.top_worksets[0].count : 1;
  rawData.top_worksets.forEach(function(item) {
    var pctWidth = Math.max(2, (item.count / maxCount) * 100);
    var div = document.createElement('div');
    div.className = 'bar-row';
    div.innerHTML = 
      '<div class="bar-info">' +
        '<span class="bar-name" title="' + item.name + '">' + item.name + '</span>' +
        '<span class="bar-count">' + item.count.toLocaleString() + ' (' + item.percent + '%)</span>' +
      '</div>' +
      '<div class="bar-track"><div class="bar-fill" style="width:' + pctWidth + '%;"></div></div>';
    topBarsContainer.appendChild(div);
  });

  function renderTable() {
    var tbody = document.getElementById('workset-tbody');
    tbody.innerHTML = '';

    var filtered = rawData.worksets.filter(function(w) {
      if (currentFilter === 'warning' && !(w.grade === 'C' || w.grade === 'D' || w.grade === 'F')) return false;
      if (currentFilter === 'empty' && w.total_count !== 0) return false;
      if (searchQuery) {
        var q = searchQuery.toLowerCase();
        var matchName = w.name.toLowerCase().indexOf(q) !== -1;
        var matchIssue = w.issues.join(' ').toLowerCase().indexOf(q) !== -1;
        if (!matchName && !matchIssue) return false;
      }
      return true;
    });

    if (filtered.length === 0) {
      tbody.innerHTML = '<tr><td colspan="8" style="text-align: center; color: var(--text-muted); padding: 30px;">No worksets match your filter.</td></tr>';
      return;
    }

    filtered.forEach(function(w) {
      var tr = document.createElement('tr');
      var issuesHtml = '';
      if (w.issues.length > 0) {
        issuesHtml = '<br>' + w.issues.map(function(iss){ return '<span class="issues-tag">⚠️ ' + iss + '</span>'; }).join(' ');
      }

      tr.innerHTML = 
        '<td style="font-weight: 600;">' + w.name + '</td>' +
        '<td style="text-align: right; font-family: monospace;">' + w.total_count.toLocaleString() + '</td>' +
        '<td style="text-align: right; color: var(--text-secondary);">' + w.percent + '%</td>' +
        '<td style="text-align: right; color: #38bdf8;">' + w.count_3d.toLocaleString() + '</td>' +
        '<td style="text-align: right; color: #a855f7;">' + w.count_2d.toLocaleString() + '</td>' +
        '<td style="text-align: right; color: #f59e0b;">' + (w.count_link + w.count_cad).toLocaleString() + '</td>' +
        '<td style="text-align: center;"><span class="badge-grade grade-' + w.grade + '">' + w.grade + '</span></td>' +
        '<td><span style="color: var(--text-secondary);">' + w.recommendation + '</span>' + issuesHtml + '</td>';
      tbody.appendChild(tr);
    });
  }

  function filterTable(type, btn) {
    currentFilter = type;
    var tabs = document.querySelectorAll('.tab-btn');
    tabs.forEach(function(t){ t.classList.remove('active'); });
    btn.classList.add('active');
    renderTable();
  }

  function handleSearch() {
    searchQuery = document.getElementById('search-box').value;
    renderTable();
  }

  function sortTable(n) {
    var rows = rawData.worksets;
    var keyMap = ['name', 'total_count', 'percent', 'count_3d', 'count_2d', 'count_link', 'score', 'recommendation'];
    var key = keyMap[n];
    var isAsc = (sortTable.lastSortCol === n && sortTable.lastSortAsc);
    rows.sort(function(a, b) {
      if (a[key] < b[key]) return isAsc ? 1 : -1;
      if (a[key] > b[key]) return isAsc ? -1 : 1;
      return 0;
    });
    sortTable.lastSortCol = n;
    sortTable.lastSortAsc = !isAsc;
    renderTable();
  }

  function exportCSV() {
    var csv = 'Workset Name,Total Elements,Percent Share,3D Count,2D Count,Links,Grade,Score,Recommendation,Issues\\n';
    rawData.worksets.forEach(function(w) {
      csv += '"' + w.name.replace(/"/g, '""') + '",' + w.total_count + ',' + w.percent + '%,' + w.count_3d + ',' + w.count_2d + ',' + (w.count_link + w.count_cad) + ',"' + w.grade + '",' + w.score + ',"' + w.recommendation + '","' + w.issues.join('; ').replace(/"/g, '""') + '"\\n';
    });
    var blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    var link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'Workset_KPI_' + rawData.doc_title + '.csv';
    link.click();
  }

  renderTable();
</script>
</body>
</html>"""

    # Save to temp HTML file
    temp_html_path = os.path.join(tempfile.gettempdir(), "P13_Workset_KPI_Dashboard.html")
    with open(temp_html_path, "w") as f:
        f.write(html_code)

    # 5. Automatically Launch the Full Interactive Dashboard in Modern Browser (Chrome / Edge)
    try:
        os.startfile(temp_html_path)
    except:
        webbrowser.open("file:///" + temp_html_path.replace("\\", "/"))

    # 6. Output Native Clean Summary in pyRevit Window (No IE Script Error!)
    out.print_md("# **⚡ PyMole - Workset KPI Dashboard**")
    out.print_md("### Model: **{}** &nbsp;|&nbsp; Status: **{} ({}/100)**".format(doc.Title, overall_status, overall_score))
    out.print_md("---")
    out.print_md("🌐 **เปิดหน้าต่าง Interactive Dashboard แบบเต็มจอในเบราว์เซอร์ของคุณเรียบร้อยแล้ว**")
    out.print_md("[👉 คลิกที่นี่เพื่อเปิดหน้าต่างเว็บอีกครั้ง (Open Dashboard)]({})".format("file:///" + temp_html_path.replace("\\", "/")))
    out.print_md("---")

    # Executive Summary Table
    out.print_md("### **Executive Summary**")
    out.print_md("- **คะแนนสุขภาพรวม:** **{} / 100 (Grade {})**".format(overall_score, overall_grade))
    out.print_md("- **จำนวนชิ้นงานทั้งหมด:** **{:,}** ชิ้น".format(total_model_elements))
    out.print_md("- **จำนวน Worksets ทั้งหมด:** **{}** Worksets (มี Workset ร้าง {} ตัว)".format(total_worksets, empty_worksets))
    
    if polluted_workset1_count > 0:
        out.print_md("- ⚠️ **Workset1 Pollution:** มีชิ้นงานตกค้าง **{:,}** ชิ้น *(ตามมาตรฐานควรเป็น 0)*".format(polluted_workset1_count))
    else:
        out.print_md("- ✅ **Workset1 Pollution:** สะอาดสมบูรณ์ (0 ชิ้น)")

    if link_violations > 0:
        out.print_md("- ⚠️ **Link Placement Issues:** พบการวางโมเดลลิงก์ผิดที่ **{}** รายการ".format(link_violations))

    out.print_md("---")
    out.print_md("### **🔥 Top 10 Heaviest Worksets (Workset ที่หนักที่สุด 10 อันดับแรก)**")
    
    table_data = []
    for idx, item in enumerate(dashboard_data["top_worksets"]):
        table_data.append([
            str(idx + 1),
            item["name"],
            "{:,}".format(item["count"]),
            "{}%".format(item["percent"])
        ])

    out.print_table(
        table_data=table_data,
        title="10 อันดับ Workset ที่มีจำนวนชิ้นงานมากที่สุด",
        columns=["#", "Workset Name", "Element Count", "% Share"]
    )

    out.print_md("---")
    out.print_md("💡 *คำแนะนำ: คุณสามารถใช้หน้าต่าง Web Browser ที่เด้งขึ้นมาเพื่อค้นหา กรองข้อมูล หรือกดปุ่ม **Export CSV** ได้ทันทีครับ*")

if __name__ == "__main__":
    run_workset_kpi()
