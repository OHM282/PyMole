# -*- coding: utf-8 -*-
"""
OVA CHK - Revit Links Overlay vs Attachment Checker & Fixer
=============================================================
Author: Permpong Taweekun (P13)
Specialized BIM Tool to solve Autodesk Model Checker QA/QC issue:
"Revit Links overlay vs Attachment"

Audits all Revit Links in the active model, identifies links set to Attachment,
and provides a 1-click batch fix to convert them to Overlay (BIM compliant).
Also traces and identifies Parent Models for Nested Links!
"""
from __future__ import print_function, unicode_literals

__title__ = "OVA\nCHK"
__doc__ = "Check & fix Revit Links Reference Type (Overlay vs Attachment) to resolve Model Checker issues."
__author__ = "Permpong Taweekun (P13)"

import os
import sys
import re
import csv
import subprocess
import traceback
import clr
import System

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

BRUSH_BANNER_WARN_BG = make_brush("#FFFBEB")
BRUSH_BANNER_WARN_BORDER = make_brush("#FDE68A")
BRUSH_BANNER_WARN_TITLE = make_brush("#92400E")
BRUSH_BANNER_WARN_DESC = make_brush("#B45309")

BRUSH_BANNER_OK_BG = make_brush("#F0FDF4")
BRUSH_BANNER_OK_BORDER = make_brush("#BBF7D0")
BRUSH_BANNER_OK_TITLE = make_brush("#166534")
BRUSH_BANNER_OK_DESC = make_brush("#15803D")

BRUSH_FILTER_ACTIVE_BG = make_brush("#1B365D")
BRUSH_FILTER_INACTIVE_BG = make_brush("#F1F5F9")
BRUSH_FILTER_INACTIVE_FG = make_brush("#334155")
BRUSH_FILTER_BORDER = make_brush("#CBD5E1")

BRUSH_ROW_GREEN_BG = make_brush("#F0FDF4")
BRUSH_ROW_RED_BG = make_brush("#FEF2F2")
BRUSH_ROW_PURPLE_BG = make_brush("#FAF5FF")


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


def get_link_name(link_type):
    """Safely retrieve Link file name."""
    if not link_type:
        return u"-"
    try:
        p = link_type.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        if p and p.AsString():
            return unicode(p.AsString())
    except Exception:
        pass
    try:
        p = link_type.get_Parameter(BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p and p.AsString():
            return unicode(p.AsString())
    except Exception:
        pass
    try:
        return unicode(link_type.Name)
    except Exception:
        pass
    try:
        return unicode(Element.Name.__get__(link_type))
    except Exception:
        return u"Link_{0}".format(get_id_value(link_type.Id))


def get_parent_link_info(link_type, all_top_links_dict=None):
    """
    Trace parent link for nested links.
    Returns: (parent_name, parent_path, parent_id_str)
    """
    parent_name = u"-"
    parent_path = u"-"
    parent_id_str = u"-"

    if not getattr(link_type, 'IsNestedLink', False):
        return (parent_name, parent_path, parent_id_str)

    # 1. Try RevitLinkType.GetParentId()
    try:
        if hasattr(link_type, "GetParentId"):
            pid = link_type.GetParentId()
            if pid and pid != ElementId.InvalidElementId:
                parent_el = doc.GetElement(pid)
                if parent_el:
                    parent_name = get_link_name(parent_el)
                    parent_id_str = unicode(get_id_value(pid))
                    ext_ref = parent_el.GetExternalFileReference()
                    if ext_ref:
                        try:
                            parent_path = unicode(ModelPathUtils.ConvertModelPathToUserVisiblePath(ext_ref.GetPath()))
                        except Exception:
                            pass
                    return (parent_name, parent_path, parent_id_str)
    except Exception:
        pass

    # 2. Try RevitLinkType.GetRootId()
    try:
        if hasattr(link_type, "GetRootId"):
            rid = link_type.GetRootId()
            if rid and rid != ElementId.InvalidElementId:
                root_el = doc.GetElement(rid)
                if root_el:
                    parent_name = get_link_name(root_el)
                    parent_id_str = unicode(get_id_value(rid))
                    ext_ref = root_el.GetExternalFileReference()
                    if ext_ref:
                        try:
                            parent_path = unicode(ModelPathUtils.ConvertModelPathToUserVisiblePath(ext_ref.GetPath()))
                        except Exception:
                            pass
                    return (parent_name, parent_path, parent_id_str)
    except Exception:
        pass

    # 3. Fallback: Search child ids in top links
    if all_top_links_dict:
        my_id = link_type.Id
        for tl_id, tl in all_top_links_dict.items():
            try:
                if hasattr(tl, "GetChildIds") and my_id in tl.GetChildIds():
                    parent_name = get_link_name(tl)
                    parent_id_str = unicode(get_id_value(tl.Id))
                    ext_ref = tl.GetExternalFileReference()
                    if ext_ref:
                        try:
                            parent_path = unicode(ModelPathUtils.ConvertModelPathToUserVisiblePath(ext_ref.GetPath()))
                        except Exception:
                            pass
                    return (parent_name, parent_path, parent_id_str)
            except Exception:
                pass

    return (parent_name, parent_path, parent_id_str)


class LinkRow(object):
    """Data presentation model for each Revit Link in the UI DataGrid."""
    def __init__(self, link_type, instances=None, all_top_links_dict=None):
        if instances is None:
            instances = []
        self.IsChecked = True
        self.LinkType = link_type
        self.TypeId = unicode(get_id_value(link_type.Id))

        # Placed instances
        self.Instances = instances
        self.InstanceCount = len(instances)
        if self.InstanceCount > 0:
            self.InstanceCountStr = u"{0} ตัว".format(self.InstanceCount)
            self.InstanceIdsStr = u", ".join([unicode(get_id_value(i.Id)) for i in instances])
        else:
            self.InstanceCountStr = u"ไม่ได้วาง (0)"
            self.InstanceIdsStr = u"-"

        # Link Name
        self.Name = get_link_name(link_type)

        # Top-level vs Nested
        self.IsNested = bool(getattr(link_type, 'IsNestedLink', False))
        self.Nature = u"Nested" if self.IsNested else u"Top-Level"

        # Parent info for Nested Links
        parent_info = get_parent_link_info(link_type, all_top_links_dict)
        self.ParentName = parent_info[0]
        self.ParentPath = parent_info[1]
        self.ParentId = parent_info[2]

        if self.IsNested:
            if self.ParentName != u"-":
                self.ParentDisplay = u"พ่วงมาจาก: {0}".format(self.ParentName)
            else:
                self.ParentDisplay = u"พ่วงมาจากไฟล์อื่น"
        else:
            self.ParentDisplay = u"Top-Level (ตรงในโมเดลนี้)"

        # Attachment Type
        self.AttachmentType = link_type.AttachmentType
        if self.AttachmentType == AttachmentType.Overlay:
            self.IsOverlay = True
            self.IsAttachment = False
            self.StatusIcon = u"✔ Overlay"
            self.StatusColor = "Green"
            self.StatusBg = BRUSH_ROW_GREEN_BG
        else:
            self.IsOverlay = False
            self.IsAttachment = True
            self.StatusIcon = u"✖ Attachment"
            self.StatusColor = "Red"
            self.StatusBg = BRUSH_ROW_RED_BG

        # If it's a nested link, override badge to emphasize nested nature
        if self.IsNested:
            self.StatusIcon = u"🔗 Nested ({0})".format(u"Overlay" if self.IsOverlay else u"Attachment")
            self.StatusColor = "Purple"
            self.StatusBg = BRUSH_ROW_PURPLE_BG

        # Load Status and File Path
        self.LoadStatus = u"Loaded"
        self.PathType = u"-"
        self.FilePath = u"-"
        try:
            ext_ref = link_type.GetExternalFileReference()
            if ext_ref:
                try:
                    self.LoadStatus = unicode(ext_ref.GetLinkedFileStatus())
                except Exception:
                    pass
                try:
                    self.PathType = unicode(ext_ref.PathType)
                except Exception:
                    pass
                try:
                    m_path = ext_ref.GetPath()
                    self.FilePath = unicode(ModelPathUtils.ConvertModelPathToUserVisiblePath(m_path))
                except Exception:
                    pass
        except Exception:
            pass

        # Workset
        self.Workset = u"-"
        if doc.IsWorkshared:
            try:
                ws = doc.GetWorksetTable().GetWorkset(link_type.WorksetId)
                if ws:
                    self.Workset = unicode(ws.Name)
            except Exception:
                pass

        # Search Index
        try:
            self.SearchIndex = u"{0} {1} {2} {3} {4} {5} {6} {7}".format(
                self.Name.lower(),
                self.ParentName.lower(),
                self.ParentDisplay.lower(),
                self.TypeId,
                self.InstanceIdsStr,
                self.Workset.lower(),
                self.FilePath.lower(),
                self.StatusIcon.lower()
            )
        except Exception:
            self.SearchIndex = self.Name.lower()


class OvaChkWindow(forms.WPFWindow):
    """Main GUI Controller for OVA CHK Tool."""
    def __init__(self, xaml_file_path):
        forms.WPFWindow.__init__(self, xaml_file_path)
        self.all_rows = []
        self.current_filter = "ALL"

        # Wire UI Event Handlers
        if hasattr(self, 'btn_banner_fix'):
            self.btn_banner_fix.Click += self.on_fix_all
        if hasattr(self, 'btn_fix_all'):
            self.btn_fix_all.Click += self.on_fix_all
        if hasattr(self, 'btn_fix_selected'):
            self.btn_fix_selected.Click += self.on_fix_selected
        if hasattr(self, 'btn_refresh'):
            self.btn_refresh.Click += self.on_refresh
        if hasattr(self, 'btn_close'):
            self.btn_close.Click += self.on_close
        if hasattr(self, 'btn_open_parent'):
            self.btn_open_parent.Click += self.on_open_parent
        if hasattr(self, 'btn_select_revit'):
            self.btn_select_revit.Click += self.on_select_in_revit
        if hasattr(self, 'btn_copy_ids'):
            self.btn_copy_ids.Click += self.on_copy_ids
        if hasattr(self, 'btn_export_csv'):
            self.btn_export_csv.Click += self.on_export_csv

        # Selection buttons
        if hasattr(self, 'btn_check_all'):
            self.btn_check_all.Click += self.on_check_all
        if hasattr(self, 'btn_uncheck_all'):
            self.btn_uncheck_all.Click += self.on_uncheck_all

        # Filter Chips
        if hasattr(self, 'btn_filter_all'):
            self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        if hasattr(self, 'btn_filter_attachment'):
            self.btn_filter_attachment.Click += lambda s, e: self.set_filter("ATTACHMENT")
        if hasattr(self, 'btn_filter_overlay'):
            self.btn_filter_overlay.Click += lambda s, e: self.set_filter("OVERLAY")
        if hasattr(self, 'btn_filter_nested'):
            self.btn_filter_nested.Click += lambda s, e: self.set_filter("NESTED")

        # Search Box
        if hasattr(self, 'txt_search'):
            self.txt_search.TextChanged += self.on_search_changed

        # Double click row in DataGrid to toggle or view parent
        if hasattr(self, 'grid_links'):
            self.grid_links.MouseDoubleClick += self.on_grid_double_click

        # Initial Load
        self.load_data()

    def load_data(self):
        """Scan all Revit Links in the project and populate table."""
        self.all_rows = []

        try:
            # 1. Collect all RevitLinkTypes
            link_types = FilteredElementCollector(doc).OfClass(RevitLinkType).ToElements()

            # Dictionary of top links for hierarchy resolution
            top_links_dict = {lt.Id: lt for lt in link_types if not getattr(lt, 'IsNestedLink', False)}

            # 2. Collect all RevitLinkInstances and group by TypeId
            instances_by_type = {}
            link_instances = FilteredElementCollector(doc).OfClass(RevitLinkInstance).ToElements()
            for inst in link_instances:
                try:
                    tid = get_id_value(inst.GetTypeId())
                    if tid not in instances_by_type:
                        instances_by_type[tid] = []
                    instances_by_type[tid].append(inst)
                except Exception:
                    pass

            # 3. Build Row objects
            for lt in link_types:
                try:
                    tid = get_id_value(lt.Id)
                    insts = instances_by_type.get(tid, [])
                    row = LinkRow(lt, insts, top_links_dict)
                    self.all_rows.append(row)
                except Exception as ex:
                    pass

            # Sort: Attachments first (issues at top), then alphabetically
            self.all_rows.sort(key=lambda r: (not r.IsAttachment, r.IsNested, r.Name.lower()))

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการโหลดข้อมูลลิงก์: {0}".format(unicode(ex)), title="Error")

        # 4. Update KPI counters
        total_count = len(self.all_rows)
        attachment_count = sum(1 for r in self.all_rows if r.IsAttachment and not r.IsNested)
        nested_attachment = sum(1 for r in self.all_rows if r.IsAttachment and r.IsNested)
        total_attachment = attachment_count + nested_attachment
        overlay_count = sum(1 for r in self.all_rows if r.IsOverlay)
        nested_count = sum(1 for r in self.all_rows if r.IsNested)

        if hasattr(self, 'lbl_kpi_total'):
            self.lbl_kpi_total.Text = unicode(total_count)
        if hasattr(self, 'lbl_kpi_attachment'):
            self.lbl_kpi_attachment.Text = unicode(total_attachment)
        if hasattr(self, 'lbl_kpi_overlay'):
            self.lbl_kpi_overlay.Text = unicode(overlay_count)
        if hasattr(self, 'lbl_kpi_nested'):
            self.lbl_kpi_nested.Text = unicode(nested_count)

        # 5. Update Status Banner
        if hasattr(self, 'banner_status'):
            if total_attachment > 0:
                self.banner_status.Background = BRUSH_BANNER_WARN_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_WARN_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"⚠️"
                if hasattr(self, 'banner_title'):
                    if attachment_count > 0:
                        self.banner_title.Text = u"ตรวจพบ Revit Links ที่ตั้งเป็น 'Attachment' จำนวน {0} รายการ (ติดข้อกำหนด Model Checker)".format(total_attachment)
                    else:
                        self.banner_title.Text = u"ตรวจพบ Nested Links (ลิงก์ซ้อน) ที่ตั้งเป็น 'Attachment' จำนวน {0} รายการ".format(total_attachment)
                    self.banner_title.Foreground = BRUSH_BANNER_WARN_TITLE

                if hasattr(self, 'banner_desc'):
                    if attachment_count > 0:
                        self.banner_desc.Text = u"แนะนำให้กดปุ่ม 'แก้ไขทั้งหมดเป็น Overlay' ด้านขวา เพื่อแก้ปัญหา Top-Level Links ทันที"
                    else:
                        self.banner_desc.Text = u"ลิงก์ซ้อนเหล่านี้ต้องเปิดไฟล์แม่ข่ายไปแก้ (คลิกที่ปุ่มเพื่อดูรายละเอียดไฟล์แม่ข่ายและวิธีแก้)"
                    self.banner_desc.Foreground = BRUSH_BANNER_WARN_DESC

                if hasattr(self, 'btn_banner_fix'):
                    self.btn_banner_fix.Visibility = WpfVisibility.Visible
                    if attachment_count > 0:
                        self.btn_banner_fix.Content = u"⚡ แก้ไขทั้งหมดเป็น Overlay ทันที"
                    else:
                        self.btn_banner_fix.Content = u"🔍 ตรวจสอบและระบุไฟล์แม่ข่าย (Parent Guide)"
            else:
                self.banner_status.Background = BRUSH_BANNER_OK_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_OK_BORDER
                if hasattr(self, 'banner_icon'):
                    self.banner_icon.Text = u"🎉"
                if hasattr(self, 'banner_title'):
                    self.banner_title.Text = u"โมเดลนี้ผ่านเกณฑ์ BIM QA/QC เรียบร้อยแล้ว! ทุกลิงก์ตั้งค่าเป็น 'Overlay' ทั้งหมด (0 Issues)"
                    self.banner_title.Foreground = BRUSH_BANNER_OK_TITLE
                if hasattr(self, 'banner_desc'):
                    self.banner_desc.Text = u"ไม่พบข้อผิดพลาดในหัวข้อ 'Revit Links overlay vs Attachment' พร้อมส่งมอบงานและประสานงานได้อย่างมั่นใจ"
                    self.banner_desc.Foreground = BRUSH_BANNER_OK_DESC
                if hasattr(self, 'btn_banner_fix'):
                    self.btn_banner_fix.Visibility = WpfVisibility.Collapsed

        # 6. Apply filter and refresh grid
        self.apply_filter()

    def set_filter(self, filter_name):
        """Set filter mode (ALL, ATTACHMENT, OVERLAY, NESTED)."""
        self.current_filter = filter_name

        buttons = {
            "ALL": getattr(self, 'btn_filter_all', None),
            "ATTACHMENT": getattr(self, 'btn_filter_attachment', None),
            "OVERLAY": getattr(self, 'btn_filter_overlay', None),
            "NESTED": getattr(self, 'btn_filter_nested', None),
        }

        for key, btn in buttons.items():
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
        """Handle real-time search input changes."""
        if hasattr(self, 'lbl_search_hint'):
            query = self.txt_search.Text.strip()
            self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible
        self.apply_filter()

    def apply_filter(self):
        """Filter table rows based on current active filter and search text."""
        query = ""
        if hasattr(self, 'txt_search') and self.txt_search.Text:
            query = self.txt_search.Text.strip().lower()

        filtered = []
        for r in self.all_rows:
            if self.current_filter == "ATTACHMENT" and not r.IsAttachment:
                continue
            elif self.current_filter == "OVERLAY" and not r.IsOverlay:
                continue
            elif self.current_filter == "NESTED" and not r.IsNested:
                continue

            if query and query not in r.SearchIndex:
                continue

            filtered.append(r)

        if hasattr(self, 'grid_links'):
            self.grid_links.ItemsSource = filtered

    def on_check_all(self, sender, args):
        """Check all visible rows."""
        items = self.grid_links.ItemsSource
        if items:
            for item in items:
                item.IsChecked = True
            self.grid_links.Items.Refresh()

    def on_uncheck_all(self, sender, args):
        """Uncheck all visible rows."""
        items = self.grid_links.ItemsSource
        if items:
            for item in items:
                item.IsChecked = False
            self.grid_links.Items.Refresh()

    def on_fix_all(self, sender, args):
        """Fix all Top-Level Attachment links to Overlay, or guide user to Parent Models."""
        targets = [r for r in self.all_rows if r.IsAttachment and not r.IsNested]
        nested_attachment_links = [r for r in self.all_rows if r.IsAttachment and r.IsNested]

        # Case 1: All attachments are Nested Links
        if not targets and nested_attachment_links:
            self._show_nested_links_guide(nested_attachment_links)
            return

        # Case 2: No attachments at all
        if not targets and not nested_attachment_links:
            forms.alert(u"โมเดลนี้ทุกลิงก์เป็น 'Overlay' อยู่แล้ว ไม่พบรายการที่ต้องแก้ไขครับ 🎉", title="OVA CHK")
            return

        # Case 3: Have Top-Level attachments to fix
        confirm = forms.alert(
            u"คุณต้องการเปลี่ยน Top-Level Revit Links จำนวน {0} รายการ จาก 'Attachment' ให้เป็น 'Overlay' ใช่หรือไม่?\n\n"
            u"- การเปลี่ยนจะทำให้ผ่านเกณฑ์ Model Checker ทันที\n"
            u"- ป้องกันไม่ให้โมเดลพ่วงไปกับไฟล์อื่น".format(len(targets)),
            title="ยืนยันการแปลงเป็น Overlay (OVA CHK)",
            yes=True, no=True
        )

        if not confirm:
            return

        self._execute_conversion(targets)

    def _show_nested_links_guide(self, nested_links):
        """Display an intelligent action guide identifying exact Parent Models and paths."""
        lines = []
        parent_paths_to_copy = []

        for r in nested_links:
            parent_display = r.ParentName if r.ParentName != u"-" else u"ไม่ทราบ (อยู่ในไฟล์ที่ Link ซ้อน)"
            lines.append(
                u"🔹 ลิงก์ที่ติดปัญหา: {0}\n"
                u"   ➔ พ่วงมาจากไฟล์แม่ข่าย: {1}\n"
                u"   ➔ ที่อยู่ไฟล์แม่: {2}".format(
                    r.Name, parent_display, r.ParentPath
                )
            )
            if r.ParentPath and r.ParentPath != u"-":
                parent_paths_to_copy.append(r.ParentPath)

        msg = (
            u"ตรวจพบ Revit Links ที่เป็น 'Attachment' จำนวน {0} รายการ\n"
            u"⚠️ ทั้งหมดเป็น 'Nested Links' (ลิงก์ซ้อนที่พ่วงมาจากไฟล์อื่น)!\n\n"
            u"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            u"📋 รายชื่อลิงก์และไฟล์แม่ข่ายต้นทาง:\n"
            u"{1}\n"
            u"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            u"💡 สาเหตุและวิธีแก้ปัญหาให้ผ่าน Model Checker:\n"
            u"1. ตามกฎของ Revit: ไม่อนุญาตให้เปลี่ยน Attachment Type ของ Nested Link จากไฟล์นี้โดยตรง\n"
            u"2. วิธีแก้: เปิด 'ไฟล์แม่ข่าย' ตามรายชื่อด้านบนในโปรแกรม Revit\n"
            u"3. ในไฟล์แม่ข่าย ให้คลิกปุ่ม OVA CHK (หรือ Manage Links) แล้วกด 'เปลี่ยนเป็น Overlay'\n"
            u"4. บันทึก (Save) ไฟล์แม่ข่าย แล้วกลับมาที่ไฟล์นี้กด Reload ไฟล์แม่ข่าย\n"
            u"5. ลิงก์ซ้อนจะหายไป และ Model Checker ในไฟล์นี้จะผ่าน 100% ทันที!\n\n"
            u"กด 'Yes' เพื่อคัดลอก Path ของไฟล์แม่ข่าย และเปิดโฟลเดอร์ใน Windows Explorer ทันที".format(
                len(nested_links), u"\n\n".join(lines)
            )
        )

        res = forms.alert(
            msg,
            title="OVA CHK - Nested Links Action Guide",
            yes=True, no=True
        )

        if res and parent_paths_to_copy:
            try:
                Clipboard.SetText(u"\r\n".join(parent_paths_to_copy))
                # Open first valid parent folder in explorer
                for p in parent_paths_to_copy:
                    if os.path.exists(p):
                        subprocess.Popen(str('explorer /select,"{0}"'.format(p)))
                        break
                forms.alert(u"คัดลอก Path ไฟล์แม่ข่ายลง Clipboard และเปิดโฟลเดอร์ใน Windows Explorer ให้เรียบร้อยแล้วครับ", title="OVA CHK")
            except Exception as ex:
                forms.alert(u"เกิดข้อผิดพลาด: {0}".format(unicode(ex)), title="Error")

    def on_fix_selected(self, sender, args):
        """Fix checked Attachment links to Overlay."""
        items = self.grid_links.ItemsSource
        if not items:
            forms.alert(u"ไม่มีรายการในตาราง", title="OVA CHK")
            return

        targets = [r for r in items if r.IsChecked and r.IsAttachment and not r.IsNested]
        nested_checked = [r for r in items if r.IsChecked and r.IsAttachment and r.IsNested]

        if not targets:
            if nested_checked:
                self._show_nested_links_guide(nested_checked)
            else:
                forms.alert(u"กรุณาเลือก (ติ๊กถูก) รายการที่เป็น 'Attachment' ที่ต้องการเปลี่ยนเป็น Overlay", title="OVA CHK")
            return

        self._execute_conversion(targets)

    def _execute_conversion(self, targets):
        """Perform the actual Revit Transaction to change AttachmentType to Overlay."""
        success_count = 0
        failed_items = []

        with revit.Transaction("OVA CHK - Convert Links to Overlay"):
            for row in targets:
                try:
                    row.LinkType.AttachmentType = AttachmentType.Overlay
                    success_count += 1
                except Exception as ex:
                    failed_items.append(u"{0}: {1}".format(row.Name, unicode(ex)))

        # Reload table and KPIs
        self.load_data()

        if failed_items:
            forms.alert(
                u"ปรับเปลี่ยนสำเร็จ {0} รายการ\nเกิดข้อผิดพลาด {1} รายการ:\n- {2}".format(
                    success_count, len(failed_items), u"\n- ".join(failed_items[:5])
                ),
                title="OVA CHK - ผลการดำเนินการ"
            )
        else:
            forms.alert(
                u"🎉 ดำเนินการสำเร็จเรียบร้อยแล้ว!\n\n"
                u"ปรับเปลี่ยน Revit Links จำนวน {0} รายการเป็น 'Overlay' สำเร็จแล้ว\n"
                u"ขณะนี้โมเดลของคุณผ่านเกณฑ์ Model Checker หัวข้อ 'Revit Links overlay vs Attachment' 100%".format(success_count),
                title="OVA CHK - แก้ไขสำเร็จ"
            )

    def on_open_parent(self, sender, args):
        """Open parent folder in Windows Explorer for selected nested link."""
        selected_items = self.grid_links.SelectedItems
        if not selected_items or selected_items.Count == 0:
            items = self.grid_links.ItemsSource
            if items:
                selected_items = [r for r in items if r.IsChecked and r.IsNested]

        if not selected_items:
            forms.alert(u"กรุณาเลือกแถวที่เป็น Nested Link (ลิงก์ซ้อน) ในตาราง", title="OVA CHK")
            return

        opened = 0
        for r in selected_items:
            if r.ParentPath and r.ParentPath != u"-":
                if os.path.exists(r.ParentPath):
                    try:
                        subprocess.Popen(str('explorer /select,"{0}"'.format(r.ParentPath)))
                        opened += 1
                    except Exception:
                        pass
                else:
                    Clipboard.SetText(r.ParentPath)
                    forms.alert(u"ไฟล์แม่ข่าย: {0}\nPath: {1}\n\n(คัดลอกที่อยู่ไฟล์ลง Clipboard แล้ว)".format(r.ParentName, r.ParentPath), title="OVA CHK")
                    return

        if opened > 0:
            forms.alert(u"เปิดโฟลเดอร์ไฟล์แม่ข่ายใน Windows Explorer สำเร็จ!", title="OVA CHK")
        else:
            forms.alert(u"ไม่พบ Path ของไฟล์แม่ข่ายในเครื่อง (อาจเป็น Cloud Model บน BIM 360/ACC)", title="OVA CHK")

    def on_grid_double_click(self, sender, args):
        """Double click a row to toggle state (if top-level) or view parent info (if nested)."""
        selected_item = self.grid_links.SelectedItem
        if not selected_item:
            return

        if selected_item.IsNested:
            parent_display = selected_item.ParentName if selected_item.ParentName != u"-" else u"ไม่ทราบชื่อไฟล์"
            forms.alert(
                u"🔍 รายละเอียด Nested Link:\n"
                u"• ชื่อลิงก์: {0}\n"
                u"• พ่วงมาจากไฟล์แม่ข่าย: {1}\n"
                u"• ที่อยู่ไฟล์แม่: {2}\n\n"
                u"💡 คำแนะนำ:\nRevit ไม่อนุญาตให้แก้ไขในไฟล์นี้โดยตรง กรุณาเปิดไฟล์แม่ข่าย ({1}) "
                u"แล้วรันปุ่ม OVA CHK ในไฟล์นั้นเพื่อเปลี่ยนเป็น Overlay".format(
                    selected_item.Name, parent_display, selected_item.ParentPath
                ),
                title="Nested Link Details"
            )
            return

        target_name = u"Overlay" if selected_item.IsAttachment else u"Attachment"
        target_enum = AttachmentType.Overlay if selected_item.IsAttachment else AttachmentType.Attachment

        res = forms.alert(
            u"ลิงก์: {0}\nสถานะปัจจุบัน: {1}\n\nคุณต้องการเปลี่ยนสถานะเป็น '{2}' ใช่หรือไม่?".format(
                selected_item.Name, selected_item.StatusIcon, target_name
            ),
            title="สลับสถานะ Reference Type",
            yes=True, no=True
        )

        if res:
            try:
                with revit.Transaction("OVA CHK - Toggle Link Reference Type"):
                    selected_item.LinkType.AttachmentType = target_enum
                self.load_data()
            except Exception as ex:
                forms.alert(u"ไม่สามารถเปลี่ยนสถานะได้: {0}".format(unicode(ex)), title="Error")

    def on_select_in_revit(self, sender, args):
        """Select placed instances in Revit UI."""
        selected_items = self.grid_links.SelectedItems
        if not selected_items or selected_items.Count == 0:
            items = self.grid_links.ItemsSource
            if items:
                selected_items = [r for r in items if r.IsChecked]

        if not selected_items:
            forms.alert(u"กรุณาเลือกแถวที่ต้องการเลือกใน Revit", title="OVA CHK")
            return

        ids_to_select = []
        for r in selected_items:
            for inst in r.Instances:
                ids_to_select.append(inst.Id)

        if not ids_to_select:
            forms.alert(u"ลิงก์ที่เลือกยังไม่มีการวาง Instance ในโมเดล (ไม่มีวัตถุให้เลือกบนหน้าจอ)", title="OVA CHK")
            return

        try:
            id_list = List[ElementId](ids_to_select)
            uidoc.Selection.SetElementIds(id_list)
            uidoc.ShowElements(id_list)
            forms.alert(u"เลือกและซูมวัตถุลิงก์จำนวน {0} ชิ้นใน Revit สำเร็จ!".format(len(ids_to_select)), title="OVA CHK")
        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการเลือกวัตถุ: {0}".format(unicode(ex)), title="Error")

    def on_copy_ids(self, sender, args):
        """Copy Type IDs, Instance IDs and Parent Info to clipboard."""
        items = self.grid_links.ItemsSource
        if not items:
            forms.alert(u"ไม่มีรายการ", title="OVA CHK")
            return

        lines = [u"Link Name\tParent Model\tType ID\tInstance IDs\tReference Type\tNature\tWorkset\tFile Path"]
        for r in items:
            lines.append(u"{0}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}\t{7}".format(
                r.Name, r.ParentName, r.TypeId, r.InstanceIdsStr, unicode(r.AttachmentType), r.Nature, r.Workset, r.FilePath
            ))

        text_to_copy = u"\r\n".join(lines)
        Clipboard.SetText(text_to_copy)
        forms.alert(u"คัดลอกข้อมูลและ Element IDs ทั้งหมดลง Clipboard เรียบร้อยแล้ว (สามารถวางใน Excel หรือ Notepad ได้)", title="OVA CHK")

    def on_export_csv(self, sender, args):
        """Export full link audit report to CSV with UTF-8 BOM."""
        items = self.grid_links.ItemsSource
        if not items:
            forms.alert(u"ไม่มีข้อมูลสำหรับส่งออก", title="OVA CHK")
            return

        filepath = forms.save_file(file_ext='csv', default_name='OVA_CHK_Report.csv')
        if not filepath:
            return

        try:
            with open(filepath, 'w') as f:
                f.write('\xef\xbb\xbf')
                writer = csv.writer(f, lineterminator=str('\n'))
                writer.writerow([
                    "Link Name", "Parent Model", "Type ID", "Instance IDs", "Reference Type",
                    "Nature", "Instances Placed", "Load Status", "Workset", "File Path"
                ])
                for r in items:
                    writer.writerow([
                        r.Name.encode('utf-8'),
                        r.ParentName.encode('utf-8'),
                        str(r.TypeId),
                        r.InstanceIdsStr.encode('utf-8'),
                        str(r.AttachmentType),
                        str(r.Nature),
                        str(r.InstanceCount),
                        str(r.LoadStatus),
                        r.Workset.encode('utf-8'),
                        r.FilePath.encode('utf-8')
                    ])

            forms.alert(u"บันทึกไฟล์รายงานเรียบร้อยแล้วที่:\n{0}".format(filepath), title="OVA CHK - ส่งออก CSV สำเร็จ")
        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการบันทึกไฟล์: {0}".format(unicode(ex)), title="Error")

    def on_refresh(self, sender, args):
        """Reload project links."""
        self.load_data()

    def on_close(self, sender, args):
        """Close window."""
        self.Close()


def main():
    """Main execution function with full error logging."""
    if not doc:
        forms.alert(u"กรุณาเปิดไฟล์โครงการ Revit ก่อนใช้งาน", title="OVA CHK", exitscript=True)

    try:
        xaml_path = script.get_bundle_file('ui.xaml')
        if not xaml_path or not os.path.exists(xaml_path):
            bundle_dir = os.path.dirname(__file__) if '__file__' in globals() and __file__ else ""
            if bundle_dir:
                alt = os.path.join(bundle_dir, "ui.xaml")
                if os.path.exists(alt):
                    xaml_path = alt

        if not xaml_path or not os.path.exists(xaml_path):
            forms.alert(u"ไม่พบไฟล์ ui.xaml", title="OVA CHK Error", exitscript=True)

        window = OvaChkWindow(xaml_path)
        window.ShowDialog()

    except Exception as ex:
        err_msg = traceback.format_exc()
        try:
            log_dir = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit')
            log_file = os.path.join(log_dir, 'ova_error.log')
            with open(log_file, 'w') as f:
                f.write(err_msg)
        except:
            pass
        forms.alert(u"เกิดข้อผิดพลาดในการเปิด OVA CHK:\n\n{0}".format(unicode(ex)), title="OVA CHK Error")


if __name__ == "__main__":
    main()
