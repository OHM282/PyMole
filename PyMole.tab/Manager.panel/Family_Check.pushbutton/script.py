# -*- coding: utf-8 -*-
from __future__ import print_function, division, unicode_literals

__title__ = "Family\nHealth"
__doc__ = """P13 Family Health & Corruption Auditor
สแกนตรวจสอบ Family ที่เสียหาย (Corrupt) หรือเปิดแก้ไขไม่ได้ ทั้งโครงการ
พร้อมนับจำนวน Instance ที่วางใช้งาน และมีปุ่ม Purge ตัวเสียที่ไม่ได้ใช้ออกได้อย่างปลอดภัย
"""
__author__ = "เพิ่มพงษ์ | P13"

import os
import re
import sys
import codecs
import csv
import tempfile
import traceback
import System
import clr

# Load WPF and WinForms assemblies
try:
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("PresentationFramework")
    clr.AddReference("PresentationCore")
    clr.AddReference("WindowsBase")
    from System.Windows.Forms import (
        SaveFileDialog,
        DialogResult,
    )
    from System.Windows.Markup import XamlReader
    from System.Windows.Media import Brushes, ColorConverter
    from System.Windows.Threading import DispatcherTimer
    from System.Windows import Visibility as WpfVisibility
    from System.Collections.Generic import List as ClrList
except Exception as e:
    pass

from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from pyrevit import revit, DB, UI, forms, script

doc = revit.doc
uidoc = revit.uidoc
LOGGER = script.get_logger()

# ----------------------------------------------------------------------
# Helpers & Color Brushes
# ----------------------------------------------------------------------
_bc = ColorConverter()

def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent

# Badges & Text Brushes
BRUSH_CORRUPT_BG = make_brush("#FEF2F2")
BRUSH_CORRUPT_FG = make_brush("#DC2626")

BRUSH_PASS_BG = make_brush("#F0FDF4")
BRUSH_PASS_FG = make_brush("#16A34A")

BRUSH_INPLACE_BG = make_brush("#FFFBEB")
BRUSH_INPLACE_FG = make_brush("#D97706")

BRUSH_SYSTEM_BG = make_brush("#F1F5F9")
BRUSH_SYSTEM_FG = make_brush("#64748B")

BRUSH_INST_ACTIVE_BG = make_brush("#EFF6FF")
BRUSH_INST_ACTIVE_FG = make_brush("#0284C7")

BRUSH_INST_ZERO_BG = make_brush("#F1F5F9")
BRUSH_INST_ZERO_FG = make_brush("#64748B")

BRUSH_FILTER_ACTIVE_BG = make_brush("#1B365D")
BRUSH_FILTER_ACTIVE_FG = Brushes.White
BRUSH_FILTER_INACTIVE_BG = make_brush("#F1F5F9")

def get_id_value(eid):
    if not eid:
        return -1
    if hasattr(eid, "Value"):
        return eid.Value
    elif hasattr(eid, "IntegerValue"):
        return eid.IntegerValue
    try:
        return int(eid)
    except Exception:
        return -1

def make_element_id(val):
    try:
        return DB.ElementId(System.Int64(val))
    except Exception:
        try:
            return DB.ElementId(System.Int32(val))
        except Exception:
            return DB.ElementId(int(val))

# ----------------------------------------------------------------------
# Data Item Model for DataGrid
# ----------------------------------------------------------------------
class FamilyHealthItem(object):
    """Presentation data model representing one audited family."""
    def __init__(self, family, status, message, instance_count=0):
        self.IsSelected = False
        self.Family = family
        self.FamilyName = family.Name if hasattr(family, "Name") and family.Name else "<Unnamed Family>"
        
        cat = family.FamilyCategory
        self.CategoryName = cat.Name if cat else "<No Category>"
        
        self.IdVal = get_id_value(family.Id)
        self.IdStr = str(self.IdVal)
        
        self.Status = status  # CORRUPT, PASS, IN_PLACE, SYSTEM
        self.Message = message
        self.InstanceCount = instance_count
        
        self._setup_display()

    def _setup_display(self):
        # 1. Status Badges
        if self.Status == "CORRUPT":
            self.StatusText = "❌ เสียหาย"
            self.StatusBg = BRUSH_CORRUPT_BG
            self.StatusFg = BRUSH_CORRUPT_FG
            self.MessageFg = BRUSH_CORRUPT_FG
        elif self.Status == "PASS":
            self.StatusText = "✅ สมบูรณ์"
            self.StatusBg = BRUSH_PASS_BG
            self.StatusFg = BRUSH_PASS_FG
            self.MessageFg = make_brush("#334155")
        elif self.Status == "IN_PLACE":
            self.StatusText = "⚠️ In-Place"
            self.StatusBg = BRUSH_INPLACE_BG
            self.StatusFg = BRUSH_INPLACE_FG
            self.MessageFg = BRUSH_INPLACE_FG
        else:  # SYSTEM
            self.StatusText = "⚙️ System"
            self.StatusBg = BRUSH_SYSTEM_BG
            self.StatusFg = BRUSH_SYSTEM_FG
            self.MessageFg = BRUSH_SYSTEM_FG

        # 2. Instance Usage Badge
        if self.InstanceCount > 0:
            self.InstanceText = "{} ชิ้น (ในโมเดล)".format(self.InstanceCount)
            self.InstanceBg = BRUSH_INST_ACTIVE_BG
            self.InstanceFg = BRUSH_INST_ACTIVE_FG
        else:
            self.InstanceText = "0 ชิ้น (ไม่ได้ใช้)"
            self.InstanceBg = BRUSH_INST_ZERO_BG
            self.InstanceFg = BRUSH_INST_ZERO_FG

# ----------------------------------------------------------------------
# Modeless External Event Handler
# ----------------------------------------------------------------------
class RevitAsyncActionHandler(IExternalEventHandler):
    """Safely executes Revit document operations from modeless WPF window."""
    def __init__(self):
        self.action = None
        self.owner = None

    def Execute(self, ui_application):
        try:
            if self.action:
                self.action(ui_application)
        except Exception:
            if self.owner:
                self.owner.is_scanning = False
                self.owner.cancel_requested = False
                self.owner.btn_cancel_scan.Visibility = WpfVisibility.Collapsed
                self.owner.set_busy(False)
            forms.alert(traceback.format_exc(), title="Family Health Error")
        finally:
            self.action = None
            if self.owner and not self.owner.is_scanning:
                self.owner.set_busy(False)

    def GetName(self):
        return "Family Health Revit Action"

# ----------------------------------------------------------------------
# Main Form Controller
# ----------------------------------------------------------------------
class FamilyHealthForm(object):
    """Modeless GUI Controller for Family Health & Corruption Auditor."""
    def __init__(self, document, ui_document, xaml_path):
        self.doc = document
        self.uidoc = ui_document
        self.all_items = []
        self.current_filter = "ALL"
        self.cancel_requested = False
        self.is_scanning = False
        self._scan_families = []
        self._scan_index = 0
        self._inst_map = {}
        self._batch_size = 10
        self._scan_log_path = os.path.join(tempfile.gettempdir(), "PyMole_FamilyCheck_LastScan.log")

        # Load XAML
        with codecs.open(xaml_path, "r", "utf-8") as f:
            xaml_text = f.read()
        self.window = XamlReader.Parse(xaml_text)

        # Modeless external event
        self.revit_handler = RevitAsyncActionHandler()
        self.revit_handler.owner = self
        self.revit_event = ExternalEvent.Create(self.revit_handler)

        # Timer to schedule next batch cleanly outside ExternalEvent.Execute
        self._batch_timer = DispatcherTimer()
        self._batch_timer.Interval = System.TimeSpan.FromMilliseconds(15)
        self._batch_timer.Tick += self._on_batch_timer_tick

        self._bind_controls()
        self._bind_events()
        self.window.Closed += self._on_window_closed

    def _bind_controls(self):
        # DataGrid
        self.grid_families = self.window.FindName("grid_families")
        
        # KPI Cards
        self.lbl_kpi_total = self.window.FindName("lbl_kpi_total")
        self.lbl_kpi_corrupt = self.window.FindName("lbl_kpi_corrupt")
        self.lbl_kpi_passed = self.window.FindName("lbl_kpi_passed")
        self.lbl_kpi_skipped = self.window.FindName("lbl_kpi_skipped")

        # Progress
        self.lbl_progress_status = self.window.FindName("lbl_progress_status")
        self.pb_scan = self.window.FindName("pb_scan")
        self.btn_cancel_scan = self.window.FindName("btn_cancel_scan")

        # Search & Filters
        self.txt_search = self.window.FindName("txt_search")
        self.lbl_search_hint = self.window.FindName("lbl_search_hint")
        self.btn_clear_search = self.window.FindName("btn_clear_search")
        self.lbl_showing_count = self.window.FindName("lbl_showing_count")

        self.btn_filter_all = self.window.FindName("btn_filter_all")
        self.btn_filter_corrupt = self.window.FindName("btn_filter_corrupt")
        self.btn_filter_unused_corrupt = self.window.FindName("btn_filter_unused_corrupt")
        self.btn_filter_passed = self.window.FindName("btn_filter_passed")
        self.btn_filter_skipped = self.window.FindName("btn_filter_skipped")

        # Actions
        self.btn_select_model = self.window.FindName("btn_select_model")
        self.btn_purge_corrupt = self.window.FindName("btn_purge_corrupt")
        self.btn_export_csv = self.window.FindName("btn_export_csv")
        self.btn_start_scan = self.window.FindName("btn_start_scan")
        self.btn_close = self.window.FindName("btn_close")

    def _bind_events(self):
        self.btn_close.Click += lambda s, e: self.window.Close()
        self.btn_start_scan.Click += lambda s, e: self.start_audit()
        self.btn_cancel_scan.Click += lambda s, e: self.cancel_audit()

        # Search events
        self.txt_search.TextChanged += self._on_search_text_changed
        self.btn_clear_search.Click += self._on_clear_search

        # Filter buttons
        self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        self.btn_filter_corrupt.Click += lambda s, e: self.set_filter("CORRUPT")
        self.btn_filter_unused_corrupt.Click += lambda s, e: self.set_filter("UNUSED_CORRUPT")
        self.btn_filter_passed.Click += lambda s, e: self.set_filter("PASSED")
        self.btn_filter_skipped.Click += lambda s, e: self.set_filter("SKIPPED")

        # Footer Actions
        self.btn_select_model.Click += lambda s, e: self.run_select_instances()
        self.btn_purge_corrupt.Click += lambda s, e: self.run_purge_corrupt()
        self.btn_export_csv.Click += lambda s, e: self.export_to_csv()

    def show(self):
        self.window.Show()
        # Initial fast scan of count
        self._initial_count_check()

    def set_busy(self, is_busy):
        self.btn_start_scan.IsEnabled = not is_busy
        self.btn_select_model.IsEnabled = not is_busy
        self.btn_purge_corrupt.IsEnabled = not is_busy
        self.btn_export_csv.IsEnabled = not is_busy

    def _initial_count_check(self):
        try:
            total_fams = DB.FilteredElementCollector(self.doc).OfClass(DB.Family).GetElementCount()
            self.lbl_kpi_total.Text = str(total_fams)
            self.lbl_progress_status.Text = "ตรวจพบ {} Families ในโครงการ พร้อมเริ่มสแกน".format(total_fams)
        except Exception:
            pass

    def _on_window_closed(self, sender, args):
        self.cancel_requested = True
        try:
            self._batch_timer.Stop()
        except Exception:
            pass
        if self in OPEN_FORMS:
            OPEN_FORMS.remove(self)

    def _on_batch_timer_tick(self, sender, args):
        self._batch_timer.Stop()
        if self.is_scanning and not self.cancel_requested:
            self.revit_handler.action = self._scan_next_batch
            self.revit_event.Raise()

    # ------------------------------------------------------------------
    # Audit Execution (Chunked ExternalEvent - Revit Thread Safe)
    # ------------------------------------------------------------------
    def cancel_audit(self):
        if self.is_scanning:
            self.cancel_requested = True
            self.lbl_progress_status.Text = "กำลังหยุดการสแกน..."

    def start_audit(self):
        if self.is_scanning:
            return

        self.is_scanning = True
        self.cancel_requested = False
        self._scan_families = []
        self._scan_index = 0
        self._inst_map = {}
        self.all_items = []
        self.set_busy(True)
        self.btn_cancel_scan.Visibility = WpfVisibility.Visible
        self.pb_scan.Value = 0
        self.lbl_progress_status.Text = "กำลังเตรียมข้อมูล Family ในโครงการ..."

        # Run inside valid Revit API ExternalEvent context (never call EditFamily from raw WPF click!)
        self.revit_handler.action = self._scan_next_batch
        self.revit_event.Raise()

    def _write_scan_log(self, text):
        try:
            with codecs.open(self._scan_log_path, "a", "utf-8") as lf:
                lf.write(text + "\n")
        except Exception:
            pass

    def _scan_next_batch(self, ui_app):
        try:
            # First batch: collect families & build instance usage map
            if self._scan_index == 0 and not self._scan_families:
                try:
                    if os.path.exists(self._scan_log_path):
                        os.remove(self._scan_log_path)
                except Exception:
                    pass

                self._scan_families = list(
                    DB.FilteredElementCollector(self.doc).OfClass(DB.Family).ToElements()
                )
                if not self._scan_families:
                    self._finish_scan(cancelled=False, empty=True)
                    return

                self._inst_map = {}
                try:
                    inst_col = (
                        DB.FilteredElementCollector(self.doc)
                        .OfClass(DB.FamilyInstance)
                        .WhereElementIsNotElementType()
                    )
                    for inst in inst_col:
                        try:
                            sym = inst.Symbol
                            if sym and sym.Family:
                                fid = get_id_value(sym.Family.Id)
                                self._inst_map[fid] = self._inst_map.get(fid, 0) + 1
                        except Exception:
                            pass
                except Exception:
                    pass

            total = len(self._scan_families)
            end_idx = min(self._scan_index + self._batch_size, total)

            for idx in range(self._scan_index, end_idx):
                if self.cancel_requested:
                    break

                fam = self._scan_families[idx]
                if fam is None or not fam.IsValidObject:
                    continue

                fid = get_id_value(fam.Id)
                fname = fam.Name if hasattr(fam, "Name") and fam.Name else "<Unnamed>"
                inst_count = self._inst_map.get(fid, 0)

                # 1. Pre-filter In-Place
                if fam.IsInPlace:
                    item = FamilyHealthItem(
                        fam, "IN_PLACE",
                        "Model In-Place (เป็นองค์ประกอบเฉพาะที่ ไม่สามารถเปิดแก้ไขแบบ Family ปกติได้)",
                        instance_count=inst_count
                    )
                # 2. Pre-filter Uneditable / System
                elif not fam.IsEditable:
                    item = FamilyHealthItem(
                        fam, "SYSTEM",
                        "System / Internal Component (ฝังอยู่ในระบบของ Revit ไม่สามารถเปิดไฟล์แยกได้)",
                        instance_count=inst_count
                    )
                # 3. Standard Loadable Family -> Deep Health Check (valid ExternalEvent context)
                else:
                    self._write_scan_log("TRY\t{}\t{}".format(fid, fname))
                    fam_doc = None
                    try:
                        fam_doc = self.doc.EditFamily(fam)
                        if fam_doc:
                            item = FamilyHealthItem(
                                fam, "PASS",
                                "สมบูรณ์ (เปิดและอ่านข้อมูลสำเร็จ)",
                                instance_count=inst_count
                            )
                        else:
                            item = FamilyHealthItem(
                                fam, "CORRUPT",
                                "ไม่สามารถโหลดข้อมูลได้ (Revit ส่งคืนค่าว่าง)",
                                instance_count=inst_count
                            )
                    except Exception as ex:
                        err_line = str(ex).split("\n")[0].strip()
                        item = FamilyHealthItem(
                            fam, "CORRUPT",
                            "เปิดแก้ไขไม่ได้: {}".format(err_line),
                            instance_count=inst_count
                        )
                    finally:
                        if fam_doc is not None:
                            try:
                                fam_doc.Close(False)
                            except Exception:
                                pass

                self.all_items.append(item)

            self._scan_index = end_idx

            # Update Progress & live KPI/Grid after each batch
            pct = int((self._scan_index * 100.0) / total) if total > 0 else 100
            self.pb_scan.Value = pct
            last_name = ""
            if self.all_items:
                last_name = self.all_items[-1].FamilyName
            self.lbl_progress_status.Text = "กำลังตรวจสอบ ({}/{}): {}".format(
                self._scan_index, total, last_name
            )
            self.apply_filter()

            # Schedule next batch or finish
            if self.cancel_requested:
                self._finish_scan(cancelled=True)
            elif self._scan_index < total:
                self._batch_timer.Start()
            else:
                self._finish_scan(cancelled=False)

        except Exception as e:
            self._finish_scan(cancelled=False, error_msg=str(e))

    def _finish_scan(self, cancelled=False, empty=False, error_msg=None):
        try:
            self._batch_timer.Stop()
        except Exception:
            pass

        total = len(self._scan_families)
        if empty:
            self.lbl_progress_status.Text = "ไม่พบ Family ในโครงการนี้"
            forms.alert("ไม่พบ Family ในโครงการนี้", title="Family Health")
        elif error_msg:
            self.lbl_progress_status.Text = "เกิดข้อผิดพลาดระหว่างสแกน"
            forms.alert("เกิดข้อผิดพลาดระหว่างสแกน: {}".format(error_msg), title="Family Health Error")
        elif cancelled:
            self.lbl_progress_status.Text = "หยุดการสแกนแล้ว (ตรวจไปแล้ว {} / {} รายการ)".format(
                len(self.all_items), total
            )
        else:
            self.pb_scan.Value = 100
            self.lbl_progress_status.Text = "การตรวจสอบเสร็จสมบูรณ์ ทั้งหมด {} รายการ".format(total)

        self.is_scanning = False
        self.cancel_requested = False
        self.set_busy(False)
        self.btn_cancel_scan.Visibility = WpfVisibility.Collapsed
        self.apply_filter()

    # ------------------------------------------------------------------
    # Filtering & UI Rendering
    # ------------------------------------------------------------------
    def set_filter(self, filter_mode):
        self.current_filter = filter_mode
        self._update_filter_button_styles()
        self.apply_filter()

    def _update_filter_button_styles(self):
        btns = [
            (self.btn_filter_all, "ALL"),
            (self.btn_filter_corrupt, "CORRUPT"),
            (self.btn_filter_unused_corrupt, "UNUSED_CORRUPT"),
            (self.btn_filter_passed, "PASSED"),
            (self.btn_filter_skipped, "SKIPPED"),
        ]
        for btn, mode in btns:
            if mode == self.current_filter:
                btn.Background = BRUSH_FILTER_ACTIVE_BG
                btn.Foreground = BRUSH_FILTER_ACTIVE_FG
            else:
                btn.Background = BRUSH_FILTER_INACTIVE_BG
                if mode == "CORRUPT" or mode == "UNUSED_CORRUPT":
                    btn.Foreground = BRUSH_CORRUPT_FG
                elif mode == "PASSED":
                    btn.Foreground = BRUSH_PASS_FG
                elif mode == "SKIPPED":
                    btn.Foreground = BRUSH_INPLACE_FG
                else:
                    btn.Foreground = make_brush("#334155")

    def _on_search_text_changed(self, sender, args):
        query = self.txt_search.Text.strip()
        self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible
        self.btn_clear_search.Visibility = WpfVisibility.Visible if query else WpfVisibility.Collapsed
        self.apply_filter()

    def _on_clear_search(self, sender, args):
        self.txt_search.Text = ""
        self.lbl_search_hint.Visibility = WpfVisibility.Visible
        self.btn_clear_search.Visibility = WpfVisibility.Collapsed
        self.apply_filter()

    def apply_filter(self):
        query = self.txt_search.Text.strip().lower()

        # Update KPI Summary
        c_corrupt = 0
        c_unused_corrupt = 0
        c_passed = 0
        c_skipped = 0

        for item in self.all_items:
            if item.Status == "CORRUPT":
                c_corrupt += 1
                if item.InstanceCount == 0:
                    c_unused_corrupt += 1
            elif item.Status == "PASS":
                c_passed += 1
            elif item.Status in ["IN_PLACE", "SYSTEM"]:
                c_skipped += 1

        self.lbl_kpi_total.Text = str(len(self.all_items))
        self.lbl_kpi_corrupt.Text = str(c_corrupt)
        self.lbl_kpi_passed.Text = str(c_passed)
        self.lbl_kpi_skipped.Text = str(c_skipped)

        self.btn_filter_all.Content = "ทั้งหมด ({})".format(len(self.all_items))
        self.btn_filter_corrupt.Content = "❌ เสียหาย ({})".format(c_corrupt)
        self.btn_filter_unused_corrupt.Content = "🗑️ เสีย & ไม่ได้ใช้ ({})".format(c_unused_corrupt)
        self.btn_filter_passed.Content = "✅ สมบูรณ์ ({})".format(c_passed)
        self.btn_filter_skipped.Content = "⚠️ ข้าม ({})".format(c_skipped)

        # Filter items
        filtered = []
        for item in self.all_items:
            # 1. Status Filter
            if self.current_filter == "CORRUPT" and item.Status != "CORRUPT":
                continue
            elif self.current_filter == "UNUSED_CORRUPT" and not (item.Status == "CORRUPT" and item.InstanceCount == 0):
                continue
            elif self.current_filter == "PASSED" and item.Status != "PASS":
                continue
            elif self.current_filter == "SKIPPED" and item.Status not in ["IN_PLACE", "SYSTEM"]:
                continue

            # 2. Text Search
            if query:
                text_match = (
                    query in item.FamilyName.lower() or
                    query in item.CategoryName.lower() or
                    query in item.IdStr.lower() or
                    query in item.Message.lower()
                )
                if not text_match:
                    continue

            filtered.append(item)

        self.grid_families.ItemsSource = filtered
        self.lbl_showing_count.Text = "แสดง {} / {} รายการ".format(len(filtered), len(self.all_items))

    # ------------------------------------------------------------------
    # Action: Select in Model
    # ------------------------------------------------------------------
    def run_select_instances(self):
        selected_item = self.grid_families.SelectedItem
        if not selected_item:
            forms.alert("กรุณาคลิกเลือก Family ในตารางที่ต้องการค้นหาในโมเดล", title="Select in Model")
            return

        def _action(ui_app):
            try:
                sym_ids = list(selected_item.Family.GetFamilySymbolIds())
                if not sym_ids:
                    forms.alert("Family นี้ไม่มี Symbol Type ในโครงการ", title="Select in Model")
                    return

                # Find instances
                found_ids = []
                collector = DB.FilteredElementCollector(self.doc).OfClass(DB.FamilyInstance).WhereElementIsNotElementType()
                for inst in collector:
                    if inst.GetTypeId() in sym_ids:
                        found_ids.append(inst.Id)

                if not found_ids:
                    forms.alert(
                        "ไม่พบชิ้นงานของ Family '{}' ที่ถูกวางอยู่ในโมเดล\n(Instance Count = 0)".format(
                            selected_item.FamilyName
                        ),
                        title="Select in Model"
                    )
                    return

                # Select and Show in Revit
                elem_list = ClrList[DB.ElementId](found_ids)
                self.uidoc.Selection.SetElementIds(elem_list)
                self.uidoc.ShowElements(found_ids[0])

                forms.alert(
                    "พบ {} ชิ้นงานในโมเดล!\nทำการเลือก (Select) และซูมไปยังชิ้นงานให้เรียบร้อยแล้ว".format(len(found_ids)),
                    title="Select in Model"
                )
            except Exception as e:
                forms.alert("เกิดข้อผิดพลาดในการเลือกชิ้นงาน: {}".format(e), title="Select in Model Error")

        self.revit_handler.action = _action
        self.revit_event.Raise()

    # ------------------------------------------------------------------
    # Action: Purge Unused Corrupt Families
    # ------------------------------------------------------------------
    def run_purge_corrupt(self):
        # Targets: Corrupted families with 0 instances
        # Check if user checked any rows, otherwise target all unused corrupt in the project
        checked_items = [it for it in self.all_items if it.IsSelected and it.Status == "CORRUPT" and it.InstanceCount == 0]
        if not checked_items:
            checked_items = [it for it in self.all_items if it.Status == "CORRUPT" and it.InstanceCount == 0]

        if not checked_items:
            forms.alert(
                "ไม่พบ Family ที่เสียหายและ 'ไม่ได้ถูกใช้งาน' (Instance = 0) ในโครงการ\n\n"
                "หมายเหตุ: หาก Family ที่เสียหายมีชิ้นงานวางอยู่ในโมเดล (Instance > 0) "
                "กรุณาใช้ปุ่ม 'ซูมเลือกในโมเดล' เพื่อ Swap เปลี่ยนเป็น Family อื่นก่อนลบ",
                title="Purge Corrupt Families"
            )
            return

        msg = (
            "พบ Family ที่เสียหายและไม่ได้ใช้งาน (Unused Corrupted) จำนวน {} รายการ\n\n"
            "คุณต้องการลบ Family เหล่านี้ออกจากโครงการทันทีหรือไม่?\n"
            "(การลบนี้ปลอดภัยเนื่องจากไม่มีชิ้นงานวางอยู่ในโมเดล)".format(len(checked_items))
        )
        if not forms.alert(msg, title="ยืนยันการลบ Family", yes=True, no=True):
            return

        def _action(ui_app):
            try:
                deleted_names = []
                with revit.Transaction("P13 Purge Corrupt Families"):
                    for it in checked_items:
                        try:
                            self.doc.Delete(it.Family.Id)
                            deleted_names.append(it.FamilyName)
                        except Exception as ex:
                            LOGGER.warning("Could not delete family {}: {}".format(it.FamilyName, ex))

                forms.alert(
                    "ลบ Family ที่เสียหายออกจากโครงการสำเร็จ {} รายการ!".format(len(deleted_names)),
                    title="Purge Success"
                )
                # Re-run scan to update list
                self.start_audit()
            except Exception as e:
                forms.alert("เกิดข้อผิดพลาดในการลบ Family: {}".format(e), title="Purge Error")

        self.revit_handler.action = _action
        self.revit_event.Raise()

    # ------------------------------------------------------------------
    # Action: Export to CSV
    # ------------------------------------------------------------------
    def export_to_csv(self):
        if not self.all_items:
            forms.alert("ยังไม่มีข้อมูลผลการตรวจสอบ กรุณากด 'เริ่มสแกนโครงการ' ก่อนส่งออก", title="Export CSV")
            return

        sfd = SaveFileDialog()
        sfd.Filter = "CSV UTF-8 (Comma delimited) (*.csv)|*.csv"
        sfd.FileName = "Family_Health_Audit_Report.csv"
        sfd.Title = "บันทึกรายงานผลการตรวจสอบ Family"

        if sfd.ShowDialog() != DialogResult.OK:
            return

        export_path = sfd.FileName
        try:
            with codecs.open(export_path, "w", "utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Family Name",
                    "Category",
                    "Element ID",
                    "Status",
                    "Instance Count",
                    "Message / Details"
                ])
                for it in self.all_items:
                    writer.writerow([
                        it.FamilyName,
                        it.CategoryName,
                        it.IdStr,
                        it.Status,
                        it.InstanceCount,
                        it.Message
                    ])

            forms.alert(
                "ส่งออกรายงานสำเร็จ {} รายการ!\nบันทึกที่:\n{}".format(len(self.all_items), export_path),
                title="Export Completed"
            )
        except Exception as e:
            forms.alert("ไม่สามารถบันทึกไฟล์ได้: {}".format(e), title="Export CSV Error")

# ----------------------------------------------------------------------
# Main Entry Point
# ----------------------------------------------------------------------
OPEN_FORMS = []

def main():
    if not doc:
        forms.alert("ไม่พบไฟล์เอกสาร Revit ที่เปิดใช้งานอยู่", title="Family Health", exitscript=True)
        return

    # Locate ui.xaml
    xaml_path = script.get_bundle_file("ui.xaml")
    if not xaml_path or not os.path.exists(xaml_path):
        bundle_dir = os.path.dirname(__file__) if "__file__" in globals() and __file__ else ""
        if bundle_dir:
            alt = os.path.join(bundle_dir, "ui.xaml")
            if os.path.exists(alt):
                xaml_path = alt

    if not xaml_path or not os.path.exists(xaml_path):
        forms.alert("ไม่พบไฟล์ ui.xaml สำหรับแสดงผล", title="Family Health Error", exitscript=True)
        return

    # If already open, bring to front
    for f in OPEN_FORMS:
        try:
            f.window.Activate()
            return
        except Exception:
            pass

    form = FamilyHealthForm(doc, uidoc, xaml_path)
    OPEN_FORMS.append(form)
    form.show()

if __name__ == "__main__":
    main()
