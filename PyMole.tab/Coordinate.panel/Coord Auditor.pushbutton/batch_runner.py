# -*- coding: utf-8 -*-
"""
PyMole Coord Auditor - Unattended Nightly Batch CLI Runner
==========================================================
Executed automatically via Windows Task Scheduler / pyRevit CLI:
    pyrevit run "batch_runner.py" --revit=2026 --purge --import="<pushbutton_dir>"

Environment variables (optional):
    PYMOLE_COORD_REGISTRY    Path to shared coord_registry.json
    PYMOLE_AUDITOR_DIR       Path to Coord Auditor.pushbutton directory
    PYMOLE_RESUME_CHECKPOINT Set to "1" to resume from last_run_checkpoint.json

Behavior:
  - Loads coord_registry.json
  - Opens every enabled Cloud/Local model in background (Detach + Close All Worksets)
  - Suppresses all blocking TaskDialogs and Revit Warnings automatically
  - Saves crash-safe checkpoint every N models
  - Generates Interactive HTML Dashboard + latest_dashboard.html + CSV + audit_history.json
  - Fires optional Microsoft Teams / Slack / Discord webhook with new-failure alerts

Author: PyMole Tools (P13)
"""
from __future__ import division, print_function, unicode_literals

import os
import sys
import io
import json
import time
import traceback

# Resolve shared engine directory even when pyrevit run copies script to a temp folder
_CANDIDATE_DIRS = []
try:
    _CANDIDATE_DIRS.append(os.path.dirname(os.path.abspath(__file__)))
except Exception:
    pass
if os.environ.get("PYMOLE_AUDITOR_DIR"):
    _CANDIDATE_DIRS.append(os.environ.get("PYMOLE_AUDITOR_DIR"))
_CANDIDATE_DIRS.append(
    os.path.join(
        os.environ.get("APPDATA", ""),
        "pyRevit", "Extensions", "PyMole.extension",
        "PyMole.tab", "Coordinate.panel", "Coord Auditor.pushbutton"
    )
)

for _d in _CANDIDATE_DIRS:
    if _d and os.path.isdir(_d) and _d not in sys.path:
        sys.path.insert(0, _d)

import coord_audit_engine as engine
import report_generator as reporter


def _log(msg):
    line = "[{0}] {1}".format(engine.now_iso(), engine.to_text(msg))
    try:
        print(line)
        sys.stdout.flush()
    except Exception:
        pass


def _load_resume_results(checkpoint_path):
    if not os.path.exists(checkpoint_path):
        return []
    try:
        with io.open(checkpoint_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data.get("results") or []
    except Exception:
        return []


def run_nightly():
    _log("=== PyMole Nightly Coordinate Auditor Started ===")
    uiapp = None
    try:
        uiapp = __revit__  # noqa: F821
    except NameError:
        _log("ERROR: __revit__ context not found. Run this script via 'pyrevit run'.")
        return 1

    reg_override = os.environ.get("PYMOLE_COORD_REGISTRY", "").strip() or None
    registry, reg_path = engine.load_registry(reg_override)
    _log("Loaded registry: {0}".format(reg_path))

    targets = [m for m in registry.get("models", []) if m.get("enabled", True)]
    if not targets:
        _log("WARNING: No enabled models found in registry. Exiting.")
        return 0

    settings = registry.get("settings") or {}
    out_dir = engine.ensure_dir(settings.get("output_dir") or os.path.join(engine.get_default_data_dir(), "Reports"))
    cp_path = os.path.join(out_dir, "last_run_checkpoint.json")

    prior_results = []
    if os.environ.get("PYMOLE_RESUME_CHECKPOINT", "").strip() == "1":
        prior_results = _load_resume_results(cp_path)
        done_ids = set(engine.to_text(r.get("model_id", "")).lower() for r in prior_results)
        if done_ids:
            targets = [m for m in targets if engine.to_text(m.get("id", "")).lower() not in done_ids]
            _log("Resume mode: {0} already audited in checkpoint, {1} remaining.".format(len(prior_results), len(targets)))

    _log("Starting batch audit of {0} model(s)...".format(len(targets)))

    def _progress(idx, total, model_name, partial):
        if idx < total:
            _log("  ({0}/{1}) Auditing: {2}".format(idx + 1, total, model_name))

    t0 = time.time()
    run_payload = engine.run_batch_audit(
        uiapp,
        targets,
        registry,
        progress_callback=_progress,
        cancel_check=None,
        checkpoint_path=cp_path,
    )

    if prior_results:
        run_payload["results"] = prior_results + run_payload["results"]
        run_payload["total_audited"] = len(run_payload["results"])
        run_payload["total_planned"] = len(prior_results) + len(targets)

    # Persist any auto-detected Cloud Regions back to registry
    try:
        engine.save_registry(registry, reg_path)
    except Exception as ex:
        _log("Warning: failed to save registry updates: {0}".format(engine.to_text(ex)))

    # Publish HTML Dashboard, CSV, History & Webhook
    pub = reporter.publish_audit_reports(
        run_payload,
        registry,
        save_history=True,
        trigger_webhook=bool(settings.get("webhook_url")),
    )
    c = pub["counts"]
    _log("=== Audit Completed in {0:.1f}s ===".format(time.time() - t0))
    _log("KPI: Total={0} | PASS={1} ({2:.1f}%) | DETACHED={3} | DRIFTED={4} | WARN={5} | ERROR={6}".format(
        c["total"], c["PASS"], c["pass_rate"], c["FAIL_DETACHED"], c["FAIL_DRIFTED"], c["WARN"], c["ERROR"]
    ))
    _log("HTML Dashboard : {0}".format(pub["latest_html_path"]))
    _log("CSV Report     : {0}".format(pub["latest_csv_path"]))
    if pub.get("webhook"):
        _log("Webhook Result : {0}".format(pub["webhook"]))

    # Remove checkpoint after clean completion
    try:
        if os.path.exists(cp_path):
            os.remove(cp_path)
    except Exception:
        pass

    return 0


if __name__ == "__main__":
    try:
        run_nightly()
    except Exception as exc:
        _log("FATAL ERROR: {0}".format(engine.to_text(exc)))
        _log(traceback.format_exc())
