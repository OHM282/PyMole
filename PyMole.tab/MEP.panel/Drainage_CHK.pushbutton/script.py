# -*- coding: utf-8 -*-
"""
Drainage QA/QC - U-Ditch & Box Culvert Slope & Manhole Inspector
================================================================
Location in Revit: P13 Tab -> MEP Panel -> Drainage QA/QC
Author: Permpong Taweekun (P13)
Architecture: Modeless QA/QC UI based on MH Connection QA (ManholeQA)
Features:
- Modeless window allowing free viewport orbit / pan / edit while inspecting
- Row-level "Focus" buttons and double-click to instantly zoom & select in Revit
- Isolate defective drainage segments directly in active 3D view
- Real-time slope check (flat 0% error, < 1:1000 warning)
- Endpoint connection check against Manholes (Structural Foundation) and connected Ditches
- Re-Audit button to re-scan model after making fixes in Revit
"""
from __future__ import print_function, unicode_literals

import os
import sys
import math
import csv
import codecs
import traceback

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Windows.Forms")

import System
import System.Windows
WpfVisibility = System.Windows.Visibility

from System.Windows import RoutedEventHandler
from System.Windows.Controls import Button
from System.Windows.Controls.Primitives import ButtonBase
from System.Windows.Media import Brushes, BrushConverter, VisualTreeHelper
from System.Collections.Generic import List
from System.Windows.Forms import SaveFileDialog, DialogResult
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader

from Autodesk.Revit.DB import *  # noqa
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import revit, DB, UI, forms, script

__title__ = "Drainage\nQA/QC"
__author__ = "Permpong Taweekun (P13)"
__doc__ = """ตรวจสอบความลาดเอียง (Slope) และจุดต่อปลายของ U-Ditch และ Box Culvert 
ไม่ให้หลุดลอยจากบ่อพัก (Manhole) พร้อมระบบ Modeless Window หมุนและขยับจอ Revit ได้อิสระ"""

doc = revit.doc
uidoc = revit.uidoc
OPEN_FORMS = []

# Pre-cached brushes
_bc = BrushConverter()

def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent

BRUSH_ERR_BG = make_brush("#FEF2F2")
BRUSH_ERR_FG = make_brush("#DC2626")
BRUSH_WARN_BG = make_brush("#FFFBEB")
BRUSH_WARN_FG = make_brush("#D97706")
BRUSH_OK_BG = make_brush("#F0FDF4")
BRUSH_OK_FG = make_brush("#16A34A")

BRUSH_ACTIVE_FILTER = make_brush("#1B365D")
BRUSH_INACTIVE_FILTER = make_brush("#F1F5F9")
BRUSH_TEXT_ACTIVE = Brushes.White
BRUSH_TEXT_INACTIVE = make_brush("#334155")
BRUSH_BORDER = make_brush("#CBD5E1")

BRUSH_BANNER_ERR_BG = make_brush("#FEF2F2")
BRUSH_BANNER_ERR_BORDER = make_brush("#FECACA")
BRUSH_BANNER_ERR_TITLE = make_brush("#991B1B")
BRUSH_BANNER_ERR_DESC = make_brush("#B91C1C")

BRUSH_BANNER_OK_BG = make_brush("#F0FDF4")
BRUSH_BANNER_OK_BORDER = make_brush("#BBF7D0")
BRUSH_BANNER_OK_TITLE = make_brush("#166534")
BRUSH_BANNER_OK_DESC = make_brush("#15803D")

def feet_to_m(val):
    if val is None:
        return 0.0
    return val * 0.3048

def make_elem_id(id_val):
    if isinstance(id_val, ElementId):
        return id_val
    try:
        return ElementId(System.Int64(id_val))
    except Exception:
        try:
            return ElementId(System.Int32(id_val))
        except Exception:
            return ElementId(int(id_val))

def get_param_val(elem, name):
    if not elem:
        return None
    p = elem.LookupParameter(name)
    if not p:
        t_id = elem.GetTypeId()
        if t_id and t_id != ElementId.InvalidElementId:
            t_elem = elem.Document.GetElement(t_id)
            if t_elem:
                p = t_elem.LookupParameter(name)
    if p and p.HasValue:
        if p.StorageType == StorageType.Double:
            return feet_to_m(p.AsDouble())
        elif p.StorageType == StorageType.String:
            return p.AsString()
        elif p.StorageType == StorageType.Integer:
            return p.AsInteger()
    return None

def get_line_dist(px, py, p0x, p0y, p1x, p1y):
    vx = p1x - p0x
    vy = p1y - p0y
    L = math.hypot(vx, vy)
    if L < 1e-6:
        return math.hypot(px - p0x, py - p0y)
    return abs((px - p0x) * vy - (py - p0y) * vx) / L

def get_ditch_invert_edges(elem, opt):
    try:
        c = elem.Location.Curve
        p0 = (feet_to_m(c.GetEndPoint(0).X), feet_to_m(c.GetEndPoint(0).Y))
        p1 = (feet_to_m(c.GetEndPoint(1).X), feet_to_m(c.GetEndPoint(1).Y))
        
        geom = elem.get_Geometry(opt)
        edges_p0 = []
        edges_p1 = []
        
        if geom:
            for g in geom:
                if isinstance(g, Solid) and g.Faces.Size > 0:
                    for e in g.Edges:
                        ec = e.AsCurve()
                        ep0 = ec.GetEndPoint(0)
                        ep1 = ec.GetEndPoint(1)
                        if abs(ep0.Z - ep1.Z) < 0.001:
                            l = feet_to_m(ec.Length)
                            if 0.15 <= l <= 3.5:
                                mx = feet_to_m((ep0.X + ep1.X) / 2.0)
                                my = feet_to_m((ep0.Y + ep1.Y) / 2.0)
                                z = feet_to_m(ep0.Z)
                                d0 = math.hypot(mx - p0[0], my - p0[1])
                                d1 = math.hypot(mx - p1[0], my - p1[1])
                                if d0 < 2.0:
                                    edges_p0.append({'z': z, 'len': l, 'd': d0})
                                if d1 < 2.0:
                                    edges_p1.append({'z': z, 'len': l, 'd': d1})

        def pick_invert(edges):
            if not edges:
                return None
            edges.sort(key=lambda x: x['z'])
            if len(edges) >= 2 and (edges[1]['z'] - edges[0]['z']) < 0.35:
                return edges[1]['z']
            return edges[0]['z']

        return pick_invert(edges_p0), pick_invert(edges_p1)
    except Exception:
        return None, None

mh_edges_cache = {}

def get_cached_mh_edges(mh_elem, mh_bb, opt):
    mh_id = mh_elem.Id.Value if hasattr(mh_elem.Id, 'Value') else mh_elem.Id.IntegerValue
    if mh_id in mh_edges_cache:
        return mh_edges_cache[mh_id]
        
    z_min = feet_to_m(mh_bb.Min.Z)
    z_max = feet_to_m(mh_bb.Max.Z)
    
    edges = []
    try:
        geom = mh_elem.get_Geometry(opt)
        if geom:
            for g in geom:
                solids = []
                if isinstance(g, Solid) and g.Faces.Size > 0:
                    solids.append(g)
                elif isinstance(g, GeometryInstance):
                    for ig in g.GetInstanceGeometry():
                        if isinstance(ig, Solid) and ig.Faces.Size > 0:
                            solids.append(ig)
                for s in solids:
                    for e in s.Edges:
                        ec = e.AsCurve()
                        ep0 = ec.GetEndPoint(0)
                        ep1 = ec.GetEndPoint(1)
                        if abs(ep0.Z - ep1.Z) < 0.001:
                            l = feet_to_m(ec.Length)
                            z = feet_to_m(ep0.Z)
                            if 0.25 <= l <= 2.5 and (z_min + 0.15) < z < (z_max - 0.10):
                                mx = feet_to_m((ep0.X + ep1.X) / 2.0)
                                my = feet_to_m((ep0.Y + ep1.Y) / 2.0)
                                edges.append({'z': z, 'len': l, 'mx': mx, 'my': my})
    except Exception:
        pass
    mh_edges_cache[mh_id] = edges
    return edges

def find_mh_hole_sill(mh_elem, mh_pt, pt, other_pt, self_inv, opt):
    try:
        mh_bb = mh_elem.get_BoundingBox(None)
        if not mh_bb:
            return None
        edges = get_cached_mh_edges(mh_elem, mh_bb, opt)
        if not edges:
            return None
            
        mh_x, mh_y = mh_pt[0], mh_pt[1]
        v_ditch_x = other_pt[0] - mh_x
        v_ditch_y = other_pt[1] - mh_y
        
        candidates = []
        for edge in edges:
            mx, my = edge['mx'], edge['my']
            dot = (mx - mh_x) * v_ditch_x + (my - mh_y) * v_ditch_y
            if dot > 0:
                d_line = get_line_dist(mx, my, pt[0], pt[1], other_pt[0], other_pt[1])
                if d_line < 0.45:
                    candidates.append(edge)
                    
        if not candidates:
            return None
            
        candidates.sort(key=lambda c: abs(c['z'] - self_inv))
        return candidates[0]['z']
    except Exception:
        return None

class DrainageAuditItem(object):
    """Data presentation model for each drainage element row in DataGrid."""
    def __init__(self, elem_id_str, kind, family_name, type_name, length_m, slope_str, slope_ratio,
                 conn0_type, conn0_name, conn0_dist, conn0_diff_mm, conn0_self_inv, conn0_other_inv,
                 conn1_type, conn1_name, conn1_dist, conn1_diff_mm, conn1_self_inv, conn1_other_inv,
                 lvl_offset=0.0):
        self.Id = unicode(elem_id_str)
        self.Kind = unicode(kind)
        self.FamilyName = unicode(family_name)
        self.TypeName = unicode(type_name)
        self.LengthM = length_m
        self.LengthStr = "{:.3f}".format(length_m) if length_m else "0.000"
        self.SlopeStr = unicode(slope_str)
        self.SlopeRatio = slope_ratio
        
        self.Conn0Type = conn0_type
        self.Conn0Name = unicode(conn0_name)
        self.Conn0Dist = conn0_dist
        self.Conn0DiffMm = conn0_diff_mm
        self.Conn1Type = conn1_type
        self.Conn1Name = unicode(conn1_name)
        self.Conn1Dist = conn1_dist
        self.Conn1DiffMm = conn1_diff_mm
        
        self.StartConnDisplay = self._format_conn(conn0_type, conn0_name, conn0_dist, conn0_diff_mm)
        self.EndConnDisplay = self._format_conn(conn1_type, conn1_name, conn1_dist, conn1_diff_mm)

        # 1. Slope Evaluation
        self.HasSlopeError = False
        self.HasSlopeWarn = False
        if slope_ratio == 0.0 or slope_str == "Slope 0% (Flat)":
            self.HasSlopeError = True
            self.SlopeStatus = "ERROR"
            self.SlopeStatusText = u"🔴 0% Flat"
            self.SlopeBg = BRUSH_ERR_BG
            self.SlopeFg = BRUSH_ERR_FG
            self.SlopeDetailText = u"สโลป: 0% Flat (ไม่มีสโลป)"
            self.SlopeDetailFg = BRUSH_ERR_FG
            self.SlopeDetailVisibility = WpfVisibility.Visible
        elif slope_ratio is not None and slope_ratio > 1000:
            self.HasSlopeWarn = True
            self.SlopeStatus = "WARN"
            self.SlopeStatusText = u"🟡 {}".format(slope_str)
            self.SlopeBg = BRUSH_WARN_BG
            self.SlopeFg = BRUSH_WARN_FG
            self.SlopeDetailText = u"สโลป: {} (<1:1000 สโลปน้อย)".format(slope_str)
            self.SlopeDetailFg = BRUSH_WARN_FG
            self.SlopeDetailVisibility = WpfVisibility.Visible
        else:
            self.SlopeStatus = "OK"
            self.SlopeStatusText = u"✅ {}".format(slope_str)
            self.SlopeBg = BRUSH_OK_BG
            self.SlopeFg = BRUSH_OK_FG
            self.SlopeDetailText = ""
            self.SlopeDetailFg = BRUSH_OK_FG
            self.SlopeDetailVisibility = WpfVisibility.Collapsed

        # 2. Connection & Level Evaluation (Tolerance 0 mm)
        self.HasConnError = False
        max_diff = max(conn0_diff_mm or 0.0, conn1_diff_mm or 0.0)
        if conn0_type == "NO_HOLE" or conn1_type == "NO_HOLE":
            self.HasConnError = True
            self.ConnStatus = "ERROR"
            self.ConnStatusText = u"🔴 บ่อไม่เจาะรู"
            self.ConnBg = BRUSH_ERR_BG
            self.ConnFg = BRUSH_ERR_FG
        elif max_diff >= 1.0:
            self.HasConnError = True
            self.ConnStatus = "ERROR"
            self.ConnStatusText = u"🔴 ต่าง {:.0f}mm".format(max_diff)
            self.ConnBg = BRUSH_ERR_BG
            self.ConnFg = BRUSH_ERR_FG
        elif conn0_type in ["MISS_MH", "DETACHED"] or conn1_type in ["MISS_MH", "DETACHED"]:
            self.HasConnError = True
            self.ConnStatus = "ERROR"
            self.ConnStatusText = u"🔴 ไม่ต่อบ่อพัก"
            self.ConnBg = BRUSH_ERR_BG
            self.ConnFg = BRUSH_ERR_FG
        else:
            self.ConnStatus = "OK"
            self.ConnStatusText = u"✅ ปกติ"
            self.ConnBg = BRUSH_OK_BG
            self.ConnFg = BRUSH_OK_FG

        # 3. Overall Status
        if self.HasSlopeError or self.HasConnError:
            self.Status = "ERROR"
            self.StatusText = u"🔴 ผิดพลาด"
            self.StatusBg = BRUSH_ERR_BG
            self.StatusFg = BRUSH_ERR_FG
        elif self.HasSlopeWarn:
            self.Status = "WARN"
            self.StatusText = u"🟡 เตือน"
            self.StatusBg = BRUSH_WARN_BG
            self.StatusFg = BRUSH_WARN_FG
        else:
            self.Status = "OK"
            self.StatusText = u"✅ ผ่าน"
            self.StatusBg = BRUSH_OK_BG
            self.StatusFg = BRUSH_OK_FG

        self.IsFullyPassed = (self.Status == "OK")

        # 4. Level Values (เดิม vs ควรเป็น) & Independent Red/Green Coloring
        inv0_proj = (conn0_self_inv + lvl_offset) if conn0_self_inv is not None else 0.0
        inv0_target_proj = (conn0_other_inv + lvl_offset) if conn0_other_inv is not None else None
        inv1_proj = (conn1_self_inv + lvl_offset) if conn1_self_inv is not None else 0.0
        inv1_target_proj = (conn1_other_inv + lvl_offset) if conn1_other_inv is not None else None

        # Start Level Comparison
        if conn0_type == "NO_HOLE":
            self.StartConnFg = BRUSH_ERR_FG
            self.StartLevelDetailText = u"หัว: เดิม {:.3f}m  ควรเป็น [บ่อไม่เจาะรู]".format(inv0_proj)
            self.StartLevelDetailFg = BRUSH_ERR_FG
        elif conn0_type in ["MISS_MH", "DETACHED"]:
            self.StartConnFg = BRUSH_ERR_FG
            self.StartLevelDetailText = u"หัว: เดิม {:.3f}m  ควรเป็น [ปลายลอย]".format(inv0_proj)
            self.StartLevelDetailFg = BRUSH_ERR_FG
        elif (conn0_diff_mm or 0.0) >= 1.0:
            self.StartConnFg = BRUSH_ERR_FG
            target_val = inv0_target_proj if inv0_target_proj is not None else inv0_proj
            self.StartLevelDetailText = u"หัว: เดิม {:.3f}m  ควรเป็น {:.3f}m (ต่าง {:.0f}mm)".format(
                inv0_proj, target_val, conn0_diff_mm
            )
            self.StartLevelDetailFg = BRUSH_ERR_FG
        else:
            self.StartConnFg = BRUSH_OK_FG
            self.StartLevelDetailText = u"หัว: เดิม {:.3f}m  ควรเป็น {:.3f}m".format(inv0_proj, inv0_proj)
            self.StartLevelDetailFg = BRUSH_OK_FG

        # End Level Comparison
        if conn1_type == "NO_HOLE":
            self.EndConnFg = BRUSH_ERR_FG
            self.EndLevelDetailText = u"ท้าย: เดิม {:.3f}m  ควรเป็น [บ่อไม่เจาะรู]".format(inv1_proj)
            self.EndLevelDetailFg = BRUSH_ERR_FG
        elif conn1_type in ["MISS_MH", "DETACHED"]:
            self.EndConnFg = BRUSH_ERR_FG
            self.EndLevelDetailText = u"ท้าย: เดิม {:.3f}m  ควรเป็น [ปลายลอย]".format(inv1_proj)
            self.EndLevelDetailFg = BRUSH_ERR_FG
        elif (conn1_diff_mm or 0.0) >= 1.0:
            self.EndConnFg = BRUSH_ERR_FG
            target_val = inv1_target_proj if inv1_target_proj is not None else inv1_proj
            self.EndLevelDetailText = u"ท้าย: เดิม {:.3f}m  ควรเป็น {:.3f}m (ต่าง {:.0f}mm)".format(
                inv1_proj, target_val, conn1_diff_mm
            )
            self.EndLevelDetailFg = BRUSH_ERR_FG
        else:
            self.EndConnFg = BRUSH_OK_FG
            self.EndLevelDetailText = u"ท้าย: เดิม {:.3f}m  ควรเป็น {:.3f}m".format(inv1_proj, inv1_proj)
            self.EndLevelDetailFg = BRUSH_OK_FG

        # Combined string for text search & CSV export
        lines = []
        if self.SlopeDetailText:
            lines.append(self.SlopeDetailText)
        lines.append(self.StartLevelDetailText)
        lines.append(self.EndLevelDetailText)
        self.IssueDetails = unicode("\n".join(lines))

    def _format_conn(self, c_type, name, dist, diff_mm=0.0):
        if c_type == "NO_HOLE":
            return u"🔴 บ่อ: {} (ไม่เจาะรู)".format(name)
        elif c_type == "MANHOLE":
            if diff_mm and diff_mm >= 1.0:
                return u"⚠️ บ่อ: {} (ต่าง {:.0f}mm)".format(name, diff_mm)
            else:
                return u"✅ บ่อ: {} (เท่ากัน)".format(name)
        elif c_type == "DRAINAGE":
            if diff_mm and diff_mm >= 1.0:
                return u"⚠️ ราง: {} (ต่าง {:.0f}mm)".format(name, diff_mm)
            else:
                return u"✅ ราง: {} (เท่ากัน)".format(name)
        elif c_type == "MISS_MH":
            return u"⚠️ เฉียดบ่อ: {} ({:.2f}m)".format(name, dist)
        else:
            return u"🔴 ปลายลอย"

class RevitActionHandler(IExternalEventHandler):
    """External event handler to run Revit actions safely on Revit UI thread while window is modeless."""
    def __init__(self):
        self.action = None
        self.owner = None

    def Execute(self, ui_application):
        try:
            if self.action:
                self.action(ui_application)
        except Exception:
            forms.alert(traceback.format_exc(), title="Drainage QA/QC")
        finally:
            self.action = None
            if self.owner:
                self.owner.set_busy(False)

    def GetName(self):
        return "Drainage QA/QC Revit Action"

class DrainageQAForm(object):
    """Modeless GUI Controller for Drainage QA/QC Tool (same architecture as MH Connection QA)."""
    def __init__(self, document, ui_document, xaml_path):
        self.doc = document
        self.uidoc = ui_document
        self.all_items = []
        self.current_filter = "ALL"
        
        with codecs.open(xaml_path, "r", "utf-8") as f:
            xaml_text = f.read()
        self.window = XamlReader.Parse(xaml_text)

        self.revit_handler = RevitActionHandler()
        self.revit_handler.owner = self
        self.revit_event = ExternalEvent.Create(self.revit_handler)

        # Find controls from XAML
        self.grid_drainage = self.window.FindName("grid_drainage")
        self.txt_search = self.window.FindName("txt_search")
        self.lbl_search_hint = self.window.FindName("lbl_search_hint")
        self.lbl_showing_count = self.window.FindName("lbl_showing_count")
        
        # Scope controls
        self.rad_scope_view = self.window.FindName("rad_scope_view")
        self.rad_scope_all = self.window.FindName("rad_scope_all")
        self.lbl_scope_view_name = self.window.FindName("lbl_scope_view_name")

        # KPI Cards (5 Cards)
        self.card_total = self.window.FindName("card_total")
        self.card_slope_err = self.window.FindName("card_slope_err")
        self.card_slope_warn = self.window.FindName("card_slope_warn")
        self.card_conn_err = self.window.FindName("card_conn_err")
        self.card_passed = self.window.FindName("card_passed")

        self.lbl_kpi_total = self.window.FindName("lbl_kpi_total")
        self.lbl_kpi_slope_err = self.window.FindName("lbl_kpi_slope_err")
        self.lbl_kpi_slope_warn = self.window.FindName("lbl_kpi_slope_warn")
        self.lbl_kpi_conn_err = self.window.FindName("lbl_kpi_conn_err")
        self.lbl_kpi_passed = self.window.FindName("lbl_kpi_passed")
        
        self.banner_status = self.window.FindName("banner_status")
        self.banner_icon = self.window.FindName("banner_icon")
        self.banner_title = self.window.FindName("banner_title")
        self.banner_desc = self.window.FindName("banner_desc")
        
        # Filter Buttons
        self.btn_filter_all = self.window.FindName("btn_filter_all")
        self.btn_filter_slope_err = self.window.FindName("btn_filter_slope_err")
        self.btn_filter_slope_warn = self.window.FindName("btn_filter_slope_warn")
        self.btn_filter_conn_err = self.window.FindName("btn_filter_conn_err")
        self.btn_filter_passed = self.window.FindName("btn_filter_passed")
        self.btn_filter_udc = self.window.FindName("btn_filter_udc")
        self.btn_filter_bc = self.window.FindName("btn_filter_bc")
        
        self.btn_zoom_select = self.window.FindName("btn_zoom_select")
        self.btn_isolate_view = self.window.FindName("btn_isolate_view")
        self.btn_re_audit = self.window.FindName("btn_re_audit")
        self.btn_export_csv = self.window.FindName("btn_export_csv")
        self.btn_close = self.window.FindName("btn_close")

        self.is_auditing = False
        self._wire_events()

        try:
            WindowInteropHelper(self.window).Owner = ui_document.Application.MainWindowHandle
        except Exception:
            pass

        self.run_audit()

    def show(self):
        self.window.Show()

    def on_closed(self, sender, args):
        try:
            if hasattr(self, 'revit_handler') and self.revit_handler:
                self.revit_handler.action = None
                self.revit_handler.owner = None
            self.revit_event = None
        except Exception:
            pass
        if self in OPEN_FORMS:
            OPEN_FORMS.remove(self)

    def set_busy(self, is_busy):
        # Keeps UI responsive while action executes
        pass

    def _update_revit_context(self, ui_application):
        active_uidoc = ui_application.ActiveUIDocument
        if active_uidoc:
            self.uidoc = active_uidoc
            self.doc = active_uidoc.Document

    def _raise_revit_action(self, action):
        if self.revit_handler.action:
            return
        self.revit_handler.action = action
        self.set_busy(True)
        self.revit_event.Raise()

    def _wire_events(self):
        # KPI Card Clicks
        if self.card_total:
            self.card_total.MouseLeftButtonUp += lambda s, e: self.set_filter("ALL")
        if self.card_slope_err:
            self.card_slope_err.MouseLeftButtonUp += lambda s, e: self.set_filter("SLOPE_ERR")
        if self.card_slope_warn:
            self.card_slope_warn.MouseLeftButtonUp += lambda s, e: self.set_filter("SLOPE_WARN")
        if self.card_conn_err:
            self.card_conn_err.MouseLeftButtonUp += lambda s, e: self.set_filter("CONN_ERR")
        if self.card_passed:
            self.card_passed.MouseLeftButtonUp += lambda s, e: self.set_filter("PASSED")

        # Filter Button Clicks
        if self.btn_filter_all:
            self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        if self.btn_filter_slope_err:
            self.btn_filter_slope_err.Click += lambda s, e: self.set_filter("SLOPE_ERR")
        if self.btn_filter_slope_warn:
            self.btn_filter_slope_warn.Click += lambda s, e: self.set_filter("SLOPE_WARN")
        if self.btn_filter_conn_err:
            self.btn_filter_conn_err.Click += lambda s, e: self.set_filter("CONN_ERR")
        if self.btn_filter_passed:
            self.btn_filter_passed.Click += lambda s, e: self.set_filter("PASSED")
        if self.btn_filter_udc:
            self.btn_filter_udc.Click += lambda s, e: self.set_filter("UDC")
        if self.btn_filter_bc:
            self.btn_filter_bc.Click += lambda s, e: self.set_filter("BC")

        # Scope Radios
        if self.rad_scope_view:
            self.rad_scope_view.Checked += self.on_scope_changed
        if self.rad_scope_all:
            self.rad_scope_all.Checked += self.on_scope_changed

        if self.txt_search:
            self.txt_search.TextChanged += self.search_changed

        if self.btn_zoom_select:
            self.btn_zoom_select.Click += self.focus_selected_click
        if self.btn_isolate_view:
            self.btn_isolate_view.Click += self.isolate_view_click
        if self.btn_re_audit:
            self.btn_re_audit.Click += self.re_audit_click
        if self.btn_export_csv:
            self.btn_export_csv.Click += self.export_csv_click
        if self.btn_close:
            self.btn_close.Click += lambda s, e: self.window.Close()

        if self.grid_drainage:
            # Wire row "Focus" button click just like in ManholeQA
            self.grid_drainage.AddHandler(ButtonBase.ClickEvent, RoutedEventHandler(self.on_grid_button_click))
            self.grid_drainage.MouseDoubleClick += self.grid_double_click

        self.window.Closed += self.on_closed

    def run_audit(self):
        """Audit all drainage and manhole connections."""
        if self.is_auditing:
            return
        self.is_auditing = True
        try:
            self.all_items = []
            
            # Check audit scope (View vs Entire Project)
            is_view_scope = True
            if self.rad_scope_all and self.rad_scope_all.IsChecked:
                is_view_scope = False

            active_view = self.uidoc.ActiveView if self.uidoc else None
            if active_view and self.lbl_scope_view_name:
                self.lbl_scope_view_name.Text = u"({})".format(active_view.Name)

            view_ids = None
            if is_view_scope and active_view:
                view_ids = set()
                try:
                    for e in FilteredElementCollector(self.doc, active_view.Id).OfCategory(
                        BuiltInCategory.OST_StructuralFraming
                    ).WhereElementIsNotElementType():
                        id_v = e.Id.Value if hasattr(e.Id, "Value") else e.Id.IntegerValue
                        view_ids.add(id_v)
                except Exception:
                    view_ids = None

            # 1. Collect Manholes (Structural Foundations)
            mh_edges_cache.clear()
            geom_opt = Options()
            geom_opt.DetailLevel = ViewDetailLevel.Fine

            mh_collector = FilteredElementCollector(self.doc).OfCategory(
                BuiltInCategory.OST_StructuralFoundation
            ).WhereElementIsNotElementType()
            
            manholes = []
            for f in mh_collector:
                try:
                    name = f.Name
                    fam_name = f.Symbol.FamilyName if hasattr(f, "Symbol") and f.Symbol else ""
                    u_name = name.upper()
                    u_fam = fam_name.upper()
                    
                    if "MANHOLE" in u_fam or "DP" in u_name or "MH" in u_name or "MANHOLE" in u_name:
                        bbox = f.get_BoundingBox(None)
                        loc = f.Location
                        pt = loc.Point if hasattr(loc, "Point") else None
                        
                        id_val = f.Id.Value if hasattr(f.Id, "Value") else f.Id.IntegerValue
                        manholes.append({
                            "elem": f,
                            "id": str(id_val),
                            "name": name,
                            "family": fam_name,
                            "pt": (feet_to_m(pt.X), feet_to_m(pt.Y), feet_to_m(pt.Z)) if pt else None,
                            "bbox": {
                                "min": (feet_to_m(bbox.Min.X), feet_to_m(bbox.Min.Y), feet_to_m(bbox.Min.Z)),
                                "max": (feet_to_m(bbox.Max.X), feet_to_m(bbox.Max.Y), feet_to_m(bbox.Max.Z)),
                            } if bbox else None,
                        })
                except Exception:
                    pass

            # 2. Collect Drainage Framing (U-Ditch & Box Culvert)
            framing_collector = FilteredElementCollector(self.doc).OfCategory(
                BuiltInCategory.OST_StructuralFraming
            ).WhereElementIsNotElementType()
            
            raw_drainage = []
            seen_elem_ids = set()
            for elem in framing_collector:
                try:
                    name = elem.Name
                    fam_name = elem.Symbol.FamilyName if hasattr(elem, "Symbol") and elem.Symbol else ""
                    u_name = name.upper()
                    u_fam = fam_name.upper()
                    
                    # Exclude non-drainage elements: wall beams (เคสรูป 2) and end caps
                    if "BEAM WALL" in u_fam or "BEAM 175" in u_name:
                        continue
                    if "TRENCH_END" in u_fam or "UDC-END" in u_name:
                        continue
                        
                    is_udc = "UDC" in u_name or "TRENCH" in u_fam or "DITCH" in u_fam or "SCD" in u_name
                    is_bc = "BC" in u_name or "BOX CULVERT" in u_fam or "CULVERT" in u_fam
                    
                    if not (is_udc or is_bc):
                        continue
                        
                    id_val = elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue
                    if id_val in seen_elem_ids:
                        continue
                    seen_elem_ids.add(id_val)

                    loc = elem.Location
                    if not hasattr(loc, "Curve") or not loc.Curve:
                        continue
                        
                    curve = loc.Curve
                    curve_len = feet_to_m(curve.Length)
                    if curve_len < 0.10:  # Exclude tiny stubs < 10 cm inside manholes
                        continue

                    p0 = curve.GetEndPoint(0)
                    p1 = curve.GetEndPoint(1)
                    
                    p0_m = (feet_to_m(p0.X), feet_to_m(p0.Y), feet_to_m(p0.Z))
                    p1_m = (feet_to_m(p1.X), feet_to_m(p1.Y), feet_to_m(p1.Z))

                    # Invert Level Calculation:
                    # Curve endpoints (p0_m, p1_m) in Revit already include Level Elevation & Level Offset.
                    # All framing beams in this drainage model have z Justification = 0 (Top Justification).
                    if is_udc:
                        start_h = get_param_val(elem, "Start Height") or 0.0
                        end_h = get_param_val(elem, "End Height") or 0.0
                        z_inv0 = p0_m[2] - start_h
                        z_inv1 = p1_m[2] - end_h
                    elif is_bc:
                        bt = get_param_val(elem, "Bt") or 0.200
                        hight = get_param_val(elem, "HIGHT") or get_param_val(elem, "Height") or 1.000
                        z_inv0 = p0_m[2] - hight + bt
                        z_inv1 = p1_m[2] - hight + bt

                    # Physical 3D geometry invert edges refinement (exact match with Spot Elevation)
                    g_inv0, g_inv1 = get_ditch_invert_edges(elem, geom_opt)
                    if g_inv0 is not None:
                        z_inv0 = g_inv0
                    if g_inv1 is not None:
                        z_inv1 = g_inv1
                    
                    bbox = elem.get_BoundingBox(None)
                    bbox_data = None
                    if bbox:
                        bbox_data = {
                            "min": (feet_to_m(bbox.Min.X), feet_to_m(bbox.Min.Y), feet_to_m(bbox.Min.Z)),
                            "max": (feet_to_m(bbox.Max.X), feet_to_m(bbox.Max.Y), feet_to_m(bbox.Max.Z)),
                        }

                    id_val = elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue
                    in_scope = (view_ids is None or id_val in view_ids)
                    raw_drainage.append({
                        "elem": elem,
                        "id_str": str(id_val),
                        "name": name,
                        "fam": fam_name,
                        "is_udc": is_udc,
                        "is_bc": is_bc,
                        "p0": p0_m,
                        "p1": p1_m,
                        "z_inv0": z_inv0,
                        "z_inv1": z_inv1,
                        "bbox": bbox_data,
                        "in_scope": in_scope
                    })
                except Exception:
                    pass

            # Geometric tolerances (meters)
            SNAP_TOL_DRAINAGE = 0.50       # 500 mm between consecutive drainage elements (accounts for beam miter cutbacks)
            SNAP_TOL_MANHOLE_BBOX = 0.40  # 400 mm outside manhole bbox
            SNAP_TOL_Z = 0.50             # 500 mm max vertical gap to avoid crossing elements on different levels (e.g. underground culverts vs surface ditches)

            levels = list(FilteredElementCollector(self.doc).OfClass(Level))
            lvl_offset = feet_to_m(levels[0].Elevation - levels[0].ProjectElevation) if levels else 0.0

            items = []
            for item in raw_drainage:
                if not item.get("in_scope", True):
                    continue
                try:
                    elem = item["elem"]
                    p0 = item["p0"]
                    p1 = item["p1"]
                    z_inv0 = item["z_inv0"]
                    z_inv1 = item["z_inv1"]
                    
                    dx = p1[0] - p0[0]
                    dy = p1[1] - p0[1]
                    run_2d = math.hypot(dx, dy)
                    cut_len = get_param_val(elem, "Cut Length") or run_2d
                    
                    slope_text = "N/A"
                    slope_ratio = None
                    delta = z_inv1 - z_inv0
                    if abs(delta) < 1e-4:
                        slope_text = "Slope 0% (Flat)"
                        slope_ratio = 0.0
                    else:
                        ratio = run_2d / abs(delta)
                        slope_ratio = ratio
                        slope_text = "1:{:.0f}".format(ratio)

                    # Check endpoints connectivity & junction invert level match (Tolerance 0)
                    def check_endpoint(pt, other_pt, self_inv, self_item):
                        self_id_str = self_item["id_str"]
                        for mh in manholes:
                            is_hit = False
                            b = mh["bbox"]
                            if b:
                                tol = SNAP_TOL_MANHOLE_BBOX
                                if (b["min"][0] - tol <= pt[0] <= b["max"][0] + tol and
                                    b["min"][1] - tol <= pt[1] <= b["max"][1] + tol and
                                    b["min"][2] - 0.5 <= pt[2] <= b["max"][2] + 0.5):
                                    is_hit = True
                            c = mh["pt"]
                            if not is_hit and c and math.hypot(pt[0] - c[0], pt[1] - c[1]) < 1.5 and abs(pt[2] - c[2]) < 2.0:
                                is_hit = True
                                
                            if is_hit:
                                sill_z = find_mh_hole_sill(mh["elem"], mh["pt"], pt, other_pt, self_inv, geom_opt)
                                if sill_z is None:
                                    return "NO_HOLE", mh["name"], 0.0, 0.0, mh["id"], self_inv, self_inv
                                diff_mm = abs(self_inv - sill_z) * 1000.0
                                return "MANHOLE", mh["name"], 0.0, diff_mm, mh["id"], self_inv, sill_z

                        best_drainage = None
                        min_d = 999999.0
                        for other in raw_drainage:
                            if other["id_str"] == self_id_str:
                                continue
                            d0 = math.hypot(pt[0] - other["p0"][0], pt[1] - other["p0"][1])
                            d1 = math.hypot(pt[0] - other["p1"][0], pt[1] - other["p1"][1])
                            d_min = min(d0, d1)
                            
                            # 3D Elevation check: cannot connect if on completely different elevations (e.g. crossing over/under)
                            other_touch_z = other["p0"][2] if d0 <= d1 else other["p1"][2]
                            if abs(pt[2] - other_touch_z) > SNAP_TOL_Z:
                                continue

                            is_touching = (d_min <= SNAP_TOL_DRAINAGE)
                            
                            # Physical 3D bounding box overlap check for mitered / cutback beam joins
                            if not is_touching and self_item["bbox"] and other["bbox"]:
                                b1, b2 = self_item["bbox"], other["bbox"]
                                t = 0.05  # 5cm tolerance
                                if (b1["min"][0] - t <= b2["max"][0] and b1["max"][0] + t >= b2["min"][0] and
                                    b1["min"][1] - t <= b2["max"][1] and b1["max"][1] + t >= b2["min"][1] and
                                    b1["min"][2] - t <= b2["max"][2] and b1["max"][2] + t >= b2["min"][2]):
                                    is_touching = True

                            if is_touching:
                                if d_min < min_d:
                                    min_d = d_min
                                    other_inv = other["z_inv0"] if d0 <= d1 else other["z_inv1"]
                                    inv_diff_mm = abs(self_inv - other_inv) * 1000.0
                                    best_drainage = (other["name"], other["id_str"], d_min, inv_diff_mm, other_inv)

                        if best_drainage:
                            name_with_id = u"{} [ID:{}]".format(best_drainage[0], best_drainage[1])
                            return "DRAINAGE", name_with_id, best_drainage[2], best_drainage[3], best_drainage[1], self_inv, best_drainage[4]

                        min_mh_dist = 999999.0
                        closest_mh_name = ""
                        for mh in manholes:
                            if mh["bbox"]:
                                cx = (mh["bbox"]["min"][0] + mh["bbox"]["max"][0]) / 2.0
                                cy = (mh["bbox"]["min"][1] + mh["bbox"]["max"][1]) / 2.0
                                d = math.hypot(pt[0] - cx, pt[1] - cy)
                                if d < min_mh_dist:
                                    min_mh_dist = d
                                    closest_mh_name = mh["name"]
                            elif mh["pt"]:
                                d = math.hypot(pt[0] - mh["pt"][0], pt[1] - mh["pt"][1])
                                if d < min_mh_dist:
                                    min_mh_dist = d
                                    closest_mh_name = mh["name"]
                        
                        if min_mh_dist <= 2.5:
                            return "MISS_MH", closest_mh_name, min_mh_dist, 0.0, "", self_inv, 0.0
                        return "DETACHED", closest_mh_name, min_mh_dist, 0.0, "", self_inv, 0.0

                    c0_type, c0_name, c0_dist, c0_diff_mm, c0_other_id, c0_self_inv, c0_other_inv = check_endpoint(p0, p1, z_inv0, item)
                    c1_type, c1_name, c1_dist, c1_diff_mm, c1_other_id, c1_self_inv, c1_other_inv = check_endpoint(p1, p0, z_inv1, item)

                    kind_str = "U-Ditch" if item["is_udc"] else "Box Culvert"
                    audit_item = DrainageAuditItem(
                        item["id_str"], kind_str, item["fam"], item["name"], cut_len,
                        slope_text, slope_ratio,
                        c0_type, c0_name, c0_dist, c0_diff_mm, c0_self_inv, c0_other_inv,
                        c1_type, c1_name, c1_dist, c1_diff_mm, c1_self_inv, c1_other_inv,
                        lvl_offset
                    )
                    items.append(audit_item)
                except Exception:
                    pass

            status_order = {"ERROR": 0, "WARN": 1, "OK": 2}
            items.sort(key=lambda x: (status_order.get(x.Status, 9), x.TypeName))

            self.all_items = items
            self._update_kpi()
            self._apply_filter()

        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการตรวจสอบโมเดล:\n\n{0}".format(unicode(ex)), title="Drainage QA/QC Error")
        finally:
            self.is_auditing = False

    def on_scope_changed(self, sender, e):
        if not self.is_auditing:
            self.run_audit()

    def set_filter(self, filter_name):
        self.current_filter = filter_name
        self._update_filter_button_styles()
        self._apply_filter()

    def _update_filter_button_styles(self):
        btn_map = {
            "ALL": self.btn_filter_all,
            "SLOPE_ERR": self.btn_filter_slope_err,
            "SLOPE_WARN": self.btn_filter_slope_warn,
            "CONN_ERR": self.btn_filter_conn_err,
            "PASSED": self.btn_filter_passed,
            "UDC": self.btn_filter_udc,
            "BC": self.btn_filter_bc,
        }
        active_btn = btn_map.get(self.current_filter)
        for name, btn in btn_map.items():
            if not btn:
                continue
            if btn == active_btn:
                btn.Background = BRUSH_ACTIVE_FILTER
                btn.Foreground = BRUSH_TEXT_ACTIVE
                btn.BorderThickness = System.Windows.Thickness(0)
            else:
                btn.Background = BRUSH_INACTIVE_FILTER
                btn.Foreground = BRUSH_TEXT_INACTIVE
                btn.BorderBrush = BRUSH_BORDER
                btn.BorderThickness = System.Windows.Thickness(1)

    def _update_kpi(self):
        total = len(self.all_items)
        slope_err = sum(1 for i in self.all_items if i.HasSlopeError)
        slope_warn = sum(1 for i in self.all_items if i.HasSlopeWarn)
        conn_err = sum(1 for i in self.all_items if i.HasConnError)
        passed = sum(1 for i in self.all_items if i.IsFullyPassed)

        if self.lbl_kpi_total:
            self.lbl_kpi_total.Text = unicode(total)
        if self.lbl_kpi_slope_err:
            self.lbl_kpi_slope_err.Text = unicode(slope_err)
        if self.lbl_kpi_slope_warn:
            self.lbl_kpi_slope_warn.Text = unicode(slope_warn)
        if self.lbl_kpi_conn_err:
            self.lbl_kpi_conn_err.Text = unicode(conn_err)
        if self.lbl_kpi_passed:
            self.lbl_kpi_passed.Text = unicode(passed)

        if self.banner_status:
            if (slope_err + conn_err) > 0:
                self.banner_status.Background = BRUSH_BANNER_ERR_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_ERR_BORDER
                if self.banner_icon:
                    self.banner_icon.Text = u"⚠️"
                if self.banner_title:
                    self.banner_title.Text = u"ตรวจพบข้อผิดพลาด: สโลป 0% จำนวน {} รายการ, จุดต่อ/ระดับคลาดเคลื่อน จำนวน {} รายการ!".format(slope_err, conn_err)
                    self.banner_title.Foreground = BRUSH_BANNER_ERR_TITLE
                if self.banner_desc:
                    self.banner_desc.Text = u"คลิกปุ่ม 'Focus' หรือดับเบิลคลิกแถวในตารางเพื่อซูมเลือกชิ้นงานใน Revit ทันที (หมุน/ขยับจอ Revit ได้อิสระ)"
                    self.banner_desc.Foreground = BRUSH_BANNER_ERR_DESC
            elif slope_warn > 0:
                self.banner_status.Background = BRUSH_WARN_BG
                self.banner_status.BorderBrush = BRUSH_BORDER
                if self.banner_icon:
                    self.banner_icon.Text = u"⚡"
                if self.banner_title:
                    self.banner_title.Text = u"ไม่พบข้อผิดพลาดรุนแรง แต่พบสโลปที่น้อยกว่าเกณฑ์ 1:1000 จำนวน {} รายการ".format(slope_warn)
                    self.banner_title.Foreground = BRUSH_WARN_FG
                if self.banner_desc:
                    self.banner_desc.Text = u"ควรตรวจสอบระดับเพื่อความมั่นใจในการระบายน้ำจริงหน้างาน"
                    self.banner_desc.Foreground = BRUSH_WARN_FG
            else:
                self.banner_status.Background = BRUSH_BANNER_OK_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_OK_BORDER
                if self.banner_icon:
                    self.banner_icon.Text = u"🎉"
                if self.banner_title:
                    self.banner_title.Text = u"โมเดลระบบระบายน้ำผ่านเกณฑ์ BIM QA/QC สมบูรณ์ 100%! ไม่พบสโลปแบนและระดับจุดต่อตรงกันทุกจุด"
                    self.banner_title.Foreground = BRUSH_BANNER_OK_TITLE
                if self.banner_desc:
                    self.banner_desc.Text = u"ท่อเหลี่ยม (Box Culvert) และรางยู (U-Ditch) ทุกตัวเชื่อมต่อบ่อพักอย่างถูกต้องและมีความลาดเอียงระบายน้ำได้ดี"
                    self.banner_desc.Foreground = BRUSH_BANNER_OK_DESC

    def _apply_filter(self):
        try:
            query = ""
            if self.txt_search and self.txt_search.Text:
                query = self.txt_search.Text.strip().lower()

            if self.lbl_search_hint:
                self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible

            filtered = []
            for item in self.all_items:
                if self.current_filter == "SLOPE_ERR" and not item.HasSlopeError:
                    continue
                if self.current_filter == "SLOPE_WARN" and not item.HasSlopeWarn:
                    continue
                if self.current_filter == "CONN_ERR" and not item.HasConnError:
                    continue
                if self.current_filter == "PASSED" and not item.IsFullyPassed:
                    continue
                if self.current_filter == "UDC" and item.Kind != "U-Ditch":
                    continue
                if self.current_filter == "BC" and item.Kind != "Box Culvert":
                    continue

                if query:
                    search_str = u"{} {} {} {} {} {} {} {} {}".format(
                        item.Id,
                        item.TypeName,
                        item.FamilyName,
                        item.SlopeStatusText,
                        item.ConnStatusText,
                        item.IssueDetails,
                        item.StartConnDisplay,
                        item.EndConnDisplay,
                        item.SlopeStr
                    ).lower()
                    if query not in search_str:
                        continue

                filtered.append(item)

            if self.grid_drainage:
                self.grid_drainage.ItemsSource = filtered

            if self.lbl_showing_count:
                self.lbl_showing_count.Text = u"กำลังแสดง {} จาก {} รายการ".format(len(filtered), len(self.all_items))
        except Exception as ex:
            forms.alert(u"เกิดข้อผิดพลาดในการกรองข้อมูล: {0}".format(unicode(ex)), title="Error")

    def search_changed(self, sender, e):
        self._apply_filter()

    def on_grid_button_click(self, sender, args):
        """Handle click on 'Focus' button inside any row in the DataGrid."""
        try:
            button = self._find_button(args.OriginalSource)
            if not button or str(button.Content) != "Focus":
                return
            row = button.DataContext
            if isinstance(row, DrainageAuditItem):
                self.focus_items([row])
                args.Handled = True
        except Exception:
            pass

    def _find_button(self, source):
        try:
            current = source
            while current:
                if isinstance(current, Button):
                    return current
                try:
                    current = VisualTreeHelper.GetParent(current)
                except Exception:
                    return None
            return None
        except Exception:
            return None

    def grid_double_click(self, sender, e):
        try:
            selected = self.grid_drainage.SelectedItems
            if selected and selected.Count > 0:
                self.focus_items(list(selected))
        except Exception:
            pass

    def focus_selected_click(self, sender, e):
        try:
            selected = self.grid_drainage.SelectedItems
            if not selected or selected.Count == 0:
                forms.alert(u"กรุณาคลิกเลือกรายการในตารางก่อนกด Focus ค่ะ", title="แจ้งเตือน")
                return
            self.focus_items(list(selected))
        except Exception:
            pass

    def focus_items(self, items):
        self._raise_revit_action(lambda uiapp: self._focus_items_in_revit_context(uiapp, items))

    def _focus_items_in_revit_context(self, ui_application, items):
        self._update_revit_context(ui_application)
        elem_ids = List[ElementId]()
        for item in items:
            el_id = make_elem_id(item.Id)
            el = self.doc.GetElement(el_id)
            if el:
                elem_ids.Add(el.Id)

        if elem_ids.Count == 0:
            return

        # 1. Select elements in Revit
        try:
            self.uidoc.Selection.SetElementIds(elem_ids)
        except Exception:
            pass

        # 2. Smooth zoom using UIView ZoomAndCenterRectangle
        # (NEVER call ShowElements: ShowElements activates ArrowEditor which causes GraphicsMgr.cpp crash on Structural Framing!)
        self._zoom_to_elements(elem_ids)

    def _zoom_to_elements(self, elem_ids):
        """Safely center active view camera on elements."""
        try:
            active_view = self.uidoc.ActiveView
            if not active_view:
                return

            uiview = None
            for uv in self.uidoc.GetOpenUIViews():
                if uv.ViewId == active_view.Id:
                    uiview = uv
                    break

            if not uiview:
                return

            min_x, min_y, min_z = float("inf"), float("inf"), float("inf")
            max_x, max_y, max_z = float("-inf"), float("-inf"), float("-inf")
            found = False

            for eid in elem_ids:
                el = self.doc.GetElement(eid)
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
                pad = 3.28  # 1 meter padding
                p_min = XYZ(min_x - pad, min_y - pad, min_z - pad)
                p_max = XYZ(max_x + pad, max_y + pad, max_z + pad)
                uiview.ZoomAndCenterRectangle(p_min, p_max)
        except Exception:
            pass

    def isolate_view_click(self, sender, e):
        selected = self.grid_drainage.SelectedItems
        if selected and selected.Count > 0:
            target_items = list(selected)
        else:
            target_items = [i for i in self.all_items if i.Status != "OK"]

        if not target_items:
            forms.alert(u"ไม่พบชิ้นงานที่มีปัญหา หรือไม่มีรายการที่เลือกเพื่อ Isolate", title="แจ้งเตือน")
            return

        self._raise_revit_action(lambda uiapp: self._isolate_items_in_revit_context(uiapp, target_items))

    def _isolate_items_in_revit_context(self, ui_application, items):
        self._update_revit_context(ui_application)
        elem_ids = List[ElementId]()
        for item in items:
            el_id = make_elem_id(item.Id)
            el = self.doc.GetElement(el_id)
            if el:
                elem_ids.Add(el.Id)

        if elem_ids.Count == 0:
            return

        active_view = self.uidoc.ActiveView
        if not active_view:
            return

        try:
            active_view.IsolateElementsTemporary(elem_ids)
        except Exception:
            try:
                with revit.Transaction("Drainage QA/QC Isolate", self.doc):
                    active_view.IsolateElementsTemporary(elem_ids)
            except Exception:
                pass

        self.uidoc.Selection.SetElementIds(elem_ids)
        self._zoom_to_elements(elem_ids)

    def re_audit_click(self, sender, e):
        self._raise_revit_action(self._re_audit_in_revit_context)

    def _re_audit_in_revit_context(self, ui_application):
        self._update_revit_context(ui_application)
        self.run_audit()
        forms.alert(u"ตรวจเช็คโมเดลและอัปเดตข้อมูลล่าสุดเรียบร้อยแล้วค่ะ 🎉", title="Re-Audit สำเร็จ")

    def export_csv_click(self, sender, e):
        if not self.all_items:
            forms.alert(u"ไม่มีข้อมูลสำหรับส่งออก", title="แจ้งเตือน")
            return

        sfd = SaveFileDialog()
        sfd.Filter = "CSV Files (*.csv)|*.csv"
        sfd.FileName = "Drainage_QAQC_Report.csv"
        if sfd.ShowDialog() == DialogResult.OK:
            try:
                with codecs.open(sfd.FileName, "w", "utf-8-sig") as f:
                    writer = csv.writer(f)
                    writer.writerow([
                        "Element ID", "Status", "Slope Status", "Conn Status", "Kind", "Family", "Type Name",
                        "Length (m)", "Slope", "Start Connection", "End Connection", "Issue Details"
                    ])
                    for item in self.all_items:
                        writer.writerow([
                            item.Id.encode('utf-8'),
                            item.Status.encode('utf-8'),
                            item.SlopeStatusText.encode('utf-8'),
                            item.ConnStatusText.encode('utf-8'),
                            item.Kind.encode('utf-8'),
                            item.FamilyName.encode('utf-8'),
                            item.TypeName.encode('utf-8'),
                            item.LengthStr.encode('utf-8'),
                            item.SlopeStr.encode('utf-8'),
                            item.StartConnDisplay.encode('utf-8'),
                            item.EndConnDisplay.encode('utf-8'),
                            item.IssueDetails.encode('utf-8')
                        ])
                forms.alert(u"บันทึกรายงาน CSV เรียบร้อยแล้วที่:\n\n{0}".format(sfd.FileName), title="ส่งออก CSV สำเร็จ")
            except Exception as ex:
                forms.alert(u"ไม่สามารถส่งออกไฟล์ CSV ได้: {0}".format(unicode(ex)), title="ข้อผิดพลาด")

def main():
    if not doc:
        forms.alert("No open Revit document found.", exitscript=True)
        return

    try:
        output = script.get_output()
        output.close()
    except Exception:
        pass

    xaml_path = script.get_bundle_file('ui.xaml')
    if not xaml_path or not os.path.exists(xaml_path):
        bundle_dir = os.path.dirname(__file__) if '__file__' in globals() and __file__ else ""
        if bundle_dir:
            alt = os.path.join(bundle_dir, "ui.xaml")
            if os.path.exists(alt):
                xaml_path = alt

    if not xaml_path or not os.path.exists(xaml_path):
        forms.alert("ไม่พบไฟล์ ui.xaml", title="Drainage QA/QC Error", exitscript=True)
        return

    # If already open, bring to front
    for f in OPEN_FORMS:
        try:
            f.window.Activate()
            return
        except Exception:
            pass

    form = DrainageQAForm(doc, uidoc, xaml_path)
    OPEN_FORMS.append(form)
    form.show()

if __name__ == "__main__":
    main()
