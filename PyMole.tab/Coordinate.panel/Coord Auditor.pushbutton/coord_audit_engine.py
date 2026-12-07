# -*- coding: utf-8 -*-
"""
PyMole Coord Auditor - Core Batch Coordinate Audit Engine
=========================================================
Shared engine used by both:
  1. Interactive PyMole WPF Pushbutton (script.py)
  2. Unattended Nightly Batch CLI Runner (batch_runner.py via pyrevit run)

Supports:
  - Multi-Building / Multi-Zone projects sharing 1 Master Coordinate model
  - Zero-APS Model Discovery:
      * Active Document + All Linked Cloud Models (even Unloaded via ExternalResourceReference)
      * Revit CollaborationCache scanner (+ BasicFileInfo metadata)
      * Local / Desktop Connector folder scanner
      * CSV / RBP / Team Cache Merge import & export
  - Safe Background Open (DetachAndPreserveWorksets + CloseAllWorksets + Non-Workshared fallback)
  - Full DialogBoxShowing & FailuresProcessing suppression for unattended runs
  - 5-Point Coordinate Integrity Audit:
      1. Active Site Name & Rogue Sites check
      2. Master Link Shared Site, Pin status & Exact Shared-Transform Alignment (cross-zone!)
      3. Survey Point Shared Coordinates & Clip status vs Master
      4. Geo-Location (Lat/Lon) vs Master
      5. Zone / Per-Model Baseline comparison (Origin E/W, N/S, Elev, True North Angle, PBP)
  - Crash-safe incremental checkpointing for 300+ model batches

Author: PyMole Tools (P13)
Compatible with: Revit 2020 - 2026+ (IronPython 2.7 & Python 3)
"""
from __future__ import division, print_function, unicode_literals

import os
import sys
import re
import io
import json
import math
import time
import codecs
import traceback
from datetime import datetime

FEET_TO_METERS = 0.3048
METERS_TO_MM = 1000.0
FEET_TO_MM = 304.8

GUID_REGEX = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

DEFAULT_ZONE_REGEX_RULES = [
    [r"(?i)(?:^|[_\-\s])(ZONE[_\-]?[A-Z0-9]+)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(BLDG[_\-]?\d+[A-Z]?)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(B\d{1,2}[A-Z]?)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(Z\d{1,2}[A-Z]?)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(PKG[_\-]?\d+[A-Z]?)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(AREA[_\-]?[A-Z0-9]+)(?:$|[_\-\s\.])", r"\1"],
    [r"(?i)(?:^|[_\-\s])(SITE|MASTER|COORD|OVERALL|CAMPUSPLAN)(?:$|[_\-\s\.])", "MASTER"],
    [r"(?i)^([A-Z]{2,5}\d+[A-Z]?)[_\-]", r"\1"],
]

# Try importing Revit API when running inside Revit
try:
    import clr
    import System
    from Autodesk.Revit import DB
    from Autodesk.Revit import UI
    HAS_REVIT = True
except Exception:
    clr = None
    System = None
    DB = None
    UI = None
    HAS_REVIT = False


# ==============================================================================
# 1. STRING, MATH & HELPER UTILITIES (IronPython 2.7 + Python 3 safe)
# ==============================================================================

def to_text(val):
    """Safely convert any value (.NET string, bytes, unicode, None) to unicode text."""
    if val is None:
        return ""
    try:
        # Python 2 unicode check
        if isinstance(val, unicode):  # noqa: F821
            return val
    except NameError:
        if isinstance(val, str):
            return val
    try:
        if isinstance(val, bytes):
            return val.decode("utf-8", "replace")
    except Exception:
        pass
    try:
        return u"{0}".format(val)
    except Exception:
        try:
            return str(val).decode("utf-8", "replace")
        except Exception:
            return ""


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def now_stamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def round_val(val, digits=4):
    if val is None:
        return None
    r = round(float(val), digits)
    return 0.0 if r == 0.0 else r


def normalize_angle_deg(deg):
    """Normalize any angle in degrees into [0, 360)."""
    if deg is None:
        return 0.0
    a = float(deg) % 360.0
    if abs(a - 360.0) < 1e-9 or abs(a) < 1e-9:
        return 0.0
    return a


def shortest_angle_delta_deg(actual_deg, expected_deg):
    """Return signed shortest angular difference (actual - expected) in (-180, 180]."""
    diff = (float(actual_deg) - float(expected_deg) + 180.0) % 360.0 - 180.0
    if abs(diff + 180.0) < 1e-9:
        return 180.0
    return diff


def vector_heading_deg(vx, vy):
    """Return heading angle in degrees [0, 360) for a 2D vector (vx, vy)."""
    return normalize_angle_deg(math.degrees(math.atan2(float(vy), float(vx))))


def get_id_value(element_id):
    if element_id is None:
        return -1
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


def ensure_dir(path):
    if path and not os.path.exists(path):
        os.makedirs(path)
    return path


def get_default_data_dir():
    """Return default writable directory for registry & reports."""
    docs_dir = os.path.join(os.path.expanduser("~"), "Documents", "PyMole_CoordAuditor")
    return ensure_dir(docs_dir)


def get_pointer_config_path():
    """Pointer file in %APPDATA% so both WPF UI and Nightly CLI share the exact same active registry."""
    cfg_dir = ensure_dir(os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "PyMole", "CoordAuditor"))
    return os.path.join(cfg_dir, "active_config.json")


def get_active_registry_path():
    """Resolve currently configured coord_registry.json path."""
    env_override = os.environ.get("PYMOLE_COORD_REGISTRY", "").strip()
    if env_override:
        return env_override
    ptr_path = get_pointer_config_path()
    if os.path.exists(ptr_path):
        try:
            with io.open(ptr_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            reg_path = to_text(data.get("registry_path", "")).strip()
            if reg_path:
                return reg_path
        except Exception:
            pass
    return os.path.join(get_default_data_dir(), "coord_registry.json")


def set_active_registry_path(registry_path):
    ptr_path = get_pointer_config_path()
    ensure_dir(os.path.dirname(ptr_path))
    with io.open(ptr_path, "w", encoding="utf-8") as fp:
        json.dump({"registry_path": to_text(registry_path), "updated_at": now_iso()}, fp, indent=2, ensure_ascii=False)


# ==============================================================================
# 2. REGISTRY SCHEMA & PERSISTENCE
# ==============================================================================

def create_default_registry(output_dir=None):
    out_dir = output_dir or os.path.join(get_default_data_dir(), "Reports")
    return {
        "schema_version": 2,
        "updated_at": now_iso(),
        "settings": {
            "project_name": "Revit Cloud Project",
            "master_file_keyword": "MASTER",
            "expected_site_name": "",
            "pos_tolerance_mm": 1.0,
            "elev_tolerance_mm": 1.0,
            "angle_tolerance_deg": 0.001,
            "geo_tolerance_deg": 0.0005,
            "default_region": "AUTO",
            "open_detached": True,
            "close_all_worksets": True,
            "require_master_link_pinned": True,
            "check_survey_point_vs_master": True,
            "check_geo_vs_master": False,
            "checkpoint_interval": 5,
            "output_dir": out_dir,
            "webhook_url": "",
            "revit_year": "2026",
            "zone_regex_rules": list(DEFAULT_ZONE_REGEX_RULES),
        },
        "master_reference": None,
        "zones": {},
        "models": [],
    }


def load_registry(registry_path=None):
    path = registry_path or get_active_registry_path()
    default_reg = create_default_registry()
    if not os.path.exists(path):
        ensure_dir(os.path.dirname(path))
        save_registry(default_reg, path)
        return default_reg, path
    try:
        with io.open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except Exception:
        data = default_reg

    # Merge missing setting defaults gracefully
    if "settings" not in data or not isinstance(data["settings"], dict):
        data["settings"] = dict(default_reg["settings"])
    else:
        for k, v in default_reg["settings"].items():
            if k not in data["settings"]:
                data["settings"][k] = v
    if "zones" not in data or not isinstance(data["zones"], dict):
        data["zones"] = {}
    if "models" not in data or not isinstance(data["models"], list):
        data["models"] = []
    if "master_reference" not in data:
        data["master_reference"] = None
    return data, path


def save_registry(registry, registry_path=None):
    path = registry_path or get_active_registry_path()
    ensure_dir(os.path.dirname(path))
    registry["updated_at"] = now_iso()
    tmp_path = path + ".tmp"
    with io.open(tmp_path, "w", encoding="utf-8") as fp:
        json.dump(registry, fp, indent=2, ensure_ascii=False)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass
    os.rename(tmp_path, path)
    set_active_registry_path(path)
    return path


def detect_zone_from_name(model_name, regex_rules=None):
    """Auto-classify Zone / Building name from filename using configurable regex rules."""
    name = to_text(model_name)
    if not name:
        return "UNASSIGNED"
    base = os.path.splitext(os.path.basename(name))[0]
    rules = regex_rules if regex_rules else DEFAULT_ZONE_REGEX_RULES
    for rule in rules:
        if not rule or len(rule) < 2:
            continue
        pattern, replacement = rule[0], rule[1]
        try:
            m = re.search(pattern, base)
            if m:
                if replacement.startswith("\\") or "\\" in replacement:
                    val = m.expand(replacement)
                else:
                    val = replacement
                val = val.strip(" _-").upper()
                if val:
                    return val
        except Exception:
            continue
    return "UNASSIGNED"


def make_model_entry(
    name,
    source_type="CLOUD_GUID",
    region="AUTO",
    project_guid="",
    model_guid="",
    file_path="",
    central_path="",
    zone="",
    revit_version="",
    discovered_from="MANUAL",
    enabled=True,
    regex_rules=None,
):
    clean_name = to_text(name).strip()
    p_guid = to_text(project_guid).strip().lower()
    m_guid = to_text(model_guid).strip().lower()
    f_path = to_text(file_path).strip()
    c_path = to_text(central_path).strip()
    src = to_text(source_type).strip().upper() or ("CLOUD_GUID" if m_guid else "LOCAL_FILE")
    reg = to_text(region).strip().upper() or "AUTO"

    if not clean_name:
        if c_path:
            clean_name = c_path.replace("\\", "/").split("/")[-1]
        elif f_path:
            clean_name = os.path.basename(f_path)
        elif m_guid:
            clean_name = m_guid + ".rvt"
        else:
            clean_name = "Unnamed.rvt"

    if not zone:
        zone = detect_zone_from_name(clean_name, regex_rules)

    entry_id = m_guid if (src == "CLOUD_GUID" and m_guid) else os.path.normcase(os.path.abspath(f_path)) if f_path else clean_name.lower()

    return {
        "id": entry_id,
        "name": clean_name,
        "source_type": src,
        "region": reg,
        "project_guid": p_guid,
        "model_guid": m_guid,
        "file_path": f_path,
        "central_path": c_path,
        "zone": to_text(zone).strip().upper() or "UNASSIGNED",
        "revit_version": to_text(revit_version).strip(),
        "discovered_from": to_text(discovered_from).strip(),
        "enabled": bool(enabled),
        "baseline_override": None,
        "added_at": now_iso(),
    }


def merge_models_into_registry(registry, new_entries):
    """Merge discovered model entries into registry by unique ID (model_guid or normalized file_path).
    Preserves existing zone/enabled/baseline_override while enriching missing metadata.
    Returns (added_count, updated_count).
    """
    by_id = {}
    for idx, m in enumerate(registry.get("models", [])):
        by_id[to_text(m.get("id", "")).lower()] = idx

    added = 0
    updated = 0
    for entry in new_entries:
        eid = to_text(entry.get("id", "")).lower()
        if not eid:
            continue
        if eid in by_id:
            existing = registry["models"][by_id[eid]]
            changed = False
            # Enrich missing fields without overwriting curated user edits
            if existing.get("name", "").endswith(".rvt") and GUID_REGEX.match(os.path.splitext(existing["name"])[0]):
                if entry.get("name") and not GUID_REGEX.match(os.path.splitext(entry["name"])[0]):
                    existing["name"] = entry["name"]
                    changed = True
            for field in ("central_path", "file_path", "project_guid", "model_guid", "revit_version"):
                if not existing.get(field) and entry.get(field):
                    existing[field] = entry[field]
                    changed = True
            if existing.get("region", "AUTO") in ("", "AUTO") and entry.get("region") not in ("", "AUTO"):
                existing["region"] = entry["region"]
                changed = True
            if existing.get("zone", "UNASSIGNED") in ("", "UNASSIGNED") and entry.get("zone") not in ("", "UNASSIGNED"):
                existing["zone"] = entry["zone"]
                changed = True
            if changed:
                updated += 1
        else:
            registry["models"].append(entry)
            by_id[eid] = len(registry["models"]) - 1
            added += 1
    return added, updated


# ==============================================================================
# 3. CSV IMPORT / EXPORT (Supports Standard CSV, Team Cache Merge & RBP Lists)
# ==============================================================================

CSV_COLUMNS = [
    "ModelName", "Zone", "SourceType", "Region",
    "ProjectGUID", "ModelGUID", "FilePath", "CentralPath", "RevitVersion", "Enabled"
]


def _csv_escape(val):
    s = to_text(val)
    if any(ch in s for ch in (",", "\"", "\r", "\n")):
        return "\"" + s.replace("\"", "\"\"") + "\""
    return s


def _parse_csv_line(line):
    """RFC-4180 compliant single-line CSV parser safe for IronPython 2.7 unicode."""
    fields = []
    cur = []
    in_quotes = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_quotes:
            if ch == "\"":
                if i + 1 < n and line[i + 1] == "\"":
                    cur.append("\"")
                    i += 2
                    continue
                else:
                    in_quotes = False
            else:
                cur.append(ch)
        else:
            if ch == "\"":
                in_quotes = True
            elif ch == ",":
                fields.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def export_inventory_csv(models, csv_path):
    """Export model inventory to UTF-8-BOM CSV (Excel friendly for Thai)."""
    ensure_dir(os.path.dirname(csv_path))
    with io.open(csv_path, "w", encoding="utf-8-sig", newline="") as fp:
        fp.write(",".join(CSV_COLUMNS) + "\r\n")
        for m in models:
            row = [
                m.get("name", ""),
                m.get("zone", "UNASSIGNED"),
                m.get("source_type", "CLOUD_GUID"),
                m.get("region", "AUTO"),
                m.get("project_guid", ""),
                m.get("model_guid", ""),
                m.get("file_path", ""),
                m.get("central_path", ""),
                m.get("revit_version", ""),
                "TRUE" if m.get("enabled", True) else "FALSE",
            ]
            fp.write(",".join(_csv_escape(x) for x in row) + "\r\n")
    return csv_path


def import_inventory_csv(csv_path, regex_rules=None):
    """Import inventory from standard CSV OR Revit Batch Processor (RBP) text/CSV list."""
    entries = []
    with io.open(csv_path, "r", encoding="utf-8-sig") as fp:
        raw_lines = [ln.rstrip("\r\n") for ln in fp if ln.strip()]

    if not raw_lines:
        return entries

    # Detect header row vs RBP space/tab format (e.g. "2026 <projectGuid> <modelGuid> [ModelName]")
    first_cols = [c.strip().lower() for c in _parse_csv_line(raw_lines[0])]
    has_header = any(h in first_cols for h in ("modelname", "modelguid", "projectguid", "filepath", "model_guid", "project_guid"))

    if has_header:
        col_map = {}
        for idx, h in enumerate(first_cols):
            col_map[h.replace(" ", "").replace("_", "")] = idx

        def _get(row, *keys):
            for k in keys:
                idx = col_map.get(k)
                if idx is not None and idx < len(row):
                    return row[idx].strip()
            return ""

        for line in raw_lines[1:]:
            row = _parse_csv_line(line)
            if not any(c.strip() for c in row):
                continue
            p_guid = _get(row, "projectguid", "projectid", "cloudprojectguid")
            m_guid = _get(row, "modelguid", "modelid", "cloudmodelguid")
            f_path = _get(row, "filepath", "path", "localpath")
            c_path = _get(row, "centralpath", "cloudpath")
            name = _get(row, "modelname", "name", "filename")
            zone = _get(row, "zone", "building", "area")
            region = _get(row, "region", "cloudregion") or "AUTO"
            src = _get(row, "sourcetype", "source") or ("CLOUD_GUID" if m_guid else "LOCAL_FILE")
            revit_ver = _get(row, "revitversion", "version")
            en_raw = _get(row, "enabled", "active")
            enabled = en_raw.lower() not in ("false", "0", "no", "n") if en_raw else True

            if not (m_guid or f_path):
                continue
            entries.append(make_model_entry(
                name=name,
                source_type=src,
                region=region,
                project_guid=p_guid,
                model_guid=m_guid,
                file_path=f_path,
                central_path=c_path,
                zone=zone,
                revit_version=revit_ver,
                discovered_from="CSV_IMPORT",
                enabled=enabled,
                regex_rules=regex_rules,
            ))
    else:
        # Parse RBP / plain path list line-by-line
        for line in raw_lines:
            if line.lstrip().startswith("#") or line.lstrip().startswith("//"):
                continue
            tokens = re.split(r"[\t,]+", line.strip())
            if len(tokens) == 1:
                tokens = line.strip().split()
            guids = [t.strip() for t in tokens if GUID_REGEX.match(t.strip())]
            if len(guids) >= 2:
                # RBP format: [Year] <ProjectGUID> <ModelGUID> [Region] [Name]
                p_guid, m_guid = guids[0], guids[1]
                region = "AUTO"
                name = ""
                revit_ver = ""
                for t in tokens:
                    ts = t.strip()
                    if ts in (p_guid, m_guid):
                        continue
                    if ts.upper() in ("US", "EMEA", "EU", "APAC", "AUS"):
                        region = "EMEA" if ts.upper() == "EU" else ts.upper()
                    elif re.match(r"^20\d{2}$", ts):
                        revit_ver = ts
                    elif ts.lower().endswith(".rvt"):
                        name = ts
                entries.append(make_model_entry(
                    name=name,
                    source_type="CLOUD_GUID",
                    region=region,
                    project_guid=p_guid,
                    model_guid=m_guid,
                    revit_version=revit_ver,
                    discovered_from="RBP_IMPORT",
                    regex_rules=regex_rules,
                ))
            elif line.strip().lower().endswith(".rvt"):
                f_path = line.strip().strip("\"")
                entries.append(make_model_entry(
                    name=os.path.basename(f_path),
                    source_type="LOCAL_FILE",
                    region="",
                    file_path=f_path,
                    discovered_from="CSV_IMPORT",
                    regex_rules=regex_rules,
                ))
    return entries


# ==============================================================================
# 4. ZERO-APS MODEL DISCOVERY ENGINES
# ==============================================================================

def _safe_extract_basic_file_info(rvt_path):
    """Extract BasicFileInfo metadata using Revit API if available, with OLE fallback."""
    info = {
        "central_path": "",
        "format": "",
        "is_workshared": False,
        "username": "",
        "display_name": "",
    }
    if not rvt_path or not os.path.exists(rvt_path):
        return info

    if HAS_REVIT:
        try:
            bfi = DB.BasicFileInfo.Extract(rvt_path)
            if bfi:
                info["central_path"] = to_text(getattr(bfi, "CentralPath", ""))
                info["format"] = to_text(getattr(bfi, "Format", ""))
                info["is_workshared"] = bool(getattr(bfi, "IsWorkshared", False))
                info["username"] = to_text(getattr(bfi, "Username", ""))
                if info["central_path"]:
                    info["display_name"] = info["central_path"].replace("\\", "/").split("/")[-1]
                return info
        except Exception:
            pass

    # Lightweight binary scan fallback (reads UTF-16LE BasicFileInfo stream keys without opening Revit)
    try:
        with open(rvt_path, "rb") as fp:
            head = fp.read(262144)
        text = head.decode("utf-16-le", "ignore")
        m_cp = re.search(r"Central Model Path:\s*([^\r\n]+)", text)
        if m_cp:
            cp = m_cp.group(1).strip()
            info["central_path"] = cp
            info["display_name"] = cp.replace("\\", "/").split("/")[-1]
        m_fmt = re.search(r"Format:\s*(\d{4})", text)
        if m_fmt:
            info["format"] = m_fmt.group(1)
        m_ws = re.search(r"Worksharing:\s*([^\r\n]+)", text)
        if m_ws:
            info["is_workshared"] = "not enabled" not in m_ws.group(1).lower()
        m_usr = re.search(r"Username:\s*([^\r\n]+)", text)
        if m_usr:
            info["username"] = m_usr.group(1).strip()
    except Exception:
        pass
    return info


def get_cloud_info_from_doc(doc):
    """Return dict(is_cloud, region, project_guid, model_guid, central_path, title) for an open Document."""
    res = {
        "is_cloud": False,
        "region": "",
        "project_guid": "",
        "model_guid": "",
        "central_path": "",
        "file_path": "",
        "title": to_text(getattr(doc, "Title", "")),
    }
    if doc is None:
        return res

    try:
        res["file_path"] = to_text(doc.PathName)
    except Exception:
        pass

    try:
        if getattr(doc, "IsModelInCloud", False):
            res["is_cloud"] = True
            cmp_path = doc.GetCloudModelPath()
            if cmp_path:
                try:
                    res["region"] = to_text(cmp_path.Region).upper()
                except Exception:
                    pass
                try:
                    res["project_guid"] = to_text(cmp_path.GetProjectGUID()).lower()
                except Exception:
                    pass
                try:
                    res["model_guid"] = to_text(cmp_path.GetModelGUID()).lower()
                except Exception:
                    pass
                try:
                    res["central_path"] = to_text(DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(cmp_path))
                except Exception:
                    pass
    except Exception:
        pass

    if not res["central_path"]:
        try:
            if doc.IsWorkshared:
                mp = doc.GetWorksharingCentralModelPath()
                if mp:
                    res["central_path"] = to_text(DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(mp))
        except Exception:
            pass

    return res


def discover_from_active_doc(doc, regex_rules=None):
    """Discover the active model AND all Revit Links (including Unloaded Cloud Links!)."""
    entries = []
    if not HAS_REVIT or doc is None:
        return entries

    # 1. Active document itself
    cinfo = get_cloud_info_from_doc(doc)
    title = cinfo["title"]
    if title and not title.lower().endswith(".rvt"):
        title = title + ".rvt"
    if cinfo["is_cloud"] and cinfo["model_guid"]:
        entries.append(make_model_entry(
            name=title,
            source_type="CLOUD_GUID",
            region=cinfo["region"] or "AUTO",
            project_guid=cinfo["project_guid"],
            model_guid=cinfo["model_guid"],
            central_path=cinfo["central_path"],
            discovered_from="ACTIVE_DOC",
            regex_rules=regex_rules,
        ))
    elif cinfo["file_path"] and os.path.exists(cinfo["file_path"]):
        entries.append(make_model_entry(
            name=os.path.basename(cinfo["file_path"]),
            source_type="LOCAL_FILE",
            region="",
            file_path=cinfo["file_path"],
            central_path=cinfo["central_path"],
            discovered_from="ACTIVE_DOC",
            regex_rules=regex_rules,
        ))

    # 2. All RevitLinkType elements (even Unloaded links store Cloud GUIDs in ExternalResourceReference!)
    link_types = DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkType).ToElements()
    for lt in link_types:
        try:
            # Skip nested links that don't have independent refs unless they have cloud IDs
            link_name = ""
            try:
                p = lt.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                if p and p.AsString():
                    link_name = to_text(p.AsString())
            except Exception:
                pass
            if not link_name:
                try:
                    link_name = to_text(lt.Name)
                except Exception:
                    link_name = "Link_{0}.rvt".format(get_id_value(lt.Id))

            found_cloud = False
            try:
                ext_refs = lt.GetExternalResourceReferences()
                if ext_refs:
                    for kvp in ext_refs:
                        ext_ref = kvp.Value
                        if ext_ref is None:
                            continue
                        ref_info = ext_ref.GetReferenceInformation()
                        if ref_info:
                            p_guid = ""
                            m_guid = ""
                            region = ""
                            for rkey in ("LinkedModelProjectId", "ProjectGuid", "ProjectId"):
                                if ref_info.ContainsKey(rkey) and ref_info[rkey]:
                                    p_guid = to_text(ref_info[rkey]).strip()
                                    break
                            for rkey in ("LinkedModelModelId", "ModelGuid", "ModelId"):
                                if ref_info.ContainsKey(rkey) and ref_info[rkey]:
                                    m_guid = to_text(ref_info[rkey]).strip()
                                    break
                            for rkey in ("LinkedModelRegion", "Region"):
                                if ref_info.ContainsKey(rkey) and ref_info[rkey]:
                                    region = to_text(ref_info[rkey]).strip().upper()
                                    break

                            in_sess = ""
                            try:
                                in_sess = to_text(ext_ref.InSessionPath)
                            except Exception:
                                pass

                            if m_guid and GUID_REGEX.match(m_guid) and p_guid and GUID_REGEX.match(p_guid):
                                entries.append(make_model_entry(
                                    name=link_name,
                                    source_type="CLOUD_GUID",
                                    region=region or cinfo["region"] or "AUTO",
                                    project_guid=p_guid,
                                    model_guid=m_guid,
                                    central_path=in_sess,
                                    discovered_from="LINK_SCAN",
                                    regex_rules=regex_rules,
                                ))
                                found_cloud = True
                                break
            except Exception:
                pass

            if not found_cloud:
                # Fallback: local / network ExternalFileReference
                try:
                    efr = lt.GetExternalFileReference()
                    if efr:
                        mp = efr.GetAbsolutePath()
                        if mp:
                            u_path = to_text(DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(mp))
                            if u_path and os.path.exists(u_path):
                                entries.append(make_model_entry(
                                    name=os.path.basename(u_path),
                                    source_type="LOCAL_FILE",
                                    region="",
                                    file_path=u_path,
                                    discovered_from="LINK_SCAN",
                                    regex_rules=regex_rules,
                                ))
                except Exception:
                    pass
        except Exception:
            continue

    return entries


def _extract_project_name_from_central_path(central_path):
    """Extract ACC / BIM 360 Project Name from 'Autodesk Docs://Project/File.rvt' or 'BIM 360://Project/File.rvt'."""
    cp = to_text(central_path).strip()
    if not cp:
        return ""
    m = re.match(r"^(?:BIM\s*360|Autodesk\s*Docs|ACC)://([^/\\]+)", cp, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _scan_journals_for_cloud_metadata(revit_year, max_files=80):
    """Harvest model_guid -> {name, central_path, project_name, region, project_guid} from Revit Journals."""
    meta_by_mguid = {}
    local_app = os.environ.get("LOCALAPPDATA", "")
    jdir = os.path.join(local_app, "Autodesk", "Revit", "Autodesk Revit {0}".format(revit_year), "Journals")
    if not os.path.isdir(jdir):
        return meta_by_mguid

    try:
        jfiles = [
            os.path.join(jdir, fn)
            for fn in os.listdir(jdir)
            if fn.lower().startswith("journal.") and fn.lower().endswith(".txt")
        ]
        jfiles.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    except Exception:
        return meta_by_mguid

    # Pattern 1: Server-based Central Model [identity = <mguid>, region = "US", path = "Autodesk Docs://Proj/Model.rvt"]
    re_central = re.compile(
        r'identity\s*=\s*([0-9a-fA-F\-]{36})\s*,\s*region\s*=\s*"([^"]+)"\s*,\s*path\s*=\s*"([^"]+)"',
        re.IGNORECASE,
    )
    # Pattern 2: ModelBrowserOpenDocumentEvent JSON containing projectGuid & modelGuid
    re_open_ev = re.compile(
        r'projectGuid""?:""?([0-9a-fA-F\-]{36})""?.*?modelGuid""?:""?([0-9a-fA-F\-]{36})""?',
        re.IGNORECASE,
    )

    for jf in jfiles[:max_files]:
        try:
            with io.open(jf, "r", encoding="utf-8", errors="ignore") as fp:
                for line in fp:
                    if "identity =" in line and "region =" in line:
                        m = re_central.search(line)
                        if m:
                            mg = m.group(1).lower()
                            reg = m.group(2).strip().upper()
                            cp = m.group(3).strip()
                            dname = cp.replace("\\", "/").split("/")[-1]
                            pname = _extract_project_name_from_central_path(cp)
                            entry = meta_by_mguid.setdefault(mg, {})
                            if not entry.get("central_path") and cp:
                                entry["central_path"] = cp
                            if not entry.get("name") and dname:
                                entry["name"] = dname
                            if not entry.get("project_name") and pname:
                                entry["project_name"] = pname
                            if not entry.get("region") and reg:
                                entry["region"] = reg
                    elif "ModelBrowserOpenDocumentEvent" in line and "projectGuid" in line:
                        m2 = re_open_ev.search(line)
                        if m2:
                            pg = m2.group(1).lower()
                            mg = m2.group(2).lower()
                            entry = meta_by_mguid.setdefault(mg, {})
                            if not entry.get("project_guid"):
                                entry["project_guid"] = pg
        except Exception:
            continue
    return meta_by_mguid


def list_collaboration_cache_projects(revit_year=None, read_basic_file_info=False, skip_unnamed_guids=True):
    """Scan local Revit CollaborationCache + Journals (fast, zero heavy file reads by default).
    Returns list of dicts: {project_guid, project_name, revit_year, region, model_count, skipped_unnamed, models:[...]}.
    """
    local_app = os.environ.get("LOCALAPPDATA", "")
    revit_root = os.path.join(local_app, "Autodesk", "Revit")
    if not os.path.exists(revit_root):
        return []

    target_years = []
    if revit_year:
        target_years.append(to_text(revit_year))
    else:
        for d in sorted(os.listdir(revit_root), reverse=True):
            m = re.match(r"^Autodesk Revit (\d{4})$", d)
            if m:
                target_years.append(m.group(1))

    projects_map = {}

    for yr in target_years:
        cc_dir = os.path.join(revit_root, "Autodesk Revit {0}".format(yr), "CollaborationCache")
        if not os.path.isdir(cc_dir):
            continue
        journal_meta = _scan_journals_for_cloud_metadata(yr)

        for user_folder in os.listdir(cc_dir):
            user_path = os.path.join(cc_dir, user_folder)
            if not os.path.isdir(user_path):
                continue
            for proj_folder in os.listdir(user_path):
                if not GUID_REGEX.match(proj_folder):
                    continue
                proj_path = os.path.join(user_path, proj_folder)
                if not os.path.isdir(proj_path):
                    continue

                p_guid = proj_folder.lower()
                key = (yr, p_guid)
                if key not in projects_map:
                    projects_map[key] = {
                        "revit_year": yr,
                        "project_guid": p_guid,
                        "project_name": "",
                        "region": "",
                        "skipped_unnamed": 0,
                        "models_by_guid": {},
                    }

                # Scan both direct project folder AND LinkedModels subfolder (skip CentralCache & *_backup)
                scan_dirs = [proj_path]
                linked_dir = os.path.join(proj_path, "LinkedModels")
                if os.path.isdir(linked_dir):
                    scan_dirs.append(linked_dir)

                for sdir in scan_dirs:
                    is_linked = (sdir == linked_dir)
                    try:
                        items = os.listdir(sdir)
                    except Exception:
                        continue
                    for fname in items:
                        if not fname.lower().endswith(".rvt"):
                            continue
                        stem = os.path.splitext(fname)[0]
                        if not GUID_REGEX.match(stem):
                            continue
                        m_guid = stem.lower()
                        full_path = os.path.join(sdir, fname)
                        if not os.path.isfile(full_path):
                            continue

                        # Prefer direct file over LinkedModels copy if both exist
                        existing = projects_map[key]["models_by_guid"].get(m_guid)
                        if existing and not existing.get("_is_linked") and is_linked:
                            continue

                        jinfo = journal_meta.get(m_guid) or {}
                        bfi = _safe_extract_basic_file_info(full_path) if (read_basic_file_info and not jinfo.get("name")) else {}

                        central_path = bfi.get("central_path") or jinfo.get("central_path", "")
                        display_name = bfi.get("display_name") or jinfo.get("name", "")
                        region = jinfo.get("region", "")

                        pname = _extract_project_name_from_central_path(central_path) or jinfo.get("project_name", "")
                        if pname and not projects_map[key]["project_name"]:
                            projects_map[key]["project_name"] = pname
                        if region and not projects_map[key]["region"]:
                            projects_map[key]["region"] = region

                        if not display_name:
                            if skip_unnamed_guids:
                                projects_map[key]["skipped_unnamed"] += 1
                                continue
                            display_name = m_guid + ".rvt"

                        projects_map[key]["models_by_guid"][m_guid] = {
                            "name": display_name,
                            "project_guid": p_guid,
                            "model_guid": m_guid,
                            "region": region,
                            "central_path": central_path,
                            "revit_version": bfi.get("format", "") or yr,
                            "cached_path": full_path,
                            "_is_linked": is_linked,
                        }

    results = []
    for key, pdata in projects_map.items():
        models_list = list(pdata["models_by_guid"].values())
        if not models_list and skip_unnamed_guids:
            continue
        proj_region = pdata["region"]
        for m in models_list:
            if not m.get("region") and proj_region:
                m["region"] = proj_region
        models_list.sort(key=lambda x: x["name"].lower())
        results.append({
            "revit_year": pdata["revit_year"],
            "project_guid": pdata["project_guid"],
            "project_name": pdata["project_name"] or ("ACC Project " + pdata["project_guid"][:8]),
            "region": proj_region or "AUTO",
            "model_count": len(models_list),
            "skipped_unnamed": pdata["skipped_unnamed"],
            "models": models_list,
        })
    results.sort(key=lambda x: (-x["model_count"], x["project_name"].lower()))
    return results


def discover_from_collaboration_cache(revit_year=None, project_guid_filter=None, default_region="AUTO", regex_rules=None, skip_unnamed_guids=True):
    """Convert CollaborationCache projects into standard registry model entries."""
    projects = list_collaboration_cache_projects(revit_year=revit_year, skip_unnamed_guids=skip_unnamed_guids)
    entries = []
    p_filter = to_text(project_guid_filter).strip().lower() if project_guid_filter else ""
    for proj in projects:
        if p_filter and proj["project_guid"] != p_filter:
            continue
        for m in proj["models"]:
            entries.append(make_model_entry(
                name=m["name"],
                source_type="CLOUD_GUID",
                region=m.get("region") or proj.get("region") or default_region or "AUTO",
                project_guid=m["project_guid"],
                model_guid=m["model_guid"],
                central_path=m["central_path"],
                revit_version=m["revit_version"],
                discovered_from="COLLAB_CACHE",
                regex_rules=regex_rules,
            ))
    return entries


def is_desktop_connector_path(path_str):
    p = to_text(path_str).lower().replace("/", "\\")
    return ("\\dc\\accdocs" in p) or ("\\autodesk docs\\" in p) or ("\\bim 360\\" in p)


def discover_from_folder(folder_path, recursive=False, regex_rules=None, max_depth=4, progress_callback=None, cancel_check=None):
    """Fast, ZERO-FREEZE folder scanner for .rvt files.
    IMPORTANT: NEVER opens or calls BasicFileInfo.Extract() on .rvt files here,
    so scanning Autodesk Desktop Connector (DC\\ACCDocs) cloud placeholders will NOT
    trigger multi-gigabyte cloud downloads or freeze Revit!
    """
    entries = []
    if not folder_path or not os.path.isdir(folder_path):
        return entries

    skip_backup = re.compile(r"\.\d{4}\.rvt$", re.IGNORECASE)
    skip_dirs = set(["revit_temp", "_backup", "backup", "old", "archive", "superseded", ".git"])
    is_dc = is_desktop_connector_path(folder_path)
    norm_root = os.path.normpath(folder_path)
    base_depth = norm_root.count(os.sep)

    if not recursive:
        # Ultra-fast single-directory listing (never touches subdirectories)
        if progress_callback:
            try:
                progress_callback(norm_root, 0)
            except Exception:
                pass
        try:
            names = sorted(os.listdir(norm_root))
        except Exception:
            names = []
        for fname in names:
            if cancel_check and cancel_check():
                break
            if not fname.lower().endswith(".rvt"):
                continue
            if skip_backup.search(fname):
                continue
            full_path = os.path.join(norm_root, fname)
            entry = make_model_entry(
                name=fname,
                source_type="LOCAL_FILE",
                region="",
                file_path=full_path,
                central_path="",
                revit_version="",
                discovered_from="DESKTOP_CONNECTOR" if is_dc else "FOLDER_SCAN",
                regex_rules=regex_rules,
            )
            entry["sub_folder"] = os.path.basename(norm_root)
            entries.append(entry)
        return entries

    # Recursive walk with depth cap, live progress, and instant cancel support
    for root, dirs, files in os.walk(norm_root):
        if cancel_check and cancel_check():
            break
        cur_depth = os.path.normpath(root).count(os.sep) - base_depth
        if cur_depth >= max_depth:
            dirs[:] = []
        else:
            dirs[:] = [
                d for d in sorted(dirs)
                if not d.startswith(".") and d.lower() not in skip_dirs and not d.lower().endswith("_backup")
            ]

        if progress_callback:
            try:
                progress_callback(root, len(entries))
            except Exception:
                pass

        rel = os.path.relpath(root, norm_root)
        sub_label = os.path.basename(norm_root) if rel == "." else rel

        for fname in sorted(files):
            if cancel_check and cancel_check():
                break
            if not fname.lower().endswith(".rvt"):
                continue
            if skip_backup.search(fname):
                continue
            full_path = os.path.join(root, fname)
            entry = make_model_entry(
                name=fname,
                source_type="LOCAL_FILE",
                region="",
                file_path=full_path,
                central_path="",
                revit_version="",
                discovered_from="DESKTOP_CONNECTOR" if is_dc else "FOLDER_SCAN",
                regex_rules=regex_rules,
            )
            entry["sub_folder"] = sub_label
            entries.append(entry)
    return entries


def build_silent_cloud_guid_lookup(revit_year=None):
    """Build a filename -> cloud info map from local Journals/Cache strictly for silently
    opening user-selected Desktop Connector .rvt files via live Cloud ModelPath when possible.
    Never adds any models to the user's visible list!
    """
    lookup = {}
    try:
        projects = list_collaboration_cache_projects(
            revit_year=revit_year, read_basic_file_info=False, skip_unnamed_guids=True
        )
        for p in projects:
            pname = to_text(p.get("project_name", "")).lower()
            for m in p.get("models", []):
                fname = to_text(m.get("name", "")).lower()
                if not fname:
                    continue
                item = {
                    "project_guid": m.get("project_guid", ""),
                    "model_guid": m.get("model_guid", ""),
                    "region": m.get("region") or p.get("region") or "AUTO",
                    "project_name": pname,
                    "central_path": m.get("central_path", ""),
                }
                lookup.setdefault(fname, []).append(item)
    except Exception:
        pass
    return lookup


def match_dc_file_to_cloud_guid(file_path, cloud_lookup):
    """If a user-selected Desktop Connector .rvt matches a known Cloud Model, return its cloud dict."""
    if not file_path or not cloud_lookup or not is_desktop_connector_path(file_path):
        return None
    fname = os.path.basename(file_path).lower()
    candidates = cloud_lookup.get(fname)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    norm_path = to_text(file_path).lower()
    for c in candidates:
        if c.get("project_name") and c["project_name"] in norm_path:
            return c
    return candidates[0]


# ==============================================================================
# 5. REVIT COORDINATE EXTRACTION & 5-POINT AUDIT ENGINE
# ==============================================================================

def _get_base_points(doc):
    """Return (pbp_element, sp_element) compatible across Revit 2020-2026+."""
    pbp = None
    sp = None
    try:
        if hasattr(DB.BasePoint, "GetProjectBasePoint"):
            pbp = DB.BasePoint.GetProjectBasePoint(doc)
        if hasattr(DB.BasePoint, "GetSurveyPoint"):
            sp = DB.BasePoint.GetSurveyPoint(doc)
    except Exception:
        pass

    if pbp is None or sp is None:
        try:
            for bp in DB.FilteredElementCollector(doc).OfClass(DB.BasePoint).ToElements():
                if bp.IsShared and sp is None:
                    sp = bp
                elif (not bp.IsShared) and pbp is None:
                    pbp = bp
        except Exception:
            pass
    return pbp, sp


def _extract_point_coords(doc, bp, inv_transform):
    """Extract Shared & Internal coordinates (meters) from a BasePoint."""
    data = {
        "ew_m": None,
        "ns_m": None,
        "elev_m": None,
        "angle_deg": None,
        "internal_x_m": None,
        "internal_y_m": None,
        "internal_z_m": None,
        "clipped": None,
        "last_user": "",
    }
    if bp is None:
        return data

    try:
        pos = bp.Position
        if pos is not None:
            data["internal_x_m"] = round_val(pos.X * FEET_TO_METERS, 4)
            data["internal_y_m"] = round_val(pos.Y * FEET_TO_METERS, 4)
            data["internal_z_m"] = round_val(pos.Z * FEET_TO_METERS, 4)
    except Exception:
        pos = None

    # Shared coordinates of BasePoint
    shared_xyz = None
    try:
        if hasattr(bp, "SharedPosition"):
            shared_xyz = bp.SharedPosition
    except Exception:
        shared_xyz = None

    if shared_xyz is not None:
        data["ew_m"] = round_val(shared_xyz.X * FEET_TO_METERS, 4)
        data["ns_m"] = round_val(shared_xyz.Y * FEET_TO_METERS, 4)
        data["elev_m"] = round_val(shared_xyz.Z * FEET_TO_METERS, 4)
    else:
        # Parameter fallback
        try:
            p_ew = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_EASTWEST_PARAM)
            p_ns = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_NORTHSOUTH_PARAM)
            p_el = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_ELEVATION_PARAM)
            if p_ew and p_ns and p_el:
                data["ew_m"] = round_val(p_ew.AsDouble() * FEET_TO_METERS, 4)
                data["ns_m"] = round_val(p_ns.AsDouble() * FEET_TO_METERS, 4)
                data["elev_m"] = round_val(p_el.AsDouble() * FEET_TO_METERS, 4)
        except Exception:
            pass
        if data["ew_m"] is None and pos is not None and inv_transform is not None:
            try:
                sp_pt = inv_transform.OfPoint(pos)
                data["ew_m"] = round_val(sp_pt.X * FEET_TO_METERS, 4)
                data["ns_m"] = round_val(sp_pt.Y * FEET_TO_METERS, 4)
                data["elev_m"] = round_val(sp_pt.Z * FEET_TO_METERS, 4)
            except Exception:
                pass

    # Angle to True North (only on PBP)
    try:
        p_ang = bp.get_Parameter(DB.BuiltInParameter.BASEPOINT_ANGLETON_PARAM)
        if p_ang is not None:
            data["angle_deg"] = round_val(normalize_angle_deg(math.degrees(p_ang.AsDouble())), 5)
    except Exception:
        pass

    # Clipped status (Survey Point has Clipped in Revit 2020.2+)
    try:
        data["clipped"] = bool(bp.Clipped)
    except Exception:
        data["clipped"] = None

    # Forensic: who last touched this BasePoint
    try:
        if doc.IsWorkshared:
            wt = DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, bp.Id)
            if wt:
                data["last_user"] = to_text(wt.LastChangedBy or wt.Creator)
    except Exception:
        pass

    return data


def _parse_link_shared_site_status(inst_name):
    """Parse RevitLinkInstance.Name (e.g. 'MASTER.rvt : 1 : location <Shared>') for shared status."""
    name = to_text(inst_name)
    low = name.lower()
    if "<not shared>" in low or "not shared" in low:
        return "NOT_SHARED", "<Not Shared>"
    m = re.search(r"location\s+(.+)$", name, re.IGNORECASE)
    if m:
        site_label = m.group(1).strip()
        if "not shared" in site_label.lower():
            return "NOT_SHARED", site_label
        return "SHARED", site_label
    return "UNKNOWN", name


def extract_document_snapshot(doc, master_keyword="MASTER", master_model_guid=""):
    """Read complete coordinate, base point, geo, and Master Link telemetry from an open Document."""
    active_loc = doc.ActiveProjectLocation
    site_name = to_text(active_loc.Name) if active_loc else ""

    # List all ProjectLocations (detect rogue/duplicate sites)
    all_sites = []
    try:
        for loc in doc.ProjectLocations:
            all_sites.append(to_text(loc.Name))
    except Exception:
        pass

    # Shared coordinates of Internal Origin (0,0,0)
    origin_pos = active_loc.GetProjectPosition(DB.XYZ.Zero)
    inv_tf = active_loc.GetTotalTransform().Inverse

    origin_ew_m = round_val(origin_pos.EastWest * FEET_TO_METERS, 4)
    origin_ns_m = round_val(origin_pos.NorthSouth * FEET_TO_METERS, 4)
    origin_elev_m = round_val(origin_pos.Elevation * FEET_TO_METERS, 4)
    origin_angle_deg = round_val(normalize_angle_deg(math.degrees(origin_pos.Angle)), 5)

    # Heading of Internal BasisX in Shared Space (for exact cross-building Master transform check!)
    shared_basis_x = inv_tf.OfVector(DB.XYZ.BasisX)
    origin_xaxis_heading_deg = round_val(vector_heading_deg(shared_basis_x.X, shared_basis_x.Y), 5)

    # PBP & Survey Point
    pbp_elem, sp_elem = _get_base_points(doc)
    pbp = _extract_point_coords(doc, pbp_elem, inv_tf)
    sp = _extract_point_coords(doc, sp_elem, inv_tf)

    # Geo-location (SiteLocation)
    geo = {"lat_deg": None, "lon_deg": None, "place_name": ""}
    try:
        sl = doc.SiteLocation
        if sl:
            geo["lat_deg"] = round_val(math.degrees(sl.Latitude), 6)
            geo["lon_deg"] = round_val(math.degrees(sl.Longitude), 6)
            geo["place_name"] = to_text(sl.PlaceName)
    except Exception:
        pass

    # Last changed forensic info (ProjectInfo + BasePoints)
    last_user = ""
    try:
        if doc.IsWorkshared:
            for elem in (sp_elem, pbp_elem, doc.ProjectInformation):
                if elem is not None:
                    wt = DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, elem.Id)
                    if wt and wt.LastChangedBy:
                        last_user = to_text(wt.LastChangedBy)
                        break
    except Exception:
        pass

    # Inspect RevitLinkInstances to find Master Coordinate Link
    master_kw = to_text(master_keyword).strip().lower()
    master_guid = to_text(master_model_guid).strip().lower()
    master_links = []

    try:
        link_types_by_id = {}
        for lt in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkType).ToElements():
            link_types_by_id[get_id_value(lt.Id)] = lt

        for inst in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance).ToElements():
            inst_name = to_text(inst.Name)
            lt = link_types_by_id.get(get_id_value(inst.GetTypeId()))
            lt_name = ""
            lt_guid = ""
            if lt is not None:
                try:
                    p = lt.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                    lt_name = to_text(p.AsString()) if (p and p.AsString()) else to_text(lt.Name)
                except Exception:
                    lt_name = to_text(getattr(lt, "Name", ""))
                try:
                    ext_refs = lt.GetExternalResourceReferences()
                    if ext_refs:
                        for kvp in ext_refs:
                            ri = kvp.Value.GetReferenceInformation() if kvp.Value else None
                            if ri and ri.ContainsKey("LinkedModelModelId"):
                                lt_guid = to_text(ri["LinkedModelModelId"]).strip().lower()
                                break
                except Exception:
                    pass

            is_master_match = False
            if master_guid and lt_guid and lt_guid == master_guid:
                is_master_match = True
            elif master_kw and (master_kw in inst_name.lower() or master_kw in lt_name.lower()):
                is_master_match = True

            if is_master_match:
                shared_state, shared_label = _parse_link_shared_site_status(inst_name)
                tf_link = inst.GetTotalTransform()
                m_origin_in_child = tf_link.Origin
                # Convert Master's Origin to Child's Shared Coordinates using native GetProjectPosition
                m_pos = active_loc.GetProjectPosition(m_origin_in_child)
                m_basis_x_shared = inv_tf.OfVector(tf_link.BasisX)

                link_last_user = ""
                try:
                    if doc.IsWorkshared:
                        wt = DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, inst.Id)
                        if wt:
                            link_last_user = to_text(wt.LastChangedBy or wt.Creator)
                except Exception:
                    pass

                master_links.append({
                    "link_type_name": lt_name,
                    "instance_name": inst_name,
                    "model_guid": lt_guid,
                    "pinned": bool(inst.Pinned),
                    "shared_state": shared_state,
                    "shared_site_label": shared_label,
                    "master_origin_ew_m": round_val(m_pos.EastWest * FEET_TO_METERS, 4),
                    "master_origin_ns_m": round_val(m_pos.NorthSouth * FEET_TO_METERS, 4),
                    "master_origin_elev_m": round_val(m_pos.Elevation * FEET_TO_METERS, 4),
                    "master_xaxis_heading_deg": round_val(vector_heading_deg(m_basis_x_shared.X, m_basis_x_shared.Y), 5),
                    "last_user": link_last_user,
                })
    except Exception:
        pass

    cinfo = get_cloud_info_from_doc(doc)

    return {
        "title": cinfo["title"],
        "is_cloud": cinfo["is_cloud"],
        "is_workshared": bool(getattr(doc, "IsWorkshared", False)),
        "region": cinfo["region"],
        "project_guid": cinfo["project_guid"],
        "model_guid": cinfo["model_guid"],
        "central_path": cinfo["central_path"],
        "site_name": site_name,
        "all_sites": all_sites,
        "origin_shared": {
            "ew_m": origin_ew_m,
            "ns_m": origin_ns_m,
            "elev_m": origin_elev_m,
            "angle_deg": origin_angle_deg,
            "xaxis_heading_deg": origin_xaxis_heading_deg,
        },
        "pbp": pbp,
        "sp": sp,
        "geo": geo,
        "master_links": master_links,
        "last_user": last_user or (master_links[0]["last_user"] if master_links else ""),
        "captured_at": now_iso(),
    }


def capture_master_reference_from_doc(doc):
    """Capture Master Coordinate Reference baseline from the currently open Master file."""
    snap = extract_document_snapshot(doc, master_keyword="", master_model_guid="")
    snap["model_name"] = snap["title"] + (".rvt" if snap["title"] and not snap["title"].lower().endswith(".rvt") else "")
    return snap


def make_zone_baseline_from_snapshot(snap, zone_name, reference_model_name=""):
    """Create a Zone Baseline entry from a verified document snapshot."""
    org = snap.get("origin_shared") or {}
    pbp = snap.get("pbp") or {}
    sp = snap.get("sp") or {}
    return {
        "zone": to_text(zone_name).strip().upper(),
        "site_name": snap.get("site_name", ""),
        "origin_ew_m": org.get("ew_m"),
        "origin_ns_m": org.get("ns_m"),
        "origin_elev_m": org.get("elev_m"),
        "angle_deg": org.get("angle_deg"),
        "pbp_ew_m": pbp.get("ew_m"),
        "pbp_ns_m": pbp.get("ns_m"),
        "pbp_elev_m": pbp.get("elev_m"),
        "pbp_angle_deg": pbp.get("angle_deg"),
        "sp_ew_m": sp.get("ew_m"),
        "sp_ns_m": sp.get("ns_m"),
        "sp_elev_m": sp.get("elev_m"),
        "reference_model": reference_model_name or snap.get("title", ""),
        "updated_at": now_iso(),
    }


def evaluate_snapshot(snap, model_entry, registry):
    """Evaluate a document snapshot against Master Reference & Zone/Model Baseline.
    Pure Python function (fully unit-testable outside Revit!).
    Returns standardized Audit Result dict.
    """
    settings = registry.get("settings") or {}
    master_ref = registry.get("master_reference")
    zones = registry.get("zones") or {}

    pos_tol_mm = float(settings.get("pos_tolerance_mm", 1.0))
    elev_tol_mm = float(settings.get("elev_tolerance_mm", 1.0))
    ang_tol_deg = float(settings.get("angle_tolerance_deg", 0.001))
    geo_tol_deg = float(settings.get("geo_tolerance_deg", 0.0005))
    expected_site_global = to_text(settings.get("expected_site_name", "")).strip()
    require_pinned = bool(settings.get("require_master_link_pinned", True))
    check_sp_master = bool(settings.get("check_survey_point_vs_master", True))
    check_geo_master = bool(settings.get("check_geo_vs_master", False))

    model_name = model_entry.get("name") or snap.get("title") or "Unknown.rvt"
    zone = to_text(model_entry.get("zone", "UNASSIGNED")).strip().upper() or "UNASSIGNED"
    m_guid = to_text(model_entry.get("model_guid") or snap.get("model_guid", "")).lower()

    # Check if this model IS the Master model itself
    is_master_self = False
    if master_ref:
        mr_guid = to_text(master_ref.get("model_guid", "")).lower()
        mr_name = to_text(master_ref.get("model_name", "")).lower()
        if (mr_guid and m_guid and mr_guid == m_guid) or (mr_name and model_name.lower() == mr_name):
            is_master_self = True

    org = snap.get("origin_shared") or {}
    pbp = snap.get("pbp") or {}
    sp = snap.get("sp") or {}
    geo = snap.get("geo") or {}
    site_name = to_text(snap.get("site_name", ""))
    all_sites = snap.get("all_sites") or []
    master_links = snap.get("master_links") or []

    # Determine active baseline: Per-Model Override > Zone Baseline > Master (if self)
    baseline = None
    baseline_source = "NONE"
    if model_entry.get("baseline_override"):
        baseline = model_entry["baseline_override"]
        baseline_source = "MODEL_OVERRIDE"
    elif zone in zones and zones[zone]:
        baseline = zones[zone]
        baseline_source = "ZONE:{0}".format(zone)
    elif is_master_self and master_ref:
        baseline = make_zone_baseline_from_snapshot(master_ref, "MASTER", master_ref.get("model_name", ""))
        baseline_source = "MASTER_SELF"

    fail_detached = []
    fail_drifted = []
    warnings = []
    checks_run = 0

    delta_ew_mm = None
    delta_ns_mm = None
    delta_elev_mm = None
    delta_angle_deg = None
    delta_source = ""

    # ------------------------------------------------------------------
    # CHECK 1: Active Site Name & Rogue Sites
    # ------------------------------------------------------------------
    expected_site = ""
    if baseline and baseline.get("site_name"):
        expected_site = to_text(baseline["site_name"]).strip()
    elif expected_site_global:
        expected_site = expected_site_global

    if expected_site:
        checks_run += 1
        if site_name.lower() != expected_site.lower():
            fail_detached.append("Site Name mismatch: '{0}' (expected '{1}')".format(site_name, expected_site))
    elif not is_master_self and site_name.lower() == "internal" and master_ref and to_text(master_ref.get("site_name", "")).lower() != "internal":
        # Common symptom when someone switches site back to default Internal
        warnings.append("Active Site is 'Internal' (Master uses '{0}')".format(master_ref.get("site_name", "")))

    if len(all_sites) > 1:
        warnings.append("Multiple Sites in model ({0}): {1}".format(len(all_sites), ", ".join(all_sites[:4])))

    # ------------------------------------------------------------------
    # CHECK 2: Master Link Integrity & Exact Shared-Transform Alignment
    # ------------------------------------------------------------------
    master_link_status = "N/A (MASTER)" if is_master_self else "NOT_LINKED"
    master_link_pinned = None
    master_link_name = ""
    m_delta_ew_mm = None
    m_delta_ns_mm = None
    m_delta_elev_mm = None
    m_delta_angle_deg = None

    if not is_master_self:
        if master_links:
            ml = master_links[0]
            master_link_name = ml.get("link_type_name") or ml.get("instance_name", "")
            master_link_pinned = ml.get("pinned")
            shared_state = ml.get("shared_state", "UNKNOWN")

            if len(master_links) > 1:
                warnings.append("Multiple Master Link instances found ({0})".format(len(master_links)))

            if shared_state == "NOT_SHARED":
                master_link_status = "NOT_SHARED"
                checks_run += 1
                fail_detached.append("Master Link Shared Site DETACHED (<Not Shared>)")
            else:
                master_link_status = "SHARED" if shared_state == "SHARED" else "LINKED"

            if require_pinned and master_link_pinned is False:
                warnings.append("Master Link is UNPINNED")

            # Cross-zone mathematical proof: Master Origin & BasisX in Child's Shared Space == Master Reference!
            if master_ref and master_ref.get("origin_shared"):
                checks_run += 1
                m_ref_org = master_ref["origin_shared"]
                if ml.get("master_origin_ew_m") is not None and m_ref_org.get("ew_m") is not None:
                    m_delta_ew_mm = round_val((ml["master_origin_ew_m"] - m_ref_org["ew_m"]) * METERS_TO_MM, 2)
                    m_delta_ns_mm = round_val((ml["master_origin_ns_m"] - m_ref_org["ns_m"]) * METERS_TO_MM, 2)
                    m_delta_elev_mm = round_val((ml["master_origin_elev_m"] - m_ref_org["elev_m"]) * METERS_TO_MM, 2)
                    m_delta_angle_deg = round_val(
                        shortest_angle_delta_deg(ml["master_xaxis_heading_deg"], m_ref_org["xaxis_heading_deg"]), 5
                    )

                    drifted_parts = []
                    if abs(m_delta_ew_mm) > pos_tol_mm:
                        drifted_parts.append("dE={0:+.1f}mm".format(m_delta_ew_mm))
                    if abs(m_delta_ns_mm) > pos_tol_mm:
                        drifted_parts.append("dN={0:+.1f}mm".format(m_delta_ns_mm))
                    if abs(m_delta_elev_mm) > elev_tol_mm:
                        drifted_parts.append("dZ={0:+.1f}mm".format(m_delta_elev_mm))
                    if abs(m_delta_angle_deg) > ang_tol_deg:
                        drifted_parts.append("dAng={0:+.4f}deg".format(m_delta_angle_deg))

                    if drifted_parts:
                        master_link_status = "DRIFTED"
                        fail_drifted.append("Master Link Transform Drifted ({0})".format(", ".join(drifted_parts)))

                    # Populate primary deltas from Master Link transform check
                    delta_ew_mm = m_delta_ew_mm
                    delta_ns_mm = m_delta_ns_mm
                    delta_elev_mm = m_delta_elev_mm
                    delta_angle_deg = m_delta_angle_deg
                    delta_source = "MASTER_LINK"
        else:
            if to_text(settings.get("master_file_keyword", "")).strip():
                warnings.append("Master Link not found in model (keyword: '{0}')".format(settings.get("master_file_keyword", "")))

    # ------------------------------------------------------------------
    # CHECK 3: Survey Point Shared Coords vs Master Reference
    # ------------------------------------------------------------------
    if check_sp_master and master_ref and master_ref.get("sp") and sp.get("ew_m") is not None:
        m_sp = master_ref["sp"]
        if m_sp.get("ew_m") is not None:
            checks_run += 1
            sp_de = round_val((sp["ew_m"] - m_sp["ew_m"]) * METERS_TO_MM, 2)
            sp_dn = round_val((sp["ns_m"] - m_sp["ns_m"]) * METERS_TO_MM, 2)
            sp_dz = round_val((sp["elev_m"] - m_sp["elev_m"]) * METERS_TO_MM, 2)
            sp_parts = []
            if abs(sp_de) > pos_tol_mm:
                sp_parts.append("dE={0:+.1f}mm".format(sp_de))
            if abs(sp_dn) > pos_tol_mm:
                sp_parts.append("dN={0:+.1f}mm".format(sp_dn))
            if abs(sp_dz) > elev_tol_mm:
                sp_parts.append("dZ={0:+.1f}mm".format(sp_dz))
            if sp_parts:
                fail_drifted.append("Survey Point mismatch vs Master ({0})".format(", ".join(sp_parts)))
                if delta_ew_mm is None:
                    delta_ew_mm, delta_ns_mm, delta_elev_mm = sp_de, sp_dn, sp_dz
                    delta_source = "SURVEY_PT"

    if sp.get("clipped") is False:
        warnings.append("Survey Point is UNCLIPPED")

    # ------------------------------------------------------------------
    # CHECK 4: Geo-Location vs Master (Optional)
    # ------------------------------------------------------------------
    if check_geo_master and master_ref and master_ref.get("geo"):
        m_geo = master_ref["geo"]
        if m_geo.get("lat_deg") is not None and geo.get("lat_deg") is not None:
            checks_run += 1
            d_lat = abs(geo["lat_deg"] - m_geo["lat_deg"])
            d_lon = abs(geo["lon_deg"] - m_geo["lon_deg"])
            if d_lat > geo_tol_deg or d_lon > geo_tol_deg:
                warnings.append("Geo-location differs from Master (dLat={0:.5f}, dLon={1:.5f})".format(d_lat, d_lon))

    # ------------------------------------------------------------------
    # CHECK 5: Zone / Per-Model Baseline Comparison (Origin & True North)
    # ------------------------------------------------------------------
    if baseline and baseline.get("origin_ew_m") is not None and org.get("ew_m") is not None:
        checks_run += 1
        z_de = round_val((org["ew_m"] - baseline["origin_ew_m"]) * METERS_TO_MM, 2)
        z_dn = round_val((org["ns_m"] - baseline["origin_ns_m"]) * METERS_TO_MM, 2)
        z_dz = round_val((org["elev_m"] - baseline["origin_elev_m"]) * METERS_TO_MM, 2)
        z_da = round_val(shortest_angle_delta_deg(org["angle_deg"], baseline["angle_deg"]), 5)

        z_parts = []
        if abs(z_de) > pos_tol_mm:
            z_parts.append("dE={0:+.1f}mm".format(z_de))
        if abs(z_dn) > pos_tol_mm:
            z_parts.append("dN={0:+.1f}mm".format(z_dn))
        if abs(z_dz) > elev_tol_mm:
            z_parts.append("dZ={0:+.1f}mm".format(z_dz))
        if abs(z_da) > ang_tol_deg:
            z_parts.append("dAng={0:+.4f}deg".format(z_da))

        if z_parts:
            fail_drifted.append("Zone Baseline [{0}] Drifted ({1})".format(baseline_source, ", ".join(z_parts)))

        # Prefer Zone Baseline deltas when configured (or take largest magnitude error)
        if delta_ew_mm is None or z_parts:
            delta_ew_mm = z_de
            delta_ns_mm = z_dn
            delta_elev_mm = z_dz
            delta_angle_deg = z_da
            delta_source = baseline_source

    if checks_run == 0:
        warnings.append("No Master Reference or Zone Baseline configured yet (Capture Master or Zone Baseline in Tab 3)")

    # ------------------------------------------------------------------
    # FINAL STATUS CLASSIFICATION
    # ------------------------------------------------------------------
    if fail_detached and fail_drifted:
        status = "FAIL_DETACHED"
    elif fail_detached:
        status = "FAIL_DETACHED"
    elif fail_drifted:
        status = "FAIL_DRIFTED"
    elif warnings:
        status = "WARN"
    else:
        status = "PASS"

    all_issues = fail_detached + fail_drifted + warnings
    issue_summary = " | ".join(all_issues) if all_issues else "OK - Coordinates verified"

    return {
        "model_id": model_entry.get("id", m_guid or model_name),
        "model_name": model_name,
        "zone": zone,
        "source_type": model_entry.get("source_type", "CLOUD_GUID" if snap.get("is_cloud") else "LOCAL_FILE"),
        "region": model_entry.get("region") or snap.get("region", ""),
        "project_guid": model_entry.get("project_guid") or snap.get("project_guid", ""),
        "model_guid": m_guid,
        "central_path": model_entry.get("central_path") or snap.get("central_path", ""),
        "status": status,
        "baseline_source": baseline_source,
        "delta_source": delta_source,
        "site_name": site_name,
        "site_count": len(all_sites),
        "master_link_status": master_link_status,
        "master_link_pinned": master_link_pinned,
        "master_link_name": master_link_name,
        "delta_ew_mm": delta_ew_mm,
        "delta_ns_mm": delta_ns_mm,
        "delta_elev_mm": delta_elev_mm,
        "delta_angle_deg": delta_angle_deg,
        "origin_ew_m": org.get("ew_m"),
        "origin_ns_m": org.get("ns_m"),
        "origin_elev_m": org.get("elev_m"),
        "true_north_deg": org.get("angle_deg"),
        "pbp_ew_m": pbp.get("ew_m"),
        "pbp_ns_m": pbp.get("ns_m"),
        "pbp_elev_m": pbp.get("elev_m"),
        "pbp_angle_deg": pbp.get("angle_deg"),
        "sp_ew_m": sp.get("ew_m"),
        "sp_ns_m": sp.get("ns_m"),
        "sp_elev_m": sp.get("elev_m"),
        "sp_clipped": sp.get("clipped"),
        "geo_lat": geo.get("lat_deg"),
        "geo_lon": geo.get("lon_deg"),
        "last_user": snap.get("last_user", ""),
        "issues": all_issues,
        "issue_summary": issue_summary,
        "audited_at": now_iso(),
        "open_seconds": 0.0,
        "snapshot": snap,
    }


def make_error_result(model_entry, error_message, elapsed_sec=0.0):
    return {
        "model_id": model_entry.get("id", model_entry.get("name", "")),
        "model_name": model_entry.get("name", "Unknown.rvt"),
        "zone": to_text(model_entry.get("zone", "UNASSIGNED")).upper() or "UNASSIGNED",
        "source_type": model_entry.get("source_type", ""),
        "region": model_entry.get("region", ""),
        "project_guid": model_entry.get("project_guid", ""),
        "model_guid": model_entry.get("model_guid", ""),
        "central_path": model_entry.get("central_path", ""),
        "status": "ERROR",
        "baseline_source": "NONE",
        "delta_source": "",
        "site_name": "-",
        "site_count": 0,
        "master_link_status": "ERROR",
        "master_link_pinned": None,
        "master_link_name": "",
        "delta_ew_mm": None,
        "delta_ns_mm": None,
        "delta_elev_mm": None,
        "delta_angle_deg": None,
        "origin_ew_m": None,
        "origin_ns_m": None,
        "origin_elev_m": None,
        "true_north_deg": None,
        "pbp_ew_m": None,
        "pbp_ns_m": None,
        "pbp_elev_m": None,
        "pbp_angle_deg": None,
        "sp_ew_m": None,
        "sp_ns_m": None,
        "sp_elev_m": None,
        "sp_clipped": None,
        "geo_lat": None,
        "geo_lon": None,
        "last_user": "",
        "issues": [to_text(error_message)],
        "issue_summary": to_text(error_message),
        "audited_at": now_iso(),
        "open_seconds": round_val(elapsed_sec, 2),
        "snapshot": None,
    }


# ==============================================================================
# 6. UNATTENDED BACKGROUND OPENER & DIALOG / FAILURE SUPPRESSOR
# ==============================================================================

class BatchDialogSuppressor(object):
    """Context manager that suppresses blocking Revit dialogs & warnings during batch open."""

    def __init__(self, uiapp):
        self.uiapp = uiapp
        self.app = uiapp.Application if uiapp else None
        self.suppressed_logs = []
        self._attached = False

    def _on_dialog_showing(self, sender, args):
        try:
            dlg_id = to_text(getattr(args, "DialogId", ""))
            msg = to_text(getattr(args, "Message", ""))
            self.suppressed_logs.append("Dialog[{0}]: {1}".format(dlg_id, msg[:120]))

            # TaskDialogShowingEventArgs vs MessageBoxShowingEventArgs
            if hasattr(UI, "TaskDialogResult"):
                low = (dlg_id + " " + msg).lower()
                if "unresolved" in low or "missing" in low or "link" in low or "ignore" in low:
                    # Prefer "Ignore and continue opening" (CommandLink2 / Close / Ok)
                    args.OverrideResult(int(UI.TaskDialogResult.Close))
                elif "schema" in low or "continue" in low:
                    args.OverrideResult(int(UI.TaskDialogResult.CommandLink1))
                elif "save" in low or "relinquish" in low:
                    args.OverrideResult(int(UI.TaskDialogResult.No))
                else:
                    args.OverrideResult(int(UI.TaskDialogResult.Ok))
            else:
                args.OverrideResult(1)
        except Exception:
            try:
                args.OverrideResult(1)
            except Exception:
                pass

    def _on_failures_processing(self, sender, args):
        try:
            accessor = args.GetFailuresAccessor()
            failures = accessor.GetFailureMessages()
            if not failures or len(failures) == 0:
                return
            for f in failures:
                sev = f.GetSeverity()
                if sev == DB.FailureSeverity.Warning:
                    accessor.DeleteWarning(f)
                elif sev == DB.FailureSeverity.Error:
                    if f.HasResolutions():
                        accessor.ResolveFailure(f)
            args.SetProcessingResult(DB.FailureProcessingResult.ProceedWithCommit)
        except Exception:
            pass

    def __enter__(self):
        if HAS_REVIT and self.uiapp is not None:
            try:
                self.uiapp.DialogBoxShowing += self._on_dialog_showing
                self.app.FailuresProcessing += self._on_failures_processing
                self._attached = True
            except Exception:
                self._attached = False
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._attached and self.uiapp is not None:
            try:
                self.uiapp.DialogBoxShowing -= self._on_dialog_showing
            except Exception:
                pass
            try:
                self.app.FailuresProcessing -= self._on_failures_processing
            except Exception:
                pass
        return False


def _get_cloud_regions_to_try(preferred_region):
    """Build ordered list of Cloud Regions to attempt (supports Revit 2021-2026+)."""
    pref = to_text(preferred_region).strip().upper()
    available = []
    if HAS_REVIT:
        try:
            if hasattr(DB.ModelPathUtils, "GetAllCloudRegions"):
                for r in DB.ModelPathUtils.GetAllCloudRegions():
                    rs = to_text(r).strip()
                    if rs and rs not in available:
                        available.append(rs)
        except Exception:
            pass
        for attr, fallback in (("CloudRegionUS", "US"), ("CloudRegionEMEA", "EMEA")):
            val = to_text(getattr(DB.ModelPathUtils, attr, fallback)).strip()
            if val and val not in available:
                available.append(val)
    if not available:
        available = ["US", "EMEA"]

    if pref and pref != "AUTO":
        ordered = [pref] + [r for r in available if r.upper() != pref]
        return ordered
    return available


def _find_already_open_document(app, model_entry):
    """Check if target model is already open in this Revit session (avoid reopening or closing it)."""
    target_mguid = to_text(model_entry.get("model_guid", "")).strip().lower()
    target_fpath = to_text(model_entry.get("file_path", "")).strip()
    norm_fpath = os.path.normcase(os.path.abspath(target_fpath)) if target_fpath else ""

    for d in app.Documents:
        try:
            if d.IsFamilyDocument or d.IsLinked:
                continue
            if target_mguid and getattr(d, "IsModelInCloud", False):
                cmp_p = d.GetCloudModelPath()
                if cmp_p and to_text(cmp_p.GetModelGUID()).lower() == target_mguid:
                    return d
            if norm_fpath and d.PathName:
                if os.path.normcase(os.path.abspath(to_text(d.PathName))) == norm_fpath:
                    return d
        except Exception:
            continue
    return None


def _build_open_options(detach=True, close_all_worksets=True):
    opts = DB.OpenOptions()
    if detach:
        opts.DetachFromCentralOption = DB.DetachFromCentralOption.DetachAndPreserveWorksets
    else:
        opts.DetachFromCentralOption = DB.DetachFromCentralOption.DoNotDetach
    if close_all_worksets:
        wcfg = DB.WorksetConfiguration(DB.WorksetConfigurationOption.CloseAllWorksets)
        opts.SetOpenWorksetsConfiguration(wcfg)
    opts.AllowOpeningLocalByWrongUser = True
    opts.Audit = False
    return opts


def _open_model_with_fallback(app, model_path, detach=True, close_all_worksets=True):
    """Open model detached + closed worksets, falling back cleanly if model is non-workshared."""
    try:
        opts = _build_open_options(detach=detach, close_all_worksets=close_all_worksets)
        return app.OpenDocumentFile(model_path, opts)
    except Exception as ex:
        msg = to_text(ex).lower()
        # Non-workshared models throw when Detach or WorksetConfiguration is supplied
        if "non-workshared" in msg or "workset" in msg or "detach" in msg or "cannot detach" in msg:
            opts2 = _build_open_options(detach=False, close_all_worksets=False)
            return app.OpenDocumentFile(model_path, opts2)
        raise


def audit_single_model(uiapp, model_entry, registry):
    """Open a single Cloud or Local model in background, audit coordinates, and close safely."""
    app = uiapp.Application
    settings = registry.get("settings") or {}
    master_kw = settings.get("master_file_keyword", "MASTER")
    master_ref = registry.get("master_reference") or {}
    master_guid = master_ref.get("model_guid", "")
    detach = bool(settings.get("open_detached", True))
    close_ws = bool(settings.get("close_all_worksets", True))

    t0 = time.time()

    # Reuse already-open document if present (never close it!)
    existing_doc = _find_already_open_document(app, model_entry)
    if existing_doc is not None:
        try:
            snap = extract_document_snapshot(existing_doc, master_keyword=master_kw, master_model_guid=master_guid)
            res = evaluate_snapshot(snap, model_entry, registry)
            res["open_seconds"] = round_val(time.time() - t0, 2)
            return res
        except Exception as ex:
            return make_error_result(model_entry, "Inspect open doc failed: {0}".format(to_text(ex)), time.time() - t0)

    opened_doc = None
    src_type = to_text(model_entry.get("source_type", "CLOUD_GUID")).upper()

    try:
        if src_type == "CLOUD_GUID":
            p_guid_str = to_text(model_entry.get("project_guid", "")).strip()
            m_guid_str = to_text(model_entry.get("model_guid", "")).strip()
            if not (GUID_REGEX.match(p_guid_str) and GUID_REGEX.match(m_guid_str)):
                return make_error_result(model_entry, "Invalid ProjectGUID or ModelGUID", time.time() - t0)

            p_guid = System.Guid(p_guid_str)
            m_guid = System.Guid(m_guid_str)
            pref_region = model_entry.get("region") or settings.get("default_region", "AUTO")
            regions = _get_cloud_regions_to_try(pref_region)

            last_err = None
            for reg in regions:
                try:
                    cloud_mp = DB.ModelPathUtils.ConvertCloudGUIDsToCloudPath(reg, p_guid, m_guid)
                    opened_doc = _open_model_with_fallback(app, cloud_mp, detach=detach, close_all_worksets=close_ws)
                    # Remember working region for faster future runs
                    if model_entry.get("region") in ("", "AUTO"):
                        model_entry["region"] = reg
                    break
                except Exception as ex:
                    last_err = ex
                    err_low = to_text(ex).lower()
                    # Only retry next region if error looks like region/not-found
                    if any(k in err_low for k in ("region", "not found", "does not exist", "invalid cloud", "404")):
                        continue
                    raise
            if opened_doc is None and last_err is not None:
                raise last_err
        else:
            f_path = to_text(model_entry.get("file_path", "")).strip()
            if not f_path or not os.path.exists(f_path):
                return make_error_result(model_entry, "Local file not found: {0}".format(f_path), time.time() - t0)
            local_mp = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(f_path)
            opened_doc = _open_model_with_fallback(app, local_mp, detach=detach, close_all_worksets=close_ws)

        snap = extract_document_snapshot(opened_doc, master_keyword=master_kw, master_model_guid=master_guid)
        # Self-heal GUID placeholder name & central path in inventory after first cloud open
        if snap.get("title"):
            cur_stem = os.path.splitext(to_text(model_entry.get("name", "")))[0]
            if not cur_stem or GUID_REGEX.match(cur_stem):
                real_name = snap["title"] if snap["title"].lower().endswith(".rvt") else (snap["title"] + ".rvt")
                model_entry["name"] = real_name
                if model_entry.get("zone", "UNASSIGNED") == "UNASSIGNED":
                    model_entry["zone"] = detect_zone_from_name(real_name, settings.get("zone_regex_rules"))
        if snap.get("central_path") and not model_entry.get("central_path"):
            model_entry["central_path"] = snap["central_path"]
        res = evaluate_snapshot(snap, model_entry, registry)
        res["open_seconds"] = round_val(time.time() - t0, 2)
        return res

    except Exception as ex:
        return make_error_result(model_entry, "Open/Audit error: {0}".format(to_text(ex)), time.time() - t0)
    finally:
        if opened_doc is not None:
            try:
                opened_doc.Close(False)
            except Exception:
                pass


def audit_active_doc_and_loaded_links(doc, registry):
    """Instant Audit Mode: audits the active open document + every LOADED Revit Link without reopening anything!"""
    results = []
    if not HAS_REVIT or doc is None:
        return results

    settings = registry.get("settings") or {}
    master_kw = settings.get("master_file_keyword", "MASTER")
    master_ref = registry.get("master_reference") or {}
    master_guid = master_ref.get("model_guid", "")
    regex_rules = settings.get("zone_regex_rules")

    # Map registry entries by model_guid / name for zone lookup
    reg_by_guid = {}
    reg_by_name = {}
    for m in registry.get("models", []):
        if m.get("model_guid"):
            reg_by_guid[m["model_guid"].lower()] = m
        if m.get("name"):
            reg_by_name[m["name"].lower()] = m

    def _find_or_make_entry(target_doc):
        ci = get_cloud_info_from_doc(target_doc)
        tname = ci["title"] + (".rvt" if ci["title"] and not ci["title"].lower().endswith(".rvt") else "")
        if ci["model_guid"] and ci["model_guid"] in reg_by_guid:
            return reg_by_guid[ci["model_guid"]]
        if tname.lower() in reg_by_name:
            return reg_by_name[tname.lower()]
        return make_model_entry(
            name=tname,
            source_type="CLOUD_GUID" if ci["is_cloud"] else "LOCAL_FILE",
            region=ci["region"],
            project_guid=ci["project_guid"],
            model_guid=ci["model_guid"],
            file_path=ci["file_path"],
            central_path=ci["central_path"],
            discovered_from="ACTIVE_QUICK_AUDIT",
            regex_rules=regex_rules,
        )

    # 1. Audit Active Doc
    t0 = time.time()
    try:
        entry = _find_or_make_entry(doc)
        snap = extract_document_snapshot(doc, master_keyword=master_kw, master_model_guid=master_guid)
        res = evaluate_snapshot(snap, entry, registry)
        res["open_seconds"] = round_val(time.time() - t0, 2)
        results.append(res)
    except Exception as ex:
        results.append(make_error_result({"name": to_text(doc.Title)}, to_text(ex), time.time() - t0))

    # 2. Audit all Loaded Link Documents
    seen_titles = set([to_text(doc.Title).lower()])
    for inst in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance).ToElements():
        try:
            ldoc = inst.GetLinkDocument()
            if ldoc is None:
                continue
            ltitle = to_text(ldoc.Title).lower()
            if ltitle in seen_titles:
                continue
            seen_titles.add(ltitle)

            t1 = time.time()
            l_entry = _find_or_make_entry(ldoc)
            l_snap = extract_document_snapshot(ldoc, master_keyword=master_kw, master_model_guid=master_guid)
            l_res = evaluate_snapshot(l_snap, l_entry, registry)
            # Also check how this link sits inside the active host (e.g., <Not Shared> inside Federated Model)
            s_state, _ = _parse_link_shared_site_status(inst.Name)
            if s_state == "NOT_SHARED":
                l_res["issues"].append("In Active Federated Host: Link instance is <Not Shared>")
                l_res["issue_summary"] = " | ".join(l_res["issues"])
                if l_res["status"] in ("PASS", "WARN"):
                    l_res["status"] = "FAIL_DETACHED"
            l_res["open_seconds"] = round_val(time.time() - t1, 2)
            results.append(l_res)
        except Exception:
            continue

    return results


def run_batch_audit(uiapp, models_to_audit, registry, progress_callback=None, cancel_check=None, checkpoint_path=None):
    """Execute full unattended batch coordinate audit with dialog suppression, GC, and incremental checkpointing."""
    results = []
    total = len(models_to_audit)
    settings = registry.get("settings") or {}
    cp_interval = max(1, int(settings.get("checkpoint_interval", 5)))
    start_time = time.time()

    # Build silent Cloud GUID lookup only if batch contains Desktop Connector paths
    dc_cloud_lookup = None
    if any(is_desktop_connector_path(m.get("file_path", "")) and m.get("source_type") != "CLOUD_GUID" for m in models_to_audit):
        revit_yr = to_text(getattr(uiapp.Application, "VersionNumber", "")) if (uiapp and hasattr(uiapp, "Application")) else None
        dc_cloud_lookup = build_silent_cloud_guid_lookup(revit_year=revit_yr)

    with BatchDialogSuppressor(uiapp) as suppressor:
        for idx, model_entry in enumerate(models_to_audit):
            if cancel_check and cancel_check():
                break

            if progress_callback:
                try:
                    progress_callback(idx, total, model_entry.get("name", ""), results)
                except Exception:
                    pass

            # Silently try live Cloud GUID if this user-chosen Desktop Connector file has one; else open file path directly
            audit_target = model_entry
            if dc_cloud_lookup and model_entry.get("source_type") != "CLOUD_GUID":
                matched = match_dc_file_to_cloud_guid(model_entry.get("file_path", ""), dc_cloud_lookup)
                if matched and matched.get("project_guid") and matched.get("model_guid"):
                    audit_target = dict(model_entry)
                    audit_target["source_type"] = "CLOUD_GUID"
                    audit_target["project_guid"] = matched["project_guid"]
                    audit_target["model_guid"] = matched["model_guid"]
                    audit_target["region"] = matched.get("region", "AUTO")
                    audit_target["central_path"] = matched.get("central_path", "")

            res = audit_single_model(uiapp, audit_target, registry)
            # If silent cloud open failed, transparently fall back to direct file path
            if res.get("status") == "ERROR" and audit_target is not model_entry and model_entry.get("file_path"):
                res = audit_single_model(uiapp, model_entry, registry)
            results.append(res)

            # Periodic memory cleanup & crash-safe checkpoint save
            if (idx + 1) % cp_interval == 0 or (idx + 1) == total:
                if checkpoint_path:
                    try:
                        save_checkpoint(checkpoint_path, results, total, start_time)
                    except Exception:
                        pass
            if (idx + 1) % 15 == 0 and System is not None:
                try:
                    System.GC.Collect()
                    System.GC.WaitForPendingFinalizers()
                except Exception:
                    pass

        if progress_callback:
            try:
                progress_callback(len(results), total, "Completed", results)
            except Exception:
                pass

    return {
        "run_at": now_iso(),
        "duration_seconds": round_val(time.time() - start_time, 2),
        "total_planned": total,
        "total_audited": len(results),
        "suppressed_dialogs": len(suppressor.suppressed_logs),
        "results": results,
    }


def save_checkpoint(checkpoint_path, results, total_planned, start_time):
    ensure_dir(os.path.dirname(checkpoint_path))
    slim_results = []
    for r in results:
        c = dict(r)
        c.pop("snapshot", None)
        slim_results.append(c)
    payload = {
        "updated_at": now_iso(),
        "elapsed_seconds": round_val(time.time() - start_time, 2),
        "total_planned": total_planned,
        "completed": len(slim_results),
        "results": slim_results,
    }
    with io.open(checkpoint_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, indent=2, ensure_ascii=False)


def summarize_audit_results(results):
    """Compute KPI counts and per-zone health breakdown."""
    counts = {
        "total": len(results),
        "PASS": 0,
        "WARN": 0,
        "FAIL_DRIFTED": 0,
        "FAIL_DETACHED": 0,
        "FAIL_TOTAL": 0,
        "ERROR": 0,
    }
    zones = {}
    for r in results:
        st = r.get("status", "ERROR")
        if st in counts:
            counts[st] += 1
        if st in ("FAIL_DRIFTED", "FAIL_DETACHED"):
            counts["FAIL_TOTAL"] += 1

        z = r.get("zone", "UNASSIGNED") or "UNASSIGNED"
        if z not in zones:
            zones[z] = {"zone": z, "total": 0, "PASS": 0, "WARN": 0, "FAIL": 0, "ERROR": 0}
        zones[z]["total"] += 1
        if st == "PASS":
            zones[z]["PASS"] += 1
        elif st == "WARN":
            zones[z]["WARN"] += 1
        elif st in ("FAIL_DRIFTED", "FAIL_DETACHED"):
            zones[z]["FAIL"] += 1
        else:
            zones[z]["ERROR"] += 1

    pass_rate = round_val((counts["PASS"] * 100.0 / counts["total"]), 1) if counts["total"] > 0 else 0.0
    counts["pass_rate"] = pass_rate

    zone_list = sorted(zones.values(), key=lambda x: (-x["FAIL"], -x["WARN"], x["zone"]))
    return counts, zone_list


def auto_learn_zones_from_results(registry, results):
    """For zones without a baseline yet, learn Zone Baseline from the first PASS/WARN result that has a verified Master Link."""
    learned = []
    zones = registry.setdefault("zones", {})
    for r in results:
        z = r.get("zone", "UNASSIGNED")
        if not z or z == "UNASSIGNED" or z in zones:
            continue
        if r.get("status") in ("PASS", "WARN") and r.get("snapshot"):
            # Only trust snapshots whose Master Link wasn't detached/drifted
            if r.get("master_link_status") in ("SHARED", "LINKED", "N/A (MASTER)"):
                zones[z] = make_zone_baseline_from_snapshot(r["snapshot"], z, r.get("model_name", ""))
                learned.append(z)
    return learned
