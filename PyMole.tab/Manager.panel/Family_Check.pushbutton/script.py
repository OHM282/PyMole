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
import zipfile
import tempfile
import traceback
from xml.sax.saxutils import escape as xml_escape
import System
import clr

# Load WPF and WinForms assemblies
try:
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("PresentationFramework")
    clr.AddReference("PresentationCore")
    clr.AddReference("WindowsBase")
    from System.Drawing import Size as DrawingSize, Bitmap as DrawingBitmap, Graphics, Color as DrawingColor
    from System.Drawing.Imaging import ImageFormat
    from System.IO import MemoryStream
    from System.Windows.Forms import (
        SaveFileDialog,
        DialogResult,
    )
    from System.Windows.Markup import XamlReader
    from System.Windows.Media import Brushes, ColorConverter
    from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption
    from System.Windows.Data import ListCollectionView, PropertyGroupDescription
    from System.Windows.Threading import DispatcherPriority
    from System.Windows import Visibility as WpfVisibility
    from System.Collections.Generic import List as ClrList
except Exception as e:
    pass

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

_PREVIEW_SIZE = DrawingSize(320, 320)

def get_family_types(document, family):
    """Return sorted list of (symbol_id, type_name) tuples for a Family."""
    results = []
    try:
        sym_ids = family.GetFamilySymbolIds()
        if sym_ids:
            for sid in sym_ids:
                sym = document.GetElement(sid)
                if sym is None:
                    continue
                tname = None
                try:
                    p = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                    if p and p.HasValue:
                        tname = p.AsString()
                except Exception:
                    pass
                if not tname:
                    try:
                        p = sym.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
                        if p and p.HasValue:
                            tname = p.AsString()
                    except Exception:
                        pass
                if not tname:
                    try:
                        tname = DB.Element.Name.GetValue(sym)
                    except Exception:
                        pass
                results.append((sid, tname if tname else "<Unnamed Type>"))
    except Exception:
        pass
    results.sort(key=lambda pair: (pair[1] or "").lower())
    return results

def get_family_thumbnail(document, family):
    """Extract (frozen WPF BitmapImage, PNG bytes) on clean white background without leaking GDI handles."""
    try:
        sym_ids = family.GetFamilySymbolIds()
        if not sym_ids or sym_ids.Count == 0:
            return None, None
        for sid in sym_ids:
            sym = document.GetElement(sid)
            if sym is None:
                continue
            bmp = None
            white_bmp = None
            gfx = None
            ms = None
            try:
                bmp = sym.GetPreviewImage(_PREVIEW_SIZE)
                if bmp is None:
                    continue
                # Composite onto clean white background so transparent/dark pixels render clearly in Excel
                white_bmp = DrawingBitmap(bmp.Width, bmp.Height)
                gfx = Graphics.FromImage(white_bmp)
                gfx.Clear(DrawingColor.White)
                gfx.DrawImage(bmp, 0, 0, bmp.Width, bmp.Height)
                gfx.Dispose()
                gfx = None

                ms = MemoryStream()
                white_bmp.Save(ms, ImageFormat.Png)
                png_bytes = bytes(bytearray(ms.ToArray()))
                ms.Position = 0
                bi = BitmapImage()
                bi.BeginInit()
                bi.CacheOption = BitmapCacheOption.OnLoad
                bi.StreamSource = ms
                bi.EndInit()
                bi.Freeze()
                return bi, png_bytes
            except Exception:
                continue
            finally:
                for res in (ms, gfx, white_bmp, bmp):
                    if res is not None:
                        try:
                            res.Dispose()
                        except Exception:
                            pass
    except Exception:
        pass
    return None, None

# ----------------------------------------------------------------------
# Data Item Model for DataGrid
# ----------------------------------------------------------------------
class FamilyHealthItem(object):
    """Presentation data model representing one Type row grouped under its parent Family."""
    def __init__(self, family, status, message, instance_count=0, thumbnail=None, png_bytes=None,
                 type_name="-", symbol_id=None, family_total_instances=0):
        self.IsSelected = False
        self.Family = family
        self.FamilyName = family.Name if hasattr(family, "Name") and family.Name else "<Unnamed Family>"
        self.TypeName = type_name if type_name else "-"
        self.SymbolId = symbol_id
        
        cat = family.FamilyCategory
        self.CategoryName = cat.Name if cat else "<No Category>"
        
        self.IdVal = get_id_value(family.Id)
        self.IdStr = str(self.IdVal)
        
        self.Status = status  # CORRUPT, PASS, IN_PLACE, SYSTEM
        self.Message = message
        self.InstanceCount = instance_count
        self.FamilyTotalInstances = family_total_instances
        self.Thumbnail = thumbnail
        self.ThumbnailPngBytes = png_bytes
        self.ThumbnailVisibility = WpfVisibility.Visible if thumbnail is not None else WpfVisibility.Collapsed
        self.NoThumbVisibility = WpfVisibility.Collapsed if thumbnail is not None else WpfVisibility.Visible
        
        self._setup_display()
        self.FamilyGroupHeader = "{}  |  {}  [{}]  (รวม {} ชิ้น)".format(
            self.StatusText, self.FamilyName, self.CategoryName, self.FamilyTotalInstances
        )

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
# Main Form Controller (Modal ShowDialog - Native Revit API Context)
# ----------------------------------------------------------------------
class FamilyHealthForm(object):
    """Modal GUI Controller for Family Health & Corruption Auditor.
    Runs inside IExternalCommand.Execute context directly (no ExternalEvent / DoEvents crash).
    """
    def __init__(self, document, ui_document, xaml_path):
        self.doc = document
        self.uidoc = ui_document
        self.all_items = []
        self.current_filter = "ALL"
        self.cancel_requested = False
        self.is_scanning = False
        self._scan_log_path = os.path.join(tempfile.gettempdir(), "PyMole_FamilyCheck_LastScan.log")

        # Load XAML
        with codecs.open(xaml_path, "r", "utf-8") as f:
            xaml_text = f.read()
        self.window = XamlReader.Parse(xaml_text)

        self._bind_controls()
        self._bind_events()

    def _refresh_ui(self):
        """Force WPF to render progress updates without pumping WinForms/Revit input messages."""
        try:
            self.window.Dispatcher.Invoke(
                DispatcherPriority.Render,
                System.Action(lambda: None)
            )
        except Exception:
            pass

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
        # Initial fast scan of count before showing modal dialog
        self._initial_count_check()
        self.window.ShowDialog()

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

    # ------------------------------------------------------------------
    # Audit Execution (Direct Modal IExternalCommand Context - Crash Safe)
    # ------------------------------------------------------------------
    def cancel_audit(self):
        if self.is_scanning:
            self.cancel_requested = True
            self.lbl_progress_status.Text = "กำลังหยุดการสแกน..."

    def _write_scan_log(self, text):
        try:
            with codecs.open(self._scan_log_path, "a", "utf-8") as lf:
                lf.write(text + "\n")
                lf.flush()
        except Exception:
            pass

    def start_audit(self):
        if self.is_scanning:
            return

        self.is_scanning = True
        self.cancel_requested = False
        self.all_items = []
        self.set_busy(True)
        self.pb_scan.Value = 0
        self.lbl_progress_status.Text = "กำลังเตรียมข้อมูล Family ในโครงการ..."
        self._refresh_ui()

        try:
            try:
                if os.path.exists(self._scan_log_path):
                    os.remove(self._scan_log_path)
            except Exception:
                pass
            self._write_scan_log("START_AUDIT")

            all_fams = list(
                DB.FilteredElementCollector(self.doc).OfClass(DB.Family).ToElements()
            )
            total = len(all_fams)
            self._write_scan_log("TOTAL_FAMILIES\t{}".format(total))

            if total == 0:
                self.lbl_progress_status.Text = "ไม่พบ Family ในโครงการนี้"
                forms.alert("ไม่พบ Family ในโครงการนี้", title="Family Health")
                return

            self.lbl_progress_status.Text = "กำลังนับจำนวนชิ้นงานที่วางในโมเดล..."
            self._refresh_ui()

            fam_inst_map = {}
            sym_inst_map = {}
            try:
                inst_col = (
                    DB.FilteredElementCollector(self.doc)
                    .OfClass(DB.FamilyInstance)
                    .WhereElementIsNotElementType()
                )
                for inst in inst_col:
                    try:
                        sym = inst.Symbol
                        if sym:
                            sid_val = get_id_value(sym.Id)
                            sym_inst_map[sid_val] = sym_inst_map.get(sid_val, 0) + 1
                            if sym.Family:
                                fid = get_id_value(sym.Family.Id)
                                fam_inst_map[fid] = fam_inst_map.get(fid, 0) + 1
                    except Exception:
                        pass
            except Exception:
                pass
            self._write_scan_log("INST_MAP_READY\tfam={}\tsym={}".format(len(fam_inst_map), len(sym_inst_map)))

            for idx, fam in enumerate(all_fams):
                if self.cancel_requested:
                    break

                if fam is None or not fam.IsValidObject:
                    continue

                fid = get_id_value(fam.Id)
                fname = fam.Name if hasattr(fam, "Name") and fam.Name else "<Unnamed>"
                fam_total_inst = fam_inst_map.get(fid, 0)
                fam_types = get_family_types(self.doc, fam)

                # 1. Pre-filter In-Place
                if fam.IsInPlace:
                    status = "IN_PLACE"
                    msg = "Model In-Place (เป็นองค์ประกอบเฉพาะที่ ไม่สามารถเปิดแก้ไขแบบ Family ปกติได้)"
                    thumb, png_bytes = (None, None)
                # 2. Pre-filter Uneditable / System
                elif not fam.IsEditable:
                    status = "SYSTEM"
                    msg = "System / Internal Component (ฝังอยู่ในระบบของ Revit ไม่สามารถเปิดไฟล์แยกได้)"
                    thumb, png_bytes = (None, None)
                # 3. Standard Loadable Family -> Deep Health Check (once per Family)
                else:
                    self._write_scan_log("TRY\t{}\t{}".format(fid, fname))
                    fam_doc = None
                    status = "PASS"
                    msg = "สมบูรณ์ (เปิดและอ่านข้อมูลสำเร็จ)"
                    try:
                        fam_doc = self.doc.EditFamily(fam)
                        if fam_doc is None:
                            status = "CORRUPT"
                            msg = "ไม่สามารถโหลดข้อมูลได้ (Revit ส่งคืนค่าว่าง)"
                    except Exception as ex:
                        err_line = str(ex).split("\n")[0].strip()
                        status = "CORRUPT"
                        msg = "เปิดแก้ไขไม่ได้: {}".format(err_line)
                    finally:
                        if fam_doc is not None:
                            try:
                                fam_doc.Close(False)
                            except Exception:
                                pass

                    # Fetch thumbnail safely for all loadable families (once per Family)
                    thumb, png_bytes = get_family_thumbnail(self.doc, fam)

                # Emit 1 row per Type (grouped under parent Family)
                if fam_types:
                    for sid, tname in fam_types:
                        t_inst_count = sym_inst_map.get(get_id_value(sid), 0)
                        self.all_items.append(
                            FamilyHealthItem(
                                fam, status, msg,
                                instance_count=t_inst_count,
                                thumbnail=thumb,
                                png_bytes=png_bytes,
                                type_name=tname,
                                symbol_id=sid,
                                family_total_instances=fam_total_inst
                            )
                        )
                else:
                    self.all_items.append(
                        FamilyHealthItem(
                            fam, status, msg,
                            instance_count=fam_total_inst,
                            thumbnail=thumb,
                            png_bytes=png_bytes,
                            type_name="-",
                            symbol_id=None,
                            family_total_instances=fam_total_inst
                        )
                    )

                # Refresh progress bar smoothly without pumping WinForms DoEvents
                if idx % 5 == 0 or idx == total - 1:
                    pct = int(((idx + 1) * 100.0) / total)
                    self.pb_scan.Value = pct
                    self.lbl_progress_status.Text = "กำลังตรวจสอบ ({}/{}): {}".format(
                        idx + 1, total, fname
                    )
                    self._refresh_ui()

            self._write_scan_log("DONE\tfam={}\trows={}".format(total, len(self.all_items)))
            self.pb_scan.Value = 100
            self.lbl_progress_status.Text = "การตรวจสอบเสร็จสมบูรณ์ {} Families ({} Types)".format(
                total, len(self.all_items)
            )
            self.apply_filter()

        except Exception as e:
            self._write_scan_log("ERROR\t{}".format(e))
            forms.alert("เกิดข้อผิดพลาดระหว่างสแกน:\n{}".format(traceback.format_exc()), title="Family Health Error")
        finally:
            self.is_scanning = False
            self.cancel_requested = False
            self.set_busy(False)
            self.btn_cancel_scan.Visibility = WpfVisibility.Collapsed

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

        # Update KPI Summary (counted by unique Family ID so multi-type families are not double-counted)
        seen_fams = {}
        for item in self.all_items:
            if item.IdVal not in seen_fams:
                seen_fams[item.IdVal] = (item.Status, item.FamilyTotalInstances)

        c_total_fam = len(seen_fams)
        c_corrupt = 0
        c_unused_corrupt = 0
        c_passed = 0
        c_skipped = 0

        for st, fam_inst in seen_fams.values():
            if st == "CORRUPT":
                c_corrupt += 1
                if fam_inst == 0:
                    c_unused_corrupt += 1
            elif st == "PASS":
                c_passed += 1
            elif st in ["IN_PLACE", "SYSTEM"]:
                c_skipped += 1

        self.lbl_kpi_total.Text = str(c_total_fam)
        self.lbl_kpi_corrupt.Text = str(c_corrupt)
        self.lbl_kpi_passed.Text = str(c_passed)
        self.lbl_kpi_skipped.Text = str(c_skipped)

        self.btn_filter_all.Content = "ทั้งหมด ({})".format(c_total_fam)
        self.btn_filter_corrupt.Content = "❌ เสียหาย ({})".format(c_corrupt)
        self.btn_filter_unused_corrupt.Content = "🗑️ เสีย & ไม่ได้ใช้ ({})".format(c_unused_corrupt)
        self.btn_filter_passed.Content = "✅ สมบูรณ์ ({})".format(c_passed)
        self.btn_filter_skipped.Content = "⚠️ ข้าม ({})".format(c_skipped)

        # Filter Type rows
        filtered = []
        filtered_fams = set()
        for item in self.all_items:
            # 1. Status Filter
            if self.current_filter == "CORRUPT" and item.Status != "CORRUPT":
                continue
            elif self.current_filter == "UNUSED_CORRUPT" and not (item.Status == "CORRUPT" and item.FamilyTotalInstances == 0):
                continue
            elif self.current_filter == "PASSED" and item.Status != "PASS":
                continue
            elif self.current_filter == "SKIPPED" and item.Status not in ["IN_PLACE", "SYSTEM"]:
                continue

            # 2. Text Search
            if query:
                text_match = (
                    query in item.FamilyName.lower() or
                    query in item.TypeName.lower() or
                    query in item.CategoryName.lower() or
                    query in item.IdStr.lower() or
                    query in item.Message.lower()
                )
                if not text_match:
                    continue

            filtered.append(item)
            filtered_fams.add(item.IdVal)

        # Group rows by Family in DataGrid using ListCollectionView
        clr_items = ClrList[object]()
        for it in filtered:
            clr_items.Add(it)
        view = ListCollectionView(clr_items)
        view.GroupDescriptions.Add(PropertyGroupDescription("FamilyGroupHeader"))

        self.grid_families.ItemsSource = view
        self.lbl_showing_count.Text = "แสดง {} Types ({} Families)".format(len(filtered), len(filtered_fams))

    # ------------------------------------------------------------------
    # Action: Select in Model
    # ------------------------------------------------------------------
    def run_select_instances(self):
        selected_item = self.grid_families.SelectedItem
        if not selected_item:
            forms.alert("กรุณาคลิกเลือกแถว Type ในตารางที่ต้องการค้นหาในโมเดล", title="Select in Model")
            return

        try:
            if selected_item.SymbolId is not None:
                target_sym_ids = [selected_item.SymbolId]
                label = "{} : {}".format(selected_item.FamilyName, selected_item.TypeName)
            else:
                target_sym_ids = list(selected_item.Family.GetFamilySymbolIds())
                label = selected_item.FamilyName

            if not target_sym_ids:
                forms.alert("Family นี้ไม่มี Symbol Type ในโครงการ", title="Select in Model")
                return

            found_ids = []
            collector = DB.FilteredElementCollector(self.doc).OfClass(DB.FamilyInstance).WhereElementIsNotElementType()
            for inst in collector:
                if inst.GetTypeId() in target_sym_ids:
                    found_ids.append(inst.Id)

            if not found_ids:
                forms.alert(
                    "ไม่พบชิ้นงานของ '{}' ที่ถูกวางอยู่ในโมเดล\n(Instance Count = 0)".format(label),
                    title="Select in Model"
                )
                return

            elem_list = ClrList[DB.ElementId](found_ids)
            self.uidoc.Selection.SetElementIds(elem_list)
            self.uidoc.ShowElements(found_ids[0])
            self.window.Close()
        except Exception as e:
            forms.alert("เกิดข้อผิดพลาดในการเลือกชิ้นงาน: {}".format(e), title="Select in Model Error")

    # ------------------------------------------------------------------
    # Action: Purge Unused Corrupt Families
    # ------------------------------------------------------------------
    def run_purge_corrupt(self):
        # Deduplicate by Family ID and require FamilyTotalInstances == 0
        checked_fams = {}
        for it in self.all_items:
            if it.IsSelected and it.Status == "CORRUPT" and it.FamilyTotalInstances == 0:
                checked_fams[it.IdVal] = it
        if not checked_fams:
            for it in self.all_items:
                if it.Status == "CORRUPT" and it.FamilyTotalInstances == 0:
                    checked_fams[it.IdVal] = it

        checked_items = list(checked_fams.values())
        if not checked_items:
            forms.alert(
                "ไม่พบ Family ที่เสียหายและ 'ไม่ได้ถูกใช้งาน' (Instance = 0) ในโครงการ\n\n"
                "หมายเหตุ: หาก Family ที่เสียหายมีชิ้นงานวางอยู่ในโมเดล (Instance > 0) "
                "กรุณาใช้ปุ่ม 'ซูมเลือกในโมเดล' เพื่อ Swap เปลี่ยนเป็น Family อื่นก่อนลบ",
                title="Purge Corrupt Families"
            )
            return

        msg = (
            "พบ Family ที่เสียหายและไม่ได้ใช้งาน (Unused Corrupted) จำนวน {} Families\n\n"
            "คุณต้องการลบ Family เหล่านี้ออกจากโครงการทันทีหรือไม่?\n"
            "(การลบนี้ปลอดภัยเนื่องจากไม่มีชิ้นงานวางอยู่ในโมเดล)".format(len(checked_items))
        )
        if not forms.alert(msg, title="ยืนยันการลบ Family", yes=True, no=True):
            return

        try:
            deleted_names = []
            with revit.Transaction("PyMole Purge Corrupt Families"):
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
            self.start_audit()
        except Exception as e:
            forms.alert("เกิดข้อผิดพลาดในการลบ Family: {}".format(e), title="Purge Error")

    # ------------------------------------------------------------------
    # Action: Export to Excel (.xlsx with Embedded Images & Family Grouping) or CSV
    # ------------------------------------------------------------------
    def export_to_csv(self):
        if not self.all_items:
            forms.alert("ยังไม่มีข้อมูลผลการตรวจสอบ กรุณากด 'เริ่มสแกนโครงการ' ก่อนส่งออก", title="Export Report")
            return

        sfd = SaveFileDialog()
        sfd.Filter = "Excel Workbook with Images (*.xlsx)|*.xlsx|CSV UTF-8 (No Images) (*.csv)|*.csv"
        sfd.FileName = "Family_Health_Audit_Report.xlsx"
        sfd.Title = "บันทึกรายงานผลการตรวจสอบ Family"

        if sfd.ShowDialog() != DialogResult.OK:
            return

        export_path = sfd.FileName
        try:
            if export_path.lower().endswith(".csv"):
                with codecs.open(export_path, "w", "utf-8-sig") as f:
                    writer = csv.writer(f)
                    writer.writerow([
                        "Family Name",
                        "Type",
                        "Category",
                        "Element ID",
                        "Status",
                        "Type Instances",
                        "Family Total Instances",
                        "Message / Details"
                    ])
                    for it in self.all_items:
                        writer.writerow([
                            it.FamilyName,
                            it.TypeName,
                            it.CategoryName,
                            it.IdStr,
                            it.Status,
                            it.InstanceCount,
                            it.FamilyTotalInstances,
                            it.Message
                        ])
            else:
                export_items_to_xlsx(export_path, self.all_items)

            forms.alert(
                "ส่งออกรายงานสำเร็จ {} แถว!\nบันทึกที่:\n{}".format(len(self.all_items), export_path),
                title="Export Completed"
            )
        except Exception as e:
            forms.alert("ไม่สามารถบันทึกไฟล์ได้: {}\n{}".format(e, traceback.format_exc()), title="Export Error")


def _col_letter(idx_1based):
    """Convert 1-based column index to Excel column letters (1 -> A)."""
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _sanitize_xml_text(val):
    """Strip invalid XML 1.0 control characters and escape XML entities."""
    if val is None:
        return ""
    s = unicode(val) if sys.version_info[0] < 3 else str(val)
    cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", s)
    return xml_escape(cleaned)


def export_items_to_xlsx(filepath, items):
    """Write a native OpenXML .xlsx workbook with embedded PNG thumbnails in Column A."""
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>'
        '</Types>'
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Family Health" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )

    # Styles:
    # 0=Default, 1=Header, 2=CORRUPT, 3=PASS, 4=IN_PLACE, 5=SYSTEM, 6=Normal cell, 7=Centered cell
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="6">'
        '<font><sz val="11"/><name val="Segoe UI"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Segoe UI"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFDC2626"/><name val="Segoe UI"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF16A34A"/><name val="Segoe UI"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFD97706"/><name val="Segoe UI"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF64748B"/><name val="Segoe UI"/></font>'
        '</fonts>'
        '<fills count="7">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF2F2"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF0FDF4"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFBEB"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFE2E8F0"/></left>'
        '<right style="thin"><color rgb="FFE2E8F0"/></right>'
        '<top style="thin"><color rgb="FFE2E8F0"/></top>'
        '<bottom style="thin"><color rgb="FFE2E8F0"/></bottom>'
        '<diagonal/></border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="8">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="3" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="4" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="5" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '</cellXfs>'
        '</styleSheet>'
    )

    headers = ["Preview", "Status", "Family Name", "Type", "Category", "Element ID", "Instances", "Message / Details"]
    status_style_map = {"CORRUPT": 2, "PASS": 3, "IN_PLACE": 4, "SYSTEM": 5}

    row_xml_parts = []
    # Header row
    header_cells = []
    for c_idx, h in enumerate(headers, start=1):
        ref = "{}{}".format(_col_letter(c_idx), 1)
        header_cells.append('<c r="{}" s="1" t="inlineStr"><is><t>{}</t></is></c>'.format(ref, _sanitize_xml_text(h)))
    row_xml_parts.append('<row r="1" ht="28" customHeight="1">{}</row>'.format("".join(header_cells)))

    # Group contiguous rows belonging to the same Family (IdVal)
    groups = []
    for it in items:
        if groups and groups[-1][0].IdVal == it.IdVal:
            groups[-1].append(it)
        else:
            groups.append([it])

    drawing_anchors = []
    drawing_rels = []
    media_files = []
    merge_refs = []
    img_counter = 0
    current_excel_row = 2

    for grp in groups:
        start_row = current_excel_row
        n_rows = len(grp)
        end_row = start_row + n_rows - 1
        first_it = grp[0]
        st_style = status_style_map.get(first_it.Status, 5)
        has_img = bool(getattr(first_it, "ThumbnailPngBytes", None))

        # Distribute row height across group so merged image cell is at least 145pt tall
        if has_img:
            per_row_ht = max(26, int((145 + n_rows - 1) // n_rows))
        else:
            per_row_ht = 26

        for offset, it in enumerate(grp):
            r = start_row + offset
            t_str = getattr(it, "TypeName", "-") or "-"
            is_first = (offset == 0)

            if is_first:
                c_preview = '<c r="A{r}" s="7"/>'.format(r=r) if has_img else '<c r="A{r}" s="7" t="inlineStr"><is><t>2D / N/A</t></is></c>'.format(r=r)
                c_status = '<c r="B{r}" s="{s}" t="inlineStr"><is><t>{v}</t></is></c>'.format(
                    r=r, s=st_style, v=_sanitize_xml_text(it.Status)
                )
                c_name = '<c r="C{r}" s="6" t="inlineStr"><is><t>{v}</t></is></c>'.format(
                    r=r, v=_sanitize_xml_text(it.FamilyName)
                )
                c_cat = '<c r="E{r}" s="6" t="inlineStr"><is><t>{v}</t></is></c>'.format(
                    r=r, v=_sanitize_xml_text(it.CategoryName)
                )
                c_id = '<c r="F{r}" s="7"><v>{v}</v></c>'.format(r=r, v=int(it.IdVal))
                c_msg = '<c r="H{r}" s="6" t="inlineStr"><is><t>{v}</t></is></c>'.format(
                    r=r, v=_sanitize_xml_text(it.Message)
                )
            else:
                # Subsequent rows inside merged Family block carry matching borders/styles
                c_preview = '<c r="A{r}" s="7"/>'.format(r=r)
                c_status = '<c r="B{r}" s="{s}"/>'.format(r=r, s=st_style)
                c_name = '<c r="C{r}" s="6"/>'.format(r=r)
                c_cat = '<c r="E{r}" s="6"/>'.format(r=r)
                c_id = '<c r="F{r}" s="7"/>'.format(r=r)
                c_msg = '<c r="H{r}" s="6"/>'.format(r=r)

            # Type (Col D) & Type Instances (Col G) are ALWAYS per-row (never merged)
            c_type = '<c r="D{r}" s="6" t="inlineStr"><is><t>{v}</t></is></c>'.format(
                r=r, v=_sanitize_xml_text(t_str)
            )
            c_inst = '<c r="G{r}" s="7"><v>{v}</v></c>'.format(r=r, v=int(it.InstanceCount))

            row_xml_parts.append(
                '<row r="{r}" ht="{ht}" customHeight="1">{cells}</row>'.format(
                    r=r,
                    ht=per_row_ht,
                    cells="".join([c_preview, c_status, c_name, c_type, c_cat, c_id, c_inst, c_msg])
                )
            )

        # Merge Family-level columns when Family has multiple Types
        if n_rows > 1:
            for col_let in ("A", "B", "C", "E", "F", "H"):
                merge_refs.append('<mergeCell ref="{c}{s}:{c}{e}"/>'.format(c=col_let, s=start_row, e=end_row))

        # Place 1 large preview image per Family inside its merged Column A block
        if has_img:
            img_counter += 1
            rid = "rId{}".format(img_counter)
            img_name = "image{}.png".format(img_counter)
            media_files.append(("xl/media/" + img_name, first_it.ThumbnailPngBytes))
            drawing_rels.append(
                '<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{img}"/>'.format(
                    rid=rid, img=img_name
                )
            )
            row_0based = start_row - 1
            drawing_anchors.append(
                '<xdr:oneCellAnchor>'
                '<xdr:from><xdr:col>0</xdr:col><xdr:colOff>76200</xdr:colOff>'
                '<xdr:row>{row0}</xdr:row><xdr:rowOff>76200</xdr:rowOff></xdr:from>'
                '<xdr:ext cx="1619250" cy="1619250"/>'
                '<xdr:pic>'
                '<xdr:nvPicPr>'
                '<xdr:cNvPr id="{pid}" name="FamImg{pid}"/>'
                '<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr>'
                '</xdr:nvPicPr>'
                '<xdr:blipFill>'
                '<a:blip r:embed="{rid}"/>'
                '<a:stretch><a:fillRect/></a:stretch>'
                '</xdr:blipFill>'
                '<xdr:spPr>'
                '<a:xfrm><a:off x="0" y="0"/><a:ext cx="1619250" cy="1619250"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
                '</xdr:spPr>'
                '</xdr:pic>'
                '<xdr:clientData/>'
                '</xdr:oneCellAnchor>'.format(row0=row_0based, pid=img_counter, rid=rid)
            )

        current_excel_row = end_row + 1

    merge_cells_xml = ""
    if merge_refs:
        merge_cells_xml = '<mergeCells count="{cnt}">{refs}</mergeCells>'.format(
            cnt=len(merge_refs), refs="".join(merge_refs)
        )

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/>'
        '<cols>'
        '<col min="1" max="1" width="26" customWidth="1"/>'
        '<col min="2" max="2" width="14" customWidth="1"/>'
        '<col min="3" max="3" width="34" customWidth="1"/>'
        '<col min="4" max="4" width="32" customWidth="1"/>'
        '<col min="5" max="5" width="22" customWidth="1"/>'
        '<col min="6" max="6" width="13" customWidth="1"/>'
        '<col min="7" max="7" width="13" customWidth="1"/>'
        '<col min="8" max="8" width="52" customWidth="1"/>'
        '</cols>'
        '<sheetData>{rows}</sheetData>'
        '<autoFilter ref="A1:H{last_row}"/>'
        '{merge_cells}'
        '<drawing r:id="rId1"/>'
        '</worksheet>'
    ).format(rows="".join(row_xml_parts), last_row=max(1, len(items) + 1), merge_cells=merge_cells_xml)

    sheet1_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/>'
        '</Relationships>'
    )

    drawing1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '{anchors}'
        '</xdr:wsDr>'
    ).format(anchors="".join(drawing_anchors))

    drawing1_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '{rels}'
        '</Relationships>'
    ).format(rels="".join(drawing_rels))

    with zipfile.ZipFile(filepath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/_rels/sheet1.xml.rels", sheet1_rels_xml.encode("utf-8"))
        zf.writestr("xl/drawings/drawing1.xml", drawing1_xml.encode("utf-8"))
        zf.writestr("xl/drawings/_rels/drawing1.xml.rels", drawing1_rels_xml.encode("utf-8"))
        for media_path, png_data in media_files:
            zf.writestr(media_path, png_data)

# ----------------------------------------------------------------------
# Main Entry Point
# ----------------------------------------------------------------------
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

    form = FamilyHealthForm(doc, uidoc, xaml_path)
    form.show()

if __name__ == "__main__":
    main()
