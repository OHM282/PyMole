# -*- coding: utf-8 -*-
"""
PyMole Coord Auditor - Direct Folder-First Coordinate Auditor
=============================================================
Ribbon Location: PyMole Tab -> Coordinate Panel -> Coord Auditor
Supports Zero-Doc startup.

Workflow (Clean & Predictable — Zero Random Cache Dumping!):
  1. Pick YOUR OWN folder (modern non-hanging Windows Explorer dialog OR paste path + Enter)
     * Default: current folder only (instant <0.1s, zero Desktop Connector freeze!)
     * Optional checkbox: include subfolders (with live progress + Stop button)
  2. (Once) Open Master file -> click "📍 ใช้ไฟล์ที่เปิดอยู่"
  3. Click "▶ ตรวจไฟล์ที่ติ๊ก" (or "⚡ ตรวจไฟล์ที่เปิดอยู่") -> Green/Red live + HTML Dashboard + Excel CSV

Author: PyMole Tools (P13)
"""
from __future__ import division, print_function, unicode_literals

__title__ = "Coord\nAuditor"
__doc__ = "เลือกโฟลเดอร์ไฟล์ .rvt เองแล้วตรวจพิกัด Shared Coordinates ยกชุด พร้อม HTML Dashboard และตั้งรันตอนกลางคืน"
__author__ = "PyMole Tools (P13)"
__context__ = "zero-doc"

import os
import sys
import io
import time
import subprocess
import traceback

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import clr
import System

clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from System.Windows import Visibility
from System.Windows.Input import Key
from System.Windows.Media import Brushes, BrushConverter
from System.Windows.Threading import Dispatcher, DispatcherPriority
import Microsoft.Win32 as Win32

from pyrevit import forms

import coord_audit_engine as engine
import report_generator as reporter


# ==============================================================================
# BRUSHES & MODERN NON-HANGING DIALOG HELPERS
# ==============================================================================

_BC = BrushConverter()


def make_brush(hex_str):
    try:
        b = _BC.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent


B_PENDING_BG = make_brush("#F1F5F9")
B_PENDING_FG = make_brush("#475569")
B_RUNNING_BG = make_brush("#DBEAFE")
B_RUNNING_FG = make_brush("#1D4ED8")
B_PASS_BG = make_brush("#DCFCE7")
B_PASS_FG = make_brush("#166534")
B_WARN_BG = make_brush("#FEF3C7")
B_WARN_FG = make_brush("#92400E")
B_DRIFT_BG = make_brush("#FEE2E2")
B_DRIFT_FG = make_brush("#B91C1C")
B_DET_BG = make_brush("#991B1B")
B_DET_FG = make_brush("#FFFFFF")
B_ERR_BG = make_brush("#EDE9FE")
B_ERR_FG = make_brush("#6D28D9")

B_MASTER_OK_BG = make_brush("#F0FDF4")
B_MASTER_OK_BD = make_brush("#BBF7D0")
B_MASTER_WARN_BG = make_brush("#FFFBEB")
B_MASTER_WARN_BD = make_brush("#FDE68A")

B_NAVY = make_brush("#1B365D")
B_SLATE_BG = make_brush("#F8FAFC")
B_SLATE_FG = make_brush("#334155")


def pump_wpf_events():
    try:
        Dispatcher.CurrentDispatcher.Invoke(
            DispatcherPriority.Background,
            System.Action(lambda: None)
        )
    except Exception:
        pass


def fmt_num(val, dec=1, signed=False):
    if val is None:
        return "-"
    try:
        pat = "{0:+." + engine.to_text(dec) + "f}" if signed else "{0:." + engine.to_text(dec) + "f}"
        return pat.format(float(val))
    except Exception:
        return "-"


def pick_folder_modern(owner_window, initial_dir="", title="เลือกโฟลเดอร์ไฟล์ .rvt"):
    """Use modern native Windows 11 WPF OpenFolderDialog (.NET 8 / Revit 2025-2026)
    which NEVER hangs on Autodesk Desktop Connector (DC\\ACCDocs) like legacy WinForms FolderBrowserDialog!
    """
    init = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
    if not init:
        dc_root = os.path.join(os.path.expanduser("~"), "DC", "ACCDocs")
        if os.path.isdir(dc_root):
            init = dc_root

    # 1. Preferred: Native .NET 8 WPF Microsoft.Win32.OpenFolderDialog
    if hasattr(Win32, "OpenFolderDialog"):
        try:
            dlg = Win32.OpenFolderDialog()
            dlg.Title = title
            dlg.Multiselect = False
            if init:
                dlg.InitialDirectory = init
            res = dlg.ShowDialog(owner_window)
            if res:
                return engine.to_text(dlg.FolderName)
            return None
        except Exception:
            pass

    # 2. Safe modern Explorer fallback (OpenFileDialog folder-select mode — never uses legacy SHBrowseForFolder)
    try:
        dlg = Win32.OpenFileDialog()
        dlg.Title = title + " (เข้าไปในโฟลเดอร์ที่ต้องการแล้วกด Open)"
        dlg.ValidateNames = False
        dlg.CheckFileExists = False
        dlg.CheckPathExists = True
        dlg.FileName = "เลือกโฟลเดอร์นี้"
        if init:
            dlg.InitialDirectory = init
        res = dlg.ShowDialog(owner_window)
        if res and dlg.FileName:
            return os.path.dirname(engine.to_text(dlg.FileName))
        return None
    except Exception:
        return None


def pick_save_file(owner_window, filter_str, default_name, initial_dir=""):
    dlg = Win32.SaveFileDialog()
    dlg.Filter = filter_str
    dlg.FileName = default_name
    if initial_dir and os.path.isdir(initial_dir):
        dlg.InitialDirectory = initial_dir
    if dlg.ShowDialog(owner_window):
        return engine.to_text(dlg.FileName)
    return None


def pick_open_files(owner_window, filter_str, multiselect=True):
    dlg = Win32.OpenFileDialog()
    dlg.Filter = filter_str
    dlg.Multiselect = multiselect
    if dlg.ShowDialog(owner_window):
        return [engine.to_text(f) for f in dlg.FileNames]
    return []


def find_pyrevit_cli():
    candidates = [
        os.path.join(os.environ.get("APPDATA", ""), "pyRevit-Master", "bin", "pyrevit.exe"),
        r"C:\Program Files\pyRevit-Master\bin\pyrevit.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "pyRevit-Master", "bin", "pyrevit.exe"),
        r"C:\ProgramData\pyRevit-Master\bin\pyrevit.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    for pdir in os.environ.get("PATH", "").split(os.pathsep):
        exe = os.path.join(pdir.strip(), "pyrevit.exe")
        if os.path.isfile(exe):
            return exe
    return "pyrevit.exe"


# ==============================================================================
# UNIFIED LIVE ROW VIEW-MODEL
# ==============================================================================

class UnifiedModelRow(object):
    def __init__(self, entry_dict, result_dict=None, is_running=False):
        self.entry = entry_dict
        self.result = result_dict
        self.ModelId = engine.to_text(entry_dict.get("id", "")).lower()
        self.Name = engine.to_text((result_dict or {}).get("model_name") or entry_dict.get("name", ""))

        # Folder / Origin display
        sub = engine.to_text(entry_dict.get("sub_folder", "")).strip()
        disc = engine.to_text(entry_dict.get("discovered_from", "")).upper()
        if sub:
            self.FolderLabel = sub
        elif disc in ("LINK_SCAN", "QUICK_AUDIT"):
            self.FolderLabel = "🔗 Revit Link"
        elif disc == "ACTIVE_DOC":
            self.FolderLabel = "📄 ไฟล์ที่เปิดอยู่"
        elif disc in ("CSV_IMPORT", "RBP_IMPORT"):
            self.FolderLabel = "📥 CSV"
        else:
            fp = engine.to_text(entry_dict.get("file_path", ""))
            self.FolderLabel = os.path.basename(os.path.dirname(fp)) if fp else "-"

        if is_running:
            self.StatusKey = "RUNNING"
            self.StatusLabel = "⏳ กำลังตรวจ..."
            self.StatusBg = B_RUNNING_BG
            self.StatusFg = B_RUNNING_FG
            self.MasterLinkText = "..."
            self.DeviationText = "กำลังเปิดไฟล์..."
            self.LastUser = "-"
            self.DetailSummary = "กำลังเปิดอ่านค่าพิกัดแบบพื้นหลัง..."
        elif result_dict is None:
            self.StatusKey = "PENDING"
            self.StatusLabel = "⏸ รอตรวจ"
            self.StatusBg = B_PENDING_BG
            self.StatusFg = B_PENDING_FG
            self.MasterLinkText = "-"
            self.DeviationText = "-"
            self.LastUser = "-"
            self.DetailSummary = engine.to_text(entry_dict.get("file_path") or entry_dict.get("central_path") or "พร้อมตรวจ")
        else:
            st = result_dict.get("status", "ERROR")
            self.StatusKey = st
            if st == "PASS":
                self.StatusLabel = "✅ ปกติ"
                self.StatusBg = B_PASS_BG
                self.StatusFg = B_PASS_FG
            elif st == "WARN":
                self.StatusLabel = "⚠️ เตือน"
                self.StatusBg = B_WARN_BG
                self.StatusFg = B_WARN_FG
            elif st == "FAIL_DETACHED":
                self.StatusLabel = "🚨 พิกัดหลุด!"
                self.StatusBg = B_DET_BG
                self.StatusFg = B_DET_FG
            elif st == "FAIL_DRIFTED":
                self.StatusLabel = "❌ พิกัดเพี้ยน"
                self.StatusBg = B_DRIFT_BG
                self.StatusFg = B_DRIFT_FG
            else:
                self.StatusLabel = "❌ เปิดไม่ได้"
                self.StatusBg = B_ERR_BG
                self.StatusFg = B_ERR_FG

            mls = result_dict.get("master_link_status", "-")
            pin = result_dict.get("master_link_pinned")
            if mls == "N/A (MASTER)":
                self.MasterLinkText = "⭐ ไฟล์ Master"
            elif mls == "NOT_SHARED":
                self.MasterLinkText = "🚨 หลุด (<Not Shared>)"
            elif mls == "DRIFTED":
                self.MasterLinkText = "❌ ตำแหน่งเพี้ยน"
            elif mls in ("SHARED", "LINKED"):
                self.MasterLinkText = "✅ Shared + Pin" if pin else "⚠️ Shared (ไม่ Pin)"
            elif mls == "NOT_LINKED":
                self.MasterLinkText = "ไม่มี Master Link"
            else:
                self.MasterLinkText = engine.to_text(mls)

            de = result_dict.get("delta_ew_mm")
            dn = result_dict.get("delta_ns_mm")
            dz = result_dict.get("delta_elev_mm")
            da = result_dict.get("delta_angle_deg")
            if de is None and da is None:
                self.DeviationText = "-"
            else:
                max_xy = max(abs(de or 0.0), abs(dn or 0.0), abs(dz or 0.0))
                ang_abs = abs(da or 0.0)
                if max_xy <= 0.05 and ang_abs <= 0.0001:
                    self.DeviationText = "ตรงเป๊ะ (0.0 mm)"
                elif ang_abs > 0.0005:
                    self.DeviationText = "{0:.1f} mm / {1:+.3f}°".format(max_xy, da or 0.0)
                else:
                    self.DeviationText = "{0:.1f} mm".format(max_xy)

            self.LastUser = engine.to_text(result_dict.get("last_user", "")) or "-"
            self.DetailSummary = engine.to_text(result_dict.get("issue_summary", ""))

    @property
    def Enabled(self):
        return bool(self.entry.get("enabled", True))

    @Enabled.setter
    def Enabled(self, value):
        self.entry["enabled"] = bool(value)

    @property
    def Zone(self):
        return engine.to_text(self.entry.get("zone", "UNASSIGNED"))

    @Zone.setter
    def Zone(self, value):
        self.entry["zone"] = engine.to_text(value).strip().upper() or "UNASSIGNED"

    @property
    def SearchText(self):
        return " ".join([
            self.StatusLabel, self.Name, self.FolderLabel, self.Zone,
            self.MasterLinkText, self.DeviationText, self.LastUser, self.DetailSummary
        ]).lower()


# ==============================================================================
# MAIN DIRECT-FOLDER WPF CONTROLLER
# ==============================================================================

class FolderCoordAuditorWindow(forms.WPFWindow):
    def __init__(self, xaml_path, uiapp):
        forms.WPFWindow.__init__(self, xaml_path)
        self.uiapp = uiapp
        self.app = uiapp.Application
        self.registry, self.registry_path = engine.load_registry()

        # Remove any old auto-dumped COLLAB_CACHE models from previous version so ONLY user-chosen files exist!
        self._strip_legacy_auto_cache()

        self.results_by_id = {}
        self.running_model_id = None
        self.last_run_payload = None
        self.last_report_paths = None
        self.status_filter = "ALL"
        self._cancel_requested = False
        self._is_running = False

        self.cmb_sched_revit.ItemsSource = ["2026", "2025", "2024", "2023", "2022"]

        self._wire_events()
        self._load_settings_to_ui()
        self._update_active_doc_banner()
        self._update_master_banner()
        self._refresh_table()

    def _strip_legacy_auto_cache(self):
        """Ensure startup NEVER displays random auto-dumped CollaborationCache files."""
        orig = self.registry.get("models", [])
        kept = [m for m in orig if engine.to_text(m.get("discovered_from", "")).upper() != "COLLAB_CACHE"]
        if len(kept) != len(orig):
            self.registry["models"] = kept
            engine.save_registry(self.registry, self.registry_path)

    def _get_active_doc(self):
        try:
            uidoc = self.uiapp.ActiveUIDocument
            return uidoc.Document if uidoc else None
        except Exception:
            return None

    def _wire_events(self):
        self.btn_toggle_settings.Click += self.on_toggle_settings
        self.btn_set_master.Click += self.on_set_master

        # Direct Folder Picker controls
        self.btn_browse_folder.Click += lambda s, e: self._pick_and_load_folder(replace_existing=True)
        self.btn_add_folder.Click += lambda s, e: self._pick_and_load_folder(replace_existing=False)
        self.btn_add_from_links.Click += self.on_add_from_active_links
        self.txt_folder_path.KeyDown += self.on_folder_path_keydown

        # Run / Stop
        self.btn_run_quick.Click += self.on_run_quick
        self.btn_run_batch.Click += self.on_run_batch
        self.btn_stop.Click += self.on_stop

        # Filter & Selection
        self.btn_flt_all.Click += lambda s, e: self._set_filter("ALL")
        self.btn_flt_fail.Click += lambda s, e: self._set_filter("FAIL")
        self.btn_flt_warn.Click += lambda s, e: self._set_filter("WARN")
        self.btn_flt_pass.Click += lambda s, e: self._set_filter("PASS")
        self.btn_check_all.Click += lambda s, e: self._toggle_visible_checks(True)
        self.btn_uncheck_all.Click += lambda s, e: self._toggle_visible_checks(False)
        self.btn_clear_list.Click += self.on_clear_list
        self.txt_search.TextChanged += lambda s, e: self._refresh_table()
        self.grid_models.SelectionChanged += self.on_row_selected

        # Settings Drawer
        self.btn_capture_zone.Click += self.on_capture_zone
        self.btn_setup_nightly.Click += self.on_setup_nightly
        self.btn_save_settings.Click += self.on_save_settings
        self.btn_import_csv.Click += self.on_import_csv
        self.btn_export_team_csv.Click += self.on_export_team_csv
        self.btn_change_registry.Click += self.on_change_registry
        self.btn_open_reports.Click += self.on_open_reports
        self.btn_remove_checked.Click += self.on_remove_checked

        # Footer
        self.btn_open_html.Click += self.on_open_html
        self.btn_export_csv.Click += self.on_export_csv
        self.btn_close.Click += lambda s, e: self.Close()

    def _set_status(self, msg):
        self.lbl_status.Text = engine.to_text(msg)
        pump_wpf_events()

    def _update_active_doc_banner(self):
        doc = self._get_active_doc()
        if doc is None:
            self.lbl_active_doc_info.Text = "เปิดจากหน้า Revit Home — กด '📁 เลือกโฟลเดอร์' เพื่อเลือกไฟล์ .rvt ที่ต้องการตรวจ"
            self.btn_run_quick.IsEnabled = False
        else:
            self.lbl_active_doc_info.Text = "ไฟล์ที่เปิดอยู่: {0}  •  เลือกโฟลเดอร์ด้านล่างแล้วกด '▶ ตรวจไฟล์ที่ติ๊ก' หรือกด '⚡ ตรวจไฟล์ที่เปิดอยู่'".format(
                engine.to_text(doc.Title)
            )
            self.btn_run_quick.IsEnabled = True

    def _update_master_banner(self):
        mr = self.registry.get("master_reference")
        if mr:
            org = mr.get("origin_shared") or {}
            self.box_master.Background = B_MASTER_OK_BG
            self.box_master.BorderBrush = B_MASTER_OK_BD
            self.lbl_master_summary.Text = "✅ {0}  (Site: {1} | E={2}m N={3}m)".format(
                mr.get("model_name", "-"), mr.get("site_name", "-"),
                fmt_num(org.get("ew_m"), 2), fmt_num(org.get("ns_m"), 2),
            )
            self.btn_set_master.Content = "📍 เปลี่ยน Master"
        else:
            self.box_master.Background = B_MASTER_WARN_BG
            self.box_master.BorderBrush = B_MASTER_WARN_BD
            self.lbl_master_summary.Text = "ยังไม่ได้ตั้ง — เปิดไฟล์ Master แล้วกดปุ่มขวา"
            self.btn_set_master.Content = "📍 ใช้ไฟล์ที่เปิดอยู่"

    def _load_settings_to_ui(self):
        s = self.registry.get("settings") or {}
        self.txt_folder_path.Text = engine.to_text(s.get("last_folder", ""))
        self.txt_master_kw.Text = engine.to_text(s.get("master_file_keyword", "MASTER"))
        self.txt_pos_tol.Text = engine.to_text(s.get("pos_tolerance_mm", 1.0))
        self.txt_ang_tol.Text = engine.to_text(s.get("angle_tolerance_deg", 0.001))
        self.txt_webhook_url.Text = engine.to_text(s.get("webhook_url", ""))
        self.chk_require_pin.IsChecked = bool(s.get("require_master_link_pinned", True))
        self.chk_sp_master.IsChecked = bool(s.get("check_survey_point_vs_master", True))
        rv = engine.to_text(s.get("revit_year", getattr(self.app, "VersionNumber", "2026")))
        self.cmb_sched_revit.SelectedItem = rv if rv in ("2026", "2025", "2024", "2023", "2022") else "2026"

    def _save_settings_from_ui(self):
        s = self.registry.setdefault("settings", {})
        s["last_folder"] = engine.to_text(self.txt_folder_path.Text).strip()
        s["master_file_keyword"] = engine.to_text(self.txt_master_kw.Text).strip()
        try:
            tol = max(0.01, float(self.txt_pos_tol.Text))
            s["pos_tolerance_mm"] = tol
            s["elev_tolerance_mm"] = tol
        except Exception:
            pass
        try:
            s["angle_tolerance_deg"] = max(0.00001, float(self.txt_ang_tol.Text))
        except Exception:
            pass
        s["webhook_url"] = engine.to_text(self.txt_webhook_url.Text).strip()
        s["require_master_link_pinned"] = bool(self.chk_require_pin.IsChecked)
        s["check_survey_point_vs_master"] = bool(self.chk_sp_master.IsChecked)
        s["revit_year"] = engine.to_text(self.cmb_sched_revit.SelectedItem or "2026")
        if s["last_folder"]:
            s["project_name"] = os.path.basename(os.path.normpath(s["last_folder"])) or s.get("project_name", "Revit Project")
        engine.save_registry(self.registry, self.registry_path)

    # --------------------------------------------------------------------------
    # DIRECT FOLDER LOADING (FAST, ZERO-FREEZE, CANCELLABLE)
    # --------------------------------------------------------------------------

    def on_folder_path_keydown(self, sender, args):
        if args.Key == Key.Return:
            folder = engine.to_text(self.txt_folder_path.Text).strip().strip("\"")
            if folder and os.path.isdir(folder):
                self._scan_folder_into_table(folder, replace_existing=True)
            else:
                forms.alert("ไม่พบโฟลเดอร์:\n{0}".format(folder), title="Path ไม่ถูกต้อง")

    def _pick_and_load_folder(self, replace_existing=True):
        cur_dir = engine.to_text(self.txt_folder_path.Text).strip().strip("\"")
        title = "เลือกโฟลเดอร์ไฟล์ .rvt ที่ต้องการตรวจ" if replace_existing else "เลือกโฟลเดอร์เพิ่มต่อท้ายรายการ"
        folder = pick_folder_modern(self, initial_dir=cur_dir, title=title)
        if not folder:
            return
        self.txt_folder_path.Text = folder
        self._scan_folder_into_table(folder, replace_existing=replace_existing)

    def _scan_folder_into_table(self, folder, replace_existing=True):
        recursive = bool(self.chk_include_subfolders.IsChecked)
        rules = self.registry.get("settings", {}).get("zone_regex_rules")

        self._cancel_requested = False
        self._set_running_ui(True)
        self.prog_bar.IsIndeterminate = True
        self._set_status("กำลังอ่านรายชื่อไฟล์ .rvt จาก: {0} ...".format(folder))

        t0 = time.time()
        try:
            def _on_dir(cur_dir, count_so_far):
                self._set_status("กำลังสแกนโฟลเดอร์: {0} (พบ {1} ไฟล์ .rvt)".format(os.path.basename(cur_dir), count_so_far))

            found = engine.discover_from_folder(
                folder,
                recursive=recursive,
                regex_rules=rules,
                max_depth=4,
                progress_callback=_on_dir,
                cancel_check=lambda: self._cancel_requested,
            )

            if replace_existing:
                self.registry["models"] = found
                self.results_by_id = {}
                msg_count = "โหลด {0} ไฟล์ .rvt จาก '{1}' ({2:.2f} วิ)".format(
                    len(found), os.path.basename(os.path.normpath(folder)), time.time() - t0
                )
            else:
                added, updated = engine.merge_models_into_registry(self.registry, found)
                msg_count = "เพิ่ม {0} ไฟล์ใหม่ (อัปเดต {1}) จาก '{2}' ({3:.2f} วิ)".format(
                    added, updated, os.path.basename(os.path.normpath(folder)), time.time() - t0
                )

            self._save_settings_from_ui()
            self._refresh_table()

            if len(found) == 0 and not self._cancel_requested:
                hint = "" if recursive else "\n\n(ลองติ๊กช่อง '☑ รวมโฟลเดอร์ย่อย' ด้านบนหากไฟล์ .rvt อยู่ในโฟลเดอร์ย่อย)"
                forms.alert("ไม่พบไฟล์ .rvt ในโฟลเดอร์:\n{0}{1}".format(folder, hint), title="ไม่พบไฟล์ .rvt")
            self._set_status(msg_count)
        except Exception as ex:
            forms.alert("อ่านโฟลเดอร์ไม่สำเร็จ:\n{0}".format(engine.to_text(ex)), title="Coord Auditor")
        finally:
            self.prog_bar.IsIndeterminate = False
            self.prog_bar.Value = 0
            self._set_running_ui(False)

    def on_add_from_active_links(self, sender, args):
        doc = self._get_active_doc()
        if doc is None:
            forms.alert("กรุณาเปิดโมเดลใน Revit ก่อนกดปุ่ม '🔗 จากลิงก์' ครับ", title="Coord Auditor")
            return
        rules = self.registry.get("settings", {}).get("zone_regex_rules")
        found = engine.discover_from_active_doc(doc, regex_rules=rules)
        added, updated = engine.merge_models_into_registry(self.registry, found)
        engine.save_registry(self.registry, self.registry_path)
        self._refresh_table()
        self._set_status("ดึงจากลิงก์ในไฟล์ '{0}': เพิ่ม {1} ไฟล์ใหม่ (อัปเดต {2})".format(doc.Title, added, updated))

    # --------------------------------------------------------------------------
    # TABLE RENDERING & FILTERS
    # --------------------------------------------------------------------------

    def _refresh_table(self):
        models = self.registry.get("models", [])
        q = engine.to_text(self.txt_search.Text).strip().lower()
        self.lbl_search_hint.Visibility = Visibility.Collapsed if q else Visibility.Visible

        all_rows = []
        cnt_all = 0
        cnt_fail = 0
        cnt_warn = 0
        cnt_pass = 0
        cnt_checked = 0

        for m in models:
            mid = engine.to_text(m.get("id", "")).lower()
            res = self.results_by_id.get(mid)
            is_run = (self.running_model_id is not None and mid == self.running_model_id)
            row = UnifiedModelRow(m, res, is_running=is_run)
            all_rows.append(row)
            cnt_all += 1
            if m.get("enabled", True):
                cnt_checked += 1
            if row.StatusKey in ("FAIL_DETACHED", "FAIL_DRIFTED", "ERROR"):
                cnt_fail += 1
            elif row.StatusKey == "WARN":
                cnt_warn += 1
            elif row.StatusKey == "PASS":
                cnt_pass += 1

        visible = []
        for row in all_rows:
            if self.status_filter == "FAIL" and row.StatusKey not in ("FAIL_DETACHED", "FAIL_DRIFTED", "ERROR"):
                continue
            elif self.status_filter == "WARN" and row.StatusKey != "WARN":
                continue
            elif self.status_filter == "PASS" and row.StatusKey != "PASS":
                continue
            if q and q not in row.SearchText:
                continue
            visible.append(row)

        prio = {"RUNNING": 0, "FAIL_DETACHED": 1, "FAIL_DRIFTED": 2, "ERROR": 3, "WARN": 4, "PASS": 5, "PENDING": 6}
        visible.sort(key=lambda r: (prio.get(r.StatusKey, 9), r.FolderLabel.lower(), r.Name.lower()))

        self._visible_rows = visible
        self.grid_models.ItemsSource = visible

        self.btn_flt_all.Content = "ทั้งหมด ({0})".format(cnt_all)
        self.btn_flt_fail.Content = "🚨 หลุด/เพี้ยน ({0})".format(cnt_fail)
        self.btn_flt_warn.Content = "⚠️ เตือน ({0})".format(cnt_warn)
        self.btn_flt_pass.Content = "✅ ปกติ ({0})".format(cnt_pass)

        if not self._is_running:
            if cnt_all == 0:
                self.lbl_status.Text = "ยังไม่มีรายการไฟล์ — กดปุ่ม '📁 เลือกโฟลเดอร์' ด้านบนเพื่อเลือกโฟลเดอร์ไฟล์ .rvt"
            else:
                self.lbl_status.Text = "รายการทั้งหมด {0} ไฟล์ (ติ๊กเลือกไว้ {1} ไฟล์) • กด '▶ ตรวจไฟล์ที่ติ๊ก' เพื่อเริ่มตรวจสอบ".format(
                    cnt_all, cnt_checked
                )

    def _set_filter(self, flt):
        self.status_filter = flt
        self.btn_flt_all.Background = B_NAVY if flt == "ALL" else B_SLATE_BG
        self.btn_flt_all.Foreground = Brushes.White if flt == "ALL" else B_SLATE_FG
        self.btn_flt_fail.Background = make_brush("#DC2626") if flt == "FAIL" else make_brush("#FEF2F2")
        self.btn_flt_fail.Foreground = Brushes.White if flt == "FAIL" else make_brush("#DC2626")
        self.btn_flt_warn.Background = make_brush("#D97706") if flt == "WARN" else make_brush("#FFFBEB")
        self.btn_flt_warn.Foreground = Brushes.White if flt == "WARN" else make_brush("#D97706")
        self.btn_flt_pass.Background = make_brush("#16A34A") if flt == "PASS" else make_brush("#F0FDF4")
        self.btn_flt_pass.Foreground = Brushes.White if flt == "PASS" else make_brush("#16A34A")
        self._refresh_table()

    def _toggle_visible_checks(self, state):
        for r in getattr(self, "_visible_rows", []):
            r.Enabled = state
        self._refresh_table()

    def on_row_selected(self, sender, args):
        row = self.grid_models.SelectedItem
        if row is None:
            return
        r = row.result
        if r is None:
            self.lbl_detail.Text = "{0}  |  Zone: {1}  |  Path: {2}".format(
                row.Name, row.Zone, row.entry.get("file_path") or row.entry.get("central_path") or "-"
            )
            return
        self.lbl_detail.Text = (
            "[{0}] {1}  |  Site: {2}  |  Origin: E={3}m N={4}m Z={5}m (TrueNorth={6}°)  |  "
            "SP: E={7}m N={8}m Z={9}m (Clipped={10})  |  เปิดไฟล์ {11} วิ"
        ).format(
            row.StatusLabel, row.Name, r.get("site_name", "-"),
            fmt_num(r.get("origin_ew_m"), 3), fmt_num(r.get("origin_ns_m"), 3),
            fmt_num(r.get("origin_elev_m"), 3), fmt_num(r.get("true_north_deg"), 4),
            fmt_num(r.get("sp_ew_m"), 3), fmt_num(r.get("sp_ns_m"), 3), fmt_num(r.get("sp_elev_m"), 3),
            r.get("sp_clipped"), r.get("open_seconds", 0),
        )

    # --------------------------------------------------------------------------
    # MASTER, AUDIT EXECUTION & SETTINGS
    # --------------------------------------------------------------------------

    def on_toggle_settings(self, sender, args):
        self.pnl_settings.Visibility = (
            Visibility.Collapsed if self.pnl_settings.Visibility == Visibility.Visible else Visibility.Visible
        )

    def on_set_master(self, sender, args):
        doc = self._get_active_doc()
        if doc is None:
            forms.alert("กรุณาเปิดไฟล์ Master กลางใน Revit ก่อน แล้วกดปุ่ม '📍 ใช้ไฟล์ที่เปิดอยู่' ครับ", title="ตั้งไฟล์ Master")
            return
        mr = engine.capture_master_reference_from_doc(doc)
        self.registry["master_reference"] = mr
        m_stem = os.path.splitext(mr.get("model_name", ""))[0]
        if m_stem:
            self.txt_master_kw.Text = m_stem
            self.registry["settings"]["master_file_keyword"] = m_stem
        engine.save_registry(self.registry, self.registry_path)
        self._update_master_banner()
        self._set_status("ตั้ง '{0}' เป็นไฟล์ Master ต้นทางเรียบร้อย!".format(mr.get("model_name", "")))

    def _set_running_ui(self, running):
        self._is_running = running
        self.btn_run_batch.IsEnabled = not running
        self.btn_run_quick.IsEnabled = (not running) and (self._get_active_doc() is not None)
        self.btn_browse_folder.IsEnabled = not running
        self.btn_add_folder.IsEnabled = not running
        self.btn_stop.Visibility = Visibility.Visible if running else Visibility.Collapsed
        pump_wpf_events()

    def on_stop(self, sender, args):
        self._cancel_requested = True
        self._set_status("กำลังหยุด...")

    def on_run_quick(self, sender, args):
        doc = self._get_active_doc()
        if doc is None:
            forms.alert("ยังไม่ได้เปิดโมเดลใน Revit ครับ", title="Coord Auditor")
            return
        self._save_settings_from_ui()
        self._set_running_ui(True)
        self.prog_bar.Value = 30
        self._set_status("กำลังตรวจไฟล์ที่เปิดอยู่ + ลิงก์ที่โหลดอยู่ทั้งหมด...")
        t0 = time.time()
        try:
            results = engine.audit_active_doc_and_loaded_links(doc, self.registry)
            new_entries = []
            for r in results:
                mid = engine.to_text(r.get("model_id", "")).lower()
                self.results_by_id[mid] = r
                new_entries.append(engine.make_model_entry(
                    name=r.get("model_name", ""),
                    source_type=r.get("source_type", "CLOUD_GUID"),
                    region=r.get("region", "AUTO"),
                    project_guid=r.get("project_guid", ""),
                    model_guid=r.get("model_guid", ""),
                    central_path=r.get("central_path", ""),
                    zone=r.get("zone", ""),
                    discovered_from="QUICK_AUDIT",
                ))
            engine.merge_models_into_registry(self.registry, new_entries)
            engine.auto_learn_zones_from_results(self.registry, results)
            engine.save_registry(self.registry, self.registry_path)

            self.last_run_payload = {
                "run_at": engine.now_iso(),
                "duration_seconds": engine.round_val(time.time() - t0, 2),
                "total_planned": len(results),
                "total_audited": len(results),
                "suppressed_dialogs": 0,
                "results": results,
            }
            self.last_report_paths = reporter.publish_audit_reports(
                self.last_run_payload, self.registry, save_history=False, trigger_webhook=False
            )
            self.prog_bar.Value = 100
            self._refresh_table()
            c = self.last_report_paths["counts"]
            self._set_status("เสร็จใน {0:.1f} วิ: ✅ ปกติ {1} | 🚨 หลุด/เพี้ยน {2} | ⚠️ เตือน {3}".format(
                time.time() - t0, c["PASS"], c["FAIL_TOTAL"], c["WARN"]
            ))
        except Exception as ex:
            forms.alert("เกิดข้อผิดพลาด:\n{0}".format(engine.to_text(ex)), title="Coord Auditor")
        finally:
            self._set_running_ui(False)

    def on_run_batch(self, sender, args):
        self._save_settings_from_ui()
        targets = [m for m in self.registry.get("models", []) if m.get("enabled", True)]
        if not targets:
            forms.alert("ยังไม่มีไฟล์ที่ติ๊กเลือกครับ\nกรุณากดปุ่ม '📁 เลือกโฟลเดอร์' ด้านบนก่อนครับ", title="Coord Auditor")
            return

        if len(targets) >= 15:
            est = max(1, int(round(len(targets) * 6.0 / 60.0)))
            if not forms.alert(
                "เริ่มตรวจพิกัดแบบพื้นหลังจำนวน {0} ไฟล์ (ประมาณ {1}–{2} นาที)\n"
                "• เปิดแบบ Detach + ปิดทุก Workset\n"
                "• กดปุ่ม '⏹ หยุด' ได้ตลอดเวลา\n\nยืนยันเริ่มเลยหรือไม่?".format(len(targets), est, est * 2),
                title="เริ่มตรวจพิกัด", yes=True, no=True
            ):
                return

        self._cancel_requested = False
        self._set_running_ui(True)
        self.prog_bar.Value = 0

        out_dir = engine.ensure_dir(self.registry["settings"]["output_dir"])
        cp_path = os.path.join(out_dir, "last_run_checkpoint.json")

        def _on_progress(idx, total, mname, partial):
            for r in partial:
                self.results_by_id[engine.to_text(r.get("model_id", "")).lower()] = r
            self.running_model_id = engine.to_text(targets[idx].get("id", "")).lower() if idx < total else None
            pct = float(idx) * 100.0 / float(max(1, total))
            self.prog_bar.Value = pct
            self._refresh_table()
            self._set_status("กำลังตรวจ ({0}/{1}) [{2:.0f}%]: {3}".format(min(idx + 1, total), total, pct, mname))

        try:
            run_payload = engine.run_batch_audit(
                self.uiapp,
                targets,
                self.registry,
                progress_callback=_on_progress,
                cancel_check=lambda: self._cancel_requested,
                checkpoint_path=cp_path,
            )
            self.running_model_id = None
            for r in run_payload["results"]:
                self.results_by_id[engine.to_text(r.get("model_id", "")).lower()] = r

            engine.auto_learn_zones_from_results(self.registry, run_payload["results"])
            engine.save_registry(self.registry, self.registry_path)

            self.last_run_payload = run_payload
            self.last_report_paths = reporter.publish_audit_reports(
                run_payload, self.registry, save_history=True,
                trigger_webhook=bool(self.registry["settings"].get("webhook_url"))
            )
            self.prog_bar.Value = 100
            self._refresh_table()
            c = self.last_report_paths["counts"]
            self._set_status(
                "ตรวจเสร็จ {0} ไฟล์ ({1:.1f} วิ): ✅ ปกติ {2} | 🚨 หลุด {3} | ❌ เพี้ยน {4} | ⚠️ เตือน {5}".format(
                    c["total"], run_payload["duration_seconds"],
                    c["PASS"], c["FAIL_DETACHED"], c["FAIL_DRIFTED"], c["WARN"]
                )
            )
            if forms.alert(
                "ตรวจพิกัดเสร็จแล้ว! ({0} ไฟล์ ใช้เวลา {1:.1f} วินาที)\n\n"
                "✅ ปกติ: {2} ({3:.1f}%)\n"
                "🚨 พิกัดหลุด (Detached): {4}\n"
                "❌ พิกัดเพี้ยน (Drifted): {5}\n"
                "⚠️ เตือน: {6}   |   เปิดไม่ได้: {7}\n\n"
                "เปิดหน้า Dashboard (HTML) ดูสรุปเลยไหม?".format(
                    c["total"], run_payload["duration_seconds"],
                    c["PASS"], c["pass_rate"], c["FAIL_DETACHED"], c["FAIL_DRIFTED"], c["WARN"], c["ERROR"]
                ),
                title="ตรวจพิกัดเสร็จสิ้น", yes=True, no=True
            ):
                os.startfile(self.last_report_paths["latest_html_path"])
        except Exception as ex:
            self.running_model_id = None
            forms.alert("เกิดข้อผิดพลาด:\n{0}\n\n{1}".format(engine.to_text(ex), traceback.format_exc()), title="Coord Auditor")
        finally:
            self.running_model_id = None
            self._set_running_ui(False)

    def on_clear_list(self, sender, args):
        if not self.registry.get("models"):
            return
        if not forms.alert("ล้างรายชื่อไฟล์ในตารางทั้งหมดหรือไม่?\n(ค่า Master และ Zone Baselines ยังอยู่ครบ)", title="ล้างรายการ", yes=True, no=True):
            return
        self.registry["models"] = []
        self.results_by_id = {}
        engine.save_registry(self.registry, self.registry_path)
        self._refresh_table()

    def on_remove_checked(self, sender, args):
        checked_ids = set(r.ModelId for r in getattr(self, "_visible_rows", []) if r.Enabled)
        if not checked_ids:
            return
        if not forms.alert("ลบ {0} ไฟล์ที่ติ๊กเลือกออกจากรายการหรือไม่?".format(len(checked_ids)), title="ยืนยัน", yes=True, no=True):
            return
        self.registry["models"] = [m for m in self.registry.get("models", []) if engine.to_text(m.get("id", "")).lower() not in checked_ids]
        engine.save_registry(self.registry, self.registry_path)
        self._refresh_table()

    def on_save_settings(self, sender, args):
        self._save_settings_from_ui()
        self._set_status("บันทึกการตั้งค่าเรียบร้อยแล้ว")

    def on_capture_zone(self, sender, args):
        doc = self._get_active_doc()
        if doc is None:
            forms.alert("กรุณาเปิดไฟล์ต้นแบบที่พิกัดถูกต้องของอาคารนั้นก่อนครับ", title="Zone Baseline")
            return
        default_z = engine.detect_zone_from_name(doc.Title, self.registry["settings"].get("zone_regex_rules"))
        zname = forms.ask_for_string(
            default="" if default_z == "UNASSIGNED" else default_z,
            prompt="ตั้งชื่อ Zone / อาคาร (เช่น CHB1A, B1, ZONE_A):",
            title="บันทึก Zone Baseline"
        )
        if not zname:
            return
        zname = engine.to_text(zname).strip().upper()
        snap = engine.extract_document_snapshot(doc, master_keyword=self.txt_master_kw.Text)
        self.registry.setdefault("zones", {})[zname] = engine.make_zone_baseline_from_snapshot(snap, zname, engine.to_text(doc.Title))
        engine.save_registry(self.registry, self.registry_path)
        self._set_status("บันทึก Zone Baseline [{0}] จาก '{1}' เรียบร้อย".format(zname, doc.Title))

    def on_setup_nightly(self, sender, args):
        self._save_settings_from_ui()
        out_dir = engine.ensure_dir(self.registry["settings"]["output_dir"])
        sched_dir = engine.ensure_dir(os.path.join(out_dir, "NightlyScheduler"))
        pyrevit_exe = find_pyrevit_cli()
        batch_script = os.path.join(SCRIPT_DIR, "batch_runner.py")
        revit_yr = self.registry["settings"].get("revit_year", "2026")
        run_time = engine.to_text(self.txt_sched_time.Text).strip() or "02:00"

        bat_path = os.path.join(sched_dir, "run_nightly_coord_audit.bat")
        bat_content = (
            '@echo off\r\n'
            'chcp 65001 >nul\r\n'
            'setlocal\r\n'
            'set "PYMOLE_COORD_REGISTRY={reg_path}"\r\n'
            'set "PYMOLE_AUDITOR_DIR={auditor_dir}"\r\n'
            'set "LOG_DIR={log_dir}"\r\n'
            'if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"\r\n'
            'for /f %%i in (\'powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"\') do set "TS=%%i"\r\n'
            'set "LOG_FILE=%LOG_DIR%\\nightly_audit_%TS%.log"\r\n'
            'echo [%DATE% %TIME%] Starting PyMole Nightly Coordinate Audit (Revit {yr})... > "%LOG_FILE%"\r\n'
            '"{pyrevit}" run "{runner}" --revit={yr} --purge --import="{auditor_dir}" >> "%LOG_FILE%" 2>&1\r\n'
            'echo [%DATE% %TIME%] Finished ExitCode=%ERRORLEVEL% >> "%LOG_FILE%"\r\n'
            'endlocal\r\n'
        ).format(
            reg_path=self.registry_path,
            auditor_dir=SCRIPT_DIR,
            log_dir=os.path.join(out_dir, "Logs"),
            yr=revit_yr,
            pyrevit=pyrevit_exe,
            runner=batch_script,
        )
        with io.open(bat_path, "w", encoding="utf-8") as fp:
            fp.write(bat_content)

        if forms.alert(
            "สร้างไฟล์รันอัตโนมัติเรียบร้อยแล้ว:\n{0}\n\n"
            "ต้องการลงทะเบียนให้ Windows รันอัตโนมัติทุกคืนเวลา {1} น. (Revit {2}) ตอนนี้เลยหรือไม่?".format(
                bat_path, run_time, revit_yr
            ),
            title="ตั้งรันอัตโนมัติตอนกลางคืน", yes=True, no=True
        ):
            cmd = 'schtasks /Create /F /SC DAILY /ST {0} /TN "PyMole_Nightly_Coord_Audit" /TR "\\"{1}\\""'.format(run_time, bat_path)
            ret = subprocess.call(cmd, shell=True)
            if ret == 0:
                self._set_status("ตั้งเวลารันอัตโนมัติทุกคืนเวลา {0} น. เรียบร้อยแล้ว!".format(run_time))
                forms.alert("ตั้งรันอัตโนมัติทุกคืนเวลา {0} น. เรียบร้อย!\nตอนเช้าเปิดดูผลได้ที่:\n{1}".format(
                    run_time, os.path.join(out_dir, "latest_dashboard.html")
                ), title="สำเร็จ!")
            else:
                os.startfile(sched_dir)

    def on_import_csv(self, sender, args):
        paths = pick_open_files(self, "CSV / Text List (*.csv;*.txt)|*.csv;*.txt", multiselect=True)
        if not paths:
            return
        rules = self.registry.get("settings", {}).get("zone_regex_rules")
        added, updated = 0, 0
        for fp in paths:
            a, u = engine.merge_models_into_registry(self.registry, engine.import_inventory_csv(fp, regex_rules=rules))
            added += a
            updated += u
        engine.save_registry(self.registry, self.registry_path)
        self._refresh_table()
        self._set_status("นำเข้าจาก CSV เรียบร้อย: เพิ่มใหม่ {0} ไฟล์ (อัปเดต {1})".format(added, updated))

    def on_export_team_csv(self, sender, args):
        path = pick_save_file(self, "CSV Files (*.csv)|*.csv", "CoordModels_{0}.csv".format(engine.now_stamp()))
        if path:
            engine.export_inventory_csv(self.registry.get("models", []), path)
            self._set_status("ส่งออกรายชื่อ CSV เรียบร้อย: {0}".format(path))

    def on_change_registry(self, sender, args):
        path = pick_save_file(self, "JSON (*.json)|*.json", os.path.basename(self.registry_path), os.path.dirname(self.registry_path))
        if path:
            self.registry, self.registry_path = engine.load_registry(path)
            engine.set_active_registry_path(self.registry_path)
            self.results_by_id = {}
            self._load_settings_to_ui()
            self._update_master_banner()
            self._refresh_table()
            self._set_status("สลับไปใช้ไฟล์ Registry: {0}".format(self.registry_path))

    def on_open_reports(self, sender, args):
        os.startfile(engine.ensure_dir(self.registry["settings"]["output_dir"]))

    def on_open_html(self, sender, args):
        cand = None
        if self.last_report_paths and os.path.exists(self.last_report_paths.get("latest_html_path", "")):
            cand = self.last_report_paths["latest_html_path"]
        else:
            p = os.path.join(self.registry["settings"]["output_dir"], "latest_dashboard.html")
            if os.path.exists(p):
                cand = p
        if cand:
            os.startfile(cand)
        else:
            forms.alert("ยังไม่มี Dashboard กรุณากดตรวจก่อนครับ", title="Coord Auditor")

    def on_export_csv(self, sender, args):
        audited = list(self.results_by_id.values())
        if not audited:
            forms.alert("ยังไม่มีผลตรวจให้ Export กรุณากดตรวจก่อนครับ", title="Coord Auditor")
            return
        path = pick_save_file(self, "CSV Files (*.csv)|*.csv", "CoordAudit_{0}.csv".format(engine.now_stamp()))
        if path:
            reporter.export_audit_csv(audited, path)
            self._set_status("Export Excel (CSV) เรียบร้อย: {0}".format(path))


def main():
    uiapp = __revit__  # noqa: F821
    xaml_path = os.path.join(SCRIPT_DIR, "ui.xaml")
    win = FolderCoordAuditorWindow(xaml_path, uiapp)
    win.ShowDialog()


if __name__ == "__main__":
    main()
