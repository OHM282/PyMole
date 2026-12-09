# -*- coding: utf-8 -*-
"""
PyMole Trench Auto-Detail - CAD to Precast Detail Item Generator & QA/QC
========================================================================
Reads precast trench wall layouts from .dwg (via AutoCAD accoreconsole)
or .dxf files, aligns to the active Revit plan view, calibrates Detail
Item family origin/axis/references automatically, creates missing length
Types, detects & fixes mismatched existing panels, places new Detail
Items at exact positions & angles, populates Mark parameters, places
clean Tags (no leader, beside panel center), and creates continuous
Dimension chains matching project standards.
"""
from __future__ import print_function, division, unicode_literals

import os
import sys
import json
import glob
import math
import codecs
import tempfile
import traceback

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Windows.Forms")
try:
    clr.AddReference("System.ObjectModel")
except Exception:
    pass
try:
    clr.AddReference("System")
except Exception:
    pass

import System
from System.Collections.Generic import List
from System.Collections.ObjectModel import ObservableCollection
try:
    from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
    _HAS_INPC = True
except Exception:
    INotifyPropertyChanged = object
    PropertyChangedEventArgs = None
    _HAS_INPC = False

from System.Windows.Markup import XamlReader
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import Brushes, BrushConverter
from System.Windows.Forms import OpenFileDialog, DialogResult

from Autodesk.Revit.DB import (
    BuiltInCategory,
    BuiltInParameter,
    Curve,
    Dimension,
    DimensionStyleType,
    DimensionType,
    Element,
    ElementId,
    ElementTransformUtils,
    FamilyInstance,
    FamilyInstanceReferenceType,
    FamilySymbol,
    FilteredElementCollector,
    GeometryInstance,
    IndependentTag,
    Line,
    LocationCurve,
    LocationPoint,
    Options,
    PolyLine,
    Reference,
    ReferenceArray,
    Solid,
    StorageType,
    TagOrientation,
    Transaction,
    ViewType,
    XYZ,
)
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter
from Autodesk.Revit.Exceptions import OperationCanceledException
from pyrevit import revit, forms

sys.modules.pop("cad_trench_parser", None)
import cad_trench_parser as parser

__title__ = "Trench\nDetail"
__author__ = "OHM282"

MM_TO_FT = 1.0 / 304.8
FT_TO_MM = 304.8
STATE_FILE = os.path.join(tempfile.gettempdir(), "PyMole_TrenchCAD_state.json")
OPEN_FORMS = []

_bc = BrushConverter()


def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent


BRUSH_OK_BG = make_brush("#ECFDF5")
BRUSH_OK_BD = make_brush("#A7F3D0")
BRUSH_OK_FG = make_brush("#166534")
BRUSH_WARN_BG = make_brush("#FFFBEB")
BRUSH_WARN_BD = make_brush("#FDE68A")
BRUSH_WARN_FG = make_brush("#92400E")
BRUSH_ERR_BG = make_brush("#FEF2F2")
BRUSH_ERR_BD = make_brush("#FECACA")
BRUSH_ERR_FG = make_brush("#991B1B")


def get_id_val(eid):
    if eid is None:
        return -1
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)


def get_elem_name(elem):
    if elem is None:
        return ""
    try:
        return Element.Name.__get__(elem) or ""
    except Exception:
        try:
            return elem.Name or ""
        except Exception:
            return ""


def get_param(elem, name):
    if elem is None or not name:
        return None
    p = elem.LookupParameter(name)
    if p is not None:
        return p
    try:
        tid = elem.GetTypeId()
        if tid and tid != ElementId.InvalidElementId:
            sym = elem.Document.GetElement(tid)
            if sym:
                return sym.LookupParameter(name)
    except Exception:
        pass
    return None


def get_param_str(elem, name):
    p = get_param(elem, name)
    if p and p.HasValue:
        if p.StorageType == StorageType.String:
            return (p.AsString() or "").strip()
        try:
            return (p.AsValueString() or "").strip()
        except Exception:
            return ""
    return ""


def get_param_double_mm(elem, name, default=0.0):
    p = get_param(elem, name)
    if p and p.HasValue and p.StorageType == StorageType.Double:
        return p.AsDouble() * FT_TO_MM
    return default


def set_param_str(elem, name, val):
    if elem is None or not name:
        return False
    p = elem.LookupParameter(name)
    if p is None or p.IsReadOnly or p.StorageType != StorageType.String:
        return False
    try:
        try:
            p.Set(unicode(val))
        except NameError:
            p.Set(str(val))
        return True
    except Exception:
        return False


def set_param_double_ft(elem, name, val_ft):
    if elem is None or not name:
        return False
    p = elem.LookupParameter(name)
    if p is None or p.IsReadOnly or p.StorageType != StorageType.Double:
        return False
    try:
        p.Set(float(val_ft))
        return True
    except Exception:
        return False


def find_length_param_name(sym):
    for cand in ("Length", "L", "LENGTH", "Panel Length"):
        p = sym.LookupParameter(cand)
        if p and p.StorageType == StorageType.Double and not p.IsReadOnly:
            return cand
    for p in sym.Parameters:
        try:
            if p.StorageType == StorageType.Double and not p.IsReadOnly:
                nm = p.Definition.Name.lower()
                if "length" in nm:
                    return p.Definition.Name
        except Exception:
            pass
    return "Length"


def find_width_param_name(sym):
    for cand in ("Width", "W", "WIDTH", "Thickness", "Thick"):
        p = sym.LookupParameter(cand)
        if p and p.StorageType == StorageType.Double and not p.IsReadOnly:
            return cand
    return None


def min_angle_diff_deg(a_rad, b_rad):
    """Smallest undirected angle difference mod 180 deg."""
    d = abs((math.degrees(a_rad) - math.degrees(b_rad)) % 180.0)
    if d > 90.0:
        d = 180.0 - d
    return d


def load_last_state():
    try:
        if os.path.isfile(STATE_FILE):
            with codecs.open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_last_state(data):
    try:
        txt = json.dumps(data, ensure_ascii=False, indent=2)
        with open(STATE_FILE, "wb") as f:
            f.write(txt.encode("utf-8"))
    except Exception:
        pass


def guess_default_cad_path():
    st = load_last_state()
    last_p = st.get("last_cad_path", "")
    if last_p and os.path.isfile(last_p):
        return last_p
    for folder in (
        r"D:\WRT\Downloads\CHROME",
        os.path.join(os.path.expanduser("~"), "Downloads"),
    ):
        if os.path.isdir(folder):
            cands = glob.glob(os.path.join(folder, "*Trench*.dwg"))
            if cands:
                cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
                return cands[0]
    return ""


class DetailItemSelectionFilter(ISelectionFilter):
    def AllowElement(self, elem):
        if elem is None or elem.Category is None:
            return False
        return get_id_val(elem.Category.Id) == int(BuiltInCategory.OST_DetailComponents)

    def AllowReference(self, ref, pt):
        return False


class TrenchActionHandler(IExternalEventHandler):
    """Runs all Revit API operations safely on Revit's main thread for the Modeless window."""

    def __init__(self):
        self.window = None
        self.action = None

    def GetName(self):
        return "PyMole Trench Auto-Detail ExternalEvent"

    def Execute(self, uiapp):
        win = self.window
        act = self.action
        self.action = None
        if win is None or not act:
            return
        try:
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None:
                return
            win.uidoc = uidoc
            win.doc = uidoc.Document
            win.view = uidoc.Document.ActiveView
            try:
                win.lbl_view_name.Text = "View: " + get_elem_name(win.view)
            except Exception:
                pass

            if act == "PLACE":
                win._execute_place_panels()
            elif act == "PICK_PANEL":
                win.do_pick_panel_in_revit()
            elif act == "PICK_POINT":
                win.do_pick_point_in_revit()
            elif act == "ZOOM":
                win.do_zoom_in_revit()
            elif act == "REFRESH":
                win._scan_existing_in_view()
                win._rebuild_preview()
            elif act == "AUTO_ALIGN":
                if win._try_auto_align(silent=False):
                    win._rebuild_preview()
            elif act == "AUTO_ALIGN_SILENT":
                if not win._try_auto_align(silent=True):
                    win.aligned = False
                    win._set_align_banner(
                        "โหลด CAD แล้ว ({0} แผ่น) — ยังไม่พบแผ่นที่ Mark ตรงกันในวิวนี้ กรุณากด 'จิ้มแผ่นอ้างอิง' หรือ 'จิ้มจุดใน Revit'"
                        .format(len(win.all_panels)),
                        level="warn"
                    )
                win._rebuild_preview()
        except Exception as ex:
            forms.alert("เกิดข้อผิดพลาด:\n" + str(ex) + "\n\n" + traceback.format_exc(), title="PyMole Trench Detail")


class PanelRow(INotifyPropertyChanged):
    """DataGrid row model for Preview & QA/QC Mismatch Checking."""

    def __init__(self, panel_dict, rounded_len, target_family, status_text, is_selected,
                 action_mode="NEW", existing_item=None, mismatch_flags=None,
                 revit_cx=None, revit_cy=None, revit_ang=None, need_new_type=False):
        self._handlers = []
        self.panel = panel_dict
        self._is_selected = bool(is_selected)
        self.ActionMode = action_mode   # "NEW", "MISMATCH", "OK", "ERR"
        self.ExistingItem = existing_item
        self.MismatchFlags = set(mismatch_flags or [])
        self.Mark = panel_dict.get("mark", "") or "-"
        self.RawMark = panel_dict.get("mark", "")
        self.ZoneLabel = panel_dict.get("color_label", "")
        self.WidthMm = panel_dict.get("width_mm", 100)
        self.CadLengthStr = "{0:.1f}".format(panel_dict.get("length_mm", 0.0))
        self.RoundedLength = int(rounded_len)
        self.AngleStr = "{0:.1f}°".format(panel_dict.get("angle_deg", 0.0))
        self.TargetFamily = target_family or "(Not Mapped)"
        self.StatusText = status_text
        self.RevitCx = revit_cx
        self.RevitCy = revit_cy
        self.RevitAng = revit_ang
        self.NeedNewType = need_new_type

    def add_PropertyChanged(self, handler):
        self._handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        if handler in self._handlers:
            self._handlers.remove(handler)

    def _notify(self, prop_name):
        if not _HAS_INPC or PropertyChangedEventArgs is None:
            return
        args = PropertyChangedEventArgs(prop_name)
        for h in list(self._handlers):
            try:
                h(self, args)
            except Exception:
                pass

    @property
    def IsSelected(self):
        return self._is_selected

    @IsSelected.setter
    def IsSelected(self, val):
        v = bool(val)
        if self._is_selected != v:
            self._is_selected = v
            self._notify("IsSelected")


class TrenchAutoDetailWindow(object):
    def __init__(self, doc, uidoc, active_view):
        self.doc = doc
        self.uidoc = uidoc
        self.view = active_view
        self.pending_action = None
        self.pending_zoom_ids = []

        self.cad_data = None
        self.all_panels = []

        self.aligned = False
        self.dx_ft = 0.0
        self.dy_ft = 0.0
        self.rot_rad = 0.0
        self.align_summary = ""

        self.family_symbols_by_fam = {}
        self.tag_symbols = {}
        self.dim_types = {}
        self.family_calibrations = {}
        self.existing_items = []
        self.rows = ObservableCollection[object]()

        xaml_path = os.path.join(SCRIPT_DIR, "ui.xaml")
        with codecs.open(xaml_path, "r", encoding="utf-8") as f:
            xaml_str = f.read()
        self.win = XamlReader.Parse(xaml_str)
        try:
            helper = WindowInteropHelper(self.win)
            helper.Owner = uidoc.Application.MainWindowHandle
        except Exception:
            pass

        self.handler = TrenchActionHandler()
        self.handler.window = self
        self.ext_event = ExternalEvent.Create(self.handler)
        self.win.Closed += self._on_window_closed

        self._bind_controls()
        self._scan_revit_project()
        self._init_defaults()

    def _raise_action(self, action_name):
        self.handler.action = action_name
        self.ext_event.Raise()

    def _on_window_closed(self, sender, args):
        try:
            if self in OPEN_FORMS:
                OPEN_FORMS.remove(self)
        except Exception:
            pass

    def _bind_controls(self):
        w = self.win
        self.lbl_view_name = w.FindName("lbl_view_name")
        self.txt_cad_path = w.FindName("txt_cad_path")
        self.btn_browse = w.FindName("btn_browse")
        self.btn_load_cad = w.FindName("btn_load_cad")
        self.cmb_layer = w.FindName("cmb_layer")
        self.cmb_zone = w.FindName("cmb_zone")

        self.cmb_fam_100 = w.FindName("cmb_fam_100")
        self.cmb_fam_200 = w.FindName("cmb_fam_200")
        self.cmb_fam_150 = w.FindName("cmb_fam_150")
        self.cmb_fam_100_diag = w.FindName("cmb_fam_100_diag")
        self.cmb_fam_200_diag = w.FindName("cmb_fam_200_diag")
        self.cmb_round_step = w.FindName("cmb_round_step")
        self.chk_set_mark = w.FindName("chk_set_mark")
        self.cmb_mark_param = w.FindName("cmb_mark_param")
        self.chk_place_tag = w.FindName("chk_place_tag")
        self.cmb_tag_type = w.FindName("cmb_tag_type")
        self.chk_skip_existing = w.FindName("chk_skip_existing")

        self.chk_place_dim = w.FindName("chk_place_dim")
        self.cmb_dim_type = w.FindName("cmb_dim_type")
        self.cmb_dim_mode = w.FindName("cmb_dim_mode")
        self.txt_dim_offset = w.FindName("txt_dim_offset")

        self.btn_auto_align = w.FindName("btn_auto_align")
        self.btn_pick_panel = w.FindName("btn_pick_panel")
        self.cmb_ref_panel = w.FindName("cmb_ref_panel")
        self.cmb_anchor_mode = w.FindName("cmb_anchor_mode")
        self.cmb_rot_deg = w.FindName("cmb_rot_deg")
        self.btn_pick_point = w.FindName("btn_pick_point")
        self.txt_nudge_x = w.FindName("txt_nudge_x")
        self.txt_nudge_y = w.FindName("txt_nudge_y")
        self.align_banner = w.FindName("align_banner")
        self.lbl_align_status = w.FindName("lbl_align_status")

        self.lbl_kpi_total = w.FindName("lbl_kpi_total")
        self.lbl_kpi_new = w.FindName("lbl_kpi_new")
        self.lbl_kpi_skip = w.FindName("lbl_kpi_skip")
        self.lbl_kpi_mismatch = w.FindName("lbl_kpi_mismatch")
        self.lbl_kpi_types = w.FindName("lbl_kpi_types")

        self.dg_panels = w.FindName("dg_panels")
        self.dg_panels.ItemsSource = self.rows

        self.btn_sel_new = w.FindName("btn_sel_new")
        self.btn_sel_mismatch = w.FindName("btn_sel_mismatch")
        self.btn_sel_none = w.FindName("btn_sel_none")
        self.btn_zoom_sel = w.FindName("btn_zoom_sel")
        self.btn_refresh = w.FindName("btn_refresh")
        self.lbl_footer_msg = w.FindName("lbl_footer_msg")
        self.btn_place = w.FindName("btn_place")
        self.btn_close = w.FindName("btn_close")

        # Wire events
        self.btn_browse.Click += self._on_browse
        self.btn_load_cad.Click += self._on_load_cad
        self.cmb_layer.SelectionChanged += self._on_layer_changed
        self.cmb_zone.SelectionChanged += self._on_filter_changed
        self.cmb_fam_100.SelectionChanged += self._on_filter_changed
        self.cmb_fam_200.SelectionChanged += self._on_filter_changed
        self.cmb_fam_150.SelectionChanged += self._on_filter_changed
        self.cmb_fam_100_diag.SelectionChanged += self._on_filter_changed
        self.cmb_fam_200_diag.SelectionChanged += self._on_filter_changed
        self.cmb_round_step.SelectionChanged += self._on_filter_changed
        self.cmb_round_step.LostFocus += self._on_filter_changed
        self.cmb_mark_param.SelectionChanged += self._on_filter_changed
        self.chk_skip_existing.Checked += self._on_filter_changed
        self.chk_skip_existing.Unchecked += self._on_filter_changed

        self.btn_auto_align.Click += self._on_auto_align
        self.btn_pick_panel.Click += self._on_pick_panel_click
        self.btn_pick_point.Click += self._on_pick_point_click
        self.txt_nudge_x.LostFocus += self._on_filter_changed
        self.txt_nudge_y.LostFocus += self._on_filter_changed

        self.btn_sel_new.Click += self._on_sel_new
        self.btn_sel_mismatch.Click += self._on_sel_mismatch
        self.btn_sel_none.Click += self._on_sel_none
        self.btn_zoom_sel.Click += self._on_zoom_sel
        self.btn_refresh.Click += self._on_refresh_click
        self.btn_place.Click += self._on_place_click
        self.btn_close.Click += self._on_close

        self.dg_panels.CellEditEnding += self._on_grid_edit
        self.dg_panels.MouseDoubleClick += self._on_grid_double_click

    def _scan_revit_project(self):
        self.lbl_view_name.Text = "View: " + get_elem_name(self.view)

        # 1. Detail Item Families
        self.family_symbols_by_fam = {}
        syms = (
            FilteredElementCollector(self.doc)
            .OfCategory(BuiltInCategory.OST_DetailComponents)
            .OfClass(FamilySymbol)
            .ToElements()
        )
        for s in syms:
            try:
                fn = s.FamilyName or (s.Family.Name if s.Family else "")
            except Exception:
                fn = ""
            if not fn:
                continue
            self.family_symbols_by_fam.setdefault(fn, []).append(s)

        fam_names = sorted(self.family_symbols_by_fam.keys())
        for cmb in (
            self.cmb_fam_100, self.cmb_fam_200, self.cmb_fam_150,
            self.cmb_fam_100_diag, self.cmb_fam_200_diag
        ):
            cmb.Items.Clear()
            for fn in fam_names:
                cmb.Items.Add(fn)

        def _is_corner_name(fn):
            lo = fn.lower()
            return ("conner" in lo) or ("corner" in lo) or ("chamfer" in lo) or ("miter" in lo) or ("45" in lo)

        def _pick_straight(cmb, width_str):
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if ("trench" in lo) and (width_str in lo) and (not _is_corner_name(fn)):
                    cmb.SelectedIndex = i
                    return
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if ("precast" in lo) and (width_str in lo) and (not _is_corner_name(fn)):
                    cmb.SelectedIndex = i
                    return
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if ("trench" in lo) and (not _is_corner_name(fn)):
                    cmb.SelectedIndex = i
                    return
            if fam_names:
                cmb.SelectedIndex = 0

        def _pick_corner(cmb, width_str, fallback_cmb):
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if ("trench" in lo) and (width_str in lo) and _is_corner_name(fn):
                    cmb.SelectedIndex = i
                    return
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if (width_str in lo) and _is_corner_name(fn):
                    cmb.SelectedIndex = i
                    return
            for i, fn in enumerate(fam_names):
                lo = fn.lower()
                if ("trench" in lo) and _is_corner_name(fn):
                    cmb.SelectedIndex = i
                    return
            if fallback_cmb.SelectedIndex >= 0:
                cmb.SelectedIndex = fallback_cmb.SelectedIndex
            elif fam_names:
                cmb.SelectedIndex = 0

        _pick_straight(self.cmb_fam_100, "100")
        _pick_straight(self.cmb_fam_200, "200")
        _pick_straight(self.cmb_fam_150, "150")
        _pick_corner(self.cmb_fam_100_diag, "100", self.cmb_fam_100)
        _pick_corner(self.cmb_fam_200_diag, "200", self.cmb_fam_200)

        # 2. Detail Item Tag Types
        self.tag_symbols = {}
        self.cmb_tag_type.Items.Clear()
        tag_syms = (
            FilteredElementCollector(self.doc)
            .OfCategory(BuiltInCategory.OST_DetailComponentTags)
            .OfClass(FamilySymbol)
            .ToElements()
        )
        tag_labels = []
        for ts in tag_syms:
            try:
                fn = ts.FamilyName or (ts.Family.Name if ts.Family else "")
            except Exception:
                fn = ""
            tn = get_elem_name(ts)
            lbl = "{0} : {1}".format(fn, tn) if fn else tn
            self.tag_symbols[lbl] = ts
            tag_labels.append(lbl)
        tag_labels.sort()
        for lbl in tag_labels:
            self.cmb_tag_type.Items.Add(lbl)

        # 3. Linear Dimension Types
        self.dim_types = {}
        self.cmb_dim_type.Items.Clear()
        dts = FilteredElementCollector(self.doc).OfClass(DimensionType).ToElements()
        dim_labels = []
        for dt in dts:
            try:
                if dt.StyleType != DimensionStyleType.Linear:
                    continue
                nm = get_elem_name(dt)
                if not nm:
                    continue
                self.dim_types[nm] = dt
                dim_labels.append(nm)
            except Exception:
                continue
        dim_labels.sort()
        for lbl in dim_labels:
            self.cmb_dim_type.Items.Add(lbl)

        # 4. Scan existing Detail Items, Tags & Dimensions in Active View
        self._scan_existing_in_view()

        # Mark parameter auto-detection
        mark_cands = ["Mark", "CUSTOM ID", "Comments", "Label", "PartNumber", "Alt_Description"]
        detected_param = self._detect_mark_param_from_existing()
        if detected_param and detected_param not in mark_cands:
            mark_cands.insert(0, detected_param)
        self.cmb_mark_param.Items.Clear()
        for mc in mark_cands:
            self.cmb_mark_param.Items.Add(mc)
        if detected_param:
            self.cmb_mark_param.SelectedItem = detected_param
        else:
            self.cmb_mark_param.SelectedIndex = 0

        # Tag Type auto-detection
        detected_tag_lbl = self._detect_tag_type_from_existing()
        if detected_tag_lbl and detected_tag_lbl in self.tag_symbols:
            self.cmb_tag_type.SelectedItem = detected_tag_lbl
        elif tag_labels:
            picked = False
            for i, lbl in enumerate(tag_labels):
                lo = lbl.lower()
                if "trench" in lo or "precast" in lo or "mark" in lo:
                    self.cmb_tag_type.SelectedIndex = i
                    picked = True
                    break
            if not picked:
                self.cmb_tag_type.SelectedIndex = 0
        else:
            self.chk_place_tag.IsChecked = False

        # Dimension Type auto-detection from existing Dimensions in active view
        detected_dim_lbl = self._detect_dim_type_from_view()
        if detected_dim_lbl and detected_dim_lbl in self.dim_types:
            self.cmb_dim_type.SelectedItem = detected_dim_lbl
        elif dim_labels:
            self.cmb_dim_type.SelectedIndex = 0
        else:
            self.chk_place_dim.IsChecked = False

    def _scan_existing_in_view(self):
        """Scan all Detail Items in active view along with their geometry angle & linked tag IDs."""
        self.existing_items = []

        # Map element id -> list of IndependentTag ElementIds tagging it
        tag_map = {}
        tags = (
            FilteredElementCollector(self.doc, self.view.Id)
            .OfCategory(BuiltInCategory.OST_DetailComponentTags)
            .OfClass(IndependentTag)
            .ToElements()
        )
        for tg in tags:
            try:
                if hasattr(tg, "GetTaggedLocalElementIds"):
                    for tid in tg.GetTaggedLocalElementIds():
                        tag_map.setdefault(get_id_val(tid), []).append(tg.Id)
                elif hasattr(tg, "TaggedLocalElementId"):
                    tag_map.setdefault(get_id_val(tg.TaggedLocalElementId), []).append(tg.Id)
            except Exception:
                continue

        elems = (
            FilteredElementCollector(self.doc, self.view.Id)
            .OfCategory(BuiltInCategory.OST_DetailComponents)
            .OfClass(FamilyInstance)
            .ToElements()
        )
        for el in elems:
            try:
                sym = el.Symbol
                fam_name = sym.FamilyName if sym else ""
                type_name = get_elem_name(sym) if sym else ""
                bb = el.get_BoundingBox(self.view)
                if bb is None:
                    continue
                cx = 0.5 * (bb.Min.X + bb.Max.X)
                cy = 0.5 * (bb.Min.Y + bb.Max.Y)
                dx = bb.Max.X - bb.Min.X
                dy = bb.Max.Y - bb.Min.Y

                len_p = find_length_param_name(sym) if sym else "Length"
                l_mm = get_param_double_mm(el, len_p, 0.0)
                if l_mm <= 0.0:
                    l_mm = max(dx, dy) * FT_TO_MM

                # Detect visual angle of existing panel from HandOrientation or bbox
                ang_rad = None
                try:
                    ho = el.HandOrientation
                    if ho is not None and math.hypot(ho.X, ho.Y) > 1e-4:
                        ang_rad = math.atan2(ho.Y, ho.X) % math.pi
                except Exception:
                    pass
                if ang_rad is None:
                    ang_rad = 0.0 if dx >= dy else (math.pi / 2.0)

                str_params = {}
                for p in el.Parameters:
                    try:
                        if p.StorageType == StorageType.String and p.HasValue:
                            sv = (p.AsString() or "").strip()
                            if sv:
                                str_params[p.Definition.Name] = sv
                    except Exception:
                        pass

                eid_val = get_id_val(el.Id)
                self.existing_items.append({
                    "id": eid_val,
                    "elem_id": el.Id,
                    "elem": el,
                    "fam_name": fam_name,
                    "type_name": type_name,
                    "cx": cx,
                    "cy": cy,
                    "length_mm": l_mm,
                    "angle_rad": ang_rad,
                    "str_params": str_params,
                    "tag_ids": tag_map.get(eid_val, []),
                })
            except Exception:
                continue

    def _detect_mark_param_from_existing(self):
        counts = {}
        for item in self.existing_items:
            for pname, val in item["str_params"].items():
                u = val.upper()
                if "TRENCH" in u or "FCNT" in u:
                    counts[pname] = counts.get(pname, 0) + 1
        if counts:
            return sorted(counts.items(), key=lambda kv: -kv[1])[0][0]
        return None

    def _detect_tag_type_from_existing(self):
        existing_ids = set(item["id"] for item in self.existing_items)
        if not existing_ids:
            return None
        tags = (
            FilteredElementCollector(self.doc, self.view.Id)
            .OfCategory(BuiltInCategory.OST_DetailComponentTags)
            .OfClass(IndependentTag)
            .ToElements()
        )
        counts = {}
        for tg in tags:
            try:
                tagged_match = False
                if hasattr(tg, "GetTaggedLocalElementIds"):
                    for tid in tg.GetTaggedLocalElementIds():
                        if get_id_val(tid) in existing_ids:
                            tagged_match = True
                            break
                elif hasattr(tg, "TaggedLocalElementId"):
                    if get_id_val(tg.TaggedLocalElementId) in existing_ids:
                        tagged_match = True
                if not tagged_match:
                    continue
                ts = self.doc.GetElement(tg.GetTypeId())
                if ts:
                    fn = ts.FamilyName if hasattr(ts, "FamilyName") else ""
                    tn = get_elem_name(ts)
                    lbl = "{0} : {1}".format(fn, tn) if fn else tn
                    counts[lbl] = counts.get(lbl, 0) + 1
            except Exception:
                continue
        if counts:
            return sorted(counts.items(), key=lambda kv: -kv[1])[0][0]
        return None

    def _detect_dim_type_from_view(self):
        dims = (
            FilteredElementCollector(self.doc, self.view.Id)
            .OfClass(Dimension)
            .ToElements()
        )
        counts = {}
        for d in dims:
            try:
                dt = d.DimensionType
                if dt and dt.StyleType == DimensionStyleType.Linear:
                    nm = get_elem_name(dt)
                    if nm:
                        counts[nm] = counts.get(nm, 0) + 1
            except Exception:
                continue
        if counts:
            return sorted(counts.items(), key=lambda kv: -kv[1])[0][0]
        return None

    def _init_defaults(self):
        def_path = guess_default_cad_path()
        if def_path:
            self.txt_cad_path.Text = def_path
        self.lbl_footer_msg.Text = (
            "พบ Detail Item ในวิวนี้แล้ว {0} ชิ้น — เลือกไฟล์ CAD แล้วกด Load CAD ได้เลยครับ"
            .format(len(self.existing_items))
        )

    def _set_align_banner(self, text, level="warn"):
        self.lbl_align_status.Text = text
        if level == "ok":
            self.align_banner.Background = BRUSH_OK_BG
            self.align_banner.BorderBrush = BRUSH_OK_BD
            self.lbl_align_status.Foreground = BRUSH_OK_FG
        elif level == "err":
            self.align_banner.Background = BRUSH_ERR_BG
            self.align_banner.BorderBrush = BRUSH_ERR_BD
            self.lbl_align_status.Foreground = BRUSH_ERR_FG
        else:
            self.align_banner.Background = BRUSH_WARN_BG
            self.align_banner.BorderBrush = BRUSH_WARN_BD
            self.lbl_align_status.Foreground = BRUSH_WARN_FG

    # ------------------------------------------------------------------
    # CAD Loading & Filtering
    # ------------------------------------------------------------------
    def _on_browse(self, sender, args):
        dlg = OpenFileDialog()
        dlg.Title = "เลือกไฟล์ CAD Trench Layout (.dwg หรือ .dxf)"
        dlg.Filter = "CAD Files (*.dwg;*.dxf)|*.dwg;*.dxf|AutoCAD DWG (*.dwg)|*.dwg|AutoCAD DXF (*.dxf)|*.dxf|All Files (*.*)|*.*"
        cur = (self.txt_cad_path.Text or "").strip()
        if cur and os.path.isdir(os.path.dirname(cur)):
            dlg.InitialDirectory = os.path.dirname(cur)
        if dlg.ShowDialog() == DialogResult.OK:
            self.txt_cad_path.Text = dlg.FileName
            self._load_cad_file(dlg.FileName, target_layer=None)

    def _on_load_cad(self, sender, args):
        path = (self.txt_cad_path.Text or "").strip()
        if not path or not os.path.isfile(path):
            forms.alert("กรุณาเลือกไฟล์ .dwg หรือ .dxf ที่ถูกต้องก่อนครับ", title="PyMole Trench Detail")
            return
        self._load_cad_file(path, target_layer=None)

    def _on_layer_changed(self, sender, args):
        if self.cad_data is None:
            return
        sel = self.cmb_layer.SelectedItem
        if not sel:
            return
        lay = str(sel).split(" (")[0]
        if lay != self.cad_data.get("layer_used"):
            path = (self.txt_cad_path.Text or "").strip()
            if path and os.path.isfile(path):
                self._load_cad_file(path, target_layer=lay)

    def _load_cad_file(self, path, target_layer=None):
        try:
            self.lbl_footer_msg.Text = "กำลังแปลง/อ่านไฟล์ CAD (อาจใช้เวลา ~5 วินาทีสำหรับ .dwg ครั้งแรก)..."
            self.win.Cursor = System.Windows.Input.Cursors.Wait
            res = parser.extract_trench_panels_from_cad(path, target_layer=target_layer)
        except Exception as ex:
            self.win.Cursor = None
            forms.alert("ไม่สามารถอ่านไฟล์ CAD ได้:\n\n" + str(ex), title="PyMole Trench Detail")
            self.lbl_footer_msg.Text = "อ่านไฟล์ CAD ไม่สำเร็จ"
            return
        finally:
            self.win.Cursor = None

        self.cad_data = res
        self.all_panels = res["panels"]
        save_last_state({"last_cad_path": path})

        self.cmb_layer.SelectionChanged -= self._on_layer_changed
        self.cmb_layer.Items.Clear()
        sel_idx = 0
        for i, (lay, cnt) in enumerate(res["available_layers"]):
            self.cmb_layer.Items.Add("{0} ({1})".format(lay, cnt))
            if lay == res["layer_used"]:
                sel_idx = i
        if self.cmb_layer.Items.Count > 0:
            self.cmb_layer.SelectedIndex = sel_idx
        self.cmb_layer.SelectionChanged += self._on_layer_changed

        self.cmb_zone.SelectionChanged -= self._on_filter_changed
        self.cmb_zone.Items.Clear()
        self.cmb_zone.Items.Add("All Zones ({0})".format(len(self.all_panels)))
        for col_key, col_lbl, cnt in res["zones"]:
            self.cmb_zone.Items.Add("{0} [{1}]".format(col_lbl, cnt))
        self.cmb_zone.SelectedIndex = 0
        self.cmb_zone.SelectionChanged += self._on_filter_changed

        self.cmb_ref_panel.Items.Clear()
        for p in self.all_panels:
            if p.get("mark"):
                self.cmb_ref_panel.Items.Add(p["mark"])
        if self.cmb_ref_panel.Items.Count > 0:
            self.cmb_ref_panel.SelectedIndex = 0

        self.lbl_footer_msg.Text = (
            "โหลดสำเร็จ: พบแผ่น Precast {0} แผ่น (จับคู่ Mark ได้ {1}/{2}) บน Layer '{3}'"
            .format(len(self.all_panels), res["matched_marks"], res["total_marks"], res["layer_used"])
        )

        # Trigger Auto-Align + Preview safely inside Revit ExternalEvent API context
        self._raise_action("AUTO_ALIGN_SILENT")

    # ------------------------------------------------------------------
    # Alignment Logic
    # ------------------------------------------------------------------
    def _get_nudge_ft(self):
        try:
            nx = float((self.txt_nudge_x.Text or "0").strip()) * MM_TO_FT
        except Exception:
            nx = 0.0
        try:
            ny = float((self.txt_nudge_y.Text or "0").strip()) * MM_TO_FT
        except Exception:
            ny = 0.0
        return nx, ny

    def _cad_to_revit(self, x_mm, y_mm):
        xf = x_mm * MM_TO_FT
        yf = y_mm * MM_TO_FT
        c = math.cos(self.rot_rad)
        s = math.sin(self.rot_rad)
        nx, ny = self._get_nudge_ft()
        rx = self.dx_ft + nx + (xf * c - yf * s)
        ry = self.dy_ft + ny + (xf * s + yf * c)
        return rx, ry

    def _get_selected_rot_rad(self):
        try:
            item = self.cmb_rot_deg.SelectedItem
            deg = float(item.Content if hasattr(item, "Content") else str(item))
            return math.radians(deg)
        except Exception:
            return 0.0

    def _try_auto_align(self, silent=False):
        if not self.all_panels:
            if not silent:
                forms.alert("กรุณาโหลดไฟล์ CAD ก่อนครับ", title="PyMole Trench Detail")
            return False

        self._scan_existing_in_view()
        if not self.existing_items:
            if not silent:
                forms.alert(
                    "ไม่พบ Detail Item ที่วางไว้แล้วในวิวนี้\n"
                    "กรุณาใช้ปุ่ม 'จิ้มจุดใน Revit' เพื่อจัดตำแหน่งแทนครับ",
                    title="PyMole Trench Detail"
                )
            return False

        cad_by_mark = {}
        for p in self.all_panels:
            mk = (p.get("mark") or "").strip().upper()
            if mk:
                cad_by_mark[mk] = p

        mark_param_name = (self.cmb_mark_param.Text or "Mark").strip()

        matched_pairs = []
        for item in self.existing_items:
            mk_found = None
            v0 = item["str_params"].get(mark_param_name, "").strip().upper()
            if v0 in cad_by_mark:
                mk_found = v0
            else:
                for _, sv in item["str_params"].items():
                    u = sv.strip().upper()
                    if u in cad_by_mark:
                        mk_found = u
                        break
            if mk_found:
                cp = cad_by_mark[mk_found]
                matched_pairs.append((
                    cp["cx"] * MM_TO_FT, cp["cy"] * MM_TO_FT,
                    item["cx"], item["cy"],
                    mk_found
                ))

        if not matched_pairs:
            if not silent:
                forms.alert(
                    "ไม่พบ Detail Item ในวิวนี้ที่มีรหัส Mark ตรงกับไฟล์ CAD\n"
                    "แนะนำ: เลือกรหัส Mark ในช่อง 'แผ่น CAD' แล้วกด 'จิ้มแผ่นอ้างอิงในวิว' หรือ 'จิ้มจุดใน Revit' ครับ",
                    title="PyMole Trench Detail"
                )
            return False

        if len(matched_pairs) >= 2:
            n = float(len(matched_pairs))
            mcx = sum(p[0] for p in matched_pairs) / n
            mcy = sum(p[1] for p in matched_pairs) / n
            mrx = sum(p[2] for p in matched_pairs) / n
            mry = sum(p[3] for p in matched_pairs) / n

            num = 0.0
            den = 0.0
            for cx, cy, rx, ry, _ in matched_pairs:
                acx, acy = cx - mcx, cy - mcy
                arx, ary = rx - mrx, ry - mry
                num += acx * ary - acy * arx
                den += acx * arx + acy * ary

            if math.hypot(num, den) > 1e-4:
                rot = math.atan2(num, den)
                deg = math.degrees(rot) % 360.0
                for snap in (0.0, 90.0, 180.0, 270.0, 360.0):
                    if abs(deg - snap) < 1.0:
                        rot = math.radians(snap % 360.0)
                        break
            else:
                rot = self._get_selected_rot_rad()

            c = math.cos(rot)
            s = math.sin(rot)
            dxs = sorted([rx - (cx * c - cy * s) for cx, cy, rx, ry, _ in matched_pairs])
            dys = sorted([ry - (cx * s + cy * c) for cx, cy, rx, ry, _ in matched_pairs])
            mid = len(dxs) // 2
            if len(dxs) % 2 == 1:
                dx = dxs[mid]
                dy = dys[mid]
            else:
                dx = 0.5 * (dxs[mid - 1] + dxs[mid])
                dy = 0.5 * (dys[mid - 1] + dys[mid])
        else:
            rot = self._get_selected_rot_rad()
            cx, cy, rx, ry, _ = matched_pairs[0]
            c = math.cos(rot)
            s = math.sin(rot)
            dx = rx - (cx * c - cy * s)
            dy = ry - (cx * s + cy * c)

        self.rot_rad = rot
        self.dx_ft = dx
        self.dy_ft = dy
        self.aligned = True

        errs_mm = []
        c = math.cos(self.rot_rad)
        s = math.sin(self.rot_rad)
        for cx, cy, rx, ry, _ in matched_pairs:
            px = self.dx_ft + (cx * c - cy * s)
            py = self.dy_ft + (cx * s + cy * c)
            errs_mm.append(math.hypot(px - rx, py - ry) * FT_TO_MM)
        errs_mm.sort()
        med_mm = errs_mm[len(errs_mm) // 2] if errs_mm else 0.0
        max_mm = errs_mm[-1] if errs_mm else 0.0

        rot_deg = math.degrees(self.rot_rad) % 360.0
        self.align_summary = (
            "จัดตำแหน่งสำเร็จ (Auto-Align จาก {0} แผ่น | มุม {1:.1f}° | คลาดเคลื่อนมัธยฐาน {2:.1f} มม., สูงสุด {3:.1f} มม.)"
            .format(len(matched_pairs), rot_deg, med_mm, max_mm)
        )
        self._set_align_banner(self.align_summary, level="ok" if med_mm <= 20.0 else "warn")
        return True

    def _on_auto_align(self, sender, args):
        self._raise_action("AUTO_ALIGN")

    def _on_pick_panel_click(self, sender, args):
        if not self.all_panels:
            forms.alert("กรุณาโหลดไฟล์ CAD ก่อนครับ", title="PyMole Trench Detail")
            return
        self._raise_action("PICK_PANEL")

    def _on_pick_point_click(self, sender, args):
        if not self.all_panels:
            forms.alert("กรุณาโหลดไฟล์ CAD ก่อนครับ", title="PyMole Trench Detail")
            return
        self._raise_action("PICK_POINT")

    def _on_grid_double_click(self, sender, args):
        r = self.dg_panels.SelectedItem
        if r is not None and getattr(r, "ExistingItem", None) is not None:
            self.pending_zoom_ids = [r.ExistingItem["elem_id"]]
            self._raise_action("ZOOM")

    def _on_zoom_sel(self, sender, args):
        sel_rows = list(self.dg_panels.SelectedItems)
        ids = []
        for r in sel_rows:
            if r.ExistingItem is not None:
                ids.append(r.ExistingItem["elem_id"])
        if not ids:
            forms.alert(
                "กรุณาคลิกเลือกแถวในตารางที่มีแผ่นเก่าอยู่ในวิว (เช่น แถวสถานะ MISMATCH หรือ OK) ก่อนกดซูมครับ",
                title="PyMole Trench Detail"
            )
            return
        self.pending_zoom_ids = ids
        self._raise_action("ZOOM")

    def do_zoom_in_revit(self):
        if not self.pending_zoom_ids:
            return
        try:
            id_list = List[ElementId]()
            for eid in self.pending_zoom_ids:
                id_list.Add(eid)
            self.uidoc.Selection.SetElementIds(id_list)
            self.uidoc.ShowElements(id_list)
        except Exception:
            pass
        self.pending_zoom_ids = []

    def _find_ref_cad_panel(self):
        mk = (self.cmb_ref_panel.Text or "").strip().upper()
        if mk:
            for p in self.all_panels:
                if (p.get("mark") or "").strip().upper() == mk:
                    return p
        return self.all_panels[0] if self.all_panels else None

    def do_pick_panel_in_revit(self):
        self.win.Hide()
        try:
            ref = self.uidoc.Selection.PickObject(
                ObjectType.Element,
                DetailItemSelectionFilter(),
                "คลิกเลือกแผ่น Trench Precast Detail Item ที่วางไว้แล้วในวิว 1 แผ่น"
            )
        except OperationCanceledException:
            self.win.Show()
            return
        except Exception as ex:
            self.win.Show()
            forms.alert("เลือกชิ้นงานไม่สำเร็จ: " + str(ex), title="PyMole Trench Detail")
            return
        finally:
            try:
                if not self.win.IsVisible:
                    self.win.Show()
            except Exception:
                pass

        el = self.doc.GetElement(ref.ElementId)
        if el is None:
            return
        bb = el.get_BoundingBox(self.view)
        if bb is None:
            forms.alert("ไม่สามารถอ่าน BoundingBox ของชิ้นงานที่เลือกได้", title="PyMole Trench Detail")
            return

        rx = 0.5 * (bb.Min.X + bb.Max.X)
        ry = 0.5 * (bb.Min.Y + bb.Max.Y)

        cad_by_mark = dict(
            ((p.get("mark") or "").strip().upper(), p)
            for p in self.all_panels if p.get("mark")
        )
        matched_panel = None
        mark_param_name = (self.cmb_mark_param.Text or "Mark").strip()
        v0 = get_param_str(el, mark_param_name).upper()
        if v0 in cad_by_mark:
            matched_panel = cad_by_mark[v0]
        else:
            for p in el.Parameters:
                try:
                    if p.StorageType == StorageType.String and p.HasValue:
                        u = (p.AsString() or "").strip().upper()
                        if u in cad_by_mark:
                            matched_panel = cad_by_mark[u]
                            break
                except Exception:
                    pass

        if matched_panel is None:
            matched_panel = self._find_ref_cad_panel()
            if matched_panel is None:
                forms.alert("ไม่พบแผ่น CAD อ้างอิง กรุณาเลือกรหัส Mark ในช่อง 'แผ่น CAD' ก่อนครับ", title="PyMole Trench Detail")
                return

        rot = self._get_selected_rot_rad()
        cx_ft = matched_panel["cx"] * MM_TO_FT
        cy_ft = matched_panel["cy"] * MM_TO_FT
        c = math.cos(rot)
        s = math.sin(rot)
        self.rot_rad = rot
        self.dx_ft = rx - (cx_ft * c - cy_ft * s)
        self.dy_ft = ry - (cx_ft * s + cy_ft * c)
        self.aligned = True

        mk_lbl = matched_panel.get("mark") or "Panel"
        self.cmb_ref_panel.Text = mk_lbl
        self.align_summary = (
            "จัดตำแหน่งสำเร็จ (จิ้มแผ่นอ้างอิง '{0}' | มุมหมุน {1:.0f}°)"
            .format(mk_lbl, math.degrees(rot) % 360.0)
        )
        self._set_align_banner(self.align_summary, level="ok")
        self._scan_existing_in_view()
        self._rebuild_preview()

    def do_pick_point_in_revit(self):
        ref_panel = self._find_ref_cad_panel()
        if ref_panel is None:
            forms.alert("กรุณาเลือกแผ่นในช่อง 'แผ่น CAD' ก่อนครับ", title="PyMole Trench Detail")
            return

        anchor_item = self.cmb_anchor_mode.SelectedItem
        anchor_mode = str(anchor_item.Content if hasattr(anchor_item, "Content") else anchor_item)
        mk_lbl = ref_panel.get("mark") or "CAD Panel"

        self.win.Hide()
        try:
            pt = self.uidoc.Selection.PickPoint(
                "คลิกจุดในวิว Revit ที่ตรงกับตำแหน่ง {0} ของแผ่น CAD '{1}' (L={2:.0f}mm)"
                .format(anchor_mode, mk_lbl, ref_panel["length_mm"])
            )
        except OperationCanceledException:
            self.win.Show()
            return
        except Exception as ex:
            self.win.Show()
            forms.alert("ไม่สามารถจิ้มจุดได้ (ตรวจสอบว่าวิวนี้เป็น Plan View):\n" + str(ex), title="PyMole Trench Detail")
            return
        finally:
            try:
                if not self.win.IsVisible:
                    self.win.Show()
            except Exception:
                pass

        if anchor_mode == "End 1":
            ax_mm, ay_mm = ref_panel["p1"]
        elif anchor_mode == "End 2":
            ax_mm, ay_mm = ref_panel["p2"]
        else:
            ax_mm, ay_mm = ref_panel["cx"], ref_panel["cy"]

        rot = self._get_selected_rot_rad()
        ax_ft = ax_mm * MM_TO_FT
        ay_ft = ay_mm * MM_TO_FT
        c = math.cos(rot)
        s = math.sin(rot)

        self.rot_rad = rot
        self.dx_ft = pt.X - (ax_ft * c - ay_ft * s)
        self.dy_ft = pt.Y - (ax_ft * s + ay_ft * c)
        self.aligned = True

        self.align_summary = (
            "จัดตำแหน่งสำเร็จ (จิ้มจุด {0} ของ '{1}' | มุมหมุน {2:.0f}°)"
            .format(anchor_mode, mk_lbl, math.degrees(rot) % 360.0)
        )
        self._set_align_banner(self.align_summary, level="ok")
        self._scan_existing_in_view()
        self._rebuild_preview()

    # ------------------------------------------------------------------
    # Preview, Duplicate & Mismatch QA/QC Checking
    # ------------------------------------------------------------------
    def _get_round_step(self):
        try:
            txt = (self.cmb_round_step.Text or "1").strip()
            v = float(txt)
            return v if v > 0 else 1.0
        except Exception:
            return 1.0

    def _get_family_for_panel(self, panel):
        w_mm = panel.get("width_mm", 100)
        is_diag = bool(panel.get("is_diagonal", False))
        if is_diag:
            if w_mm >= 175:
                return str(self.cmb_fam_200_diag.SelectedItem or self.cmb_fam_200.SelectedItem or "")
            return str(self.cmb_fam_100_diag.SelectedItem or self.cmb_fam_100.SelectedItem or "")
        if w_mm >= 175:
            return str(self.cmb_fam_200.SelectedItem or "")
        if w_mm >= 125:
            return str(self.cmb_fam_150.SelectedItem or "")
        return str(self.cmb_fam_100.SelectedItem or "")

    def _existing_type_lengths_for_family(self, fam_name):
        names = set()
        lengths = []
        for sym in self.family_symbols_by_fam.get(fam_name, []):
            names.add(get_elem_name(sym).strip())
            l_name = find_length_param_name(sym)
            l_mm = get_param_double_mm(sym, l_name, 0.0)
            if l_mm > 0:
                lengths.append(l_mm)
        return names, lengths

    def _has_type_for_length(self, fam_name, rounded_len, cache):
        if fam_name not in cache:
            cache[fam_name] = self._existing_type_lengths_for_family(fam_name)
        names, lengths = cache[fam_name]
        if str(int(rounded_len)) in names:
            return True
        for lm in lengths:
            if abs(lm - rounded_len) <= 0.49:
                return True
        return False

    def _on_filter_changed(self, sender, args):
        self._rebuild_preview()

    def _on_refresh_click(self, sender, args):
        self._raise_action("REFRESH")

    def _on_sel_new(self, sender, args):
        for r in self.rows:
            r.IsSelected = (r.ActionMode == "NEW")
        try:
            self.dg_panels.Items.Refresh()
        except Exception:
            pass
        self._update_kpis()

    def _on_sel_mismatch(self, sender, args):
        cnt = 0
        for r in self.rows:
            is_mm = (r.ActionMode == "MISMATCH")
            r.IsSelected = is_mm
            if is_mm:
                cnt += 1
        try:
            self.dg_panels.Items.Refresh()
        except Exception:
            pass
        self._update_kpis()
        if cnt == 0:
            self.lbl_footer_msg.Text = "ไม่พบแผ่นเก่าที่ผิดจาก CAD ในตัวกรองนี้ครับ (ทุกตัวที่วางแล้วตรงหมด)"
        else:
            self.lbl_footer_msg.Text = "เลือกแผ่นเก่าที่ผิดจาก CAD {0} ชิ้น — กด 'สร้าง / แก้ไขที่เลือก' เพื่ออัปเดตได้เลยครับ".format(cnt)

    def _on_sel_none(self, sender, args):
        for r in self.rows:
            r.IsSelected = False
        try:
            self.dg_panels.Items.Refresh()
        except Exception:
            pass
        self._update_kpis()

    def _on_grid_edit(self, sender, args):
        self.win.Dispatcher.BeginInvoke(System.Action(self._update_kpis))

    def _get_item_mark(self, item, mark_param_name):
        v0 = item["str_params"].get(mark_param_name, "").strip()
        if v0:
            return v0
        for _, sv in item["str_params"].items():
            u = sv.strip().upper()
            if "TRENCH" in u or "FCNT" in u:
                return sv.strip()
        return ""

    def _rebuild_preview(self):
        self.rows.Clear()
        if not self.all_panels:
            self._update_kpis()
            return

        zone_idx = self.cmb_zone.SelectedIndex
        selected_color = "__ALL__"
        if self.cad_data and zone_idx > 0 and (zone_idx - 1) < len(self.cad_data["zones"]):
            selected_color = self.cad_data["zones"][zone_idx - 1][0]

        step_mm = self._get_round_step()
        skip_existing = bool(self.chk_skip_existing.IsChecked)
        set_mark = bool(self.chk_set_mark.IsChecked)
        mark_param_name = (self.cmb_mark_param.Text or "Mark").strip()

        # Index existing items by Mark
        existing_by_mark = {}
        for item in self.existing_items:
            mk = self._get_item_mark(item, mark_param_name).upper()
            if mk:
                existing_by_mark.setdefault(mk, []).append(item)

        type_cache = {}
        mismatch_total = 0

        for p in self.all_panels:
            if selected_color != "__ALL__" and p["color"] != selected_color:
                continue

            rounded_len = parser.round_length_mm(p["length_mm"], step_mm)
            if rounded_len < 100:
                rounded_len = int(round(p["length_mm"]))
            fam_name = self._get_family_for_panel(p)
            has_type = self._has_type_for_length(fam_name, rounded_len, type_cache) if fam_name else False

            rx = ry = rang = None
            if self.aligned:
                rx, ry = self._cad_to_revit(p["cx"], p["cy"])
                rang = p["angle_rad"] + self.rot_rad

            # Find matching existing Detail Item in view (by Mark first, else by proximity <= 300mm)
            matched_ex = None
            mk_u = (p.get("mark") or "").strip().upper()
            if mk_u and mk_u in existing_by_mark:
                cands = existing_by_mark[mk_u]
                if self.aligned and rx is not None and len(cands) > 1:
                    cands.sort(key=lambda it: math.hypot(rx - it["cx"], ry - it["cy"]))
                matched_ex = cands[0]
            elif self.aligned and rx is not None:
                best_d = 300.0
                for item in self.existing_items:
                    d_mm = math.hypot(rx - item["cx"], ry - item["cy"]) * FT_TO_MM
                    if d_mm <= best_d:
                        best_d = d_mm
                        matched_ex = item

            if matched_ex is not None:
                # QA/QC Mismatch Audit against CAD!
                reasons = []
                flags = set()

                if fam_name and matched_ex["fam_name"] != fam_name:
                    reasons.append("Family เดิม '{0}'".format(matched_ex["fam_name"]))
                    flags.add("family")

                len_diff = abs(rounded_len - matched_ex["length_mm"])
                if len_diff > 2.5:
                    reasons.append("ยาวเดิม {0:.0f}≠{1}".format(matched_ex["length_mm"], rounded_len))
                    flags.add("length")

                if self.aligned and rx is not None:
                    pos_err = math.hypot(rx - matched_ex["cx"], ry - matched_ex["cy"]) * FT_TO_MM
                    if pos_err > 25.0:
                        reasons.append("ตำแหน่งเยื้อง {0:.0f} มม.".format(pos_err))
                        flags.add("position")

                ex_mk = self._get_item_mark(matched_ex, mark_param_name)
                if set_mark and mk_u and ex_mk.upper() != mk_u:
                    reasons.append("Mark เดิม '{0}'".format(ex_mk or "-"))
                    flags.add("mark")

                if reasons:
                    mismatch_total += 1
                    action_mode = "MISMATCH"
                    status_text = "⚠ ผิดจาก CAD: " + " | ".join(reasons)
                    # Unchecked by default so user reviews & chooses to fix (or clicks 'เลือกเฉพาะตัวที่ผิด')
                    is_sel = False
                else:
                    action_mode = "OK"
                    status_text = "OK (ตรง CAD - ข้าม)"
                    is_sel = not skip_existing
            else:
                flags = set()
                if not fam_name:
                    action_mode = "ERR"
                    status_text = "ERR (ไม่พบ Family)"
                    is_sel = False
                else:
                    action_mode = "NEW"
                    status_text = "NEW" if has_type else "NEW (+สร้าง Type {0})".format(rounded_len)
                    is_sel = True

            row = PanelRow(
                panel_dict=p,
                rounded_len=rounded_len,
                target_family=fam_name,
                status_text=status_text,
                is_selected=is_sel,
                action_mode=action_mode,
                existing_item=matched_ex,
                mismatch_flags=flags,
                revit_cx=rx,
                revit_cy=ry,
                revit_ang=rang,
                need_new_type=(not has_type),
            )
            self.rows.Add(row)

        self._update_kpis()
        if mismatch_total > 0:
            self.lbl_footer_msg.Text = (
                "⚠ ตรวจพบแผ่นเก่าในวิวไม่ตรงกับ CAD จำนวน {0} ชิ้น! คลิก 'ซูมดูตัวที่เลือก' หรือกด 'เลือกเฉพาะตัวที่ผิด' เพื่อแก้ไข"
                .format(mismatch_total)
            )

    def _update_kpis(self):
        total = self.rows.Count
        sel_cnt = 0
        ok_cnt = 0
        mismatch_cnt = 0
        new_types = set()
        for r in self.rows:
            if r.ActionMode == "OK":
                ok_cnt += 1
            elif r.ActionMode == "MISMATCH":
                mismatch_cnt += 1
            if r.IsSelected:
                sel_cnt += 1
                if r.NeedNewType and r.TargetFamily:
                    new_types.add((r.TargetFamily, r.RoundedLength))

        self.lbl_kpi_total.Text = str(total)
        self.lbl_kpi_new.Text = str(sel_cnt)
        self.lbl_kpi_skip.Text = str(ok_cnt)
        self.lbl_kpi_mismatch.Text = str(mismatch_cnt)
        self.lbl_kpi_types.Text = str(len(new_types))

    # ------------------------------------------------------------------
    # Family Origin, Axis, Trapezoid Flip & Dimension Reference Calibration
    # ------------------------------------------------------------------
    def _extract_geom_lines_2d(self, elem, compute_refs=False):
        """Extract all 2D segments [(x1, y1, x2, y2, L_ft, ref), ...] including FilledRegion Solids."""
        out = []
        opt = Options()
        opt.View = self.view
        opt.ComputeReferences = bool(compute_refs)
        geom = elem.get_Geometry(opt)
        if geom is None:
            return out

        def _add_curve(c, ref_override=None):
            if c is None:
                return
            try:
                p0 = c.GetEndPoint(0)
                p1 = c.GetEndPoint(1)
                L = math.hypot(p1.X - p0.X, p1.Y - p0.Y)
                if L > 1e-4:
                    ref = ref_override if ref_override is not None else getattr(c, "Reference", None)
                    out.append((p0.X, p0.Y, p1.X, p1.Y, L, ref))
            except Exception:
                pass

        def _walk(g_iter):
            for obj in g_iter:
                if isinstance(obj, GeometryInstance):
                    try:
                        _walk(obj.GetInstanceGeometry())
                    except Exception:
                        pass
                elif isinstance(obj, Solid):
                    try:
                        for edge in obj.Edges:
                            _add_curve(edge.AsCurve(), edge.Reference if compute_refs else None)
                    except Exception:
                        pass
                elif isinstance(obj, Line):
                    _add_curve(obj)
                elif isinstance(obj, PolyLine):
                    pts = obj.GetCoordinates()
                    for idx in range(pts.Count - 1):
                        p0 = pts[idx]
                        p1 = pts[idx + 1]
                        L = math.hypot(p1.X - p0.X, p1.Y - p0.Y)
                        if L > 1e-4:
                            out.append((p0.X, p0.Y, p1.X, p1.Y, L, None))
                elif isinstance(obj, Curve):
                    _add_curve(obj)

        _walk(geom)
        return out

    def _probe_dim_refs_on_tmp(self, tmp, base_ang):
        """
        Test which FamilyInstanceReferenceTypes produce valid longitudinal Revit Dimensions
        parallel to base_ang (called inside rollback calibration transaction).
        Returns dict: {"start": refType, "center": refType or None, "end": refType} or None.
        """
        u0x = math.cos(base_ang)
        u0y = math.sin(base_ang)
        n0x = -u0y
        n0y = u0x
        p_a = XYZ(n0x * 2.0, n0y * 2.0, 0.0)
        p_b = XYZ(n0x * 2.0 + u0x * 10.0, n0y * 2.0 + u0y * 10.0, 0.0)
        test_line = Line.CreateBound(p_a, p_b)

        def _try_dim(ref1, ref2):
            if ref1 is None or ref2 is None:
                return False
            try:
                ra = ReferenceArray()
                ra.Append(ref1)
                ra.Append(ref2)
                d = self.doc.Create.NewDimension(self.view, test_line, ra)
                return (d is not None)
            except Exception:
                return False

        def _first_ref(rt):
            try:
                refs = tmp.GetReferences(rt)
                if refs and refs.Count > 0:
                    return refs[0]
            except Exception:
                pass
            return None

        groups = [
            (FamilyInstanceReferenceType.Left, FamilyInstanceReferenceType.CenterLeftRight, FamilyInstanceReferenceType.Right),
            (FamilyInstanceReferenceType.Front, FamilyInstanceReferenceType.CenterFrontBack, FamilyInstanceReferenceType.Back),
        ]
        for rt_s, rt_c, rt_e in groups:
            rs = _first_ref(rt_s)
            rc = _first_ref(rt_c)
            re_ = _first_ref(rt_e)
            has_se = _try_dim(rs, re_)
            has_sc = _try_dim(rs, rc)
            has_ce = _try_dim(rc, re_)
            if has_se or has_sc or has_ce:
                return {
                    "mode": "named",
                    "start": rt_s if (has_se or has_sc) else None,
                    "center": rt_c if (has_sc or has_ce) else None,
                    "end": rt_e if (has_se or has_ce) else None,
                }
        return {"mode": "geom"}

    def _calibrate_family(self, fam_name):
        if fam_name in self.family_calibrations:
            return self.family_calibrations[fam_name]

        syms = self.family_symbols_by_fam.get(fam_name, [])
        if not syms:
            raise RuntimeError("Family not found: " + fam_name)

        base_sym = syms[0]
        len_param = find_length_param_name(base_sym)
        wid_param = find_width_param_name(base_sym)
        L0_ft = get_param_double_mm(base_sym, len_param, 6000.0) * MM_TO_FT
        W0_ft = get_param_double_mm(base_sym, wid_param, 100.0) * MM_TO_FT if wid_param else (100.0 * MM_TO_FT)

        cal = {
            "is_line_based": False,
            "base_angle": 0.0,
            "k_along": 0.0,
            "c_along_ft": 0.0,
            "k_perp": 0.0,
            "c_perp_ft": 0.0,
            "local_long_n": None,
            "dim_refs": {"mode": "geom"},
            "len_param": len_param,
            "wid_param": wid_param,
        }

        def _snap_ratio(val):
            for s in (-0.5, 0.0, 0.5):
                if abs(val - s) <= 0.06:
                    return s
            return val

        t = Transaction(self.doc, "PyMole Calibrate Family (Temp)")
        t.Start()
        try:
            if not base_sym.IsActive:
                base_sym.Activate()
                self.doc.Regenerate()

            try:
                tmp = self.doc.Create.NewFamilyInstance(XYZ(0.0, 0.0, 0.0), base_sym, self.view)
                self.doc.Regenerate()
                if isinstance(tmp.Location, LocationCurve):
                    cal["is_line_based"] = True
                else:
                    glines = self._extract_geom_lines_2d(tmp, compute_refs=False)
                    bb = tmp.get_BoundingBox(self.view)

                    bb_max_span = 0.0
                    if bb is not None:
                        bb_max_span = max(bb.Max.X - bb.Min.X, bb.Max.Y - bb.Min.Y)

                    base_ang = None
                    if glines:
                        glines.sort(key=lambda seg: -seg[4])
                        x1, y1, x2, y2, L_max, _ = glines[0]
                        if bb_max_span <= 1e-4 or L_max >= 0.5 * bb_max_span:
                            ang = math.atan2(y2 - y1, x2 - x1)
                            if ang < 0.0:
                                ang += math.pi
                            if ang >= math.pi - 1e-4:
                                ang = 0.0
                            base_ang = ang

                    if base_ang is None and bb is not None:
                        dx = bb.Max.X - bb.Min.X
                        dy = bb.Max.Y - bb.Min.Y
                        base_ang = 0.0 if dx >= dy else (math.pi / 2.0)

                    if base_ang is None:
                        base_ang = 0.0

                    u0x = math.cos(base_ang)
                    u0y = math.sin(base_ang)
                    n0x = -u0y
                    n0y = u0x

                    geom_cx = geom_cy = None
                    L_geom = L0_ft if L0_ft > 1e-4 else 1.0
                    W_geom = W0_ft if W0_ft > 1e-4 else (100.0 * MM_TO_FT)
                    n_min = n_max = None

                    is_axis_aligned = (abs(base_ang) < 0.03) or (abs(base_ang - math.pi / 2.0) < 0.03)
                    if is_axis_aligned and bb is not None:
                        dx = bb.Max.X - bb.Min.X
                        dy = bb.Max.Y - bb.Min.Y
                        geom_cx = 0.5 * (bb.Min.X + bb.Max.X)
                        geom_cy = 0.5 * (bb.Min.Y + bb.Max.Y)
                        if abs(base_ang) < 0.03:
                            L_geom = dx if dx > 1e-4 else L_geom
                            W_geom = dy if dy > 1e-4 else W_geom
                            n_min, n_max = bb.Min.Y, bb.Max.Y
                        else:
                            L_geom = dy if dy > 1e-4 else L_geom
                            W_geom = dx if dx > 1e-4 else W_geom
                            n_min, n_max = -bb.Max.X, -bb.Min.X
                    elif glines:
                        ts = []
                        ns = []
                        for gx1, gy1, gx2, gy2, _, _ in glines:
                            ts.append(gx1 * u0x + gy1 * u0y)
                            ts.append(gx2 * u0x + gy2 * u0y)
                            ns.append(gx1 * n0x + gy1 * n0y)
                            ns.append(gx2 * n0x + gy2 * n0y)
                        t_min, t_max = min(ts), max(ts)
                        n_min, n_max = min(ns), max(ns)
                        L_geom = (t_max - t_min) if (t_max - t_min) > 1e-4 else L_geom
                        W_geom = (n_max - n_min) if (n_max - n_min) > 1e-4 else W_geom
                        t_mid = 0.5 * (t_min + t_max)
                        n_mid = 0.5 * (n_min + n_max)
                        geom_cx = t_mid * u0x + n_mid * n0x
                        geom_cy = t_mid * u0y + n_mid * n0y

                    if glines and n_min is not None and n_max is not None:
                        tol_ft = 10.0 * MM_TO_FT
                        max_L_nmax = 0.0
                        max_L_nmin = 0.0
                        for gx1, gy1, gx2, gy2, gL, _ in glines:
                            gang = math.atan2(gy2 - gy1, gx2 - gx1)
                            if gang < 0.0:
                                gang += math.pi
                            if gang >= math.pi - 1e-4:
                                gang = 0.0
                            if abs(gang - base_ang) > 0.035:
                                continue
                            gn = 0.5 * ((gx1 + gx2) * n0x + (gy1 + gy2) * n0y)
                            if abs(gn - n_max) <= tol_ft and gL > max_L_nmax:
                                max_L_nmax = gL
                            if abs(gn - n_min) <= tol_ft and gL > max_L_nmin:
                                max_L_nmin = gL
                        if max_L_nmax > 0.0 and max_L_nmin > 0.0 and abs(max_L_nmax - max_L_nmin) * FT_TO_MM > 15.0:
                            sgn = 1.0 if max_L_nmax > max_L_nmin else -1.0
                            cal["local_long_n"] = (sgn * n0x, sgn * n0y)

                    cal["base_angle"] = base_ang
                    if geom_cx is not None:
                        raw_along = geom_cx * u0x + geom_cy * u0y
                        raw_perp = geom_cx * n0x + geom_cy * n0y
                        k_a = _snap_ratio(raw_along / L_geom)
                        k_p = _snap_ratio(raw_perp / W_geom)
                        cal["k_along"] = k_a
                        cal["k_perp"] = k_p
                        # Preserve any constant overhang offset (e.g. 45-deg mitered bevel tip 29.3mm on Conner!)
                        ref_l0 = L0_ft if L0_ft > 1e-4 else L_geom
                        ref_w0 = W0_ft if W0_ft > 1e-4 else W_geom
                        cal["c_along_ft"] = raw_along - (k_a * ref_l0)
                        cal["c_perp_ft"] = raw_perp - (k_p * ref_w0)

                    # Probe valid longitudinal Dimension Reference planes
                    cal["dim_refs"] = self._probe_dim_refs_on_tmp(tmp, base_ang)
            except Exception:
                cal["is_line_based"] = True
        finally:
            t.RollBack()

        self.family_calibrations[fam_name] = cal
        return cal

    def _get_or_create_symbol(self, fam_name, rounded_len_mm, width_mm, cal, sym_cache):
        key = (fam_name, int(rounded_len_mm))
        if key in sym_cache:
            return sym_cache[key], False

        syms = self.family_symbols_by_fam.get(fam_name, [])
        if not syms:
            return None, False

        len_param = cal["len_param"]
        wid_param = cal["wid_param"]
        target_name = str(int(rounded_len_mm))

        for s in syms:
            if get_elem_name(s).strip() == target_name:
                if not s.IsActive:
                    s.Activate()
                sym_cache[key] = s
                return s, False

        for s in syms:
            lm = get_param_double_mm(s, len_param, -1.0)
            if lm > 0 and abs(lm - rounded_len_mm) <= 0.49:
                if not s.IsActive:
                    s.Activate()
                sym_cache[key] = s
                return s, False

        base_sym = syms[0]
        if wid_param:
            for s in syms:
                wm = get_param_double_mm(s, wid_param, -1.0)
                if abs(wm - width_mm) <= 5.0:
                    base_sym = s
                    break

        new_name = target_name
        existing_names = set(get_elem_name(s).strip() for s in syms)
        suffix = 1
        while new_name in existing_names:
            new_name = "{0}_{1}".format(target_name, suffix)
            suffix += 1

        new_sym = base_sym.Duplicate(new_name)
        set_param_double_ft(new_sym, len_param, float(rounded_len_mm) * MM_TO_FT)
        if wid_param:
            cur_w = get_param_double_mm(new_sym, wid_param, -1.0)
            if cur_w > 0 and abs(cur_w - width_mm) > 5.0:
                set_param_double_ft(new_sym, wid_param, float(width_mm) * MM_TO_FT)
        if not new_sym.IsActive:
            new_sym.Activate()

        self.family_symbols_by_fam[fam_name].append(new_sym)
        sym_cache[key] = new_sym
        return new_sym, True

    # ------------------------------------------------------------------
    # Auto-Dimension Helper (Continuous Chains Along Wall Runs)
    # ------------------------------------------------------------------
    def _get_panel_dim_refs(self, inst, cal, ux, uy):
        """
        Return dict {'start': Ref, 'center': Ref, 'end': Ref} sorted along (ux, uy).
        Uses calibrated FamilyInstanceReferenceTypes first, falling back to perpendicular Solid.Edges.
        """
        dr = cal.get("dim_refs", {"mode": "geom"})
        center_ref = None
        end_refs = []

        if dr.get("mode") == "named":
            if dr.get("center") is not None:
                try:
                    c_refs = inst.GetReferences(dr["center"])
                    if c_refs and c_refs.Count > 0:
                        center_ref = c_refs[0]
                except Exception:
                    pass
            for key in ("start", "end"):
                rt = dr.get(key)
                if rt is not None:
                    try:
                        rs = inst.GetReferences(rt)
                        if rs and rs.Count > 0:
                            end_refs.append(rs[0])
                    except Exception:
                        pass

        # Always prefer geometry end edges sorted strictly along (ux, uy) so start=t_min and end=t_max
        # even if a panel instance was rotated 180 deg; fall back to named Left/Right refs if needed.
        geom_ends = []
        glines = self._extract_geom_lines_2d(inst, compute_refs=True)
        for gx1, gy1, gx2, gy2, gL, gref in glines:
            if gref is None:
                continue
            dx = gx2 - gx1
            dy = gy2 - gy1
            dot = abs((dx * ux + dy * uy) / gL)
            if dot < 0.12:  # perpendicular to panel length
                tm = 0.5 * ((gx1 + gx2) * ux + (gy1 + gy2) * uy)
                geom_ends.append((tm, gref))
        if len(geom_ends) >= 2:
            geom_ends.sort(key=lambda item: item[0])
            return {"start": geom_ends[0][1], "center": center_ref, "end": geom_ends[-1][1]}

        if len(end_refs) >= 2:
            return {"start": end_refs[0], "center": center_ref, "end": end_refs[1]}
        if center_ref is not None:
            return {"start": None, "center": center_ref, "end": None}
        return None

    def _create_dimension_chains(self, placed_records, dim_type, center_to_center, offset_mm):
        """
        Group placed panels into collinear runs and create continuous Dimension chains
        (Center-to-Center like project standard, or End-to-End).
        """
        if not placed_records:
            return 0

        # Canonicalize each record's axis angle into [0, pi)
        items = []
        for rec in placed_records:
            ang = rec["ang"] % math.pi
            if ang >= math.pi - 1e-4:
                ang = 0.0
            ux = math.cos(ang)
            uy = math.sin(ang)
            nx = -uy
            ny = ux
            n_val = rec["tx"] * nx + rec["ty"] * ny
            t_val = rec["tx"] * ux + rec["ty"] * uy
            # Keep tag side aligned with canonical n
            side_sign = rec["tag_side"]
            if math.cos(rec["ang"]) * ux + math.sin(rec["ang"]) * uy < 0.0:
                side_sign = -side_sign
            items.append({
                "rec": rec,
                "ang": ang,
                "ux": ux, "uy": uy,
                "nx": nx, "ny": ny,
                "n": n_val,
                "t": t_val,
                "t1": t_val - 0.5 * rec["L_ft"],
                "t2": t_val + 0.5 * rec["L_ft"],
                "side": side_sign,
            })

        # Cluster collinear runs (same ang within 1.5 deg, same n within 25mm)
        runs = []
        tol_n = 25.0 * MM_TO_FT
        for it in items:
            placed_in_run = False
            for run in runs:
                ref = run[0]
                if min_angle_diff_deg(it["ang"], ref["ang"]) < 1.5 and abs(it["n"] - ref["n"]) <= tol_n:
                    run.append(it)
                    placed_in_run = True
                    break
            if not placed_in_run:
                runs.append([it])

        # Split each collinear run into continuous sub-chains (gap <= 450mm)
        chains = []
        max_gap_ft = 450.0 * MM_TO_FT
        for run in runs:
            run.sort(key=lambda x: x["t"])
            cur = [run[0]]
            for it in run[1:]:
                if (it["t1"] - cur[-1]["t2"]) <= max_gap_ft:
                    cur.append(it)
                else:
                    chains.append(cur)
                    cur = [it]
            chains.append(cur)

        dims_created = 0
        offset_ft = max(200.0, float(offset_mm)) * MM_TO_FT

        for chain in chains:
            if not chain:
                continue
            ux = chain[0]["ux"]
            uy = chain[0]["uy"]
            nx = chain[0]["nx"]
            ny = chain[0]["ny"]
            avg_n = sum(x["n"] for x in chain) / float(len(chain))
            side_sum = sum(x["side"] for x in chain)
            side = 1.0 if side_sum >= 0.0 else -1.0

            dim_n = avg_n + side * offset_ft
            t_start = chain[0]["t1"]
            t_end = chain[-1]["t2"]
            if abs(t_end - t_start) < 0.1:
                continue

            p_a = XYZ(t_start * ux + dim_n * nx, t_start * uy + dim_n * ny, 0.0)
            p_b = XYZ(t_end * ux + dim_n * nx, t_end * uy + dim_n * ny, 0.0)
            dim_line = Line.CreateBound(p_a, p_b)

            ra = ReferenceArray()
            ref_count = 0

            if center_to_center:
                # Start end of first panel + Center of EVERY panel + End of last panel
                # (Automatically falls back to Start/End if a panel has no Center ref plane!)
                for idx, item in enumerate(chain):
                    rdict = self._get_panel_dim_refs(item["rec"]["inst"], item["rec"]["cal"], ux, uy)
                    if not rdict:
                        continue
                    c_ref = rdict.get("center")
                    s_ref = rdict.get("start")
                    e_ref = rdict.get("end")
                    if c_ref is not None:
                        if idx == 0 and s_ref is not None:
                            ra.Append(s_ref)
                            ref_count += 1
                        ra.Append(c_ref)
                        ref_count += 1
                        if idx == len(chain) - 1 and e_ref is not None:
                            ra.Append(e_ref)
                            ref_count += 1
                    else:
                        if s_ref is not None:
                            ra.Append(s_ref)
                            ref_count += 1
                        if e_ref is not None:
                            ra.Append(e_ref)
                            ref_count += 1
            else:
                # End-to-End for every panel
                for item in chain:
                    rdict = self._get_panel_dim_refs(item["rec"]["inst"], item["rec"]["cal"], ux, uy)
                    if not rdict:
                        continue
                    if rdict.get("start") is not None:
                        ra.Append(rdict["start"])
                        ref_count += 1
                    if rdict.get("end") is not None:
                        ra.Append(rdict["end"])
                        ref_count += 1

            if ref_count < 2:
                continue

            try:
                if dim_type is not None:
                    self.doc.Create.NewDimension(self.view, dim_line, ra, dim_type)
                else:
                    self.doc.Create.NewDimension(self.view, dim_line, ra)
                dims_created += 1
            except Exception:
                # Fallback: try pairwise consecutive refs if full chain had a bad ref
                if center_to_center and len(chain) >= 2:
                    ra2 = ReferenceArray()
                    cnt2 = 0
                    for item in chain:
                        rdict = self._get_panel_dim_refs(item["rec"]["inst"], item["rec"]["cal"], ux, uy)
                        if rdict and rdict.get("center") is not None:
                            ra2.Append(rdict["center"])
                            cnt2 += 1
                    if cnt2 >= 2:
                        try:
                            if dim_type is not None:
                                self.doc.Create.NewDimension(self.view, dim_line, ra2, dim_type)
                            else:
                                self.doc.Create.NewDimension(self.view, dim_line, ra2)
                            dims_created += 1
                        except Exception:
                            pass

        return dims_created

    # ------------------------------------------------------------------
    # Main Place / Fix / Tag / Dimension Execution
    # ------------------------------------------------------------------
    def _on_place_click(self, sender, args):
        if not self.aligned:
            forms.alert(
                "กรุณาจัดตำแหน่ง (Align) ก่อนสร้างหรือแก้ไขชิ้นงานครับ",
                title="PyMole Trench Detail"
            )
            return

        selected_rows = [r for r in self.rows if r.IsSelected and r.TargetFamily and r.RevitCx is not None]
        if not selected_rows:
            forms.alert("ไม่มีรายการที่ถูกติ๊กเลือกครับ", title="PyMole Trench Detail")
            return

        self.lbl_footer_msg.Text = "กำลังสร้าง / แก้ไข Detail Item ({0} รายการ)...".format(len(selected_rows))
        self._raise_action("PLACE")

    def _execute_place_panels(self):
        selected_rows = [r for r in self.rows if r.IsSelected and r.TargetFamily and r.RevitCx is not None]
        if not selected_rows:
            return

        set_mark = bool(self.chk_set_mark.IsChecked)
        mark_param_name = (self.cmb_mark_param.Text or "Mark").strip()
        place_tag = bool(self.chk_place_tag.IsChecked)
        tag_lbl = str(self.cmb_tag_type.SelectedItem or "")
        tag_sym = self.tag_symbols.get(tag_lbl) if place_tag else None

        place_dim = bool(self.chk_place_dim.IsChecked)
        dim_lbl = str(self.cmb_dim_type.SelectedItem or "")
        dim_type = self.dim_types.get(dim_lbl) if place_dim else None
        dim_c2c = (self.cmb_dim_mode.SelectedIndex == 0)
        try:
            dim_offset_mm = float((self.txt_dim_offset.Text or "550").strip())
        except Exception:
            dim_offset_mm = 550.0

        # Pre-calibrate all required families
        needed_fams = sorted(set(r.TargetFamily for r in selected_rows))
        try:
            for fn in needed_fams:
                self._calibrate_family(fn)
        except Exception as ex:
            forms.alert("ไม่สามารถ Calibrate Family ได้:\n" + str(ex), title="PyMole Trench Detail")
            return

        created_count = 0
        fixed_count = 0
        types_created = 0
        tags_created = 0
        dims_created = 0
        errors = []
        sym_cache = {}
        placed_records = []

        t = Transaction(self.doc, "PyMole Trench Auto-Detail ({0} items)".format(len(selected_rows)))
        t.Start()
        try:
            if tag_sym is not None and not tag_sym.IsActive:
                tag_sym.Activate()

            # Pre-create all needed types
            row_symbols = []
            for r in selected_rows:
                # Special fast-path: MISMATCH where ONLY Mark is wrong -> update Mark in-place!
                if r.ActionMode == "MISMATCH" and r.MismatchFlags == set(["mark"]) and r.ExistingItem is not None:
                    row_symbols.append((r, None, None, True))
                    continue

                cal = self.family_calibrations[r.TargetFamily]
                try:
                    sym, is_new = self._get_or_create_symbol(
                        r.TargetFamily, r.RoundedLength, r.WidthMm, cal, sym_cache
                    )
                    if is_new:
                        types_created += 1
                    row_symbols.append((r, sym, cal, False))
                except Exception as ex:
                    errors.append("{0}: สร้าง Type {1} ไม่สำเร็จ ({2})".format(r.Mark, r.RoundedLength, str(ex)))

            if types_created > 0:
                self.doc.Regenerate()

            for r, sym, cal, mark_only_fix in row_symbols:
                if mark_only_fix:
                    try:
                        ex_el = r.ExistingItem["elem"]
                        if set_mark and r.RawMark:
                            ok_m = set_param_str(ex_el, mark_param_name, r.RawMark)
                            if not ok_m and mark_param_name != "Mark":
                                set_param_str(ex_el, "Mark", r.RawMark)
                            fixed_count += 1
                    except Exception as ex:
                        errors.append("{0}: อัปเดต Mark ไม่สำเร็จ ({1})".format(r.Mark, str(ex)))
                    continue

                if sym is None:
                    continue

                try:
                    is_fix = (r.ActionMode == "MISMATCH" and r.ExistingItem is not None)
                    if is_fix:
                        ex_el = r.ExistingItem["elem"]
                        try:
                            if ex_el.Pinned:
                                ex_el.Pinned = False
                        except Exception:
                            pass
                        # Delete old tags attached to this mismatched element first
                        for old_tid in r.ExistingItem.get("tag_ids", []):
                            try:
                                self.doc.Delete(old_tid)
                            except Exception:
                                pass
                        self.doc.Delete(ex_el.Id)

                    L_ft = get_param_double_mm(sym, cal["len_param"], float(r.RoundedLength)) * MM_TO_FT
                    if L_ft <= 1e-4:
                        L_ft = float(r.RoundedLength) * MM_TO_FT
                    W_ft = (
                        get_param_double_mm(sym, cal["wid_param"], float(r.WidthMm)) * MM_TO_FT
                        if cal["wid_param"] else (float(r.WidthMm) * MM_TO_FT)
                    )
                    if W_ft <= 1e-4:
                        W_ft = float(r.WidthMm) * MM_TO_FT

                    tx = r.RevitCx
                    ty = r.RevitCy
                    ang = r.RevitAng

                    if cal["is_line_based"]:
                        hx = 0.5 * L_ft * math.cos(ang)
                        hy = 0.5 * L_ft * math.sin(ang)
                        line = Line.CreateBound(XYZ(tx - hx, ty - hy, 0.0), XYZ(tx + hx, ty + hy, 0.0))
                        inst = self.doc.Create.NewFamilyInstance(line, sym, self.view)
                    else:
                        base_ang = cal["base_angle"]
                        rot = ang - base_ang

                        p_lnx = r.panel.get("long_nx")
                        p_lny = r.panel.get("long_ny")
                        fam_ln = cal.get("local_long_n")
                        if p_lnx is not None and p_lny is not None and fam_ln is not None:
                            ca = math.cos(self.rot_rad)
                            sa = math.sin(self.rot_rad)
                            tnx = p_lnx * ca - p_lny * sa
                            tny = p_lnx * sa + p_lny * ca

                            cr = math.cos(rot)
                            sr = math.sin(rot)
                            rnx = fam_ln[0] * cr - fam_ln[1] * sr
                            rny = fam_ln[0] * sr + fam_ln[1] * cr
                            if (rnx * tnx + rny * tny) < 0.0:
                                rot += math.pi

                        u0x = math.cos(base_ang)
                        u0y = math.sin(base_ang)
                        n0x = -u0y
                        n0y = u0x
                        along_ft = cal["k_along"] * L_ft + cal.get("c_along_ft", 0.0)
                        perp_ft = cal["k_perp"] * W_ft + cal.get("c_perp_ft", 0.0)
                        ox = along_ft * u0x + perp_ft * n0x
                        oy = along_ft * u0y + perp_ft * n0y

                        c = math.cos(rot)
                        s = math.sin(rot)
                        ins_pt = XYZ(tx - (ox * c - oy * s), ty - (ox * s + oy * c), 0.0)
                        inst = self.doc.Create.NewFamilyInstance(ins_pt, sym, self.view)
                        if abs(rot) > 1e-6:
                            axis = Line.CreateBound(ins_pt, XYZ(ins_pt.X, ins_pt.Y, ins_pt.Z + 10.0))
                            ElementTransformUtils.RotateElement(self.doc, inst.Id, axis, rot)

                    if is_fix:
                        fixed_count += 1
                    else:
                        created_count += 1

                    if set_mark and r.RawMark:
                        ok_m = set_param_str(inst, mark_param_name, r.RawMark)
                        if not ok_m and mark_param_name != "Mark":
                            set_param_str(inst, "Mark", r.RawMark)

                    # Determine clean side (+n or -n) matching CAD MTEXT side
                    nx = -math.sin(ang)
                    ny = math.cos(ang)
                    side = 1.0
                    p = r.panel
                    if p.get("mark_x") is not None and p.get("mark_y") is not None:
                        mx_r, my_r = self._cad_to_revit(p["mark_x"], p["mark_y"])
                        if ((mx_r - tx) * nx + (my_r - ty) * ny) < 0.0:
                            side = -1.0

                    # Place Tag: NO leader arrow, longitudinally centered, offset beside panel face
                    if tag_sym is not None:
                        try:
                            deg_mod = math.degrees(ang) % 180.0
                            orient = TagOrientation.Vertical if (60.0 <= deg_mod <= 120.0) else TagOrientation.Horizontal
                            off_ft = (0.5 * W_ft) + (180.0 * MM_TO_FT)
                            tag_pt = XYZ(tx + side * nx * off_ft, ty + side * ny * off_ft, 0.0)
                            tg = IndependentTag.Create(
                                self.doc,
                                tag_sym.Id,
                                self.view.Id,
                                Reference(inst),
                                False,
                                orient,
                                tag_pt
                            )
                            try:
                                tg.TagHeadPosition = tag_pt
                            except Exception:
                                pass
                            tags_created += 1
                        except Exception:
                            pass

                    placed_records.append({
                        "inst": inst,
                        "cal": cal,
                        "tx": tx,
                        "ty": ty,
                        "ang": ang,
                        "L_ft": L_ft,
                        "W_ft": W_ft,
                        "tag_side": side,
                    })

                except Exception as ex:
                    errors.append("{0}: {1}".format(r.Mark, str(ex)))

            # Regenerate once before creating Dimensions so all geometry & ref planes are updated
            if place_dim and placed_records:
                self.doc.Regenerate()
                dims_created = self._create_dimension_chains(
                    placed_records, dim_type, dim_c2c, dim_offset_mm
                )

            t.Commit()
        except Exception as ex:
            t.RollBack()
            forms.alert("เกิดข้อผิดพลาดระหว่างทำงาน:\n" + str(ex) + "\n\n" + traceback.format_exc(), title="PyMole Trench Detail")
            return

        self._scan_existing_in_view()
        self._rebuild_preview()

        msg = (
            "ดำเนินการสำเร็จ!\n\n"
            "• วางแผ่น Precast ใหม่: {0} ชิ้น\n"
            "• แก้ไขแผ่นเก่าที่ผิดจาก CAD: {1} ชิ้น\n"
            "• สร้าง Type ความยาวใหม่: {2} Types\n"
            "• วาง Tag อัตโนมัติ: {3} ตัว\n"
            "• สร้างแนว Dimension ต่อเนื่อง: {4} เส้น"
            .format(created_count, fixed_count, types_created, tags_created, dims_created)
        )
        if errors:
            msg += "\n\n⚠️ พบข้อผิดพลาด {0} รายการ:\n• ".format(len(errors)) + "\n• ".join(errors[:8])

        self.lbl_footer_msg.Text = (
            "เสร็จสิ้น: ใหม่ {0} | แก้ไข {1} | Type ใหม่ {2} | Tag {3} | Dim {4}"
            .format(created_count, fixed_count, types_created, tags_created, dims_created)
        )
        forms.alert(msg, title="PyMole Trench Auto-Detail")

    def _on_close(self, sender, args):
        self.pending_action = None
        self.win.Close()

    def run(self):
        OPEN_FORMS.append(self)
        self.win.Show()


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    view = doc.ActiveView

    valid_views = (
        ViewType.FloorPlan,
        ViewType.EngineeringPlan,
        ViewType.CeilingPlan,
        ViewType.AreaPlan,
        ViewType.Detail,
        ViewType.DraftingView,
        ViewType.Section,
        ViewType.Elevation,
    )
    if view is None or view.ViewType not in valid_views:
        forms.alert(
            "กรุณาเปิด Plan View / Structural Plan (เช่น TRENCH PRECAST LAYOUT) ก่อนรันเครื่องมือนี้ครับ",
            title="PyMole Trench Auto-Detail"
        )
        return

    app = TrenchAutoDetailWindow(doc, uidoc, view)
    app.run()


if __name__ == "__main__":
    main()
