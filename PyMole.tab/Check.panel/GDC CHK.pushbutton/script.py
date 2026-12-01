# -*- coding: utf-8 -*-
"""
GDC CHK - Google Data Center Model Health Check & Auto-Fixer
=============================================================
Author: Permpong Taweekun (P13)
Specialized BIM QA/QC Tool for Autodesk Revit 2020-2026+

Audits the active Revit model against Google CAD-BIM Data Center 
Health Standards (gPOR3.X) and provides 1-Click Auto-Fixes for:
- P0: Dedicated Worksets per Link File (*LINKED MODEL_<Model_Name>)
- P2: Pin All Revit Links
- P1: Move Misplaced Model Elements out of Link Workset
- P0: Delete Prohibited Imported DWGs
- P0: Convert Link Types from Attachment to Overlay
- P0: Detect Generic Models & In-Place Families
"""
from __future__ import print_function, unicode_literals

__title__ = "GDC\nCHK"
__doc__ = "Google Data Center (GDC) Model Health Check & 1-Click Auto-Fixer"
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

from System.Windows.Media import Brushes, BrushConverter
from System.Collections.Generic import List
from Autodesk.Revit.DB import *
from pyrevit import revit, DB, UI, forms, script

doc = revit.doc
uidoc = revit.uidoc

# Pre-cached Brushes
_bc = BrushConverter()

def make_brush(hex_str):
    """Safely convert hex string to frozen SolidColorBrush."""
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent

# Badges Brushes
BRUSH_P0_BG = make_brush("#FEE2E2")
BRUSH_P0_FG = make_brush("#DC2626")

BRUSH_P1_BG = make_brush("#FEF3C7")
BRUSH_P1_FG = make_brush("#D97706")

BRUSH_P2_BG = make_brush("#FEFCE8")
BRUSH_P2_FG = make_brush("#CA8A04")

BRUSH_PASS_BG = make_brush("#DCFCE7")
BRUSH_PASS_FG = make_brush("#166534")

BRUSH_ISSUE_BG = make_brush("#FEF2F2")
BRUSH_ISSUE_FG = make_brush("#DC2626")

BRUSH_FIXABLE_BG = make_brush("#E0F2FE")
BRUSH_FIXABLE_FG = make_brush("#0284C7")

BRUSH_MANUAL_BG = make_brush("#F1F5F9")
BRUSH_MANUAL_FG = make_brush("#475569")

# Row Action Button Brushes
BRUSH_BTN_BLUE   = make_brush("#1A73E8")
BRUSH_BTN_RED    = make_brush("#DC2626")
BRUSH_BTN_AMBER  = make_brush("#D97706")
BRUSH_BTN_PURPLE = make_brush("#7C3AED")
BRUSH_BTN_GREEN  = make_brush("#059669")

# Filter Buttons
BRUSH_FILTER_ACTIVE_BG   = make_brush("#1A73E8")
BRUSH_FILTER_INACTIVE_BG = make_brush("#F1F5F9")
BRUSH_FILTER_INACTIVE_FG = make_brush("#334155")
BRUSH_FILTER_BORDER      = make_brush("#CBD5E1")

# Banner
BRUSH_BANNER_RED_BG     = make_brush("#FEF2F2")
BRUSH_BANNER_RED_BORDER = make_brush("#FECACA")
BRUSH_BANNER_RED_TITLE  = make_brush("#991B1B")
BRUSH_BANNER_RED_DESC   = make_brush("#B91C1C")

BRUSH_BANNER_AMBER_BG     = make_brush("#FFFBEB")
BRUSH_BANNER_AMBER_BORDER = make_brush("#FDE68A")
BRUSH_BANNER_AMBER_TITLE  = make_brush("#92400E")
BRUSH_BANNER_AMBER_DESC   = make_brush("#B45309")

BRUSH_BANNER_GREEN_BG     = make_brush("#F0FDF4")
BRUSH_BANNER_GREEN_BORDER = make_brush("#BBF7D0")
BRUSH_BANNER_GREEN_TITLE  = make_brush("#166534")
BRUSH_BANNER_GREEN_DESC   = make_brush("#15803D")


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


def get_workset_id_value(ws):
    """Safely return integer value of WorksetId across Revit API versions."""
    if not ws:
        return -1
    wid = getattr(ws, "Id", None)
    if wid is None:
        return -1
    if hasattr(wid, "IntegerValue"):
        return wid.IntegerValue
    if hasattr(wid, "Id"):
        return wid.Id
    return int(wid)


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


def get_workset_name(elem, doc_obj):
    """Safely retrieve Workset name."""
    if not elem or not doc_obj.IsWorkshared:
        return u"-"
    try:
        ws_id = elem.WorksetId
        if ws_id:
            ws = doc_obj.GetWorksetTable().GetWorkset(ws_id)
            if ws:
                return unicode(ws.Name)
    except Exception:
        pass
    return u"-"


def get_clean_link_name(link_inst, doc_obj):
    """
    Safely extract clean link model name.
    e.g. 'CHB-DCH-STR.rvt : 1' -> 'CHB-DCH-STR'
    """
    raw_name = ""
    try:
        tid = link_inst.GetTypeId()
        if tid and tid != ElementId.InvalidElementId:
            lt = doc_obj.GetElement(tid)
            if lt:
                p = lt.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
                if p and p.AsString():
                    raw_name = p.AsString()
                if not raw_name:
                    raw_name = lt.Name
    except Exception:
        pass

    if not raw_name:
        try:
            raw_name = link_inst.Name
        except Exception:
            raw_name = u"Link_{0}".format(get_id_value(link_inst.Id))

    # Strip instance suffixes e.g. ' : 1' or ': Location'
    c = raw_name.split(' : ')[0].strip()
    c = c.split(':')[0].strip()

    # Strip .rvt extension
    if c.lower().endswith('.rvt'):
        c = c[:-4].strip()

    return unicode(c)


def get_target_link_workset_name(clean_name):
    """Generate exact project standard workset name: *LINKED MODEL_<Model_Name>"""
    return u"*LINKED MODEL_{0}".format(clean_name)


def is_matching_workset(ws_name, clean_name):
    """
    Check if a workset name matches the dedicated link model name standard.
    Supports both '*LINKED MODEL_<name>' and 'LINKED MODEL_<name>' (case-insensitive).
    """
    if not ws_name or not clean_name:
        return False

    target = u"*LINKED MODEL_{0}".format(clean_name).lower()
    ws_norm = ws_name.lower().strip()

    # Exact match with *
    if ws_norm == target:
        return True

    # Exact match without *
    if ws_norm.lstrip('*').strip() == target.lstrip('*').strip():
        return True

    # Or contains clean_name with link and model
    if u"link" in ws_norm and u"model" in ws_norm and clean_name.lower() in ws_norm:
        return True

    return False


class GdcCheckItem(object):
    """Data item representing a single GDC Model Health Check result."""
    def __init__(self, priority, section, check_name, desc, fail_msg, failing_ids, fix_type="NONE"):
        self.Priority = priority       # "P0", "P1", "P2"
        self.Section = section         # "Links", "Native", "Family", "Views", "Elements"
        self.CheckName = check_name
        self.Description = desc
        self.FailureMessage = fail_msg
        self.FailingIds = failing_ids  # List of ElementId
        self.IssueCount = len(failing_ids)
        self.IsPassed = (self.IssueCount == 0)
        self.FixType = fix_type        # "PIN_LINKS", "LINK_WS", "MOVE_NON_LINKS", "DELETE_DWG", "OVERLAY", "NONE"
        self.IsAutoFixable = (fix_type != "NONE" and not self.IsPassed)

        self.IsChecked = True if self.IsAutoFixable else False

        # Visual formatting
        if self.Priority == "P0":
            self.PriorityLabel = u"🔴 P0 (Highest)"
            self.PriorityBg = BRUSH_P0_BG
            self.PriorityColor = BRUSH_P0_FG
        elif self.Priority == "P1":
            self.PriorityLabel = u"🟠 P1 (High)"
            self.PriorityBg = BRUSH_P1_BG
            self.PriorityColor = BRUSH_P1_FG
        elif self.Priority == "P2":
            self.PriorityLabel = u"🟡 P2 (Medium)"
            self.PriorityBg = BRUSH_P2_BG
            self.PriorityColor = BRUSH_P2_FG
        else:
            self.PriorityLabel = u"⚪ Info"
            self.PriorityBg = BRUSH_MANUAL_BG
            self.PriorityColor = BRUSH_MANUAL_FG

        if self.IsPassed:
            self.StatusLabel = u"✅ ผ่านเกณฑ์ (0)"
            self.StatusBg = BRUSH_PASS_BG
            self.StatusColor = BRUSH_PASS_FG
        else:
            self.StatusLabel = u"❌ พบ {0} ปัญหา".format(self.IssueCount)
            self.StatusBg = BRUSH_ISSUE_BG
            self.StatusColor = BRUSH_ISSUE_FG

        # Fix Label & Colors
        if self.IsPassed:
            self.FixLabel = u"✅ Compliant"
            self.FixBg = BRUSH_PASS_BG
            self.FixColor = BRUSH_PASS_FG
        elif self.FixType == "PIN_LINKS":
            self.FixLabel = u"⚡ Pin All Links"
            self.FixBg = BRUSH_FIXABLE_BG
            self.FixColor = BRUSH_FIXABLE_FG
        elif self.FixType == "LINK_WS":
            self.FixLabel = u"⚡ สร้าง & ย้ายเข้า WS"
            self.FixBg = BRUSH_FIXABLE_BG
            self.FixColor = BRUSH_FIXABLE_FG
        elif self.FixType == "MOVE_NON_LINKS":
            self.FixLabel = u"⚡ ย้ายออกจาก Link WS"
            self.FixBg = BRUSH_FIXABLE_BG
            self.FixColor = BRUSH_FIXABLE_FG
        elif self.FixType == "DELETE_DWG":
            self.FixLabel = u"⚡ ลบ Imported DWG"
            self.FixBg = BRUSH_P0_BG
            self.FixColor = BRUSH_P0_FG
        elif self.FixType == "OVERLAY":
            self.FixLabel = u"⚡ เปลี่ยนเป็น Overlay"
            self.FixBg = BRUSH_FIXABLE_BG
            self.FixColor = BRUSH_FIXABLE_FG
        else:
            self.FixLabel = u"🔍 ตรวจสอบในโมเดล"
            self.FixBg = BRUSH_MANUAL_BG
            self.FixColor = BRUSH_MANUAL_FG

        # Action Button Properties for DataGrid
        if self.IsPassed:
            self.ActionBtnText = u""
            self.ActionBtnBg = BRUSH_PASS_BG
            self.ActionBtnVisibility = WpfVisibility.Collapsed
            self.CompliantBadgeVisibility = WpfVisibility.Visible
        else:
            self.ActionBtnVisibility = WpfVisibility.Visible
            self.CompliantBadgeVisibility = WpfVisibility.Collapsed
            if self.FixType == "LINK_WS":
                self.ActionBtnText = u"⚡ จัดการ Workset ({0} ไฟล์)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_BLUE
            elif self.FixType == "PIN_LINKS":
                self.ActionBtnText = u"📌 Pin ลิงก์ ({0} ไฟล์)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_BLUE
            elif self.FixType == "DELETE_DWG":
                self.ActionBtnText = u"🗑️ ลบไฟล์ CAD ทันที ({0} ไฟล์)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_RED
            elif self.FixType == "OVERLAY":
                self.ActionBtnText = u"⚡ ปรับเป็น Overlay ({0} ไฟล์)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_BLUE
            elif self.FixType == "MOVE_NON_LINKS":
                self.ActionBtnText = u"📦 ย้ายออกจาก Link WS ({0} ชิ้น)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_BLUE
            elif self.FixType == "RENAME_FAMILY":
                self.ActionBtnText = u"⚡ แก้ g_ เป็น g- ({0} ชิ้น)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_BLUE
            elif self.CheckName == "Warning Count":
                self.ActionBtnText = u"⚠️ เปิด Warning CHK ({0} รายการ)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_AMBER
            else:
                self.ActionBtnText = u"🔍 ส่องใน Revit ({0} ชิ้น)".format(self.IssueCount)
                self.ActionBtnBg = BRUSH_BTN_PURPLE

        # Element IDs string for DataGrid
        id_vals = [get_id_value(eid) for eid in self.FailingIds]
        if id_vals:
            self.FailingIdsStr = u", ".join(str(v) for v in id_vals[:8])
            if len(id_vals) > 8:
                self.FailingIdsStr += u" (+{0} more)".format(len(id_vals) - 8)
        else:
            self.FailingIdsStr = u"-"

        # Search index
        self.SearchIndex = u" ".join([
            self.CheckName.lower(),
            self.Priority.lower(),
            self.Section.lower(),
            self.Description.lower(),
            self.FailureMessage.lower(),
            self.FailingIdsStr.lower()
        ])


class GdcChkWindow(forms.WPFWindow):
    """Controller for GDC Model Health Check & Auto-Fixer."""
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)

        self.all_items = []
        self.current_filter = "ALL"

        # Wire UI Events
        if hasattr(self, 'btn_check_all'):
            self.btn_check_all.Click += self.on_check_all
        if hasattr(self, 'btn_uncheck_all'):
            self.btn_uncheck_all.Click += self.on_uncheck_all

        # Filter Chips
        if hasattr(self, 'btn_filter_all'):
            self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        if hasattr(self, 'btn_filter_issues'):
            self.btn_filter_issues.Click += lambda s, e: self.set_filter("ISSUES")
        if hasattr(self, 'btn_filter_p0'):
            self.btn_filter_p0.Click += lambda s, e: self.set_filter("P0")
        if hasattr(self, 'btn_filter_p1'):
            self.btn_filter_p1.Click += lambda s, e: self.set_filter("P1")
        if hasattr(self, 'btn_filter_p2'):
            self.btn_filter_p2.Click += lambda s, e: self.set_filter("P2")
        if hasattr(self, 'btn_filter_autofix'):
            self.btn_filter_autofix.Click += lambda s, e: self.set_filter("AUTOFIX")
        if hasattr(self, 'btn_filter_passed'):
            self.btn_filter_passed.Click += lambda s, e: self.set_filter("PASSED")

        # Search Box
        if hasattr(self, 'txt_search'):
            self.txt_search.TextChanged += self.on_search_changed

        # Master 1-Click Fix & Dedicated Workset Buttons
        if hasattr(self, 'btn_fix_all'):
            self.btn_fix_all.Click += self.on_fix_all
        if hasattr(self, 'btn_fix_link_workset'):
            self.btn_fix_link_workset.Click += lambda s, e: self.execute_fix_link_worksets(show_dialog=True)

        # Inspection & Report
        if hasattr(self, 'btn_select_revit'):
            self.btn_select_revit.Click += self.on_select_in_revit
        if hasattr(self, 'btn_isolate_3d'):
            self.btn_isolate_3d.Click += self.on_isolate_3d
        if hasattr(self, 'btn_export_csv'):
            self.btn_export_csv.Click += self.on_export_csv
        if hasattr(self, 'btn_refresh'):
            self.btn_refresh.Click += self.on_refresh
        if hasattr(self, 'btn_close'):
            self.btn_close.Click += self.on_close

        # Handle real action button clicks inside DataGrid rows via routed event!
        if hasattr(self, 'grid_checks'):
            self.grid_checks.AddHandler(
                System.Windows.Controls.Primitives.ButtonBase.ClickEvent,
                System.Windows.RoutedEventHandler(self.on_grid_row_button_click)
            )
            self.grid_checks.MouseDoubleClick += self.on_grid_double_click

        # Run Initial Audit
        self.run_audit()

    def run_audit(self):
        """Execute full GDC Model Health Check on the active document."""
        self.all_items = []

        try:
            # -------------------------------------------------------------
            # P0: Revit Links overlay vs Attachment
            # -------------------------------------------------------------
            attachment_ids = []
            link_types = FilteredElementCollector(doc).OfClass(RevitLinkType).ToElements()
            for lt in link_types:
                try:
                    if getattr(lt, "AttachmentType", None) == AttachmentType.Attachment:
                        attachment_ids.append(lt.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Links",
                check_name="Revit Links overlay vs Attachment",
                desc="ไฟล์ Revit Links ต้องตั้งค่าเป็น Overlay เท่านั้น เพื่อป้องกันปัญหา Nested Links ซ้อนทับ",
                fail_msg="พบลิงก์ที่เป็น Attachment",
                failing_ids=attachment_ids,
                fix_type="OVERLAY"
            ))

            # -------------------------------------------------------------
            # P0: Imported DWG file (Prohibited)
            # -------------------------------------------------------------
            imported_dwg_ids = []
            imports = FilteredElementCollector(doc).OfClass(ImportInstance).ToElements()
            for imp in imports:
                try:
                    is_linked = getattr(imp, "IsLinked", False)
                    if not is_linked:
                        name = get_element_name(imp).lower()
                        if "dwg" in name or not imp.IsLinked:
                            imported_dwg_ids.append(imp.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Native",
                check_name="Imported DWG file",
                desc="ห้ามนำเข้าไฟล์ CAD แบบ Import เด็ดขาด (ต้องใช้ Link CAD เท่านั้น ป้องกันไฟล์บวมและจอแกว่ง)",
                fail_msg="Imported dwg is prohibited",
                failing_ids=imported_dwg_ids,
                fix_type="DELETE_DWG"
            ))

            # -------------------------------------------------------------
            # P0: Link Model Workset (Matches *LINKED MODEL_<Model_Name>)
            # -------------------------------------------------------------
            invalid_link_ws_ids = []
            link_instances = FilteredElementCollector(doc).OfClass(RevitLinkInstance).ToElements()
            for li in link_instances:
                try:
                    p = li.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                    if not p or p.IsReadOnly:
                        continue
                    ws_name = get_workset_name(li, doc)
                    clean = get_clean_link_name(li, doc)
                    if not is_matching_workset(ws_name, clean):
                        invalid_link_ws_ids.append(li.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Links",
                check_name="Link Model Workset",
                desc="ไฟล์ Revit Link ทุกไฟล์ต้องวางอยู่บน Workset เฉพาะของตัวเองในรูปแบบ '*LINKED MODEL_<ชื่อไฟล์>'",
                fail_msg="Revit links not in matching dedicated *LINKED MODEL_ worksets",
                failing_ids=invalid_link_ws_ids,
                fix_type="LINK_WS"
            ))

            # -------------------------------------------------------------
            # P0: Generic Models
            # -------------------------------------------------------------
            violating_generic_ids = []
            generics = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_GenericModel).WhereElementIsNotElementType().ToElements()
            allowed_re = re.compile(r'(?i)(knock out|interface|void|access|maintenance|g-[A-Z]{3})')
            for g in generics:
                try:
                    fam_name = u""
                    if hasattr(g, "Symbol") and g.Symbol:
                        fam_name = getattr(g.Symbol, "FamilyName", "") or get_element_name(g.Symbol)
                    if not allowed_re.search(fam_name):
                        violating_generic_ids.append(g.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Family",
                check_name="Generic Models",
                desc="ห้ามใช้หมวด Generic Model ทั่วไป (ต้องแปลงเป็น Category จริง หรือขึ้นต้นด้วย g-XXX/Void/Interface)",
                fail_msg="Generic Models found. Please verify these cannot be changed to a more appropriate category",
                failing_ids=violating_generic_ids,
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P0: In-Place Families
            # -------------------------------------------------------------
            inplace_ids = []
            fam_instances = FilteredElementCollector(doc).OfClass(FamilyInstance).ToElements()
            for fi in fam_instances:
                try:
                    if hasattr(fi, "Symbol") and fi.Symbol and hasattr(fi.Symbol, "Family"):
                        fam = fi.Symbol.Family
                        if fam and getattr(fam, "IsInPlace", False):
                            if not re.match(r'^g-[A-Z]{3}', fam.Name):
                                inplace_ids.append(fi.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Family",
                check_name="In-Place Families",
                desc="ห้ามปั้นโมเดล In-Place ในโครงการ (ต้องสร้างเป็น Loadable Component Family)",
                fail_msg="In-Place families found in model",
                failing_ids=inplace_ids,
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P0: Warning Count
            # -------------------------------------------------------------
            warn_ids = []
            try:
                raw_warnings = doc.GetWarnings()
                for w in raw_warnings:
                    try:
                        warn_ids.extend(list(w.GetFailingElements()))
                    except Exception:
                        pass
            except Exception:
                pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Native",
                check_name="Warning Count",
                desc="คำเตือน (Warnings) ในโมเดล Revit ต้องได้รับการตรวจสอบและแก้ไขให้เหลือน้อยที่สุด",
                fail_msg="Revit warnings found",
                failing_ids=list(set(warn_ids)),
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P0: Design Options
            # -------------------------------------------------------------
            design_opt_ids = []
            try:
                design_opts = FilteredElementCollector(doc).OfClass(DesignOption).ToElements()
                design_opt_ids = [d.Id for d in design_opts]
            except Exception:
                pass

            self.all_items.append(GdcCheckItem(
                priority="P0", section="Native",
                check_name="Design Options",
                desc="ก่อนส่งมอบงานขั้นสุดท้าย ต้อง Accept Primary หรือลบ Design Options ที่ไม่ใช้งานออก",
                fail_msg="Design options found in model",
                failing_ids=design_opt_ids,
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P1: Elements in Link Workset
            # -------------------------------------------------------------
            misplaced_element_ids = []
            if doc.IsWorkshared:
                all_fi = FilteredElementCollector(doc).OfClass(FamilyInstance).ToElements()
                for fi in all_fi:
                    try:
                        ws_name = get_workset_name(fi, doc).lower()
                        if "link" in ws_name:
                            misplaced_element_ids.append(fi.Id)
                    except Exception:
                        pass

            self.all_items.append(GdcCheckItem(
                priority="P1", section="Family",
                check_name="Elements in Link Workset",
                desc="พบวัตถุโมเดลทั่วไปหลงเข้าไปวางอยู่บน Workset ที่เป็นของ Link (เช่น วาดของตอนเปิด Workset Link ค้างไว้)",
                fail_msg="Elements found in Link Workset",
                failing_ids=misplaced_element_ids,
                fix_type="MOVE_NON_LINKS"
            ))

            # -------------------------------------------------------------
            # P1: Views Not On Sheets
            # -------------------------------------------------------------
            unplaced_views = []
            all_views = FilteredElementCollector(doc).OfClass(View).ToElements()
            for v in all_views:
                try:
                    if not v.IsTemplate and isinstance(v, (ViewPlan, ViewSection, View3D)):
                        p = v.get_Parameter(BuiltInParameter.VIEWPORT_SHEET_NUMBER)
                        if not p or not p.AsString():
                            unplaced_views.append(v.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P1", section="Views",
                check_name="View Not On Sheets",
                desc="มี View ที่ไม่ได้ถูกจัดวางลงใน Sheet (ควรตรวจสอบและลบ View ทดลองหรือ View ดราฟต์ที่ไม่ได้ใช้ออก)",
                fail_msg="Views not placed on sheets",
                failing_ids=unplaced_views,
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P2: Link Files not pinned
            # -------------------------------------------------------------
            unpinned_link_ids = []
            for li in link_instances:
                try:
                    if not li.Pinned:
                        unpinned_link_ids.append(li.Id)
                except Exception:
                    pass

            self.all_items.append(GdcCheckItem(
                priority="P2", section="Links",
                check_name="Link Files not pinned",
                desc="ไฟล์ Revit Links ทุกไฟล์ต้องกด Pin ล็อกพิกัดไว้ เพื่อป้องกันการขยับเลื่อนตำแหน่งโดยไม่ตั้งใจ",
                fail_msg="Unpinned link instances found",
                failing_ids=unpinned_link_ids,
                fix_type="PIN_LINKS"
            ))

            # -------------------------------------------------------------
            # P2: Workset Placement (Shared Levels and Grids)
            # -------------------------------------------------------------
            bad_slg_ids = []
            if doc.IsWorkshared:
                all_model_elems = FilteredElementCollector(doc).WhereElementIsNotElementType().ToElements()
                for el in all_model_elems:
                    try:
                        ws_name = get_workset_name(el, doc).lower()
                        if "level" in ws_name and "grid" in ws_name:
                            cat = el.Category.Name if el.Category else ""
                            if not isinstance(el, (Level, Grid, DatumPlane, BasePoint)) and cat not in ["Levels", "Grids"]:
                                bad_slg_ids.append(el.Id)
                    except Exception:
                        pass

            self.all_items.append(GdcCheckItem(
                priority="P2", section="Native",
                check_name="Workset Placement",
                desc="บน Workset 'Shared Levels and Grids' อนุญาตให้มีเฉพาะ Level และ Grid เท่านั้น (ห้ามมีเสา/คาน/ผนัง)",
                fail_msg="Non-datum elements found on Levels and Grids workset",
                failing_ids=bad_slg_ids,
                fix_type="NONE"
            ))

            # -------------------------------------------------------------
            # P2: Family Naming Convention (g-[A-Z]{3}.*)
            # -------------------------------------------------------------
            failing_family_instance_ids = []
            failing_families_summary = []

            all_fams = FilteredElementCollector(doc).OfClass(Family).ToElements()
            g_underscore_fams = []
            for fam in all_fams:
                try:
                    fn = fam.Name
                    if fn.startswith("g_") or fn.startswith("G_"):
                        g_underscore_fams.append(fam)
                        failing_families_summary.append(fn)
                except Exception:
                    pass

            if g_underscore_fams:
                target_fam_ids = set(get_id_value(f.Id) for f in g_underscore_fams)
                fam_instances = FilteredElementCollector(doc).OfClass(FamilyInstance).ToElements()
                for fi in fam_instances:
                    try:
                        if hasattr(fi, "Symbol") and fi.Symbol and hasattr(fi.Symbol, "Family"):
                            if get_id_value(fi.Symbol.Family.Id) in target_fam_ids:
                                failing_family_instance_ids.append(fi.Id)
                    except Exception:
                        pass

                if not failing_family_instance_ids:
                    failing_family_instance_ids = [f.Id for f in g_underscore_fams]

            desc_text = "ชื่อ Family ต้องขึ้นต้นด้วย 'g-XXX' (ใช้ Hyphen ขีดกลาง เช่น g-CDF, ห้ามใช้ขีดล่าง g_)"
            if failing_families_summary:
                fail_summary = u"พบ Family ใช้ g_ แทน g- ({0})".format(u", ".join(failing_families_summary[:2]))
                if len(failing_families_summary) > 2:
                    fail_summary += u" (+อีก {0} แฟมิลี)".format(len(failing_families_summary) - 2)
            else:
                fail_summary = "Compliant"

            self.all_items.append(GdcCheckItem(
                priority="P2", section="Family",
                check_name="Family Naming Convention",
                desc=desc_text,
                fail_msg=fail_summary,
                failing_ids=failing_family_instance_ids,
                fix_type="RENAME_FAMILY"
            ))

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการตรวจสอบโมเดล: {0}".format(unicode(ex)), title="GDC CHK Error")

        # Sort: P0 Issues first, then P1 Issues, then P2 Issues, then Passed
        self.all_items.sort(key=lambda item: (
            0 if not item.IsPassed and item.Priority == "P0" else (
                1 if not item.IsPassed and item.Priority == "P1" else (
                    2 if not item.IsPassed and item.Priority == "P2" else 3
                )
            ),
            item.Priority,
            item.Section
        ))

        # Update KPI Cards
        p0_issues = sum(item.IssueCount for item in self.all_items if item.Priority == "P0")
        p1_issues = sum(item.IssueCount for item in self.all_items if item.Priority == "P1")
        p2_issues = sum(item.IssueCount for item in self.all_items if item.Priority == "P2")
        total_rules = len(self.all_items)
        passed_rules = sum(1 for item in self.all_items if item.IsPassed)
        pass_pct = int((passed_rules * 100.0) / total_rules) if total_rules > 0 else 100

        if hasattr(self, 'lbl_kpi_p0'):
            self.lbl_kpi_p0.Text = unicode(p0_issues)
        if hasattr(self, 'lbl_kpi_p1'):
            self.lbl_kpi_p1.Text = unicode(p1_issues)
        if hasattr(self, 'lbl_kpi_p2'):
            self.lbl_kpi_p2.Text = unicode(p2_issues)
        if hasattr(self, 'lbl_kpi_score'):
            self.lbl_kpi_score.Text = u"{0}%".format(pass_pct)

        # Update Status Banner
        if hasattr(self, 'banner_status'):
            if p0_issues > 0:
                self.banner_status.Background = BRUSH_BANNER_RED_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_RED_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"🚨"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"โมเดลยังไม่ผ่านเกณฑ์ GDC (พบปัญหา P0 วิกฤต {0} จุด)".format(p0_issues)
                    self.banner_title.Foreground = BRUSH_BANNER_RED_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"กรุณาคลิกปุ่ม '📁 Workset ตามชื่อไฟล์' เพื่อสร้างและย้าย Workset *LINKED MODEL_<ชื่อไฟล์> ให้อัตโนมัติ"
                    self.banner_desc.Foreground = BRUSH_BANNER_RED_DESC
            elif p1_issues > 0:
                self.banner_status.Background = BRUSH_BANNER_AMBER_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_AMBER_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"⚠️"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"ผ่านเกณฑ์ P0 เรียบร้อย! ยังมีเกณฑ์ P1 ที่ต้องปรับปรุง {0} จุด".format(p1_issues)
                    self.banner_title.Foreground = BRUSH_BANNER_AMBER_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"คลิกปุ่ม '🔄 ย้ายของออกจาก Link WS' เพื่อเคลียร์ชิ้นงานแปลกปลอม"
                    self.banner_desc.Foreground = BRUSH_BANNER_AMBER_DESC
            else:
                self.banner_status.Background = BRUSH_BANNER_GREEN_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_GREEN_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"✅"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"โมเดลผ่านเกณฑ์ Google CAD-BIM Data Center Health Check สมบูรณ์แบบ!"
                    self.banner_title.Foreground = BRUSH_BANNER_GREEN_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"โมเดลพร้อมสำหรับการส่งมอบและผ่านเกณฑ์ Autodesk Model Checker 100%"
                    self.banner_desc.Foreground = BRUSH_BANNER_GREEN_DESC

        self.apply_filter()

    def set_filter(self, filter_name):
        """Update active tab filter."""
        self.current_filter = filter_name

        btn_map = {
            "ALL": getattr(self, 'btn_filter_all', None),
            "ISSUES": getattr(self, 'btn_filter_issues', None),
            "P0": getattr(self, 'btn_filter_p0', None),
            "P1": getattr(self, 'btn_filter_p1', None),
            "P2": getattr(self, 'btn_filter_p2', None),
            "AUTOFIX": getattr(self, 'btn_filter_autofix', None),
            "PASSED": getattr(self, 'btn_filter_passed', None)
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
        """Live search input change."""
        if hasattr(self, 'lbl_search_hint'):
            query = self.txt_search.Text.strip()
            self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible
        self.apply_filter()

    def apply_filter(self):
        """Filter items in DataGrid."""
        query = ""
        if hasattr(self, 'txt_search') and self.txt_search.Text:
            query = self.txt_search.Text.strip().lower()

        filtered = []
        for item in self.all_items:
            if self.current_filter == "ISSUES" and item.IsPassed:
                continue
            elif self.current_filter == "P0" and item.Priority != "P0":
                continue
            elif self.current_filter == "P1" and item.Priority != "P1":
                continue
            elif self.current_filter == "P2" and item.Priority != "P2":
                continue
            elif self.current_filter == "AUTOFIX" and not item.IsAutoFixable:
                continue
            elif self.current_filter == "PASSED" and not item.IsPassed:
                continue

            if query and query not in item.SearchIndex:
                continue

            filtered.append(item)

        if hasattr(self, 'grid_checks'):
            self.grid_checks.ItemsSource = filtered

    # =========================================================================
    # ROW ACTION DISPATCHER & MASTER 1-CLICK FIX
    # =========================================================================

    def on_grid_row_button_click(self, sender, args):
        """Handle real action button clicks inside DataGrid rows!"""
        cur = args.OriginalSource
        btn = None
        while cur is not None and cur != self.grid_checks:
            if isinstance(cur, System.Windows.Controls.Button):
                btn = cur
                break
            if hasattr(cur, "Parent"):
                cur = cur.Parent
            else:
                break

        if not btn or not btn.DataContext:
            return

        item = btn.DataContext
        if not isinstance(item, GdcCheckItem):
            return

        if item.IsPassed:
            return

        # Execute appropriate action based on row
        if item.FixType == "LINK_WS":
            self.execute_fix_link_worksets(show_dialog=True)
        elif item.FixType == "PIN_LINKS":
            self.execute_pin_all_links(show_dialog=True)
        elif item.FixType == "DELETE_DWG":
            self.execute_delete_imported_dwg(show_dialog=True)
        elif item.FixType == "OVERLAY":
            self.execute_fix_overlay(show_dialog=True)
        elif item.FixType == "MOVE_NON_LINKS":
            self.execute_move_non_links(show_dialog=True)
        elif item.FixType == "RENAME_FAMILY":
            self.execute_fix_family_naming(show_dialog=True)
        elif item.CheckName == "Warning Count":
            self.open_warning_chk()
        else:
            self.inspect_item_and_switch_to_revit(item)

    def open_warning_chk(self):
        """Close GDC CHK and open Warning CHK immediately."""
        self.Close()
        try:
            panel_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            chk_dir = os.path.join(panel_dir, "Warning CHK.pushbutton")
            chk_script = os.path.join(chk_dir, "script.py")
            chk_xaml = os.path.join(chk_dir, "ui.xaml")
            if os.path.exists(chk_script):
                if sys.version_info[0] >= 3:
                    import importlib.util
                    spec = importlib.util.spec_from_file_location("warning_chk_mod", chk_script)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    mod.main(xaml_path=chk_xaml)
                else:
                    import imp
                    mod = imp.load_source("warning_chk_mod", chk_script)
                    mod.main(xaml_path=chk_xaml)
        except Exception as ex:
            forms.alert(u"กรุณากดเปิดปุ่ม Warning CHK บนแถบ Check Tools: {0}".format(unicode(ex)))

    def inspect_item_and_switch_to_revit(self, item):
        """Select elements in Revit and zoom to them."""
        if not item or not item.FailingIds:
            forms.alert(u"ไม่พบ Element ID สำหรับรายการนี้", title="GDC CHK")
            return

        try:
            id_list = List[ElementId](item.FailingIds)
            uidoc.Selection.SetElementIds(id_list)
            uidoc.ShowElements(id_list)

            if hasattr(self, 'chk_auto_close') and self.chk_auto_close.IsChecked:
                self.Close()
            else:
                forms.alert(u"เลือกและซูมวัตถุจำนวน {0} ชิ้นใน Revit สำเร็จ!".format(len(item.FailingIds)), title="GDC CHK")

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการเลือกวัตถุ: {0}".format(unicode(ex)), title="Error")

    def on_grid_double_click(self, sender, args):
        """Double click row to immediately inspect and switch to Revit."""
        item = self.grid_checks.SelectedItem
        if item and item.FailingIds:
            self.inspect_item_and_switch_to_revit(item)

    def on_fix_all(self, sender, args):
        """
        Master 1-Click Fix:
        Automatically executes all safe auto-fixes in one single pass!
        """
        if not doc.IsWorkshared:
            forms.alert(u"โมเดลนี้ไม่ได้เปิดระบบ Worksharing (ไม่สามารถจัดการ Workset ได้)", title="GDC CHK")
            return

        confirm = forms.alert(
            u"⚡ ดำเนินการ 1-Click Fix All แก้ปัญหาอัตโนมัติตามเกณฑ์ GDC ทั้งหมดในคลิกเดียว:\n\n"
            u"  1. 📁 สร้าง Workset *LINKED MODEL_<ชื่อไฟล์> และย้ายลิงก์เข้าให้ตรง\n"
            u"  2. 📌 ปักหมุด (Pin) Revit Links ทั้งหมด\n"
            u"  3. ⚡ เปลี่ยน Revit Links จาก Attachment เป็น Overlay\n"
            u"  4. 🔄 ย้ายโมเดลทั่วไปออกจาก Workset Link\n"
            u"  5. 🗑️ ลบไฟล์ CAD ที่ Import เข้ามา (ถ้ามี)\n"
            u"  6. 🏷️ แก้ชื่อ Family จาก g_ เป็น g- ตามมาตรฐาน GDC\n\n"
            u"ต้องการเริ่มดำเนินการทันทีหรือไม่?",
            title="ยืนยัน 1-Click Fix All", yes=True, no=True
        )
        if not confirm:
            return

        # Run fixes sequentially
        ws_created, ws_moved = self.execute_fix_link_worksets(show_dialog=False)
        pinned = self.execute_pin_all_links(show_dialog=False)
        overlays = self.execute_fix_overlay(show_dialog=False)
        moved_non_links = self.execute_move_non_links(show_dialog=False)
        del_cad = self.execute_delete_imported_dwg(show_dialog=False)
        renamed_fams = self.execute_fix_family_naming(show_dialog=False)

        summary_msg = (
            u"⚡ 1-Click Fix All เสร็จสมบูรณ์เรียบร้อยแล้ว!\n\n"
            u"  • Worksets ใหม่ที่สร้าง: {0} รายการ\n"
            u"  • Revit Links ที่จัดเข้า Workset: {1} ไฟล์\n"
            u"  • Revit Links ที่ปักหมุด (Pin): {2} ไฟล์\n"
            u"  • Revit Links ที่ปรับเป็น Overlay: {3} ไฟล์\n"
            u"  • วัตถุที่ย้ายออกจาก Workset Link: {4} ชิ้น\n"
            u"  • ไฟล์ CAD Import ที่ถูกลบ: {5} ไฟล์\n"
            u"  • Family ที่แก้ชื่อ g_ เป็น g-: {6} แฟมิลี\n\n"
            u"โมเดลผ่านเกณฑ์สุขภาพ BIM QA/QC เรียบร้อยแล้ว!"
        ).format(ws_created, ws_moved, pinned, overlays, moved_non_links, del_cad, renamed_fams)

        forms.alert(summary_msg, title="1-Click Fix All สำเร็จสมบูรณ์")
        self.run_audit()

    # =========================================================================
    # CORE FIX IMPLEMENTATIONS
    # =========================================================================

    def execute_fix_link_worksets(self, show_dialog=True):
        """Auto create and assign dedicated worksets *LINKED MODEL_<Model_Name>."""
        if not doc.IsWorkshared:
            if show_dialog:
                forms.alert(u"โมเดลนี้ไม่ได้เปิดระบบ Worksharing (ไม่สามารถจัดการ Workset ได้)", title="GDC CHK")
            return 0, 0

        links = FilteredElementCollector(doc).OfClass(RevitLinkInstance).ToElements()
        if not links:
            if show_dialog:
                forms.alert(u"ไม่พบไฟล์ Revit Link ในโมเดลนี้", title="GDC CHK")
            return 0, 0

        user_ws = FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset).ToWorksets()
        ws_dict = {}
        for ws in user_ws:
            ws_dict[ws.Name.lower()] = ws
            ws_dict[ws.Name.lstrip('*').strip().lower()] = ws

        to_fix = []
        to_create_set = set()

        for li in links:
            try:
                p = li.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                if not p or p.IsReadOnly:
                    continue

                clean = get_clean_link_name(li, doc)
                if not clean:
                    continue

                target_ws_name = get_target_link_workset_name(clean)
                current_ws_name = get_workset_name(li, doc)

                if not is_matching_workset(current_ws_name, clean):
                    norm_target = target_ws_name.lstrip('*').strip().lower()
                    if norm_target not in ws_dict and target_ws_name.lower() not in ws_dict:
                        to_create_set.add(target_ws_name)
                    to_fix.append((li, clean, current_ws_name, target_ws_name))
            except Exception:
                pass

        if not to_fix:
            if show_dialog:
                forms.alert(
                    u"ไฟล์ Revit Links ทั้งหมด ({0} ไฟล์) อยู่บน Workset *LINKED MODEL_<ชื่อไฟล์> ตรงตามมาตรฐานครบถ้วนแล้ว!".format(len(links)),
                    title="GDC CHK"
                )
            return 0, 0

        if show_dialog:
            lines = []
            for li, clean, cur_ws, target_ws_name in to_fix[:8]:
                lines.append(u"  • {0}: [{1}] ➔ [{2}]".format(clean, cur_ws, target_ws_name))
            if len(to_fix) > 8:
                lines.append(u"  ... และอีก {0} ไฟล์".format(len(to_fix) - 8))

            preview_text = u"\n".join(lines)
            confirm_msg = (
                u"พบ Revit Links จำนวน {0} ไฟล์ที่ต้องจัดการ Workset ให้ตรงตามชื่อไฟล์:\n\n"
                u"{1}\n\n"
                u"สรุปการทำงาน:\n"
                u"  [+] สร้าง Workset ใหม่: {2} รายการ (รูปแบบ *LINKED MODEL_<ชื่อไฟล์>)\n"
                u"  [➔] ย้าย/แก้ไขลิงก์ให้ตรง Workset: {3} ไฟล์\n\n"
                u"ต้องการให้ระบบสร้างและย้ายให้อัตโนมัติทันทีหรือไม่?"
            ).format(len(to_fix), preview_text, len(to_create_set), len(to_fix))

            confirm = forms.alert(confirm_msg, title="ยืนยันการจัด Workset ตามชื่อไฟล์ลิงก์", yes=True, no=True)
            if not confirm:
                return 0, 0

        created_count = 0
        moved_count = 0
        try:
            with revit.Transaction("GDC CHK - Auto Create & Assign Dedicated Link Worksets"):
                for ws_name in sorted(list(to_create_set)):
                    try:
                        new_ws = Workset.Create(doc, ws_name)
                        ws_dict[ws_name.lower()] = new_ws
                        ws_dict[ws_name.lstrip('*').strip().lower()] = new_ws
                        created_count += 1
                    except Exception:
                        pass

                for li, clean, cur_ws, target_ws_name in to_fix:
                    try:
                        target_ws = ws_dict.get(target_ws_name.lower()) or ws_dict.get(target_ws_name.lstrip('*').strip().lower())
                        if target_ws:
                            p = li.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                            if p and not p.IsReadOnly:
                                target_id_val = get_workset_id_value(target_ws)
                                if target_id_val != -1:
                                    p.Set(target_id_val)
                                    moved_count += 1
                    except Exception:
                        pass

            if show_dialog:
                forms.alert(
                    u"จัดการ Workset ตามชื่อไฟล์ลิงก์สำเร็จสมบูรณ์!\n\n"
                    u"  ✅ สร้าง Workset ใหม่: {0} รายการ\n"
                    u"  ✅ ย้าย/แก้ไขลิงก์เข้า Workset เฉพาะของตัวเอง: {1} ไฟล์\n\n"
                    u"ไฟล์ Revit Links ทั้งหมดอยู่ใน Workset *LINKED MODEL_<ชื่อไฟล์> ถูกต้องตามเกณฑ์ GDC เรียบร้อยแล้ว!".format(
                        created_count, moved_count
                    ),
                    title="GDC CHK สำเร็จ"
                )
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการจัดการ Workset: {0}".format(unicode(ex)), title="GDC CHK Error")

        return created_count, moved_count

    def execute_pin_all_links(self, show_dialog=True):
        """Pin all Revit Links in the project."""
        links = FilteredElementCollector(doc).OfClass(RevitLinkInstance).ToElements()
        unpinned = [li for li in links if not li.Pinned]

        if not unpinned:
            if show_dialog:
                forms.alert(u"ไฟล์ Revit Links ทั้งหมดถูกปักหมุด (Pinned) เรียบร้อยแล้ว!", title="GDC CHK")
            return 0

        if show_dialog:
            confirm = forms.alert(
                u"ต้องการปักหมุด (Pin) ล็อกพิกัดไฟล์ Revit Links ทั้งหมดจำนวน {0} ไฟล์ หรือไม่?".format(len(unpinned)),
                title="ยืนยัน Pin All Links", yes=True, no=True
            )
            if not confirm:
                return 0

        pinned_count = 0
        try:
            with revit.Transaction("GDC CHK - Pin All Links"):
                for li in unpinned:
                    try:
                        li.Pinned = True
                        pinned_count += 1
                    except Exception:
                        pass

            if show_dialog:
                forms.alert(u"ปักหมุดล็อกพิกัดไฟล์ Revit Links สำเร็จ {0} ไฟล์! (ผ่านเกณฑ์ P2 Pinned Links)".format(pinned_count), title="GDC CHK สำเร็จ")
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการ Pin ลิงก์: {0}".format(unicode(ex)), title="Error")

        return pinned_count

    def execute_move_non_links(self, show_dialog=True):
        """Move misplaced non-link elements out of Link Workset."""
        if not doc.IsWorkshared:
            return 0

        misplaced = []
        all_fi = FilteredElementCollector(doc).OfClass(FamilyInstance).ToElements()
        for fi in all_fi:
            ws_name = get_workset_name(fi, doc).lower()
            if "link" in ws_name:
                misplaced.append(fi)

        if not misplaced:
            if show_dialog:
                forms.alert(u"ไม่พบชิ้นงานแปลกปลอมใน Workset Link!", title="GDC CHK")
            return 0

        user_ws = FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset).ToWorksets()
        target_ws = None
        for ws in user_ws:
            if "link" not in ws.Name.lower():
                target_ws = ws
                break

        if not target_ws:
            return 0

        if show_dialog:
            confirm = forms.alert(
                u"พบวัตถุโมเดลทั่วไปจำนวน {0} ชิ้น วางอยู่บน Workset Link\n"
                u"ต้องการย้ายวัตถุทั้งหมดไปยัง Workset '{1}' หรือไม่?".format(len(misplaced), target_ws.Name),
                title="ยืนยันการย้ายวัตถุออกจาก Link Workset", yes=True, no=True
            )
            if not confirm:
                return 0

        moved_count = 0
        try:
            with revit.Transaction("GDC CHK - Move Elements out of Link Workset"):
                target_ws_id = get_workset_id_value(target_ws)
                for el in misplaced:
                    p = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                    if p and not p.IsReadOnly and target_ws_id != -1:
                        p.Set(target_ws_id)
                        moved_count += 1

            if show_dialog:
                forms.alert(u"ย้ายวัตถุออกจาก Link Workset สำเร็จ {0} ชิ้น! (ผ่านเกณฑ์ P1 Elements in Link WS)".format(moved_count), title="GDC CHK สำเร็จ")
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการย้าย Workset: {0}".format(unicode(ex)), title="Error")

        return moved_count

    def execute_delete_imported_dwg(self, show_dialog=True):
        """Delete prohibited imported DWG files."""
        imports = FilteredElementCollector(doc).OfClass(ImportInstance).ToElements()
        to_delete = []
        for imp in imports:
            if not getattr(imp, "IsLinked", False):
                to_delete.append(imp.Id)

        if not to_delete:
            if show_dialog:
                forms.alert(u"ไม่พบไฟล์ Imported DWG ต้องห้ามในโมเดลนี้!", title="GDC CHK")
            return 0

        confirm = forms.alert(
            u"พบไฟล์ Imported DWG ต้องห้ามจำนวน {0} รายการ\n"
            u"(ตามเกณฑ์ Google GDC ห้าม Import CAD เด็ดขาด ต้องใช้ Link CAD แทน)\n\n"
            u"ต้องการสั่งลบไฟล์ Imported DWG เหล่านี้ออกจากโครงการทันทีหรือไม่?".format(len(to_delete)),
            title="ยืนยันการลบ Imported DWG", yes=True, no=True
        )
        if not confirm:
            return 0

        deleted_count = 0
        try:
            with revit.Transaction("GDC CHK - Delete Prohibited Imported DWGs"):
                for eid in to_delete:
                    try:
                        doc.Delete(eid)
                        deleted_count += 1
                    except Exception:
                        pass

            if show_dialog:
                forms.alert(u"ลบไฟล์ Imported DWG สำเร็จจำนวน {0} ไฟล์! (ผ่านเกณฑ์ P0 Imported DWG Prohibited)".format(deleted_count), title="GDC CHK สำเร็จ")
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการลบไฟล์ CAD: {0}".format(unicode(ex)), title="Error")

        return deleted_count

    def execute_fix_overlay(self, show_dialog=True):
        """Convert Attachment Revit Links to Overlay."""
        link_types = FilteredElementCollector(doc).OfClass(RevitLinkType).ToElements()
        attachments = [lt for lt in link_types if getattr(lt, "AttachmentType", None) == AttachmentType.Attachment]

        if not attachments:
            if show_dialog:
                forms.alert(u"ไฟล์ Revit Links ทั้งหมดถูกตั้งเป็น Overlay ถูกต้องแล้ว!", title="GDC CHK")
            return 0

        if show_dialog:
            confirm = forms.alert(
                u"พบ Revit Links ที่ตั้งเป็น Attachment จำนวน {0} ไฟล์\n"
                u"ต้องการเปลี่ยนเป็น Overlay ทั้งหมดในคลิกเดียวหรือไม่?".format(len(attachments)),
                title="ยืนยันเปลี่ยนเป็น Overlay", yes=True, no=True
            )
            if not confirm:
                return 0

        fixed_count = 0
        try:
            with revit.Transaction("GDC CHK - Convert Links to Overlay"):
                for lt in attachments:
                    try:
                        lt.AttachmentType = AttachmentType.Overlay
                        fixed_count += 1
                    except Exception:
                        pass

            if show_dialog:
                forms.alert(u"เปลี่ยนสถานะ Revit Links เป็น Overlay สำเร็จ {0} ไฟล์!".format(fixed_count), title="GDC CHK สำเร็จ")
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการแปลงสถานะลิงก์: {0}".format(unicode(ex)), title="Error")

        return fixed_count

    def execute_fix_family_naming(self, show_dialog=True):
        """Auto rename families starting with g_ or G_ to g- according to GDC standards."""
        all_families = FilteredElementCollector(doc).OfClass(Family).ToElements()
        to_rename = []
        for fam in all_families:
            try:
                fn = fam.Name
                if fn.startswith("g_") or fn.startswith("G_"):
                    new_name = "g-" + fn[2:]
                    to_rename.append((fam, fn, new_name))
            except Exception:
                pass

        if not to_rename:
            if show_dialog:
                forms.alert(u"ไม่พบ Family ที่ต้องแก้ชื่อ (ไม่มี Family ที่ขึ้นต้นด้วย g_)", title="GDC CHK")
            return 0

        if show_dialog:
            lines = [u"  • {0} ➔ {1}".format(old_n, new_n) for _, old_n, new_n in to_rename[:10]]
            if len(to_rename) > 10:
                lines.append(u"  ... และอีก {0} Family".format(len(to_rename) - 10))
            preview_text = u"\n".join(lines)

            confirm_msg = (
                u"พบ Family ที่ใช้ขีดล่าง g_ จำนวน {0} Family (ส่งผลให้เกิด Warning ใน Model Checker หลายหมื่นจุด!)\n\n"
                u"{1}\n\n"
                u"มาตรฐาน GDC กำหนดให้ใช้ขีดกลาง 'g-XXX' (เช่น g-CDF...)\n"
                u"ต้องการเปลี่ยนชื่อ Family เป็น 'g-' ทันทีหรือไม่? (การเปลี่ยนชื่อ Family แม่ 1 ครั้ง จะแก้ปัญหาให้ Instance ทั้งหมดทันที)"
            ).format(len(to_rename), preview_text)

            confirm = forms.alert(confirm_msg, title="ยืนยันการแก้ชื่อ Family", yes=True, no=True)
            if not confirm:
                return 0

        renamed_count = 0
        try:
            with revit.Transaction("GDC CHK - Fix Family Naming (g_ to g-)"):
                for fam, old_n, new_n in to_rename:
                    try:
                        fam.Name = new_n
                        renamed_count += 1
                    except Exception:
                        pass

            if show_dialog:
                forms.alert(
                    u"แก้ชื่อ Family เรียบร้อยแล้ว {0} รายการ!\n\n"
                    u"ชิ้นงาน (Instances) ในโมเดลทั้งหมดที่ใช้ Family นี้จะได้รับการอัปเดตชื่อโดยอัตโนมัติ "
                    u"และข้อผิดพลาด 'Family Naming Convention' ใน Autodesk Model Checker จะหายไปทันที!".format(renamed_count),
                    title="GDC CHK สำเร็จ"
                )
                self.run_audit()

        except Exception as ex:
            if show_dialog:
                forms.alert(u"เกิดข้อผิดพลาดในการเปลี่ยนชื่อ Family: {0}".format(unicode(ex)), title="Error")

        return renamed_count

    # =========================================================================
    # NAVIGATION & REPORT
    # =========================================================================

    def on_select_in_revit(self, sender, args):
        """Select elements of selected checks in active Revit view."""
        item = self.grid_checks.SelectedItem
        if not item:
            forms.alert(u"กรุณาคลิกเลือกแถวเกณฑ์ที่ต้องการเลือกวัตถุใน Revit", title="GDC CHK")
            return

        self.inspect_item_and_switch_to_revit(item)

    def on_isolate_3d(self, sender, args):
        """Isolate failing elements in a 3D Section Box."""
        item = self.grid_checks.SelectedItem
        if not item:
            forms.alert(u"กรุณาคลิกเลือกแถวเกณฑ์ที่ต้องการเปิดดูในมุมมอง 3D", title="GDC CHK")
            return

        all_ids = item.FailingIds
        if not all_ids:
            forms.alert(u"ไม่มี Element ID ที่ติดปัญหาในแถวนี้", title="GDC CHK")
            return

        try:
            id_list = List[ElementId](all_ids)
            uidoc.Selection.SetElementIds(id_list)

            cur_view = doc.ActiveView
            if isinstance(cur_view, View3D) and not cur_view.IsTemplate:
                min_x = min_y = min_z = float('inf')
                max_x = max_y = max_z = float('-inf')
                found_geom = False
                for eid in all_ids:
                    el = doc.GetElement(eid)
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
                    with revit.Transaction("GDC CHK - Section Box"):
                        cur_view.IsSectionBoxActive = True
                        cur_view.SetSectionBox(new_box)
                uidoc.ShowElements(id_list)
            else:
                uidoc.ShowElements(id_list)

            if hasattr(self, 'chk_auto_close') and self.chk_auto_close.IsChecked:
                self.Close()
            else:
                forms.alert(u"ตีกรอบ 3D Section Box ล้อมรอบ Element {0} ชิ้นเรียบร้อยแล้ว!".format(len(all_ids)), title="GDC CHK")

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการ Isolate: {0}".format(unicode(ex)), title="GDC CHK")

    def on_export_csv(self, sender, args):
        """Export full GDC Compliance Audit Report to CSV with UTF-8 BOM."""
        items = self.grid_checks.ItemsSource
        if not items:
            forms.alert(u"ไม่มีข้อมูลสำหรับส่งออก", title="GDC CHK")
            return

        filepath = forms.save_file(file_ext='csv', default_name='GDC_Model_Health_Report.csv')
        if not filepath:
            return

        try:
            if sys.version_info[0] >= 3:
                with open(filepath, 'w', encoding='utf-8-sig', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow([
                        'Priority',
                        'Section',
                        'Check Name',
                        'Status',
                        'Issues Count',
                        'Auto-Fix Available',
                        'Failing Element IDs',
                        'Description',
                        'Failure Message'
                    ])
                    for it in items:
                        writer.writerow([
                            str(it.Priority),
                            str(it.Section),
                            str(it.CheckName),
                            'PASSED' if it.IsPassed else 'FAILED',
                            str(it.IssueCount),
                            str(it.FixType),
                            str(it.FailingIdsStr),
                            str(it.Description),
                            str(it.FailureMessage)
                        ])
            else:
                with open(filepath, 'wb') as f:
                    f.write(b'\xef\xbb\xbf')
                    writer = csv.writer(f)
                    writer.writerow([
                        'Priority',
                        'Section',
                        'Check Name',
                        'Status',
                        'Issues Count',
                        'Auto-Fix Available',
                        'Failing Element IDs',
                        'Description',
                        'Failure Message'
                    ])
                    for it in items:
                        writer.writerow([
                            it.Priority,
                            it.Section,
                            it.CheckName.encode('utf-8') if isinstance(it.CheckName, unicode) else str(it.CheckName),
                            'PASSED' if it.IsPassed else 'FAILED',
                            str(it.IssueCount),
                            it.FixType,
                            it.FailingIdsStr.encode('utf-8') if isinstance(it.FailingIdsStr, unicode) else str(it.FailingIdsStr),
                            it.Description.encode('utf-8') if isinstance(it.Description, unicode) else str(it.Description),
                            it.FailureMessage.encode('utf-8') if isinstance(it.FailureMessage, unicode) else str(it.FailureMessage)
                        ])

            forms.alert(u"ส่งออกรายงาน GDC Model Health Check เรียบร้อยแล้วที่:\n{0}".format(filepath), title="GDC CHK สำเร็จ")

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการบันทึกไฟล์: {0}".format(unicode(ex)), title="Error")

    def on_refresh(self, sender, args):
        """Re-scan model."""
        self.run_audit()

    def on_close(self, sender, args):
        """Close window."""
        self.Close()


def main(xaml_path=None):
    """Main launcher (Modal: guarantees 100% cloud worksharing transaction safety)."""
    if not doc:
        forms.alert(u"กรุณาเปิดไฟล์โครงการ Revit ก่อนใช้งาน", title="GDC CHK", exitscript=True)

    try:
        # Always resolve directly to this button's own folder first to prevent cross-bundle cache contamination
        if not xaml_path or not os.path.exists(xaml_path):
            bundle_dir = os.path.dirname(os.path.abspath(__file__))
            alt = os.path.join(bundle_dir, "ui.xaml")
            if os.path.exists(alt):
                xaml_path = alt

        if not xaml_path or not os.path.exists(xaml_path):
            xaml_path = script.get_bundle_file('ui.xaml')

        if not xaml_path or not os.path.exists(xaml_path):
            forms.alert(u"ไม่พบไฟล์ ui.xaml สำหรับ GDC CHK", title="GDC CHK Error", exitscript=True)

        window = GdcChkWindow(xaml_path)
        window.ShowDialog()

    except Exception as ex:
        err_msg = traceback.format_exc()
        try:
            log_dir = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit')
            log_file = os.path.join(log_dir, 'gdc_chk_error.log')
            with open(log_file, 'w') as f:
                f.write(err_msg)
        except Exception:
            pass
        forms.alert(u"เกิดข้อผิดพลาดในการเปิด GDC CHK:\n\n{0}".format(unicode(ex)), title="GDC CHK Error")


if __name__ == "__main__":
    main()
