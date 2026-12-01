# -*- coding: utf-8 -*-
"""
Warning CHK - Revit Model Warnings Inspector & Auto-Fixer
=============================================================
Author: Permpong Taweekun (P13)
Specialized BIM QA/QC Tool for Autodesk Revit 2020-2026+

Scans all Warnings in the active model, groups them intelligently,
provides 1-Click Auto-Fix for Duplicate Instances and Duplicate Values,
and features 3D Section Box isolation and real-time element selection.
"""
from __future__ import print_function, unicode_literals

__title__ = "Warning\nCHK"
__doc__ = "Inspect, group, locate, and 1-click auto-fix Revit model warnings."
__author__ = "Permpong Taweekun (P13)"

import os
import sys
import re
import csv
import traceback
import clr
import System

try:
    unicode
except NameError:
    unicode = str

clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Windows import Clipboard
import System.Windows
WpfVisibility = System.Windows.Visibility

from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import Brushes, BrushConverter
from System.Collections.Generic import List
from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import revit, DB, UI, forms, script

doc = revit.doc
uidoc = revit.uidoc
OPEN_WARNING_CHK = []


class WarningChkActionHandler(IExternalEventHandler):
    """External event handler to run Revit actions safely on Revit UI thread while window is modeless."""
    def __init__(self):
        self.action = None
        self.owner = None

    def Execute(self, ui_application):
        try:
            if self.action:
                self.action(ui_application)
        except Exception:
            forms.alert(traceback.format_exc(), title="Warning CHK")
        finally:
            self.action = None

    def GetName(self):
        return "Warning CHK Revit Action"


# Pre-cached Brushes for WPF UI
_bc = BrushConverter()

def make_brush(hex_str):
    """Safely convert hex string to frozen SolidColorBrush."""
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent

# Status Badge Brushes
BRUSH_BADGE_AUTOFIX_BG = make_brush("#DCFCE7")   # Light green
BRUSH_BADGE_AUTOFIX_FG = make_brush("#166534")   # Dark green

BRUSH_BADGE_HIGH_BG    = make_brush("#FEE2E2")   # Light red
BRUSH_BADGE_HIGH_FG    = make_brush("#991B1B")   # Dark red

BRUSH_BADGE_MED_BG     = make_brush("#FEF3C7")   # Light amber
BRUSH_BADGE_MED_FG     = make_brush("#92400E")   # Dark amber

BRUSH_BADGE_INFO_BG    = make_brush("#F1F5F9")   # Light gray
BRUSH_BADGE_INFO_FG    = make_brush("#475569")   # Dark gray

# Filter Buttons Brushes
BRUSH_FILTER_ACTIVE_BG   = make_brush("#1B365D")
BRUSH_FILTER_INACTIVE_BG = make_brush("#F1F5F9")
BRUSH_FILTER_INACTIVE_FG = make_brush("#334155")
BRUSH_FILTER_BORDER      = make_brush("#CBD5E1")

# Banner Brushes
BRUSH_BANNER_WARN_BG     = make_brush("#FFFBEB")
BRUSH_BANNER_WARN_BORDER = make_brush("#FDE68A")
BRUSH_BANNER_WARN_TITLE  = make_brush("#92400E")
BRUSH_BANNER_WARN_DESC   = make_brush("#B45309")

BRUSH_BANNER_OK_BG       = make_brush("#F0FDF4")
BRUSH_BANNER_OK_BORDER   = make_brush("#BBF7D0")
BRUSH_BANNER_OK_TITLE    = make_brush("#166534")
BRUSH_BANNER_OK_DESC     = make_brush("#15803D")


def get_id_value(element_id):
    """Safely return integer/long ID across Revit 2020-2026+."""
    if element_id is None:
        return -1
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue


def create_element_id(val):
    """Create ElementId supporting both Int64 (Revit 2024+) and Int32."""
    try:
        return ElementId(System.Int64(val))
    except (TypeError, Exception):
        try:
            return ElementId(System.Int32(val))
        except Exception:
            return ElementId(val)


def get_element_name(elem):
    """Safely retrieve element name."""
    if not elem:
        return u"-"
    try:
        if hasattr(elem, "Name") and elem.Name:
            return unicode(elem.Name)
    except Exception:
        pass
    try:
        return unicode(Element.Name.__get__(elem))
    except Exception:
        pass
    return u"Element_{0}".format(get_id_value(elem.Id))


def get_element_category(elem):
    """Safely retrieve Category Name."""
    if not elem or not elem.Category:
        return u"-"
    try:
        return unicode(elem.Category.Name)
    except Exception:
        return u"-"


def get_element_family_type(elem):
    """Safely retrieve Family Name and Type Name."""
    if not elem:
        return u"-"
    try:
        tid = elem.GetTypeId()
        if tid and tid != ElementId.InvalidElementId:
            el_type = elem.Document.GetElement(tid)
            if el_type:
                fam_name = getattr(el_type, "FamilyName", "")
                type_name = get_element_name(el_type)
                if fam_name and fam_name != type_name:
                    return u"{0}: {1}".format(fam_name, type_name)
                return type_name
    except Exception:
        pass
    return get_element_name(elem)


def get_element_level(elem):
    """Safely retrieve Level name."""
    if not elem:
        return u"-"
    try:
        if hasattr(elem, "LevelId") and elem.LevelId != ElementId.InvalidElementId:
            lvl = elem.Document.GetElement(elem.LevelId)
            if lvl:
                return unicode(lvl.Name)
    except Exception:
        pass
    try:
        p = elem.get_Parameter(BuiltInParameter.SCHEDULE_LEVEL_PARAM)
        if not p:
            p = elem.get_Parameter(BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM)
        if not p:
            p = elem.get_Parameter(BuiltInParameter.LEVEL_PARAM)
        if p and p.AsValueString():
            return unicode(p.AsValueString())
    except Exception:
        pass
    return u"-"


def get_element_workset(elem, doc_obj):
    """Safely retrieve Workset name."""
    if not elem or not doc_obj.IsWorkshared:
        return u"-"
    try:
        ws_id = elem.WorksetId
        if ws_id:
            ws_table = doc_obj.GetWorksetTable()
            ws = ws_table.GetWorkset(ws_id)
            if ws:
                return unicode(ws.Name)
    except Exception:
        pass
    return u"-"


def classify_warning(desc, fail_guid_str):
    """
    Classify Revit FailureMessage into structured category and actionable tags.
    Returns: (category_group, status_icon, status_bg, status_color, is_autofixable, risk_tier)
    """
    d_lower = desc.lower()

    # 1. Duplicate Instances (Identical instances in the same place)
    if "identical instances in the same place" in d_lower or "duplicate instances" in d_lower:
        return (
            "Duplicate Instances",
            "⚡ 1-Click Fix",
            BRUSH_BADGE_AUTOFIX_BG,
            BRUSH_BADGE_AUTOFIX_FG,
            True,
            "HIGH"
        )

    # 2. Geometry in imported file has extents > 20 miles (33km)
    if "20 miles" in d_lower or "33km" in d_lower or "extents greater than" in d_lower:
        return (
            "CAD > 20 Miles",
            "🔴 High Risk",
            BRUSH_BADGE_HIGH_BG,
            BRUSH_BADGE_HIGH_FG,
            False,
            "HIGH"
        )

    # 3. Duplicate Values (Elements have duplicate "Mark" values, etc.)
    if "elements have duplicate" in d_lower and "value" in d_lower:
        return (
            "Duplicate Values",
            "🏷️ Auto-Fix",
            BRUSH_BADGE_AUTOFIX_BG,
            BRUSH_BADGE_AUTOFIX_FG,
            True,
            "MED"
        )

    # 4. Off-Axis Curve (Curve-Based Family is slightly off axis)
    if "off axis" in d_lower or "off-axis" in d_lower:
        return (
            "Off-Axis Curve",
            "📏 Align/Inspect",
            BRUSH_BADGE_MED_BG,
            BRUSH_BADGE_MED_FG,
            False,
            "MED"
        )

    # 5. Overlapping lines (Highlighted lines overlap)
    if "overlap" in d_lower and ("line" in d_lower or "loop" in d_lower):
        return (
            "Lines Overlap",
            "🔍 Inspect Loop",
            BRUSH_BADGE_MED_BG,
            BRUSH_BADGE_MED_FG,
            False,
            "MED"
        )

    # 6. MEP Physical Network Disconnect
    if "not connected in a single physical network" in d_lower or "disconnects in the system" in d_lower or "are not connected" in d_lower or "not fully connected" in d_lower or "disconnect" in d_lower:
        return (
            "MEP Disconnect",
            "💨 ปิด Calc เป็น None",
            BRUSH_BADGE_AUTOFIX_BG,
            BRUSH_BADGE_AUTOFIX_FG,
            True,
            "MED"
        )

    # 7. Integral Reveal Failed
    if "integral reveal" in d_lower or "failed to cut wall" in d_lower:
        return (
            "Wall Reveal Error",
            "🧱 Inspect Wall",
            BRUSH_BADGE_MED_BG,
            BRUSH_BADGE_MED_FG,
            False,
            "MED"
        )

    # 8. Floor Shape Editing (Informative)
    if "shape editing" in d_lower or "thickness of this floor" in d_lower:
        return (
            "Floor Shape Editing",
            "⚪ Info / Slope",
            BRUSH_BADGE_INFO_BG,
            BRUSH_BADGE_INFO_FG,
            False,
            "INFO"
        )

    # Fallback General
    return (
        "General Warning",
        "⚠️ Warning",
        BRUSH_BADGE_MED_BG,
        BRUSH_BADGE_MED_FG,
        False,
        "LOW"
    )


class WarningRow(object):
    """Data row wrapper for WPF DataGrid displaying one Revit Failure occurrence."""
    def __init__(self, failure_msg, doc_obj):
        self.FailureMessage = failure_msg
        self.Description = unicode(failure_msg.GetDescriptionText())
        
        # Failure Definition ID Guid
        try:
            self.FailureGuid = unicode(failure_msg.GetFailureDefinitionId().Guid)
        except Exception:
            self.FailureGuid = u""

        # Classification
        (self.CategoryGroup,
         self.StatusIcon,
         self.StatusBg,
         self.StatusColor,
         self.IsAutoFixable,
         self.RiskTier) = classify_warning(self.Description, self.FailureGuid)

        # Boolean Flags for fast UI filtering
        self.IsDuplicate = (self.CategoryGroup == "Duplicate Instances")
        self.IsCadFar = (self.CategoryGroup == "CAD > 20 Miles")
        self.IsDuplicateValue = (self.CategoryGroup == "Duplicate Values")
        self.IsOffAxis = (self.CategoryGroup == "Off-Axis Curve" or self.CategoryGroup == "Lines Overlap")
        self.IsMepDisconnect = (self.CategoryGroup == "MEP Disconnect")
        self.IsOther = (self.RiskTier == "INFO" or self.CategoryGroup == "General Warning" or self.CategoryGroup == "Floor Shape Editing" or self.CategoryGroup == "Wall Reveal Error")

        # Element IDs - using official Revit API methods GetFailingElements() and GetAdditionalElements()
        failing_ids_col = []
        try:
            failing_ids_col = list(failure_msg.GetFailingElements())
        except Exception:
            pass

        additional_ids_col = []
        try:
            additional_ids_col = list(failure_msg.GetAdditionalElements())
        except Exception:
            pass
        
        # Combine all unique failing element IDs
        all_ids = []
        seen_id_vals = set()
        for eid in (failing_ids_col + additional_ids_col):
            if eid is None:
                continue
            ival = get_id_value(eid)
            if ival not in seen_id_vals and ival > 0:
                seen_id_vals.add(ival)
                all_ids.append(eid)
                
        self.FailingElementIds = all_ids
        self.FailingIdValues = [get_id_value(eid) for eid in all_ids]
        self.ElementCount = len(all_ids)
        if self.FailingIdValues:
            self.FailingIdsStr = u", ".join(str(v) for v in self.FailingIdValues[:10])
            if len(self.FailingIdValues) > 10:
                self.FailingIdsStr += u" (+{0} more)".format(len(self.FailingIdValues) - 10)
        else:
            self.FailingIdsStr = u"-"

        # Inspect Elements properties
        categories = set()
        fam_types = set()
        levels = set()
        worksets = set()

        for eid in all_ids:
            try:
                el = doc_obj.GetElement(eid)
                if not el:
                    continue
                cat = get_element_category(el)
                if cat != u"-":
                    categories.add(cat)
                ft = get_element_family_type(el)
                if ft != u"-":
                    fam_types.add(ft)
                lvl = get_element_level(el)
                if lvl != u"-":
                    levels.add(lvl)
                ws = get_element_workset(el, doc_obj)
                if ws != u"-":
                    worksets.add(ws)
            except Exception:
                pass

        self.CategoryNamesStr = u", ".join(sorted(categories)) if categories else u"-"
        self.FamilyTypesStr = u", ".join(sorted(fam_types)) if fam_types else u"-"
        self.LevelsStr = u", ".join(sorted(levels)) if levels else u"-"
        self.WorksetsStr = u", ".join(sorted(worksets)) if worksets else u"-"

        # Checkbox state: Auto-check duplicates for instant 1-click batch fix
        self.IsChecked = True if self.IsDuplicate else False

        # Pre-computed search index string for real-time filter
        self.SearchIndex = u" ".join([
            self.Description.lower(),
            self.CategoryGroup.lower(),
            self.FailingIdsStr.lower(),
            self.CategoryNamesStr.lower(),
            self.FamilyTypesStr.lower(),
            self.LevelsStr.lower(),
            self.WorksetsStr.lower()
        ])


class WarningChkWindow(forms.WPFWindow):
    """Modern Modeless WPF Window for Warning Management and Auto-Fix (Same architecture as MH Connection QA)."""
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)

        self.all_rows = []
        self.current_filter = "ALL"

        self.revit_handler = WarningChkActionHandler()
        self.revit_handler.owner = self
        self.revit_event = ExternalEvent.Create(self.revit_handler)

        self.Closed += self.on_window_closed

        # Wire UI Events
        if hasattr(self, 'btn_check_selected'):
            self.btn_check_selected.Click += self.on_check_selected
        if hasattr(self, 'btn_check_all'):
            self.btn_check_all.Click += self.on_check_all
        if hasattr(self, 'btn_uncheck_all'):
            self.btn_uncheck_all.Click += self.on_uncheck_all

        # Filter Chips
        if hasattr(self, 'btn_filter_all'):
            self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        if hasattr(self, 'btn_filter_autofix'):
            self.btn_filter_autofix.Click += lambda s, e: self.set_filter("AUTOFIX")
        if hasattr(self, 'btn_filter_duplicates'):
            self.btn_filter_duplicates.Click += lambda s, e: self.set_filter("DUPLICATES")
        if hasattr(self, 'btn_filter_cad'):
            self.btn_filter_cad.Click += lambda s, e: self.set_filter("CAD")
        if hasattr(self, 'btn_filter_duplicate_val'):
            self.btn_filter_duplicate_val.Click += lambda s, e: self.set_filter("DUP_VAL")
        if hasattr(self, 'btn_filter_offaxis'):
            self.btn_filter_offaxis.Click += lambda s, e: self.set_filter("OFFAXIS")
        if hasattr(self, 'btn_filter_mep'):
            self.btn_filter_mep.Click += lambda s, e: self.set_filter("MEP")
        if hasattr(self, 'btn_filter_other'):
            self.btn_filter_other.Click += lambda s, e: self.set_filter("OTHER")

        # Search Box
        if hasattr(self, 'txt_search'):
            self.txt_search.TextChanged += self.on_search_changed

        # Footer Actions
        if hasattr(self, 'btn_fix_duplicates'):
            self.btn_fix_duplicates.Click += self.on_fix_duplicates
        if hasattr(self, 'btn_fix_duplicate_marks'):
            self.btn_fix_duplicate_marks.Click += self.on_fix_duplicate_marks
        if hasattr(self, 'btn_fix_mep_calc'):
            self.btn_fix_mep_calc.Click += self.on_fix_mep_calc
        if hasattr(self, 'btn_select_revit'):
            self.btn_select_revit.Click += self.on_select_in_revit
        if hasattr(self, 'btn_isolate_3d'):
            self.btn_isolate_3d.Click += self.on_isolate_3d
        if hasattr(self, 'btn_copy_ids'):
            self.btn_copy_ids.Click += self.on_copy_ids
        if hasattr(self, 'btn_export_csv'):
            self.btn_export_csv.Click += self.on_export_csv
        if hasattr(self, 'btn_refresh'):
            self.btn_refresh.Click += self.on_refresh
        if hasattr(self, 'btn_close'):
            self.btn_close.Click += self.on_close

        # Double-click row to select & zoom, and Spacebar key handling
        if hasattr(self, 'grid_warnings'):
            self.grid_warnings.MouseDoubleClick += self.on_grid_double_click
            self.grid_warnings.PreviewKeyDown += self.on_grid_key_down

        # Initial Load
        self.load_data()

    def on_window_closed(self, sender, args):
        """Clean up references safely without disposing ExternalEvent to prevent Revit native crashes."""
        try:
            if hasattr(self, 'revit_handler') and self.revit_handler:
                self.revit_handler.action = None
                self.revit_handler.owner = None
            self.revit_event = None
        except Exception:
            pass
        try:
            if self in OPEN_WARNING_CHK:
                OPEN_WARNING_CHK.remove(self)
        except Exception:
            pass

    def _raise_revit_action(self, action):
        if not hasattr(self, 'revit_event') or not self.revit_event or not self.revit_handler:
            return
        if self.revit_handler.action:
            return
        self.revit_handler.action = action
        self.revit_event.Raise()

    def _zoom_to_elements(self, elem_ids, act_doc, act_uidoc):
        """Safely center active view camera on elements without activating ArrowEditor."""
        try:
            active_view = act_uidoc.ActiveView
            if not active_view:
                return

            uiview = None
            for uv in act_uidoc.GetOpenUIViews():
                if uv.ViewId == active_view.Id:
                    uiview = uv
                    break

            if not uiview:
                return

            min_x = min_y = min_z = float("inf")
            max_x = max_y = max_z = float("-inf")
            found = False

            for eid in elem_ids:
                el = act_doc.GetElement(eid)
                if el:
                    bb = el.get_BoundingBox(active_view) or el.get_BoundingBox(None)
                    if bb:
                        found = True
                        min_x = min(min_x, bb.Min.X)
                        min_y = min(min_y, bb.Min.Y)
                        min_z = min(min_z, bb.Min.Z)
                        max_x = max(max_x, bb.Max.X)
                        max_y = max(max_y, bb.Max.Y)
                        max_z = max(max_z, bb.Max.Z)

            if found:
                pad = 5.0  # 5 feet padding
                p_min = XYZ(min_x - pad, min_y - pad, min_z - pad)
                p_max = XYZ(max_x + pad, max_y + pad, max_z + pad)
                uiview.ZoomAndCenterRectangle(p_min, p_max)
        except Exception:
            pass

    def load_data(self, target_doc=None):
        """Extract and categorize all Revit Warnings from the active Document."""
        if not target_doc:
            target_doc = doc
        self.all_rows = []

        try:
            warnings_list = target_doc.GetWarnings()
            for warn in warnings_list:
                try:
                    row = WarningRow(warn, target_doc)
                    self.all_rows.append(row)
                except Exception as ex:
                    print("Warning CHK: Row parse error: {0}".format(ex))

            # Sort: High Risk / Duplicates first, then AutoFixable, then Alphabetical
            self.all_rows.sort(key=lambda r: (
                0 if r.IsDuplicate else (1 if r.IsCadFar else (2 if r.IsAutoFixable else 3)),
                r.CategoryGroup,
                r.Description
            ))

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการดึงข้อมูล Warnings: {0}".format(unicode(ex)), title="Warning CHK Error")

        # Update KPI Cards
        total_count = len(self.all_rows)
        duplicates_count = sum(1 for r in self.all_rows if r.IsDuplicate)
        cad_count = sum(1 for r in self.all_rows if r.IsCadFar)
        autofix_count = sum(1 for r in self.all_rows if r.IsAutoFixable)

        if hasattr(self, 'lbl_kpi_total'):
            self.lbl_kpi_total.Text = unicode(total_count)
        if hasattr(self, 'lbl_kpi_duplicates'):
            self.lbl_kpi_duplicates.Text = unicode(duplicates_count)
        if hasattr(self, 'lbl_kpi_cad'):
            self.lbl_kpi_cad.Text = unicode(cad_count)
        if hasattr(self, 'lbl_kpi_autofix'):
            self.lbl_kpi_autofix.Text = unicode(autofix_count)

        # Update Status Banner
        if hasattr(self, 'banner_status'):
            if total_count == 0:
                self.banner_status.Background = BRUSH_BANNER_OK_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_OK_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"✅"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"โมเดลสะอาดสมบูรณ์แบบ! ไม่พบ Warning ใดๆ ในโครงการ"
                    self.banner_title.Foreground = BRUSH_BANNER_OK_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"โครงการผ่านเกณฑ์ BIM QA/QC Model Checker ด้าน Warnings เรียบร้อยแล้ว"
                    self.banner_desc.Foreground = BRUSH_BANNER_OK_DESC
            else:
                self.banner_status.Background = BRUSH_BANNER_WARN_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_WARN_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"⚠️"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"พบ Warnings ทั้งหมด {0} รายการ (มี {1} รายการที่กด Auto-Fix ลบตัวซ้ำได้ทันที)".format(total_count, autofix_count)
                    self.banner_title.Foreground = BRUSH_BANNER_WARN_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"คลิกปุ่ม '⚡ ลบตัวซ้ำ' เพื่อเคลียร์วัตถุซ้อนทับ หรือกด '📦 Isolate ใน 3D' เพื่อตีกรอบตรวจเช็กเฉพาะจุด"
                    self.banner_desc.Foreground = BRUSH_BANNER_WARN_DESC

        self.apply_filter()

    def set_filter(self, filter_name):
        """Update active filter and button visuals."""
        self.current_filter = filter_name

        btn_map = {
            "ALL": getattr(self, 'btn_filter_all', None),
            "AUTOFIX": getattr(self, 'btn_filter_autofix', None),
            "DUPLICATES": getattr(self, 'btn_filter_duplicates', None),
            "CAD": getattr(self, 'btn_filter_cad', None),
            "DUP_VAL": getattr(self, 'btn_filter_duplicate_val', None),
            "OFFAXIS": getattr(self, 'btn_filter_offaxis', None),
            "MEP": getattr(self, 'btn_filter_mep', None),
            "OTHER": getattr(self, 'btn_filter_other', None)
        }

        for key, btn in btn_map.items():
            if btn:
                if key == filter_name:
                    btn.Background = BRUSH_FILTER_ACTIVE_BG
                    btn.Foreground = Brushes.White
                    btn.BorderThickness = System.Windows.Thickness(0)
                else:
                    btn.Background = BRUSH_FILTER_INACTIVE_BG
                    btn.Foreground = BRUSH_FILTER_INACTIVE_FG
                    btn.BorderBrush = BRUSH_FILTER_BORDER
                    btn.BorderThickness = System.Windows.Thickness(1)

        self.apply_filter()

    def on_search_changed(self, sender, args):
        """Filter table rows live as user types."""
        if hasattr(self, 'lbl_search_hint'):
            query = self.txt_search.Text.strip()
            self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible
        self.apply_filter()

    def apply_filter(self):
        """Filter rows based on current active tab and search query."""
        query = ""
        if hasattr(self, 'txt_search') and self.txt_search.Text:
            query = self.txt_search.Text.strip().lower()

        filtered = []
        for r in self.all_rows:
            if self.current_filter == "AUTOFIX" and not r.IsAutoFixable:
                continue
            elif self.current_filter == "DUPLICATES" and not r.IsDuplicate:
                continue
            elif self.current_filter == "CAD" and not r.IsCadFar:
                continue
            elif self.current_filter == "DUP_VAL" and not r.IsDuplicateValue:
                continue
            elif self.current_filter == "OFFAXIS" and not r.IsOffAxis:
                continue
            elif self.current_filter == "MEP" and not r.IsMepDisconnect:
                continue
            elif self.current_filter == "OTHER" and not r.IsOther:
                continue

            if query and query not in r.SearchIndex:
                continue

            filtered.append(r)

        if hasattr(self, 'grid_warnings'):
            self.grid_warnings.ItemsSource = filtered

    def on_check_all(self, sender, args):
        """Check all visible rows."""
        items = self.grid_warnings.ItemsSource
        if items:
            for item in items:
                item.IsChecked = True
            self.grid_warnings.Items.Refresh()

    def on_uncheck_all(self, sender, args):
        """Uncheck all visible rows."""
        items = self.grid_warnings.ItemsSource
        if items:
            for item in items:
                item.IsChecked = False
            self.grid_warnings.Items.Refresh()

    def on_check_selected(self, sender, args):
        """Check all currently highlighted/selected rows in the grid."""
        selected_rows = list(self.grid_warnings.SelectedItems or [])
        if not selected_rows:
            forms.alert(u"กรุณาคลิกเลือกแถวในตารางก่อน (สามารถกดคลิกค้าง หรือกด Shift/Ctrl เพื่อเลือกหลายแถวได้ค่ะ)", title="Warning CHK")
            return
        for r in selected_rows:
            r.IsChecked = True
        self.grid_warnings.Items.Refresh()

    def on_grid_key_down(self, sender, args):
        """Allow pressing Spacebar to toggle checkboxes of all selected/highlighted rows."""
        try:
            from System.Windows.Input import Key
            if args.Key == Key.Space:
                selected_rows = list(self.grid_warnings.SelectedItems or [])
                if selected_rows:
                    any_unchecked = any(not getattr(r, 'IsChecked', False) for r in selected_rows)
                    for r in selected_rows:
                        r.IsChecked = any_unchecked
                    self.grid_warnings.Items.Refresh()
                    args.Handled = True
        except Exception:
            pass

    def get_selected_or_checked_rows(self):
        """
        Return user selected rows:
        Combines explicitly checked checkboxes and highlighted grid rows.
        Allows multi-selection via both checkboxes and Shift/Ctrl grid clicks!
        """
        items = self.grid_warnings.ItemsSource or []
        checked = [r for r in items if getattr(r, "IsChecked", False)]
        selected_grid = list(self.grid_warnings.SelectedItems or [])

        # Scenario 1: User highlighted multiple rows in the DataGrid (Shift+Click, Ctrl+Click, Drag)
        if len(selected_grid) > 1:
            combined = list(selected_grid)
            for r in checked:
                if r not in combined:
                    combined.append(r)
            return combined

        # Scenario 2: User checked one or more checkboxes
        if checked:
            return checked

        # Scenario 3: Single clicked/highlighted row in grid
        if selected_grid:
            return selected_grid

        return []

    def on_grid_double_click(self, sender, args):
        """Double click row to select and zoom in Revit (Modeless)."""
        self.on_select_in_revit(sender, args)

    def on_fix_duplicates(self, sender, args):
        """
        1-Click Auto-Fix for 'There are identical instances in the same place':
        Deletes duplicate instances while keeping 1 safe instance in the model.
        """
        items = self.grid_warnings.ItemsSource or []
        checked_duplicates = [r for r in items if getattr(r, "IsChecked", False) and r.IsDuplicate]
        selected_duplicates = [r for r in list(self.grid_warnings.SelectedItems or []) if getattr(r, "IsDuplicate", False)]

        targets = []
        seen = set()
        for r in (checked_duplicates + selected_duplicates):
            if id(r) not in seen:
                seen.add(id(r))
                targets.append(r)

        all_duplicates = [r for r in self.all_rows if r.IsDuplicate]
        if not all_duplicates:
            forms.alert(u"ไม่พบ Warning ประเภท Duplicate Instances ในโมเดลนี้", title="Warning CHK")
            return

        if not targets:
            targets = all_duplicates

        elements_to_delete = set()
        for r in targets:
            fids = r.FailingElementIds
            if len(fids) > 1:
                for dup_id in fids[1:]:
                    elements_to_delete.add(dup_id)

        if not elements_to_delete:
            forms.alert(u"ไม่พบวัตถุซ้อนทับที่ต้องลบ", title="Warning CHK")
            return

        msg = (u"ต้องการลบวัตถุที่วางซ้อนทับกันจำนวน {0} ชิ้น\n"
               u"จากตำแหน่งที่มีปัญหา {1} จุด หรือไม่?\n\n"
               u"*(ระบบจะเก็บวัตถุไว้ 1 ชิ้นต่อ 1 จุดอย่างปลอดภัย เพื่อไม่ให้คิดปริมาณเบิ้ล)*").format(
                   len(elements_to_delete), len(targets)
               )

        confirm = forms.alert(msg, title="ยืนยันการลบตัวซ้ำ (Auto-Fix Duplicates)", yes=True, no=True)
        if not confirm:
            return

        def _do_fix_dups(uiapp):
            act_uidoc = uiapp.ActiveUIDocument
            if not act_uidoc:
                return
            act_doc = act_uidoc.Document
            deleted_count = 0
            try:
                with revit.Transaction("Warning CHK - Delete Duplicate Instances", act_doc):
                    for eid in elements_to_delete:
                        try:
                            act_doc.Delete(eid)
                            deleted_count += 1
                        except Exception:
                            pass

                forms.alert(u"ลบวัตถุซ้อนทับสำเร็จเรียบร้อยจำนวน {0} ชิ้น!".format(deleted_count), title="Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                forms.alert(u"เกิดข้อผิดพลาดในการลบวัตถุ: {0}".format(unicode(ex)), title="Warning CHK Error")

        self._raise_revit_action(_do_fix_dups)

    def on_fix_duplicate_marks(self, sender, args):
        """
        1-Click Auto-Fix for 'Elements have duplicate values':
        Appends numeric sequence suffixes (e.g. Mark_1, Mark_2) to resolve duplicate collisions.
        """
        items = self.grid_warnings.ItemsSource or []
        checked_rows = [r for r in items if getattr(r, "IsChecked", False) and r.IsDuplicateValue]
        selected_rows = [r for r in list(self.grid_warnings.SelectedItems or []) if getattr(r, "IsDuplicateValue", False)]

        targets = []
        seen = set()
        for r in (checked_rows + selected_rows):
            if id(r) not in seen:
                seen.add(id(r))
                targets.append(r)

        if not targets:
            targets = [r for r in self.all_rows if r.IsDuplicateValue]

        if not targets:
            forms.alert(u"ไม่พบ Warning ประเภท Duplicate Values ที่เลือก", title="Warning CHK")
            return

        confirm = forms.alert(
            u"ต้องการรันลำดับเลขต่อท้าย (Suffix _1, _2...) ให้กับพารามิเตอร์ Mark/Value ที่ซ้ำกัน {0} รายการ เพื่อเคลียร์ Warning หรือไม่?".format(len(targets)),
            title="ยืนยันการแก้ Duplicate Values", yes=True, no=True
        )
        if not confirm:
            return

        def _do_fix_marks(uiapp):
            act_uidoc = uiapp.ActiveUIDocument
            if not act_uidoc:
                return
            act_doc = act_uidoc.Document
            fixed_count = 0
            try:
                with revit.Transaction("Warning CHK - Auto Renumber Duplicate Values", act_doc):
                    for r in targets:
                        fids = r.FailingElementIds
                        if len(fids) <= 1:
                            continue
                        counter = 1
                        for eid in fids[1:]:
                            el = act_doc.GetElement(eid)
                            if not el:
                                continue
                            p = el.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)
                            if not p or p.IsReadOnly:
                                p = el.get_Parameter(BuiltInParameter.DOOR_NUMBER)
                            if p and not p.IsReadOnly:
                                cur_val = p.AsString() or ""
                                new_val = u"{0}_{1}".format(cur_val, counter)
                                p.Set(new_val)
                                counter += 1
                                fixed_count += 1

                forms.alert(u"แก้ไขค่าพารามิเตอร์ที่ซ้ำสำเร็จจำนวน {0} รายการ!".format(fixed_count), title="Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                forms.alert(u"เกิดข้อผิดพลาดในการแก้ไขค่า: {0}".format(unicode(ex)), title="Warning CHK Error")

        self._raise_revit_action(_do_fix_marks)

    def on_fix_mep_calc(self, sender, args):
        """
        1-Click Auto-Fix for 'MEP Disconnect' / 'Elements in ... are not connected into a complete system':
        Automatically sets Calculations = None (0) for all Duct Systems and Piping Systems in the model.
        Resolves open-end disconnect warnings for underground duct banks and site utility runs.
        """
        try:
            target_doc = uidoc.Document if uidoc else doc
            if not target_doc:
                forms.alert(u"ไม่พบโมเดล Revit ที่เปิดอยู่", title="Warning CHK")
                return

            # Collect Duct System Types & Piping System Types safely via BuiltInCategory
            duct_types = list(FilteredElementCollector(target_doc).OfCategory(BuiltInCategory.OST_DuctSystem).WhereElementIsElementType().ToElements())
            pipe_types = list(FilteredElementCollector(target_doc).OfCategory(BuiltInCategory.OST_PipingSystem).WhereElementIsElementType().ToElements())

            to_turn_off_ids = []
            preview_names = []

            for st in duct_types:
                try:
                    p = st.get_Parameter(BuiltInParameter.RBS_DUCT_SYSTEM_CALCULATION_PARAM)
                    if not p:
                        p = st.LookupParameter("Calculations")
                    if not p:
                        p = st.LookupParameter(u"การคำนวณ")
                    if p and not p.IsReadOnly and p.AsInteger() != 0:
                        to_turn_off_ids.append((st.Id, "Duct", st.Name))
                        preview_names.append(u"  • [Duct System] {0}".format(st.Name))
                except Exception:
                    pass

            for st in pipe_types:
                try:
                    p = st.get_Parameter(BuiltInParameter.RBS_PIPING_SYSTEM_CALCULATION_PARAM)
                    if not p:
                        p = st.LookupParameter("Calculations")
                    if not p:
                        p = st.LookupParameter(u"การคำนวณ")
                    if p and not p.IsReadOnly and p.AsInteger() != 0:
                        to_turn_off_ids.append((st.Id, "Pipe", st.Name))
                        preview_names.append(u"  • [Piping System] {0}".format(st.Name))
                except Exception:
                    pass

            if not to_turn_off_ids:
                forms.alert(
                    u"ระบบท่อ Duct และ Piping ทั้งหมดในโมเดลนี้ถูกตั้งค่า Calculations = None (ปิดการคำนวณ) เรียบร้อยแล้วค่ะ! 🎉\n\n"
                    u"💡 หากยังมี Warning Disconnect ค้างอยู่ กรุณากดปุ่ม Refresh เพื่ออัปเดตข้อมูลล่าสุดจาก Revit",
                    title="Warning CHK - ตรวจสอบระบบท่อ"
                )
                return

            preview_str = u"\n".join(preview_names[:10])
            if len(preview_names) > 10:
                preview_str += u"\n  ... และอีก {0} ระบบ".format(len(preview_names) - 10)

            confirm_msg = (
                u"พบระบบท่อที่เปิดการคำนวณ Flow/Friction ค้างอยู่จำนวน {0} ระบบ:\n\n"
                u"{1}\n\n"
                u"ต้องการปรับ Calculations เป็น 'None' (ปิดการคำนวณ) อัตโนมัติในคลิกเดียวหรือไม่?\n\n"
                u"💡 เหมาะสำหรับท่อ Duct Bank ร้อยสายไฟ/สื่อสารใต้ดินที่วิ่งบ่อถึงบ่อ หรือท่อที่ไม่มีแอร์/พัดลมต่อปลายทาง\n"
                u"ช่วยเคลียร์ Warning 'Elements are not connected into a complete system' และทำให้โมเดลโหลดเร็วขึ้นทันที"
            ).format(len(to_turn_off_ids), preview_str)

            confirm = forms.alert(confirm_msg, title="ยืนยันการปิด Calculations ท่อ", yes=True, no=True)
            if not confirm:
                return

            def _do_fix_calc(uiapp):
                act_uidoc = uiapp.ActiveUIDocument
                if not act_uidoc:
                    return
                act_doc = act_uidoc.Document
                modified_count = 0
                try:
                    with revit.Transaction("Warning CHK - Disable MEP System Calculations", act_doc):
                        for eid, kind, name in to_turn_off_ids:
                            try:
                                el = act_doc.GetElement(eid)
                                if not el:
                                    continue
                                param = None
                                if kind == "Duct":
                                    param = el.get_Parameter(BuiltInParameter.RBS_DUCT_SYSTEM_CALCULATION_PARAM)
                                else:
                                    param = el.get_Parameter(BuiltInParameter.RBS_PIPING_SYSTEM_CALCULATION_PARAM)
                                if not param:
                                    param = el.LookupParameter("Calculations")
                                if not param:
                                    param = el.LookupParameter(u"การคำนวณ")
                                if param and not param.IsReadOnly:
                                    param.Set(0)  # 0 = None
                                    modified_count += 1

                                # Also attempt to set native CalculationLevel property if available
                                if hasattr(el, "CalculationLevel"):
                                    try:
                                        prop_type = el.CalculationLevel.GetType()
                                        el.CalculationLevel = System.Enum.ToObject(prop_type, 0)
                                    except Exception:
                                        pass
                            except Exception:
                                pass

                    forms.alert(
                        u"ปรับค่า Calculations เป็น None สำเร็จเรียบร้อยจำนวน {0} ระบบ!\n\n"
                        u"Revit จะหยุดคำนวณ Flow/Disconnect ของระบบท่อเหล่านี้ทันที\n"
                        u"Warning เกี่ยวกับ Disconnect ของบ่อถึงบ่อจะหายไปเรียบร้อยแล้วค่ะ 🎉".format(modified_count),
                        title="Warning CHK สำเร็จ"
                    )
                    self.load_data(act_doc)
                except Exception as ex:
                    forms.alert(u"เกิดข้อผิดพลาดในการปรับค่า Calculations: {0}".format(unicode(ex)), title="Warning CHK Error")

            self._raise_revit_action(_do_fix_calc)

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการตรวจสอบระบบท่อ: {0}".format(unicode(ex)), title="Warning CHK Error")

    def on_select_in_revit(self, sender, args):
        """Select elements of selected rows directly in the active Revit View (Modeless)."""
        rows = self.get_selected_or_checked_rows()
        if not rows:
            return

        ids_to_select = []
        seen_ids = set()
        for r in rows:
            for eid in r.FailingElementIds:
                ival = get_id_value(eid)
                if ival not in seen_ids and ival > 0:
                    seen_ids.add(ival)
                    ids_to_select.append(eid)

        if not ids_to_select:
            forms.alert(u"ไม่พบ Element ID ในแถวที่เลือก", title="Warning CHK")
            return

        def _do_select(uiapp):
            act_uidoc = uiapp.ActiveUIDocument
            if not act_uidoc:
                return
            act_doc = act_uidoc.Document
            id_list = List[ElementId](ids_to_select)
            act_uidoc.Selection.SetElementIds(id_list)
            self._zoom_to_elements(ids_to_select, act_doc, act_uidoc)

        self._raise_revit_action(_do_select)

    def on_isolate_3d(self, sender, args):
        """Isolate selected failing elements inside a tightly-fitted 3D Section Box (Modeless)!"""
        rows = self.get_selected_or_checked_rows()
        if not rows:
            forms.alert(u"กรุณาคลิกเลือกแถวที่ต้องการเปิดดูใน 3D", title="Warning CHK")
            return

        ids_to_isolate = []
        seen_ids = set()
        for r in rows:
            for eid in r.FailingElementIds:
                ival = get_id_value(eid)
                if ival not in seen_ids and ival > 0:
                    seen_ids.add(ival)
                    ids_to_isolate.append(eid)

        if not ids_to_isolate:
            return

        def _do_isolate(uiapp):
            act_uidoc = uiapp.ActiveUIDocument
            if not act_uidoc:
                return
            act_doc = act_uidoc.Document
            cur_view = act_doc.ActiveView
            id_list = List[ElementId](ids_to_isolate)
            act_uidoc.Selection.SetElementIds(id_list)

            if isinstance(cur_view, View3D) and not cur_view.IsTemplate:
                min_x = min_y = min_z = float('inf')
                max_x = max_y = max_z = float('-inf')
                found_geom = False
                for eid in ids_to_isolate:
                    el = act_doc.GetElement(eid)
                    if el:
                        bb = el.get_BoundingBox(cur_view) or el.get_BoundingBox(None)
                        if bb:
                            min_x = min(min_x, bb.Min.X)
                            min_y = min(min_y, bb.Min.Y)
                            min_z = min(min_z, bb.Min.Z)
                            max_x = max(max_x, bb.Max.X)
                            max_y = max(max_y, bb.Max.Y)
                            max_z = max(max_z, bb.Max.Z)
                            found_geom = True

                if found_geom and min_x != float('inf'):
                    margin = 5.0
                    new_box = BoundingBoxXYZ()
                    new_box.Min = XYZ(min_x - margin, min_y - margin, min_z - margin)
                    new_box.Max = XYZ(max_x + margin, max_y + margin, max_z + margin)
                    with revit.Transaction("Warning CHK - Section Box", act_doc):
                        cur_view.IsSectionBoxActive = True
                        cur_view.SetSectionBox(new_box)
            else:
                try:
                    cur_view.IsolateElementsTemporary(id_list)
                except Exception:
                    pass

            self._zoom_to_elements(ids_to_isolate, act_doc, act_uidoc)

        self._raise_revit_action(_do_isolate)

    def on_copy_ids(self, sender, args):
        """Copy failing Element IDs to Clipboard for easy pasting or Revit Select-by-ID."""
        rows = self.get_selected_or_checked_rows()
        if not rows:
            rows = self.grid_warnings.ItemsSource or []

        if not rows:
            forms.alert(u"ไม่มีรายการให้คัดลอก", title="Warning CHK")
            return

        all_ids = []
        lines = [u"Category\tDescription\tElement IDs\tRevit Category\tFamily & Type\tWorkset\tLevel"]

        for r in rows:
            all_ids.extend([str(v) for v in r.FailingIdValues])
            lines.append(u"{0}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}".format(
                r.CategoryGroup,
                r.Description.replace(u"\r", u" ").replace(u"\n", u" "),
                r.FailingIdsStr,
                r.CategoryNamesStr,
                r.FamilyTypesStr,
                r.WorksetsStr,
                r.LevelsStr
            ))

        unique_ids = sorted(list(set(all_ids)))
        summary_header = u"Element IDs ({0} items):\r\n{1}\r\n\r\n--- Full Table ---\r\n".format(
            len(unique_ids), u", ".join(unique_ids)
        )
        full_text = summary_header + u"\r\n".join(lines)

        Clipboard.SetText(full_text)
        forms.alert(u"คัดลอก Element IDs ({0} ชิ้น) และตารางข้อมูลลง Clipboard เรียบร้อยแล้ว!".format(len(unique_ids)), title="Warning CHK")

    def on_export_csv(self, sender, args):
        """Export full Warnings audit report to CSV with UTF-8 BOM for Microsoft Excel."""
        items = self.grid_warnings.ItemsSource
        if not items:
            forms.alert(u"ไม่มีข้อมูลสำหรับส่งออก", title="Warning CHK")
            return

        filepath = forms.save_file(file_ext='csv', default_name='Revit_Warnings_Report.csv')
        if not filepath:
            return

        try:
            if sys.version_info[0] >= 3:
                with open(filepath, 'w', encoding='utf-8-sig', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow([
                        'Category Group',
                        'Status / Action',
                        'Description',
                        'Element Count',
                        'Element IDs',
                        'Revit Category',
                        'Family & Type',
                        'Workset',
                        'Level',
                        'Failure GUID'
                    ])
                    for r in items:
                        writer.writerow([
                            str(r.CategoryGroup),
                            str(r.StatusIcon),
                            str(r.Description),
                            str(r.ElementCount),
                            str(r.FailingIdsStr),
                            str(r.CategoryNamesStr),
                            str(r.FamilyTypesStr),
                            str(r.WorksetsStr),
                            str(r.LevelsStr),
                            str(r.FailureGuid)
                        ])
            else:
                with open(filepath, 'wb') as f:
                    f.write(b'\xef\xbb\xbf')
                    writer = csv.writer(f)
                    writer.writerow([
                        'Category Group',
                        'Status / Action',
                        'Description',
                        'Element Count',
                        'Element IDs',
                        'Revit Category',
                        'Family & Type',
                        'Workset',
                        'Level',
                        'Failure GUID'
                    ])
                    for r in items:
                        writer.writerow([
                            r.CategoryGroup.encode('utf-8') if isinstance(r.CategoryGroup, unicode) else str(r.CategoryGroup),
                            r.StatusIcon.encode('utf-8') if isinstance(r.StatusIcon, unicode) else str(r.StatusIcon),
                            r.Description.encode('utf-8') if isinstance(r.Description, unicode) else str(r.Description),
                            str(r.ElementCount),
                            r.FailingIdsStr.encode('utf-8') if isinstance(r.FailingIdsStr, unicode) else str(r.FailingIdsStr),
                            r.CategoryNamesStr.encode('utf-8') if isinstance(r.CategoryNamesStr, unicode) else str(r.CategoryNamesStr),
                            r.FamilyTypesStr.encode('utf-8') if isinstance(r.FamilyTypesStr, unicode) else str(r.FamilyTypesStr),
                            r.WorksetsStr.encode('utf-8') if isinstance(r.WorksetsStr, unicode) else str(r.WorksetsStr),
                            r.LevelsStr.encode('utf-8') if isinstance(r.LevelsStr, unicode) else str(r.LevelsStr),
                            str(r.FailureGuid)
                        ])

            forms.alert(u"ส่งออกรายงาน Warnings เรียบร้อยแล้วที่:\n{0}".format(filepath), title="Warning CHK สำเร็จ")

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการบันทึกไฟล์: {0}".format(unicode(ex)), title="Error")

    def on_refresh(self, sender, args):
        """Re-scan model warnings (Modeless)."""
        def _do_refresh(uiapp):
            act_uidoc = uiapp.ActiveUIDocument
            target_doc = act_uidoc.Document if act_uidoc else doc
            self.load_data(target_doc)
        self._raise_revit_action(_do_refresh)

    def on_close(self, sender, args):
        """Close window."""
        self.Close()


def main(xaml_path=None):
    """Main launcher (Modeless: identical architecture to MH Connection QA)."""
    if not doc:
        forms.alert(u"กรุณาเปิดไฟล์โครงการ Revit ก่อนใช้งาน", title="Warning CHK", exitscript=True)

    try:
        # If already open, bring to front
        for f in OPEN_WARNING_CHK:
            try:
                f.Activate()
                return
            except Exception:
                pass

        if not xaml_path or not os.path.exists(xaml_path):
            bundle_dir = os.path.dirname(os.path.abspath(__file__))
            alt = os.path.join(bundle_dir, "ui.xaml")
            if os.path.exists(alt):
                xaml_path = alt

        if not xaml_path or not os.path.exists(xaml_path):
            xaml_path = script.get_bundle_file('ui.xaml')

        if not xaml_path or not os.path.exists(xaml_path):
            forms.alert(u"ไม่พบไฟล์ ui.xaml สำหรับ Warning CHK", title="Warning CHK Error", exitscript=True)

        window = WarningChkWindow(xaml_path)
        OPEN_WARNING_CHK.append(window)
        window.Show()

    except Exception as ex:
        err_msg = traceback.format_exc()
        try:
            log_dir = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit')
            log_file = os.path.join(log_dir, 'warning_chk_error.log')
            with open(log_file, 'w') as f:
                f.write(err_msg)
        except Exception:
            pass
        forms.alert(u"เกิดข้อผิดพลาดในการเปิด Warning CHK:\n\n{0}".format(unicode(ex)), title="Warning CHK Error")


if __name__ == "__main__":
    main()
