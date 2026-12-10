# -*- coding: utf-8 -*-
"""
Warning CHK v2.5 - Safe Revit Warnings Inspector & Assisted Fix Suite
=====================================================================
Author: Permpong Taweekun (PyMole)
Specialized BIM QA/QC Tool for Autodesk Revit 2020-2026+

Assisted Fix Suite (All Preview-Verified & Single-Transaction Undoable):
1. Duplicate Instances (+ Workset Priority Rule + Keep/Delete Swap + 11-point Safety Audit)
2. Off-Axis Straightener (Snaps slightly off-axis beams/walls/lines/grids to X/Y/Grid
   preserving exact length & Z elevations, showing angle deg & shift in mm before applying)
3. Ghost Join Cleaner (100% safe Unjoin for 'Elements are joined but do not intersect')
4. Duplicate Values Fixer (Exact parameter detection, whole-model collision check,
   supports both Renumber _1/_2 and Clear Duplicate Marks modes)
5. Selective MEP System Calculations Manager (Choose per-system; never wipes HVAC/Plumbing)
6. Guided Review Navigator (Prev / Next & Auto-Isolate to walk through manual fixes fast)
"""
from __future__ import print_function, unicode_literals

__title__ = "Warning\nCHK"
__doc__ = "Safe Revit Warnings Inspector, Safety Auditor, and Assisted Fix Suite."
__author__ = "OHM282"
__persistentengine__ = True

import os
import sys
import re
import csv
import math
import codecs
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
clr.AddReference('System.Windows.Forms')

from System.Windows import Clipboard, MessageBox, MessageBoxButton, MessageBoxImage, MessageBoxResult
import System.Windows
WpfVisibility = System.Windows.Visibility

from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader
from System.Windows.Media import Brushes, BrushConverter
from System.Windows.Forms import SaveFileDialog, DialogResult
from System.Collections.Generic import List
from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import revit, DB, UI, script

OPEN_WARNING_CHK = []


def _get_live_uidoc():
    """Always retrieve fresh ActiveUIDocument safe for persistent IronPython engines."""
    try:
        uiapp = __revit__
        if uiapp and uiapp.ActiveUIDocument:
            return uiapp.ActiveUIDocument
    except Exception:
        pass
    try:
        return revit.uidoc
    except Exception:
        return None


def _show_info(msg, title=u"Warning CHK"):
    """Native Win32 MessageBox — 100% safe inside modeless WPF and ExternalEvent callbacks."""
    try:
        MessageBox.Show(unicode(msg), unicode(title), MessageBoxButton.OK, MessageBoxImage.Information)
    except Exception:
        pass


def _show_error(msg, title=u"Warning CHK Error"):
    try:
        MessageBox.Show(unicode(msg), unicode(title), MessageBoxButton.OK, MessageBoxImage.Error)
    except Exception:
        pass


def _show_confirm(msg, title=u"Warning CHK"):
    try:
        res = MessageBox.Show(unicode(msg), unicode(title), MessageBoxButton.YesNo, MessageBoxImage.Question)
        return res == MessageBoxResult.Yes
    except Exception:
        return False


def _save_csv_path(default_name=u"Revit_Warnings_Safety_Report.csv"):
    try:
        dlg = SaveFileDialog()
        dlg.Filter = "CSV files (*.csv)|*.csv|All files (*.*)|*.*"
        dlg.DefaultExt = "csv"
        dlg.FileName = default_name
        if dlg.ShowDialog() == DialogResult.OK:
            return dlg.FileName
    except Exception:
        pass
    return None


def _set_window_owner(wpf_window, owner_hwnd=None):
    try:
        if owner_hwnd:
            WindowInteropHelper(wpf_window).Owner = owner_hwnd
            return
        u = _get_live_uidoc()
        if u and u.Application:
            WindowInteropHelper(wpf_window).Owner = u.Application.MainWindowHandle
    except Exception:
        pass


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
            _show_error(traceback.format_exc(), title=u"Warning CHK Error")
        finally:
            self.action = None

    def GetName(self):
        return "Warning CHK Revit Action"


# ---------------------------------------------------------------------------
# Pre-cached Brushes for WPF UI
# ---------------------------------------------------------------------------
_bc = BrushConverter()


def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent


BRUSH_BADGE_SAFE_BG   = make_brush("#DCFCE7")
BRUSH_BADGE_SAFE_FG   = make_brush("#166534")

BRUSH_BADGE_REVIEW_BG = make_brush("#FEF3C7")
BRUSH_BADGE_REVIEW_FG = make_brush("#92400E")

BRUSH_BADGE_HIGH_BG   = make_brush("#FEE2E2")
BRUSH_BADGE_HIGH_FG   = make_brush("#991B1B")

BRUSH_BADGE_BLUE_BG   = make_brush("#E0F2FE")
BRUSH_BADGE_BLUE_FG   = make_brush("#075985")

BRUSH_BADGE_TEAL_BG   = make_brush("#CCFBF1")
BRUSH_BADGE_TEAL_FG   = make_brush("#115E59")

BRUSH_BADGE_INFO_BG   = make_brush("#F1F5F9")
BRUSH_BADGE_INFO_FG   = make_brush("#475569")

BRUSH_FILTER_ACTIVE_BG   = make_brush("#1B365D")
BRUSH_FILTER_INACTIVE_BG = make_brush("#F1F5F9")
BRUSH_FILTER_INACTIVE_FG = make_brush("#334155")
BRUSH_FILTER_BORDER      = make_brush("#CBD5E1")

BRUSH_BANNER_WARN_BG     = make_brush("#FFFBEB")
BRUSH_BANNER_WARN_BORDER = make_brush("#FDE68A")
BRUSH_BANNER_WARN_TITLE  = make_brush("#92400E")
BRUSH_BANNER_WARN_DESC   = make_brush("#B45309")

BRUSH_BANNER_OK_BG       = make_brush("#F0FDF4")
BRUSH_BANNER_OK_BORDER   = make_brush("#BBF7D0")
BRUSH_BANNER_OK_TITLE    = make_brush("#166534")
BRUSH_BANNER_OK_DESC     = make_brush("#15803D")


# ---------------------------------------------------------------------------
# Revit API Safe Helpers (Revit 2020 - 2026+)
# ---------------------------------------------------------------------------
def get_id_value(element_id):
    if element_id is None:
        return -1
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue


def get_element_name(elem):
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
    if not elem or not elem.Category:
        return u"-"
    try:
        return unicode(elem.Category.Name)
    except Exception:
        return u"-"


def get_element_family_type(elem):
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
        for bip in (BuiltInParameter.SCHEDULE_LEVEL_PARAM,
                    BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
                    BuiltInParameter.LEVEL_PARAM):
            p = elem.get_Parameter(bip)
            if p and p.AsValueString():
                return unicode(p.AsValueString())
    except Exception:
        pass
    return u"-"


def get_element_workset(elem, doc_obj):
    if not elem or not doc_obj or not doc_obj.IsWorkshared:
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


def is_owned_by_other_user(elem_id, doc_obj):
    if not doc_obj or not doc_obj.IsWorkshared:
        return False
    try:
        status = WorksharingUtils.GetCheckoutStatus(doc_obj, elem_id)
        return status == CheckoutStatus.OwnedByOtherUser
    except Exception:
        return False


def get_param_string_safe(elem, bip):
    try:
        p = elem.get_Parameter(bip)
        if p:
            val = p.AsString()
            if val:
                return unicode(val).strip()
    except Exception:
        pass
    return u""


def get_critical_dependents(elem, doc_obj):
    """Find Tags, Dimensions, Hosted instances, Openings, Rebar depending on this element."""
    tags = dims = hosted = openings = rebar = 0
    try:
        dep_ids = elem.GetDependentElements(None)
        if not dep_ids:
            return 0, []
        self_val = get_id_value(elem.Id)
        rebar_cat_ids = set()
        for bic_name in ("OST_Rebar", "OST_AreaReinforcement", "OST_PathReinforcement", "OST_FabricReinforcement"):
            bic = getattr(BuiltInCategory, bic_name, None)
            if bic is not None:
                try:
                    rebar_cat_ids.add(int(bic))
                except Exception:
                    pass

        for dep_id in dep_ids:
            if get_id_value(dep_id) == self_val:
                continue
            dep_el = doc_obj.GetElement(dep_id)
            if not dep_el:
                continue
            if isinstance(dep_el, (IndependentTag, SpatialElementTag)):
                tags += 1
            elif isinstance(dep_el, (Dimension, SpotDimension)):
                dims += 1
            elif isinstance(dep_el, Opening):
                openings += 1
            elif isinstance(dep_el, FamilyInstance):
                try:
                    h = dep_el.Host
                    if h and get_id_value(h.Id) == self_val:
                        hosted += 1
                except Exception:
                    pass
            else:
                try:
                    if dep_el.Category and get_id_value(dep_el.Category.Id) in rebar_cat_ids:
                        rebar += 1
                except Exception:
                    pass
    except Exception:
        pass

    labels = []
    if tags:
        labels.append(u"Tag({0})".format(tags))
    if dims:
        labels.append(u"Dim({0})".format(dims))
    if hosted:
        labels.append(u"Hosted({0})".format(hosted))
    if openings:
        labels.append(u"Opening({0})".format(openings))
    if rebar:
        labels.append(u"Rebar({0})".format(rebar))
    return (tags + dims + hosted + openings + rebar), labels


def get_connected_mep_count(elem):
    count = 0
    try:
        cm = None
        if hasattr(elem, "ConnectorManager") and elem.ConnectorManager:
            cm = elem.ConnectorManager
        elif hasattr(elem, "MEPModel") and elem.MEPModel and getattr(elem.MEPModel, "ConnectorManager", None):
            cm = elem.MEPModel.ConnectorManager
        if cm and cm.Connectors:
            for c in cm.Connectors:
                try:
                    if c.IsConnected:
                        count += 1
                except Exception:
                    pass
    except Exception:
        pass
    return count


def get_joined_geometry_count(elem, doc_obj):
    try:
        joined = JoinGeometryUtils.GetJoinedElements(doc_obj, elem)
        return len(joined) if joined else 0
    except Exception:
        return 0


def get_bbox_tuple(elem):
    try:
        bb = elem.get_BoundingBox(None)
        if bb:
            return (bb.Min.X, bb.Min.Y, bb.Min.Z, bb.Max.X, bb.Max.Y, bb.Max.Z)
    except Exception:
        pass
    return None


def bboxes_match(bb1, bb2, tol=0.02):
    if bb1 is None or bb2 is None:
        return True
    for a, b in zip(bb1, bb2):
        if abs(a - b) > tol:
            return False
    return True


# ---------------------------------------------------------------------------
# Engine 1: Duplicate Instances Deep Safety Audit
# ---------------------------------------------------------------------------
def evaluate_duplicate_risks(keep, deletes, all_infos, ignore_workset_diff=False):
    """Evaluate all safety risks for a specific (keep, deletes) choice."""
    risk_reasons = []

    if any(x["in_group"] for x in all_infos):
        risk_reasons.append(u"อยู่ใน Model/Detail Group")
    if any(x["owned_other"] for x in all_infos):
        risk_reasons.append(u"ถูก Checkout โดยผู้ใช้อื่น")

    if len(set(x["type_id_val"] for x in all_infos)) > 1:
        risk_reasons.append(u"คนละ Family/Type")
    if len(set((x["cr_phase"], x["dm_phase"]) for x in all_infos)) > 1:
        risk_reasons.append(u"อยู่คนละ Phase")
    if len(set(x["dopt_val"] for x in all_infos)) > 1:
        risk_reasons.append(u"อยู่คนละ Design Option")

    ws_set = set(x["workset"] for x in all_infos)
    if len(ws_set) > 1 and not ignore_workset_diff:
        risk_reasons.append(u"ต่าง Workset ({0})".format(u" vs ".join(sorted(ws_set))))

    ref_bb = keep["bbox"]
    if any(not bboxes_match(ref_bb, d["bbox"]) for d in deletes):
        risk_reasons.append(u"ขนาด/ความสูงไม่เท่ากัน (BoundingBox ต่างกัน)")
    if len(set(x["flip_sig"] for x in all_infos)) > 1:
        risk_reasons.append(u"ทิศทาง Flip/Mirror ต่างกัน")

    non_empty_marks = set(x["mark_val"] for x in all_infos if x["mark_val"])
    if len(non_empty_marks) > 1:
        risk_reasons.append(u"ค่า Mark ต่างกัน ({0})".format(u", ".join(sorted(non_empty_marks))))
    non_empty_comms = set(x["comm_val"] for x in all_infos if x["comm_val"])
    if len(non_empty_comms) > 1:
        risk_reasons.append(u"ค่า Comments ต่างกัน")

    for d in deletes:
        if d["crit_count"] > 0:
            risk_reasons.append(u"ID {0} มี {1} ผูกอยู่ (ถ้าลบ Tag/Dim จะหาย)".format(
                d["id_val"], u"+".join(d["crit_labels"])
            ))
        if d["mep_conn"] > 0:
            risk_reasons.append(u"ID {0} เชื่อมต่อ MEP อยู่ ({1} จุด)".format(d["id_val"], d["mep_conn"]))
        if d["pinned"]:
            risk_reasons.append(u"ID {0} ถูก Pin ล็อกไว้".format(d["id_val"]))
        if d["joined_cnt"] > 0 and keep["joined_cnt"] == 0:
            risk_reasons.append(u"ID {0} มี Join Geometry ({1})".format(d["id_val"], d["joined_cnt"]))

    unique_reasons = []
    for rr in risk_reasons:
        if rr not in unique_reasons:
            unique_reasons.append(rr)
    return unique_reasons


def analyze_duplicate_group(elem_ids, doc_obj):
    infos = []
    for eid in elem_ids:
        el = doc_obj.GetElement(eid)
        if not el:
            continue
        ws = get_element_workset(el, doc_obj)
        is_temp_ws = any(k in ws.lower() for k in (u"temp", u"tmp", u"draft", u"scratch"))
        crit_count, crit_labels = get_critical_dependents(el, doc_obj)
        mep_conn = get_connected_mep_count(el)
        joined_cnt = get_joined_geometry_count(el, doc_obj)
        pinned = bool(getattr(el, "Pinned", False))
        gid = getattr(el, "GroupId", ElementId.InvalidElementId)
        in_group = (gid is not None and gid != ElementId.InvalidElementId)
        owned_other = is_owned_by_other_user(eid, doc_obj)
        mark_val = get_param_string_safe(el, BuiltInParameter.ALL_MODEL_MARK)
        comm_val = get_param_string_safe(el, BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        tid_val = get_id_value(el.GetTypeId())
        cr_phase = get_id_value(getattr(el, "CreatedPhaseId", ElementId.InvalidElementId))
        dm_phase = get_id_value(getattr(el, "DemolishedPhaseId", ElementId.InvalidElementId))
        dopt = getattr(el, "DesignOption", None)
        dopt_val = get_id_value(dopt.Id) if dopt else -1
        bb = get_bbox_tuple(el)
        flip_sig = (
            getattr(el, "FacingFlipped", None),
            getattr(el, "HandFlipped", None),
            getattr(el, "Mirrored", None),
        )

        score = crit_count * 100 + mep_conn * 100 + joined_cnt * 30
        if pinned:
            score += 50
        if not is_temp_ws and ws != u"-":
            score += 30
        if mark_val:
            score += 20
        if comm_val:
            score += 10

        infos.append({
            "eid": eid,
            "id_val": get_id_value(eid),
            "type_id_val": tid_val,
            "family_type": get_element_family_type(el),
            "category": get_element_category(el),
            "workset": ws,
            "is_temp_ws": is_temp_ws,
            "level": get_element_level(el),
            "pinned": pinned,
            "in_group": in_group,
            "owned_other": owned_other,
            "cr_phase": cr_phase,
            "dm_phase": dm_phase,
            "dopt_val": dopt_val,
            "mark_val": mark_val,
            "comm_val": comm_val,
            "bbox": bb,
            "flip_sig": flip_sig,
            "crit_count": crit_count,
            "crit_labels": crit_labels,
            "mep_conn": mep_conn,
            "joined_cnt": joined_cnt,
            "score": score,
        })

    if len(infos) < 2:
        return {
            "can_fix": False, "is_safe": False,
            "keep": infos[0] if infos else None, "deletes": [],
            "risk_reasons": [u"พบวัตถุในโมเดลน้อยกว่า 2 ชิ้น"],
            "summary": u"ไม่พบคู่ซ้ำที่ลบได้", "infos": infos,
        }

    infos.sort(key=lambda x: (-x["score"], x["id_val"]))
    keep = infos[0]
    deletes = infos[1:]
    unique_reasons = evaluate_duplicate_risks(keep, deletes, infos, ignore_workset_diff=False)
    is_safe = (len(unique_reasons) == 0)
    del_id_str = u", ".join(str(d["id_val"]) for d in deletes)

    if is_safe:
        keep_why = []
        if keep["crit_count"] > 0:
            keep_why.append(u"มี " + u"+".join(keep["crit_labels"]))
        if keep["mep_conn"] > 0:
            keep_why.append(u"ต่อ MEP")
        if keep["pinned"]:
            keep_why.append(u"Pinned")
        if keep["mark_val"]:
            keep_why.append(u"มี Mark={0}".format(keep["mark_val"]))
        why_txt = u" ({0})".format(u", ".join(keep_why)) if keep_why else u" (ID เก่ากว่า)"
        summary = u"ปลอดภัย 100%: เก็บ ID {0}{1} → ลบ ID {2} (Type/ขนาด/Workset/Phase ตรงกัน และตัวที่จะลบไม่มี Tag/Dim/Pin)".format(
            keep["id_val"], why_txt, del_id_str
        )
    else:
        summary = u"ต้องตรวจเอง (ใช้ 'กฎ Workset' ในปุ่มลบตัวซ้ำได้): แนะนำเก็บ ID {0} / ลบ ID {1} • {2}".format(
            keep["id_val"], del_id_str, u" • ".join(unique_reasons)
        )

    can_fix = not any(d["in_group"] or d["owned_other"] for d in deletes)
    return {
        "can_fix": can_fix, "is_safe": is_safe,
        "keep": keep, "deletes": deletes,
        "risk_reasons": unique_reasons, "summary": summary, "infos": infos,
    }


# ---------------------------------------------------------------------------
# Engine 2: Off-Axis Straightener Analysis
# ---------------------------------------------------------------------------
def collect_reference_axes(doc_obj):
    """Collect Cardinal X/Y axes plus unique straight Grid line orientations in [0, pi)."""
    axes = [
        (0.0, u"แกน X (0°)"),
        (math.pi / 2.0, u"แกน Y (90°)"),
    ]
    try:
        grids = FilteredElementCollector(doc_obj).OfClass(Grid).WhereElementIsNotElementType().ToElements()
        for g in grids:
            try:
                c = g.Curve
                if isinstance(c, Line):
                    p0 = c.GetEndPoint(0)
                    p1 = c.GetEndPoint(1)
                    dx = p1.X - p0.X
                    dy = p1.Y - p0.Y
                    if math.hypot(dx, dy) < 1e-4:
                        continue
                    ang = math.atan2(dy, dx) % math.pi
                    # Check if already close to an existing axis (within 0.01 deg)
                    is_dup = False
                    for existing_ang, _ in axes:
                        diff = abs((ang - existing_ang + math.pi / 2.0) % math.pi - math.pi / 2.0)
                        if diff < math.radians(0.01):
                            is_dup = True
                            break
                    if not is_dup:
                        axes.append((ang, u"Grid {0} ({1:.2f}°)".format(g.Name, math.degrees(ang))))
            except Exception:
                pass
    except Exception:
        pass
    return axes


def extract_linear_endpoints(el):
    """
    Extract (p0, p1, mode) for straight linear elements.
    mode: 'location_curve' | 'rotate_only' | None
    """
    try:
        if isinstance(el, Grid):
            c = el.Curve
            if isinstance(c, Line):
                return c.GetEndPoint(0), c.GetEndPoint(1), "rotate_only"
        elif isinstance(el, ReferencePlane):
            return el.BubbleEnd, el.FreeEnd, "rotate_only"
        elif el.Location and isinstance(el.Location, LocationCurve):
            c = el.Location.Curve
            if isinstance(c, Line):
                return c.GetEndPoint(0), c.GetEndPoint(1), "location_curve"
    except Exception:
        pass
    return None, None, None


def analyze_offaxis_element(el, doc_obj, ref_axes):
    """Analyze a single off-axis element and compute minimal midpoint-rotation straightening."""
    eid = el.Id
    cat_fam = u"{0} • {1}".format(get_element_category(el), get_element_family_type(el))
    gid = getattr(el, "GroupId", ElementId.InvalidElementId)
    in_group = (gid is not None and gid != ElementId.InvalidElementId)
    owned_other = is_owned_by_other_user(eid, doc_obj)
    pinned = bool(getattr(el, "Pinned", False))
    mep_conn = get_connected_mep_count(el)

    p0, p1, mode = extract_linear_endpoints(el)
    if p0 is None or p1 is None:
        return {
            "eid": eid, "cat_fam": cat_fam, "can_fix": False, "is_safe": False,
            "length_m": 0.0, "angle_deg": 0.0, "shift_mm": 0.0, "axis_label": u"-",
            "mode": None, "new_p0": None, "new_p1": None, "mid": None, "delta_rad": 0.0,
            "note": u"🔒 ไม่ใช่เส้นตรงแบบ LocationCurve (เช่น เส้น Sketch ในพื้น/หลังคา — กด Isolate แล้ว Edit Boundary)",
        }

    dx = p1.X - p0.X
    dy = p1.Y - p0.Y
    len_xy = math.hypot(dx, dy)
    if len_xy < 1e-4:
        return {
            "eid": eid, "cat_fam": cat_fam, "can_fix": False, "is_safe": False,
            "length_m": 0.0, "angle_deg": 0.0, "shift_mm": 0.0, "axis_label": u"-",
            "mode": None, "new_p0": None, "new_p1": None, "mid": None, "delta_rad": 0.0,
            "note": u"เส้นแนวตั้งในระนาบ XY",
        }

    elem_ang = math.atan2(dy, dx) % math.pi
    best_diff = None
    best_label = u"-"
    for ref_ang, ref_label in ref_axes:
        diff = (ref_ang - elem_ang + math.pi / 2.0) % math.pi - math.pi / 2.0
        if best_diff is None or abs(diff) < abs(best_diff):
            best_diff = diff
            best_label = ref_label

    abs_deg = math.degrees(abs(best_diff))
    mx = (p0.X + p1.X) / 2.0
    my = (p0.Y + p1.Y) / 2.0
    half_x = (p1.X - p0.X) / 2.0
    half_y = (p1.Y - p0.Y) / 2.0
    cos_a = math.cos(best_diff)
    sin_a = math.sin(best_diff)
    new_hx = half_x * cos_a - half_y * sin_a
    new_hy = half_x * sin_a + half_y * cos_a

    new_p0 = XYZ(mx - new_hx, my - new_hy, p0.Z)
    new_p1 = XYZ(mx + new_hx, my + new_hy, p1.Z)
    mid_pt = XYZ(mx, my, (p0.Z + p1.Z) / 2.0)

    shift_ft = math.hypot(new_p0.X - p0.X, new_p0.Y - p0.Y)
    shift_mm = shift_ft * 304.8
    len_m = len_xy * 0.3048

    reasons = []
    can_fix = True
    if in_group:
        can_fix = False
        reasons.append(u"อยู่ใน Group")
    if owned_other:
        can_fix = False
        reasons.append(u"ถูก Checkout โดยคนอื่น")
    if abs_deg < 1e-5:
        can_fix = False
        reasons.append(u"ตรงแกนอยู่แล้ว")
    elif abs_deg > 1.0:
        can_fix = False
        reasons.append(u"เอียงเกิน 1.0° (อาจตั้งใจเอียง)")

    if pinned:
        reasons.append(u"Pinned อยู่ (ต้องระวัง)")
    if mep_conn > 0:
        reasons.append(u"ต่อท่อ MEP ({0} จุด) อาจหลุดข้อต่อ".format(mep_conn))
    if shift_mm > 5.0 and can_fix:
        reasons.append(u"ปลายขยับเกิน 5mm ({0:.1f}mm)".format(shift_mm))

    is_safe = bool(can_fix and not pinned and mep_conn == 0 and abs_deg <= 0.25 and shift_mm <= 5.0)
    if not can_fix:
        note = u"🔒 ข้าม: " + u" • ".join(reasons)
    elif is_safe:
        note = u"✅ ปลอดภัย: คงความยาวและระดับ Z เดิม ปลายขยับเพียง {0:.2f} mm".format(shift_mm)
    else:
        note = u"⚠️ ควรตรวจเอง: " + u" • ".join(reasons)

    return {
        "eid": eid, "cat_fam": cat_fam, "can_fix": can_fix, "is_safe": is_safe,
        "length_m": len_m, "angle_deg": abs_deg, "shift_mm": shift_mm, "axis_label": best_label,
        "mode": mode, "new_p0": new_p0, "new_p1": new_p1, "mid": mid_pt, "delta_rad": best_diff,
        "pinned": pinned, "note": note,
    }


# ---------------------------------------------------------------------------
# Engine 3: Duplicate Values Parameter Parser
# ---------------------------------------------------------------------------
def extract_duplicate_param_name(desc):
    if not desc:
        return u"Mark"
    m = re.search(r'["\u201c\']([^"\u201d\']+)["\u201d\']', desc)
    if m:
        return unicode(m.group(1)).strip()
    d_lower = desc.lower()
    if "type mark" in d_lower:
        return u"Type Mark"
    if "number" in d_lower:
        return u"Number"
    if "panel name" in d_lower:
        return u"Panel Name"
    return u"Mark"


def get_param_for_duplicate_value(elem, param_name):
    if not elem:
        return None
    p_low = param_name.lower()
    if p_low == "mark":
        p = elem.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)
        if p:
            return p
    elif p_low == "number":
        for bip in (BuiltInParameter.ROOM_NUMBER,
                    BuiltInParameter.DOOR_NUMBER,
                    BuiltInParameter.SHEET_NUMBER,
                    BuiltInParameter.DATUM_TEXT):
            p = elem.get_Parameter(bip)
            if p:
                return p
    elif p_low == "type mark":
        return None
    try:
        p = elem.LookupParameter(param_name)
        if p and p.StorageType == StorageType.String:
            return p
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Warning Classification
# ---------------------------------------------------------------------------
def classify_warning(desc, fail_guid_str):
    """Returns: (category_group, status_icon, status_bg, status_color, is_assisted, risk_tier, advice)"""
    d_lower = desc.lower()

    # 1. Duplicate Instances
    if "identical instances in the same place" in d_lower or "duplicate instances" in d_lower:
        return (
            u"Duplicate Instances", u"⚡ รอตรวจ Safe", BRUSH_BADGE_SAFE_BG, BRUSH_BADGE_SAFE_FG,
            True, "HIGH",
            u"วัตถุวางซ้อนทับตำแหน่งเดียวกัน กด '⚡ ลบตัวซ้ำ' เพื่อดูผลเปรียบเทียบ Keep vs Delete หรือใช้ 'กฎเลือกเก็บตาม Workset'"
        )

    # 2. Ghost Join (Joined but do not intersect) — 100% Safe Auto-Unjoin!
    if "joined but do not intersect" in d_lower or "joined elements do not intersect" in d_lower:
        return (
            u"Ghost Join (Unjoin)", u"✅ Safe Unjoin", BRUSH_BADGE_TEAL_BG, BRUSH_BADGE_TEAL_FG,
            True, "LOW",
            u"ชิ้นงานเคย Join กันไว้แต่ตอนนี้ขยับออกจนไม่ชนกันแล้ว กด '🔗 Unjoin ไม่ชน' เพื่อเคลียร์ Warning ได้ทันทีโดยไม่กระทบ Geometry 100%"
        )

    # 3. CAD > 20 miles
    if "20 miles" in d_lower or "33km" in d_lower or "extents greater than" in d_lower:
        return (
            u"CAD > 20 Miles", u"🔴 High Risk", BRUSH_BADGE_HIGH_BG, BRUSH_BADGE_HIGH_FG,
            False, "HIGH",
            u"ไฟล์ CAD มีเส้นหลุดไกลเกิน 33 กม. ทำให้ภาพ 3D กระตุก แนะนำเปิด DWG ใน AutoCAD ลบวัตถุไกลๆ แล้ว Reload Link"
        )

    # 4. Duplicate Values
    if "elements have duplicate" in d_lower and "value" in d_lower:
        pname = extract_duplicate_param_name(desc)
        if pname.lower() == "type mark":
            return (
                u"Duplicate Values", u"⚠️ Type Mark ซ้ำ", BRUSH_BADGE_REVIEW_BG, BRUSH_BADGE_REVIEW_FG,
                False, "MED",
                u"พารามิเตอร์ 'Type Mark' ซ้ำกัน (ระดับ Family Type) ควรตรวจสอบและแก้ใน Edit Type ด้วยตนเอง"
            )
        return (
            u"Duplicate Values", u"🏷️ แก้/ล้าง ({0})".format(pname), BRUSH_BADGE_BLUE_BG, BRUSH_BADGE_BLUE_FG,
            True, "MED",
            u"ค่า '{0}' ซ้ำกัน กด '🏷️ แก้/ล้าง Mark ซ้ำ' เลือกได้ทั้งแบบต่อท้ายเลขไม่ซ้ำ (_1, _2) หรือล้างค่า Mark ที่ซ้ำให้ว่าง".format(pname)
        )

    # 5. Off-Axis Curve — Assisted Straighten Tool!
    if "off axis" in d_lower or "off-axis" in d_lower:
        return (
            u"Off-Axis Curve", u"📏 ดึงตรงได้", BRUSH_BADGE_BLUE_BG, BRUSH_BADGE_BLUE_FG,
            True, "MED",
            u"ชิ้นงานเอียงจากแกนเล็กน้อย กด '📏 ดึงตรง Off-Axis' เพื่อคำนวณมุมเอียงและระยะขยับปลาย (mm) แล้วดึงตรงเข้าแกน X/Y/Grid อัตโนมัติ"
        )

    # 6. Overlapping lines / walls
    if "overlap" in d_lower and ("line" in d_lower or "loop" in d_lower or "wall" in d_lower or "floor" in d_lower):
        return (
            u"Overlap Geometry", u"🔍 ตรวจซ้อนทับ", BRUSH_BADGE_REVIEW_BG, BRUSH_BADGE_REVIEW_FG,
            False, "MED",
            u"เส้นขอบเขต/ผนัง/พื้นซ้อนทับกัน ใช้ปุ่ม 'ถัดไป & Isolate ▶' เพื่อซูมไปทีละจุดแล้ว Edit Boundary หรือ Trim เส้นที่ซ้อนออก"
        )

    # 7. MEP Disconnect
    if ("not connected in a single physical network" in d_lower
            or "disconnects in the system" in d_lower
            or "are not connected" in d_lower
            or "not fully connected" in d_lower
            or "disconnect" in d_lower):
        return (
            u"MEP Disconnect", u"🔌 จัดการ Calc ท่อ", BRUSH_BADGE_REVIEW_BG, BRUSH_BADGE_REVIEW_FG,
            True, "MED",
            u"ระบบท่อปลายเปิด: ถ้าเป็น Duct Bank/Sleeve ร้อยสาย กด '💨 จัดการ Calc ท่อ' เพื่อเลือกปิดเฉพาะระบบนั้น • ถ้าเป็นระบบแอร์/ท่อน้ำจริงควรต่อท่อให้สมบูรณ์"
        )

    # 8. Room Enclosure / Redundant Room
    if "room" in d_lower and ("enclosed" in d_lower or "redundant" in d_lower or "multiple rooms" in d_lower):
        return (
            u"Room Boundary", u"🏠 ตรวจขอบเขตห้อง", BRUSH_BADGE_REVIEW_BG, BRUSH_BADGE_REVIEW_FG,
            False, "MED",
            u"ขอบเขตห้องไม่ปิดสนิทหรือมี Room ซ้ำในห้องเดียวกัน กด 'ถัดไป & Isolate ▶' เพื่อตรวจ Room Bounding หรือลบ Room ที่เกิน"
        )

    # 9. Wall Reveal / Cut Failed
    if "integral reveal" in d_lower or "failed to cut wall" in d_lower or "cannot keep" in d_lower:
        return (
            u"Geometry Error", u"🧱 ตรวจ Geometry", BRUSH_BADGE_REVIEW_BG, BRUSH_BADGE_REVIEW_FG,
            False, "MED",
            u"Geometry/ช่องเปิดตัดไม่สำเร็จ กด 'ถัดไป & Isolate ▶' เพื่อดูจุดที่ชนใน 3D แล้วปรับระยะ"
        )

    # 10. Floor Shape Editing
    if "shape editing" in d_lower or "thickness of this floor" in d_lower:
        return (
            u"Floor Shape Editing", u"⚪ Info / Slope", BRUSH_BADGE_INFO_BG, BRUSH_BADGE_INFO_FG,
            False, "INFO",
            u"คำเตือนเชิงข้อมูลจากการปรับ Slope พื้น (Shape Editing) โดยทั่วไปไม่กระทบโครงสร้าง"
        )

    return (
        u"General Warning", u"⚠️ ตรวจด้วย Wizard", BRUSH_BADGE_INFO_BG, BRUSH_BADGE_INFO_FG,
        False, "LOW",
        u"กดปุ่ม 'ถัดไป & Isolate ▶' ด้านล่างเพื่อไล่ตรวจและแก้ทีละจุดโดยไม่ต้องสลับหน้าต่าง"
    )


# ---------------------------------------------------------------------------
# Row Model
# ---------------------------------------------------------------------------
class WarningRow(object):
    def __init__(self, failure_msg, doc_obj):
        self.FailureMessage = failure_msg
        self.Description = unicode(failure_msg.GetDescriptionText()).replace(u"\r\n", u" ").replace(u"\n", u" ").strip()

        try:
            self.FailureGuid = unicode(failure_msg.GetFailureDefinitionId().Guid)
        except Exception:
            self.FailureGuid = u""

        (self.CategoryGroup,
         self.StatusIcon,
         self.StatusBg,
         self.StatusColor,
         self.IsAssistedFixable,
         self.RiskTier,
         self.Advice) = classify_warning(self.Description, self.FailureGuid)

        self.IsDuplicate = (self.CategoryGroup == u"Duplicate Instances")
        self.IsGhostJoin = (self.CategoryGroup == u"Ghost Join (Unjoin)")
        self.IsCadFar = (self.CategoryGroup == u"CAD > 20 Miles")
        self.IsDuplicateValue = (self.CategoryGroup == u"Duplicate Values")
        self.IsOffAxis = (self.CategoryGroup == u"Off-Axis Curve")
        self.IsMepDisconnect = (self.CategoryGroup == u"MEP Disconnect")
        self.IsOther = not (
            self.IsDuplicate or self.IsGhostJoin or self.IsCadFar
            or self.IsDuplicateValue or self.IsOffAxis or self.IsMepDisconnect
        )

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
            self.FailingIdsStr = u", ".join(str(v) for v in self.FailingIdValues[:8])
            if len(self.FailingIdValues) > 8:
                self.FailingIdsStr += u" (+{0})".format(len(self.FailingIdValues) - 8)
        else:
            self.FailingIdsStr = u"-"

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

        self.DuplicateAudit = None
        self.IsVerifiedSafe = False
        self.SafetyDetail = self.Advice

        if self.IsDuplicate and len(all_ids) >= 2:
            audit = analyze_duplicate_group(all_ids, doc_obj)
            self.DuplicateAudit = audit
            self.SafetyDetail = audit["summary"]
            if audit["is_safe"]:
                self.IsVerifiedSafe = True
                self.StatusIcon = u"✅ Safe ลบได้"
                self.StatusBg = BRUSH_BADGE_SAFE_BG
                self.StatusColor = BRUSH_BADGE_SAFE_FG
            else:
                self.IsVerifiedSafe = False
                self.StatusIcon = u"⚠️ ต้องตรวจเอง"
                self.StatusBg = BRUSH_BADGE_REVIEW_BG
                self.StatusColor = BRUSH_BADGE_REVIEW_FG
                if any(u"Group" in r or u"Checkout" in r or u"Tag" in r for r in audit["risk_reasons"]):
                    self.StatusBg = BRUSH_BADGE_HIGH_BG
                    self.StatusColor = BRUSH_BADGE_HIGH_FG
        elif self.IsGhostJoin:
            self.IsVerifiedSafe = True

        self.IsChecked = False
        self.SearchIndex = u" ".join([
            self.Description.lower(),
            self.CategoryGroup.lower(),
            self.StatusIcon.lower(),
            self.SafetyDetail.lower(),
            self.FailingIdsStr.lower(),
            self.CategoryNamesStr.lower(),
            self.FamilyTypesStr.lower(),
            self.LevelsStr.lower(),
            self.WorksetsStr.lower(),
        ])


# ---------------------------------------------------------------------------
# Dialog 1: Duplicate Instances Preview + Workset Priority Rule
# ---------------------------------------------------------------------------
DUP_PREVIEW_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="ตรวจสอบก่อนลบตัวซ้ำ (Duplicate Safety Preview + Workset Rule)"
        Height="660" Width="1160" MinHeight="520" MinWidth="920"
        WindowStartupLocation="CenterScreen" Background="#F4F5F7" FontFamily="Segoe UI" FontSize="12">
    <Grid Margin="14">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <Border Grid.Row="0" Background="#1B365D" CornerRadius="6" Padding="14,10" Margin="0,0,0,9">
            <StackPanel>
                <TextBlock Text="🛡️ ตรวจสอบความปลอดภัยก่อนลบวัตถุซ้อนทับ (Duplicate Instances Safety Preview)"
                           Foreground="White" FontSize="14.5" FontWeight="Bold"/>
                <TextBlock x:Name="lbl_dup_subtitle" Text="" Foreground="#CBD5E1" FontSize="11" Margin="0,3,0,0" TextWrapping="Wrap"/>
            </StackPanel>
        </Border>

        <!-- Action & Workset Priority Rule Bar -->
        <Border Grid.Row="1" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="6" Padding="10,8" Margin="0,0,0,8">
            <StackPanel>
                <Grid Margin="0,0,0,6">
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="220"/>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <TextBlock Grid.Column="0" Text="🎯 กฎเลือกเก็บตาม Workset (แก้คู่ที่ต่าง Workset ทีเดียว):"
                               VerticalAlignment="Center" FontWeight="Bold" Foreground="#1E293B" FontSize="11.5" Margin="0,0,8,0"/>
                    <ComboBox x:Name="cmb_ws_priority" Grid.Column="1" Height="26" VerticalContentAlignment="Center" Margin="0,0,8,0"/>
                    <Button x:Name="btn_apply_ws_rule" Grid.Column="2" Content="✅ ใช้กฎเก็บ Workset นี้" Height="26" Padding="10,0"
                            Background="#2563EB" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"
                            ToolTip="จัดให้คู่ที่ต่าง Workset เก็บชิ้นที่อยู่ใน Workset ที่เลือก และลบอีกฝั่งอัตโนมัติ (ยังคงป้องกัน Tag/Dim/Pin/ขนาดต่างกันไว้เหมือนเดิม)"/>
                    <TextBlock Grid.Column="3" Text="  (หากตัวที่จะลบไม่มี Tag/Pin/ขนาดต่างกัน จะติ๊ก Safe ให้ทันที!)"
                               VerticalAlignment="Center" Foreground="#64748B" FontSize="11" Margin="6,0,0,0"/>
                </Grid>

                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>
                    <TextBlock Grid.Column="0" VerticalAlignment="Center" Foreground="#92400E" FontSize="11" TextWrapping="Wrap"
                               Text="💡 เริ่มต้นจะติ๊กเฉพาะรายการที่ผ่านตรวจ Safe 100% • คุณสามารถกด 'สลับ Keep ↔ Delete' หรือใช้กฎ Workset ด้านบนเพื่อจัดการคู่ Review ได้รวดเร็วและปลอดภัย"/>
                    <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Center" Margin="10,0,0,0">
                        <Button x:Name="btn_dup_sel_safe" Content="✅ เลือกเฉพาะ Safe" Height="25" Padding="8,0" Margin="0,0,5,0"
                                Background="#ECFDF5" Foreground="#065F46" BorderBrush="#6EE7B7" BorderThickness="1" Cursor="Hand"/>
                        <Button x:Name="btn_dup_swap" Content="🔄 สลับ Keep ↔ Delete แถวที่เลือก" Height="25" Padding="8,0" Margin="0,0,5,0"
                                Background="#EFF6FF" Foreground="#1E40AF" BorderBrush="#93C5FD" BorderThickness="1" Cursor="Hand"/>
                        <Button x:Name="btn_dup_none" Content="☐ ยกเลิกทั้งหมด" Height="25" Padding="8,0"
                                Background="#F8FAFC" Foreground="#334155" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
                    </StackPanel>
                </Grid>
            </StackPanel>
        </Border>

        <Border Grid.Row="2" Background="White" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="6" Padding="2" Margin="0,0,0,10">
            <DataGrid x:Name="grid_preview" AutoGenerateColumns="False" CanUserAddRows="False" CanUserDeleteRows="False"
                      SelectionMode="Extended" SelectionUnit="FullRow" RowHeight="29" Background="White" BorderThickness="0"
                      HeadersVisibility="Column" GridLinesVisibility="Horizontal" HorizontalGridLinesBrush="#F1F5F9"
                      AlternatingRowBackground="#F8FAFC">
                <DataGrid.Columns>
                    <DataGridTemplateColumn Width="42" Header="ลบ?">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <CheckBox IsChecked="{Binding IsChecked, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"
                                          IsEnabled="{Binding CanFix}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTemplateColumn Header="สถานะ" Width="125">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <Border Background="{Binding StatusBg}" CornerRadius="3" Padding="6,2" HorizontalAlignment="Left" VerticalAlignment="Center">
                                    <TextBlock Text="{Binding StatusText}" Foreground="{Binding StatusFg}" FontWeight="Bold" FontSize="11"/>
                                </Border>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTextColumn Header="เก็บไว้ (Keep ID)" Binding="{Binding KeepSummary}" Width="180" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="จะลบ (Delete ID)" Binding="{Binding DeleteSummary}" Width="180" IsReadOnly="True" FontWeight="Bold"/>
                    <DataGridTextColumn Header="หมวดหมู่ / Family" Binding="{Binding CategoryFamily}" Width="190" IsReadOnly="True"/>
                    <DataGridTextColumn Header="ผลวิเคราะห์ / ข้อควรระวัง" Binding="{Binding ReasonText}" Width="*" MinWidth="240" IsReadOnly="True"/>
                </DataGrid.Columns>
            </DataGrid>
        </Border>

        <Grid Grid.Row="3">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <TextBlock x:Name="lbl_dup_footer" Grid.Column="0" VerticalAlignment="Center" Foreground="#334155" FontWeight="SemiBold" FontSize="12" Text=""/>
            <StackPanel Grid.Column="1" Orientation="Horizontal">
                <Button x:Name="btn_dup_cancel" Content="ยกเลิก" Height="31" Padding="16,0" Margin="0,0,8,0"
                        Background="#E2E8F0" Foreground="#334155" BorderThickness="0" FontWeight="SemiBold" Cursor="Hand"/>
                <Button x:Name="btn_dup_confirm" Content="⚡ ยืนยันลบรายการที่ติ๊ก" Height="31" Padding="16,0"
                        Background="#059669" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"/>
            </StackPanel>
        </Grid>
    </Grid>
</Window>
"""


class DuplicatePreviewItem(object):
    def __init__(self, warning_row, audit):
        self.WarningRow = warning_row
        self.Audit = audit
        self.AllInfos = list(audit["infos"])
        self.CanFix = audit["can_fix"]
        self.IsSafe = audit["is_safe"]
        self.RuleApplied = False
        self.IsChecked = bool(audit["is_safe"] and audit["can_fix"])
        self._keep = audit["keep"]
        self._deletes = list(audit["deletes"])
        self._risk_reasons = list(audit["risk_reasons"])
        self._refresh_display()

    def _refresh_display(self):
        k = self._keep
        ds = self._deletes
        k_tags = u" [Tag/Dim]" if k["crit_count"] > 0 else u""
        k_pin = u" [Pin]" if k["pinned"] else u""
        self.KeepSummary = u"{0} ({1}){2}{3}".format(k["id_val"], k["workset"], k_tags, k_pin)

        d_parts = []
        for d in ds:
            dt = u" [Tag/Dim!]" if d["crit_count"] > 0 else u""
            dp = u" [Pin!]" if d["pinned"] else u""
            d_parts.append(u"{0} ({1}){2}{3}".format(d["id_val"], d["workset"], dt, dp))
        self.DeleteSummary = u", ".join(d_parts)
        self.CategoryFamily = u"{0} • {1}".format(k["category"], k["family_type"])

        if not self.CanFix:
            self.StatusText = u"🔒 ห้ามลบ"
            self.StatusBg = BRUSH_BADGE_HIGH_BG
            self.StatusFg = BRUSH_BADGE_HIGH_FG
        elif self.IsSafe and self.RuleApplied:
            self.StatusText = u"✅ Safe (กฎ WS)"
            self.StatusBg = BRUSH_BADGE_SAFE_BG
            self.StatusFg = BRUSH_BADGE_SAFE_FG
        elif self.IsSafe:
            self.StatusText = u"✅ Safe 100%"
            self.StatusBg = BRUSH_BADGE_SAFE_BG
            self.StatusFg = BRUSH_BADGE_SAFE_FG
        else:
            self.StatusText = u"⚠️ Review"
            self.StatusBg = BRUSH_BADGE_REVIEW_BG
            self.StatusFg = BRUSH_BADGE_REVIEW_FG

        if self._risk_reasons:
            self.ReasonText = u" • ".join(self._risk_reasons)
        elif self.RuleApplied:
            self.ReasonText = u"ผ่านกฎ Workset (เก็บ {0}) — ตัวที่จะลบไม่มี Tag/Dim/Pin และขนาดตรงกัน 100%".format(k["workset"])
        else:
            self.ReasonText = u"Type/ขนาด/Workset/Phase ตรงกัน 100% และตัวที่จะลบไม่มี Tag/Dim/Pin"

    def apply_workset_rule(self, preferred_ws):
        """If pair spans multiple worksets and contains preferred_ws, keep preferred_ws and re-audit safety."""
        ws_set = set(x["workset"] for x in self.AllInfos)
        if len(ws_set) <= 1 or preferred_ws not in ws_set:
            return False
        preferred_cands = [x for x in self.AllInfos if x["workset"] == preferred_ws]
        other_cands = [x for x in self.AllInfos if x["workset"] != preferred_ws]
        if not preferred_cands or not other_cands:
            return False

        preferred_cands.sort(key=lambda x: (-x["score"], x["id_val"]))
        self._keep = preferred_cands[0]
        self._deletes = preferred_cands[1:] + other_cands
        self.CanFix = not any(d["in_group"] or d["owned_other"] for d in self._deletes)
        # Re-audit with workset difference explicitly resolved by user's rule
        self._risk_reasons = evaluate_duplicate_risks(
            self._keep, self._deletes, self.AllInfos, ignore_workset_diff=True
        )
        self.IsSafe = (len(self._risk_reasons) == 0 and self.CanFix)
        self.RuleApplied = True
        self.IsChecked = bool(self.IsSafe)
        self._refresh_display()
        return True

    def swap_keep_delete(self):
        if len(self._deletes) >= 1:
            old_keep = self._keep
            new_keep = self._deletes[0]
            self._keep = new_keep
            self._deletes = [old_keep] + self._deletes[1:]
            self.CanFix = not any(d["in_group"] or d["owned_other"] for d in self._deletes)
            self._risk_reasons = evaluate_duplicate_risks(
                self._keep, self._deletes, self.AllInfos, ignore_workset_diff=self.RuleApplied
            )
            self.IsSafe = (len(self._risk_reasons) == 0 and self.CanFix)
            if not self.CanFix:
                self.IsChecked = False
            self._refresh_display()

    def get_delete_ids(self):
        return [d["eid"] for d in self._deletes]


class DuplicateFixPreviewDialog(object):
    def __init__(self, preview_items, owner_hwnd=None):
        self.window = XamlReader.Parse(DUP_PREVIEW_XAML)
        _set_window_owner(self.window, owner_hwnd)
        w = self.window
        self.lbl_dup_subtitle = w.FindName("lbl_dup_subtitle")
        self.cmb_ws_priority = w.FindName("cmb_ws_priority")
        self.btn_apply_ws_rule = w.FindName("btn_apply_ws_rule")
        self.btn_dup_sel_safe = w.FindName("btn_dup_sel_safe")
        self.btn_dup_swap = w.FindName("btn_dup_swap")
        self.btn_dup_none = w.FindName("btn_dup_none")
        self.grid_preview = w.FindName("grid_preview")
        self.lbl_dup_footer = w.FindName("lbl_dup_footer")
        self.btn_dup_cancel = w.FindName("btn_dup_cancel")
        self.btn_dup_confirm = w.FindName("btn_dup_confirm")

        self.items = preview_items
        self.confirmed = False
        self.selected_delete_ids = []

        safe_cnt = sum(1 for x in preview_items if x.IsSafe)
        review_cnt = len(preview_items) - safe_cnt
        self.lbl_dup_subtitle.Text = (
            u"วิเคราะห์ทั้งหมด {0} จุด: ผ่านตรวจปลอดภัย 100% (Safe) {1} จุด • "
            u"มีข้อควรระวัง (Review) {2} จุด"
        ).format(len(preview_items), safe_cnt, review_cnt)

        # Populate Workset Priority dropdown with worksets involved in multi-workset conflicts
        conflict_ws = set()
        for item in preview_items:
            wss = set(x["workset"] for x in item.AllInfos if x["workset"] != u"-")
            if len(wss) > 1:
                conflict_ws |= wss
        if conflict_ws:
            for ws in sorted(conflict_ws):
                self.cmb_ws_priority.Items.Add(ws)
            self.cmb_ws_priority.SelectedIndex = 0
        else:
            self.cmb_ws_priority.Items.Add(u"(ไม่มีคู่ที่ต่าง Workset)")
            self.cmb_ws_priority.SelectedIndex = 0
            self.cmb_ws_priority.IsEnabled = False
            self.btn_apply_ws_rule.IsEnabled = False
            self.btn_apply_ws_rule.Opacity = 0.5

        self.grid_preview.ItemsSource = self.items
        try:
            from System.Windows.Controls.Primitives import ButtonBase
            self.grid_preview.AddHandler(
                ButtonBase.ClickEvent,
                System.Windows.RoutedEventHandler(lambda s, e: self._update_footer())
            )
        except Exception:
            pass

        self.btn_apply_ws_rule.Click += self.on_apply_ws_rule
        self.btn_dup_sel_safe.Click += self.on_sel_safe
        self.btn_dup_swap.Click += self.on_swap
        self.btn_dup_none.Click += self.on_none
        self.btn_dup_cancel.Click += self.on_cancel
        self.btn_dup_confirm.Click += self.on_confirm
        self._update_footer()

    def ShowDialog(self):
        return self.window.ShowDialog()

    def _update_footer(self):
        checked = [x for x in self.items if x.IsChecked and x.CanFix]
        del_total = sum(len(x.get_delete_ids()) for x in checked)
        risky_checked = sum(1 for x in checked if not x.IsSafe)
        warn_suffix = u" (⚠️ รวมรายการ Review {0} จุด)".format(risky_checked) if risky_checked else u""
        self.lbl_dup_footer.Text = u"พร้อมลบ: {0} จุด ({1} ชิ้น){2} — Undo (Ctrl+Z) ใน Revit ได้ทันที".format(
            len(checked), del_total, warn_suffix
        )

    def on_apply_ws_rule(self, sender, args):
        ws = self.cmb_ws_priority.SelectedItem
        if not ws or unicode(ws).startswith(u"("):
            return
        ws = unicode(ws)
        applied = 0
        safe_now = 0
        for item in self.items:
            if item.apply_workset_rule(ws):
                applied += 1
                if item.IsSafe:
                    safe_now += 1
        self.grid_preview.Items.Refresh()
        self._update_footer()
        _show_info(
            u"ใช้กฎเก็บ Workset '{0}' เรียบร้อยแล้ว!\n\n"
            u"• จัดเรียงคู่ต่าง Workset จำนวน {1} จุด\n"
            u"• ผ่านตรวจ Safe (ไม่มี Tag/Pin/ขนาดต่างกัน) และติ๊กเลือกให้ทันที {2} จุด".format(ws, applied, safe_now),
            title=u"Workset Priority Rule"
        )

    def on_sel_safe(self, sender, args):
        for x in self.items:
            x.IsChecked = bool(x.IsSafe and x.CanFix)
        self.grid_preview.Items.Refresh()
        self._update_footer()

    def on_none(self, sender, args):
        for x in self.items:
            x.IsChecked = False
        self.grid_preview.Items.Refresh()
        self._update_footer()

    def on_swap(self, sender, args):
        sel = list(self.grid_preview.SelectedItems or [])
        if not sel:
            _show_info(u"กรุณาคลิกเลือกแถวที่ต้องการสลับ Keep ↔ Delete ก่อนครับ")
            return
        for x in sel:
            x.swap_keep_delete()
        self.grid_preview.Items.Refresh()
        self._update_footer()

    def on_cancel(self, sender, args):
        self.confirmed = False
        self.window.Close()

    def on_confirm(self, sender, args):
        checked = [x for x in self.items if x.IsChecked and x.CanFix]
        if not checked:
            _show_info(u"ยังไม่ได้ติ๊กเลือกรายการใดสำหรับลบครับ")
            return

        risky = [x for x in checked if not x.IsSafe]
        if risky:
            ok = _show_confirm(
                u"คุณติ๊กเลือกรายการที่มีข้อควรระวัง (Review) รวมอยู่ด้วย {0} จุด\n"
                u"ยืนยันว่าได้ตรวจสอบแล้วและต้องการลบจริงหรือไม่?".format(len(risky)),
                title=u"ยืนยันการลบรายการ Review"
            )
            if not ok:
                return

        ids = []
        seen = set()
        for x in checked:
            for eid in x.get_delete_ids():
                iv = get_id_value(eid)
                if iv not in seen:
                    seen.add(iv)
                    ids.append(eid)

        self.selected_delete_ids = ids
        self.confirmed = True
        self.window.Close()


# ---------------------------------------------------------------------------
# Dialog 2: Off-Axis Straightener Preview Dialog
# ---------------------------------------------------------------------------
OFFAXIS_PREVIEW_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="ดึงตรงชิ้นงาน Off-Axis (Assisted Off-Axis Straightener Preview)"
        Height="640" Width="1140" MinHeight="500" MinWidth="900"
        WindowStartupLocation="CenterScreen" Background="#F4F5F7" FontFamily="Segoe UI" FontSize="12">
    <Grid Margin="14">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <Border Grid.Row="0" Background="#1E40AF" CornerRadius="6" Padding="14,10" Margin="0,0,0,9">
            <StackPanel>
                <TextBlock Text="📏 เครื่องมือช่วยดึงตรงชิ้นงาน Off-Axis (Assisted Straightener — คงความยาวและระดับ Z เดิม)"
                           Foreground="White" FontSize="14.5" FontWeight="Bold"/>
                <TextBlock x:Name="lbl_oa_sub" Text="" Foreground="#DBEAFE" FontSize="11" Margin="0,3,0,0" TextWrapping="Wrap"/>
            </StackPanel>
        </Border>

        <Border Grid.Row="1" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="6" Padding="10,7" Margin="0,0,0,8">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Grid.Column="0" VerticalAlignment="Center" Foreground="#1E3A8A" FontSize="11.5" TextWrapping="Wrap"
                           Text="✅ ระบบหมุนรอบจุดกึ่งกลางในระนาบ XY เข้าหาแกน X/Y หรือแนว Grid ที่ใกล้ที่สุด (คงความยาวเดิมและระดับ Z เป๊ะ) • ติ๊กเลือกเริ่มต้นเฉพาะชิ้นที่เอียง ≤ 0.25° และปลายขยับ ≤ 5 mm"/>
                <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Center" Margin="10,0,0,0">
                    <Button x:Name="btn_oa_safe" Content="✅ เลือกเฉพาะ Safe (≤5mm)" Height="26" Padding="9,0" Margin="0,0,5,0"
                            Background="#ECFDF5" Foreground="#065F46" BorderBrush="#6EE7B7" BorderThickness="1" Cursor="Hand"/>
                    <Button x:Name="btn_oa_none" Content="☐ ยกเลิกทั้งหมด" Height="26" Padding="9,0"
                            Background="#F8FAFC" Foreground="#334155" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
                </StackPanel>
            </Grid>
        </Border>

        <Border Grid.Row="2" Background="White" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="6" Padding="2" Margin="0,0,0,10">
            <DataGrid x:Name="grid_offaxis" AutoGenerateColumns="False" CanUserAddRows="False" CanUserDeleteRows="False"
                      SelectionMode="Extended" SelectionUnit="FullRow" RowHeight="29" Background="White" BorderThickness="0"
                      HeadersVisibility="Column" GridLinesVisibility="Horizontal" HorizontalGridLinesBrush="#F1F5F9"
                      AlternatingRowBackground="#F8FAFC">
                <DataGrid.Columns>
                    <DataGridTemplateColumn Width="44" Header="แก้?">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <CheckBox IsChecked="{Binding IsChecked, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"
                                          IsEnabled="{Binding CanFix}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTemplateColumn Header="สถานะ" Width="105">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <Border Background="{Binding StatusBg}" CornerRadius="3" Padding="6,2" HorizontalAlignment="Left" VerticalAlignment="Center">
                                    <TextBlock Text="{Binding StatusText}" Foreground="{Binding StatusFg}" FontWeight="Bold" FontSize="11"/>
                                </Border>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTextColumn Header="Element ID" Binding="{Binding IdStr}" Width="92" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="หมวดหมู่ / Family" Binding="{Binding CatFam}" Width="195" IsReadOnly="True"/>
                    <DataGridTextColumn Header="ยาว (m)" Binding="{Binding LengthStr}" Width="68" IsReadOnly="True"/>
                    <DataGridTextColumn Header="เอียง (°)" Binding="{Binding AngleStr}" Width="72" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="ปลายขยับ (mm)" Binding="{Binding ShiftStr}" Width="96" IsReadOnly="True" FontWeight="Bold"/>
                    <DataGridTextColumn Header="ดึงตรงเข้าแนว" Binding="{Binding AxisLabel}" Width="125" IsReadOnly="True"/>
                    <DataGridTextColumn Header="ผลตรวจ / หมายเหตุ" Binding="{Binding Note}" Width="*" MinWidth="200" IsReadOnly="True"/>
                </DataGrid.Columns>
            </DataGrid>
        </Border>

        <Grid Grid.Row="3">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <TextBlock x:Name="lbl_oa_footer" Grid.Column="0" VerticalAlignment="Center" Foreground="#334155" FontWeight="SemiBold" FontSize="12" Text=""/>
            <StackPanel Grid.Column="1" Orientation="Horizontal">
                <Button x:Name="btn_oa_cancel" Content="ยกเลิก" Height="31" Padding="16,0" Margin="0,0,8,0"
                        Background="#E2E8F0" Foreground="#334155" BorderThickness="0" FontWeight="SemiBold" Cursor="Hand"/>
                <Button x:Name="btn_oa_confirm" Content="📏 ยืนยันดึงตรงรายการที่ติ๊ก" Height="31" Padding="16,0"
                        Background="#2563EB" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"/>
            </StackPanel>
        </Grid>
    </Grid>
</Window>
"""


class OffAxisPreviewItem(object):
    def __init__(self, info):
        self.Info = info
        self.ElementId = info["eid"]
        self.IdStr = unicode(get_id_value(info["eid"]))
        self.CatFam = info["cat_fam"]
        self.CanFix = info["can_fix"]
        self.IsSafe = info["is_safe"]
        self.IsChecked = bool(info["is_safe"] and info["can_fix"])
        self.LengthStr = u"{0:.2f}".format(info["length_m"]) if info["length_m"] > 0 else u"-"
        self.AngleStr = u"{0:.3f}°".format(info["angle_deg"]) if info["angle_deg"] > 0 else u"-"
        self.ShiftStr = u"{0:.2f} mm".format(info["shift_mm"]) if info["length_m"] > 0 else u"-"
        self.AxisLabel = info["axis_label"]
        self.Note = info["note"]

        if not self.CanFix:
            self.StatusText = u"🔒 ข้าม"
            self.StatusBg = BRUSH_BADGE_INFO_BG
            self.StatusFg = BRUSH_BADGE_INFO_FG
        elif self.IsSafe:
            self.StatusText = u"✅ Safe"
            self.StatusBg = BRUSH_BADGE_SAFE_BG
            self.StatusFg = BRUSH_BADGE_SAFE_FG
        else:
            self.StatusText = u"⚠️ Review"
            self.StatusBg = BRUSH_BADGE_REVIEW_BG
            self.StatusFg = BRUSH_BADGE_REVIEW_FG


class OffAxisFixPreviewDialog(object):
    def __init__(self, items, owner_hwnd=None):
        self.window = XamlReader.Parse(OFFAXIS_PREVIEW_XAML)
        _set_window_owner(self.window, owner_hwnd)
        w = self.window
        self.lbl_oa_sub = w.FindName("lbl_oa_sub")
        self.grid_offaxis = w.FindName("grid_offaxis")
        self.btn_oa_safe = w.FindName("btn_oa_safe")
        self.btn_oa_none = w.FindName("btn_oa_none")
        self.lbl_oa_footer = w.FindName("lbl_oa_footer")
        self.btn_oa_cancel = w.FindName("btn_oa_cancel")
        self.btn_oa_confirm = w.FindName("btn_oa_confirm")

        self.items = items
        self.confirmed = False
        self.selected_items = []

        safe_cnt = sum(1 for x in items if x.IsSafe)
        fixable_cnt = sum(1 for x in items if x.CanFix)
        self.lbl_oa_sub.Text = u"วิเคราะห์ Off-Axis ทั้งหมด {0} ชิ้น: ดึงตรงได้ {1} ชิ้น (Safe ≤ 5mm จำนวน {2} ชิ้น) • แก้ผ่าน Sketch/ข้าม {3} ชิ้น".format(
            len(items), fixable_cnt, safe_cnt, len(items) - fixable_cnt
        )

        self.grid_offaxis.ItemsSource = self.items
        try:
            from System.Windows.Controls.Primitives import ButtonBase
            self.grid_offaxis.AddHandler(
                ButtonBase.ClickEvent,
                System.Windows.RoutedEventHandler(lambda s, e: self._update_footer())
            )
        except Exception:
            pass

        self.btn_oa_safe.Click += self.on_sel_safe
        self.btn_oa_none.Click += self.on_none
        self.btn_oa_cancel.Click += self.on_cancel
        self.btn_oa_confirm.Click += self.on_confirm
        self._update_footer()

    def ShowDialog(self):
        return self.window.ShowDialog()

    def _update_footer(self):
        chosen = [x for x in self.items if x.IsChecked and x.CanFix]
        self.lbl_oa_footer.Text = u"พร้อมดึงตรง: {0} ชิ้น — สามารถ Undo (Ctrl+Z) ใน Revit ได้ทันที".format(len(chosen))

    def on_sel_safe(self, sender, args):
        for x in self.items:
            x.IsChecked = bool(x.IsSafe and x.CanFix)
        self.grid_offaxis.Items.Refresh()
        self._update_footer()

    def on_none(self, sender, args):
        for x in self.items:
            x.IsChecked = False
        self.grid_offaxis.Items.Refresh()
        self._update_footer()

    def on_cancel(self, sender, args):
        self.confirmed = False
        self.window.Close()

    def on_confirm(self, sender, args):
        chosen = [x for x in self.items if x.IsChecked and x.CanFix]
        if not chosen:
            _show_info(u"ยังไม่ได้ติ๊กเลือกรายการที่จะดึงตรงครับ")
            return
        self.selected_items = chosen
        self.confirmed = True
        self.window.Close()


# ---------------------------------------------------------------------------
# Dialog 3: Duplicate Values Preview (2 Modes: Renumber OR Clear Duplicate Marks)
# ---------------------------------------------------------------------------
MARK_PREVIEW_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="ตรวจสอบก่อนแก้ค่าซ้ำ (Duplicate Values Safety Preview)"
        Height="610" Width="1060" MinHeight="480" MinWidth="860"
        WindowStartupLocation="CenterScreen" Background="#F4F5F7" FontFamily="Segoe UI" FontSize="12">
    <Grid Margin="14">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <Border Grid.Row="0" Background="#0369A1" CornerRadius="6" Padding="14,10" Margin="0,0,0,9">
            <StackPanel>
                <TextBlock Text="🏷️ ตรวจสอบค่าเดิม → ค่าใหม่ ก่อนแก้ Duplicate Values (Collision-Free)"
                           Foreground="White" FontSize="14.5" FontWeight="Bold"/>
                <TextBlock x:Name="lbl_mark_sub" Text="" Foreground="#E0F2FE" FontSize="11" Margin="0,3,0,0" TextWrapping="Wrap"/>
            </StackPanel>
        </Border>

        <Border Grid.Row="1" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="6" Padding="10,7" Margin="0,0,0,8">
            <StackPanel>
                <StackPanel Orientation="Horizontal" Margin="0,0,0,5">
                    <TextBlock Text="โหมดการแก้:" FontWeight="Bold" Foreground="#1E293B" VerticalAlignment="Center" Margin="0,0,10,0"/>
                    <Button x:Name="btn_mode_suffix" Content="🔢 โหมด 1: ต่อท้ายเลขไม่ซ้ำ (_1, _2...)" Height="26" Padding="10,0" Margin="0,0,6,0"
                            Background="#0284C7" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"/>
                    <Button x:Name="btn_mode_clear" Content="🧹 โหมด 2: ล้างค่า Mark ที่ซ้ำให้ว่าง (เหมาะกับเสา/คานที่ใช้ Type Mark)" Height="26" Padding="10,0"
                            Background="#F1F5F9" Foreground="#334155" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
                </StackPanel>
                <TextBlock Foreground="#92400E" FontSize="11" TextWrapping="Wrap"
                           Text="⚠️ การเปลี่ยนค่า Mark/Number จะอัปเดต Tag และ Schedule ในแบบทันที • โหมดล้างค่าว่างจะใช้ได้เฉพาะพารามิเตอร์ Mark เท่านั้น (ไม่ล้าง Room/Sheet/Grid Number)"/>
            </StackPanel>
        </Border>

        <Border Grid.Row="2" Background="White" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="6" Padding="2" Margin="0,0,0,10">
            <DataGrid x:Name="grid_marks" AutoGenerateColumns="False" CanUserAddRows="False" CanUserDeleteRows="False"
                      SelectionMode="Extended" SelectionUnit="FullRow" RowHeight="29" Background="White" BorderThickness="0"
                      HeadersVisibility="Column" GridLinesVisibility="Horizontal" HorizontalGridLinesBrush="#F1F5F9"
                      AlternatingRowBackground="#F8FAFC">
                <DataGrid.Columns>
                    <DataGridTemplateColumn Width="44" Header="แก้?">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <CheckBox IsChecked="{Binding IsChecked, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"
                                          IsEnabled="{Binding CanEdit}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTextColumn Header="Element ID" Binding="{Binding ElementIdStr}" Width="100" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="Parameter" Binding="{Binding ParamName}" Width="100" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="ค่าเดิม (Old)" Binding="{Binding OldValue}" Width="130" IsReadOnly="True"/>
                    <DataGridTextColumn Header="ค่าใหม่ (New)" Binding="{Binding NewValueDisplay}" Width="150" IsReadOnly="True" FontWeight="Bold"/>
                    <DataGridTextColumn Header="หมวดหมู่ / Family" Binding="{Binding CategoryFamily}" Width="210" IsReadOnly="True"/>
                    <DataGridTextColumn Header="หมายเหตุ / สถานะ" Binding="{Binding Note}" Width="*" MinWidth="180" IsReadOnly="True"/>
                </DataGrid.Columns>
            </DataGrid>
        </Border>

        <Grid Grid.Row="3">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center">
                <Button x:Name="btn_mark_all" Content="☑ ติ๊กทั้งหมดที่แก้ได้" Height="28" Padding="10,0" Margin="0,0,6,0"
                        Background="#F8FAFC" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
                <Button x:Name="btn_mark_none" Content="☐ ยกเลิกทั้งหมด" Height="28" Padding="10,0"
                        Background="#F8FAFC" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
            </StackPanel>
            <StackPanel Grid.Column="1" Orientation="Horizontal">
                <Button x:Name="btn_mark_cancel" Content="ยกเลิก" Height="31" Padding="16,0" Margin="0,0,8,0"
                        Background="#E2E8F0" Foreground="#334155" BorderThickness="0" FontWeight="SemiBold" Cursor="Hand"/>
                <Button x:Name="btn_mark_confirm" Content="🏷️ ยืนยันแก้ไขค่าที่ติ๊ก" Height="31" Padding="16,0"
                        Background="#0284C7" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"/>
            </StackPanel>
        </Grid>
    </Grid>
</Window>
"""


class MarkPreviewItem(object):
    def __init__(self, eid, param_name, old_val, suffix_val, cat_fam, can_edit, note):
        self.ElementId = eid
        self.ElementIdStr = unicode(get_id_value(eid))
        self.ParamName = param_name
        self.OldValue = old_val
        self.SuffixValue = suffix_val
        self.NewValue = suffix_val
        self.NewValueDisplay = suffix_val
        self.CategoryFamily = cat_fam
        self.CanEdit = can_edit
        self.IsChecked = bool(can_edit)
        self.BaseNote = note
        self.Note = note

    def set_mode(self, mode):
        if not self.CanEdit:
            return
        if mode == "CLEAR" and self.ParamName.lower() == "mark":
            self.NewValue = u""
            self.NewValueDisplay = u'(ล้างเป็นค่าว่าง "")'
            self.Note = u"ล้างค่า Mark ซ้ำให้ว่าง (เหมาะกับชิ้นงานที่ใช้ Type Mark ในแบบ)"
        else:
            self.NewValue = self.SuffixValue
            self.NewValueDisplay = self.SuffixValue
            self.Note = self.BaseNote


class MarkFixPreviewDialog(object):
    def __init__(self, items, skipped_type_marks, owner_hwnd=None):
        self.window = XamlReader.Parse(MARK_PREVIEW_XAML)
        _set_window_owner(self.window, owner_hwnd)
        w = self.window
        self.lbl_mark_sub = w.FindName("lbl_mark_sub")
        self.grid_marks = w.FindName("grid_marks")
        self.btn_mode_suffix = w.FindName("btn_mode_suffix")
        self.btn_mode_clear = w.FindName("btn_mode_clear")
        self.btn_mark_all = w.FindName("btn_mark_all")
        self.btn_mark_none = w.FindName("btn_mark_none")
        self.btn_mark_cancel = w.FindName("btn_mark_cancel")
        self.btn_mark_confirm = w.FindName("btn_mark_confirm")

        self.items = items
        self.confirmed = False
        self.selected_changes = []

        editable = sum(1 for x in items if x.CanEdit)
        extra = u" • ข้าม Type Mark ซ้ำ {0} รายการ (ต้องแก้ใน Edit Type)".format(skipped_type_marks) if skipped_type_marks else u""
        self.lbl_mark_sub.Text = u"พบรายการเปลี่ยนค่า {0} ชิ้น (แก้ไขได้ {1} ชิ้น){2}".format(len(items), editable, extra)

        self.grid_marks.ItemsSource = self.items
        self.btn_mode_suffix.Click += lambda s, e: self._switch_mode("SUFFIX")
        self.btn_mode_clear.Click += lambda s, e: self._switch_mode("CLEAR")
        self.btn_mark_all.Click += self.on_all
        self.btn_mark_none.Click += self.on_none
        self.btn_mark_cancel.Click += self.on_cancel
        self.btn_mark_confirm.Click += self.on_confirm

    def ShowDialog(self):
        return self.window.ShowDialog()

    def _switch_mode(self, mode):
        for x in self.items:
            x.set_mode(mode)
        self.grid_marks.Items.Refresh()
        if mode == "SUFFIX":
            self.btn_mode_suffix.Background = make_brush("#0284C7")
            self.btn_mode_suffix.Foreground = Brushes.White
            self.btn_mode_clear.Background = BRUSH_FILTER_INACTIVE_BG
            self.btn_mode_clear.Foreground = BRUSH_FILTER_INACTIVE_FG
        else:
            self.btn_mode_clear.Background = make_brush("#0284C7")
            self.btn_mode_clear.Foreground = Brushes.White
            self.btn_mode_suffix.Background = BRUSH_FILTER_INACTIVE_BG
            self.btn_mode_suffix.Foreground = BRUSH_FILTER_INACTIVE_FG

    def on_all(self, sender, args):
        for x in self.items:
            x.IsChecked = bool(x.CanEdit)
        self.grid_marks.Items.Refresh()

    def on_none(self, sender, args):
        for x in self.items:
            x.IsChecked = False
        self.grid_marks.Items.Refresh()

    def on_cancel(self, sender, args):
        self.confirmed = False
        self.window.Close()

    def on_confirm(self, sender, args):
        chosen = [x for x in self.items if x.IsChecked and x.CanEdit]
        if not chosen:
            _show_info(u"ยังไม่ได้เลือกรายการที่จะแก้ไขครับ")
            return
        self.selected_changes = chosen
        self.confirmed = True
        self.window.Close()


# ---------------------------------------------------------------------------
# Dialog 4: Selective MEP System Calculations Manager
# ---------------------------------------------------------------------------
MEP_CALC_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="จัดการ MEP System Calculations (เลือกปิดเฉพาะระบบที่ต้องการ)"
        Height="580" Width="980" MinHeight="460" MinWidth="820"
        WindowStartupLocation="CenterScreen" Background="#F4F5F7" FontFamily="Segoe UI" FontSize="12">
    <Grid Margin="14">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <Border Grid.Row="0" Background="#B45309" CornerRadius="6" Padding="14,10" Margin="0,0,0,9">
            <StackPanel>
                <TextBlock Text="💨 จัดการการคำนวณระบบท่อ (Selective MEP System Calculations = None)"
                           Foreground="White" FontSize="14.5" FontWeight="Bold"/>
                <TextBlock Text="เลือกปิด Calculations = None เฉพาะระบบที่ไม่ต้องการคำนวณ Flow/Pressure Drop (ไม่เหมาปิดระบบแอร์/ท่อน้ำจริงทั้งโครงการ)"
                           Foreground="#FEF3C7" FontSize="11" Margin="0,3,0,0" TextWrapping="Wrap"/>
            </StackPanel>
        </Border>

        <Border Grid.Row="1" Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="6" Padding="10,7" Margin="0,0,0,8">
            <TextBlock Foreground="#991B1B" FontSize="11.5" TextWrapping="Wrap"
                       Text="⚠️ คำเตือนสำคัญ: การปรับ Calculations = None จะหยุดคำนวณ Flow/Velocity/Pressure Drop ของระบบนั้น • แนะนำเฉพาะระบบ Duct Bank / Sleeve ร้อยสายไฟ-สื่อสารใต้ดินเท่านั้น"/>
        </Border>

        <Border Grid.Row="2" Background="White" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="6" Padding="2" Margin="0,0,0,10">
            <DataGrid x:Name="grid_mep" AutoGenerateColumns="False" CanUserAddRows="False" CanUserDeleteRows="False"
                      SelectionMode="Extended" SelectionUnit="FullRow" RowHeight="29" Background="White" BorderThickness="0"
                      HeadersVisibility="Column" GridLinesVisibility="Horizontal" HorizontalGridLinesBrush="#F1F5F9"
                      AlternatingRowBackground="#F8FAFC">
                <DataGrid.Columns>
                    <DataGridTemplateColumn Width="46" Header="ปิด?">
                        <DataGridTemplateColumn.CellTemplate>
                            <DataTemplate>
                                <CheckBox IsChecked="{Binding IsChecked, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"
                                          IsEnabled="{Binding CanDisable}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                            </DataTemplate>
                        </DataGridTemplateColumn.CellTemplate>
                    </DataGridTemplateColumn>
                    <DataGridTextColumn Header="ประเภท" Binding="{Binding KindLabel}" Width="95" IsReadOnly="True" FontWeight="SemiBold"/>
                    <DataGridTextColumn Header="ชื่อ System Type" Binding="{Binding SystemName}" Width="210" IsReadOnly="True" FontWeight="Bold"/>
                    <DataGridTextColumn Header="Calc ปัจจุบัน" Binding="{Binding CurrentCalc}" Width="115" IsReadOnly="True"/>
                    <DataGridTextColumn Header="Disconnect Warnings" Binding="{Binding WarningCount}" Width="125" IsReadOnly="True"/>
                    <DataGridTextColumn Header="คำแนะนำ" Binding="{Binding Recommendation}" Width="*" MinWidth="220" IsReadOnly="True"/>
                </DataGrid.Columns>
            </DataGrid>
        </Border>

        <Grid Grid.Row="3">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center">
                <Button x:Name="btn_mep_warn_only" Content="🔌 เลือกเฉพาะระบบที่มี Disconnect" Height="28" Padding="10,0" Margin="0,0,6,0"
                        Background="#FFFBEB" Foreground="#92400E" BorderBrush="#FCD34D" BorderThickness="1" Cursor="Hand"/>
                <Button x:Name="btn_mep_none" Content="☐ ยกเลิกทั้งหมด" Height="28" Padding="10,0"
                        Background="#F8FAFC" BorderBrush="#CBD5E1" BorderThickness="1" Cursor="Hand"/>
            </StackPanel>
            <StackPanel Grid.Column="1" Orientation="Horizontal">
                <Button x:Name="btn_mep_cancel" Content="ยกเลิก" Height="31" Padding="16,0" Margin="0,0,8,0"
                        Background="#E2E8F0" Foreground="#334155" BorderThickness="0" FontWeight="SemiBold" Cursor="Hand"/>
                <Button x:Name="btn_mep_confirm" Content="💨 ปรับเป็น None เฉพาะระบบที่ติ๊ก" Height="31" Padding="16,0"
                        Background="#D97706" Foreground="White" BorderThickness="0" FontWeight="Bold" Cursor="Hand"/>
            </StackPanel>
        </Grid>
    </Grid>
</Window>
"""


class MepSystemItem(object):
    def __init__(self, eid, kind, name, current_calc_int, current_calc_str, warn_count):
        self.ElementId = eid
        self.Kind = kind
        self.KindLabel = u"Duct System" if kind == "Duct" else u"Piping System"
        self.SystemName = name
        self.CurrentCalcInt = current_calc_int
        self.CurrentCalc = current_calc_str
        self.WarningCount = warn_count
        self.CanDisable = (current_calc_int != 0)

        name_low = name.lower()
        looks_like_ductbank = any(k in name_low for k in (
            u"duct bank", u"ductbank", u"sleeve", u"ele", u"ict", u"elv",
            u"fiber", u"comm", u"mv-", u"lv-", u"telecom", u"conduit", u"power"
        ))

        if not self.CanDisable:
            self.IsChecked = False
            self.Recommendation = u"✅ ปิดอยู่แล้ว (None)"
        elif warn_count > 0 and looks_like_ductbank:
            self.IsChecked = True
            self.Recommendation = u"✅ แนะนำปิด (Duct Bank/ร้อยสาย มี Disconnect {0} จุด)".format(warn_count)
        elif warn_count > 0:
            self.IsChecked = False
            self.Recommendation = u"⚠️ มี Disconnect {0} จุด (โปรดตรวจว่าเป็นระบบคำนวณจริงหรือไม่)".format(warn_count)
        else:
            self.IsChecked = False
            self.Recommendation = u"⚪ ไม่มี Warning Disconnect (ไม่จำเป็นต้องปิด)"


class MepCalcManagerDialog(object):
    def __init__(self, sys_items, owner_hwnd=None):
        self.window = XamlReader.Parse(MEP_CALC_XAML)
        _set_window_owner(self.window, owner_hwnd)
        w = self.window
        self.grid_mep = w.FindName("grid_mep")
        self.btn_mep_warn_only = w.FindName("btn_mep_warn_only")
        self.btn_mep_none = w.FindName("btn_mep_none")
        self.btn_mep_cancel = w.FindName("btn_mep_cancel")
        self.btn_mep_confirm = w.FindName("btn_mep_confirm")

        self.items = sys_items
        self.confirmed = False
        self.selected_systems = []

        self.grid_mep.ItemsSource = self.items
        self.btn_mep_warn_only.Click += self.on_select_warn_only
        self.btn_mep_none.Click += self.on_select_none
        self.btn_mep_cancel.Click += self.on_cancel
        self.btn_mep_confirm.Click += self.on_confirm

    def ShowDialog(self):
        return self.window.ShowDialog()

    def on_select_warn_only(self, sender, args):
        for x in self.items:
            x.IsChecked = bool(x.CanDisable and x.WarningCount > 0)
        self.grid_mep.Items.Refresh()

    def on_select_none(self, sender, args):
        for x in self.items:
            x.IsChecked = False
        self.grid_mep.Items.Refresh()

    def on_cancel(self, sender, args):
        self.confirmed = False
        self.window.Close()

    def on_confirm(self, sender, args):
        chosen = [x for x in self.items if x.IsChecked and x.CanDisable]
        if not chosen:
            _show_info(u"ยังไม่ได้ติ๊กเลือกระบบท่อที่ต้องการปิด Calculations ครับ")
            return
        self.selected_systems = chosen
        self.confirmed = True
        self.window.Close()


# ---------------------------------------------------------------------------
# Main Modeless Window (Pure XamlReader + Persistent Engine — Crash-Proof!)
# ---------------------------------------------------------------------------
class WarningChkWindow(object):
    """Modeless WPF Window Controller for Safe Warning Inspection & Assisted Fix Suite."""
    def __init__(self, document, ui_document, xaml_file_name):
        self.doc = document
        self.uidoc = ui_document
        self.all_rows = []
        self.current_filter = "ALL"

        with codecs.open(xaml_file_name, "r", "utf-8") as f:
            xaml_text = f.read()
        self.window = XamlReader.Parse(xaml_text)

        self.revit_handler = WarningChkActionHandler()
        self.revit_handler.owner = self
        self.revit_event = ExternalEvent.Create(self.revit_handler)

        self._bind_controls()
        self._wire_events()

        try:
            self.owner_hwnd = ui_document.Application.MainWindowHandle if (ui_document and ui_document.Application) else None
            _set_window_owner(self.window, self.owner_hwnd)
        except Exception:
            self.owner_hwnd = None

        self.window.Closed += self.on_window_closed
        self.load_data(self.doc)

    def _bind_controls(self):
        w = self.window
        control_names = [
            'lbl_kpi_total', 'lbl_kpi_total_sub',
            'lbl_kpi_duplicates', 'lbl_kpi_dup_sub',
            'lbl_kpi_assisted', 'lbl_kpi_assisted_sub',
            'lbl_kpi_autofix', 'lbl_kpi_autofix_sub',
            'banner_status', 'banner_icon', 'banner_title', 'banner_desc',
            'txt_search', 'lbl_search_hint', 'lbl_grid_count',
            'btn_check_safe', 'btn_check_selected', 'btn_check_all', 'btn_uncheck_all',
            'btn_filter_all', 'btn_filter_safe', 'btn_filter_duplicates', 'btn_filter_offaxis',
            'btn_filter_ghost_join', 'btn_filter_duplicate_val', 'btn_filter_mep',
            'btn_filter_cad', 'btn_filter_other',
            'grid_warnings',
            'panel_inspector', 'inspector_badge', 'lbl_inspector_tag',
            'lbl_inspector_title', 'lbl_inspector_detail', 'lbl_selection_summary',
            'btn_fix_duplicates', 'btn_fix_offaxis', 'btn_fix_ghost_join',
            'btn_fix_duplicate_marks', 'btn_fix_mep_calc',
            'btn_prev_isolate', 'btn_select_revit', 'btn_isolate_3d', 'btn_next_isolate',
            'btn_copy_ids', 'btn_export_csv', 'btn_refresh', 'btn_close',
        ]
        for cname in control_names:
            setattr(self, cname, w.FindName(cname))

    def _wire_events(self):
        if self.btn_check_safe:
            self.btn_check_safe.Click += self.on_check_safe
        if self.btn_check_selected:
            self.btn_check_selected.Click += self.on_check_selected
        if self.btn_check_all:
            self.btn_check_all.Click += self.on_check_all
        if self.btn_uncheck_all:
            self.btn_uncheck_all.Click += self.on_uncheck_all

        if self.btn_filter_all:
            self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        if self.btn_filter_safe:
            self.btn_filter_safe.Click += lambda s, e: self.set_filter("SAFE")
        if self.btn_filter_duplicates:
            self.btn_filter_duplicates.Click += lambda s, e: self.set_filter("DUPLICATES")
        if self.btn_filter_offaxis:
            self.btn_filter_offaxis.Click += lambda s, e: self.set_filter("OFFAXIS")
        if self.btn_filter_ghost_join:
            self.btn_filter_ghost_join.Click += lambda s, e: self.set_filter("GHOST_JOIN")
        if self.btn_filter_duplicate_val:
            self.btn_filter_duplicate_val.Click += lambda s, e: self.set_filter("DUP_VAL")
        if self.btn_filter_mep:
            self.btn_filter_mep.Click += lambda s, e: self.set_filter("MEP")
        if self.btn_filter_cad:
            self.btn_filter_cad.Click += lambda s, e: self.set_filter("CAD")
        if self.btn_filter_other:
            self.btn_filter_other.Click += lambda s, e: self.set_filter("OTHER")

        if self.txt_search:
            self.txt_search.TextChanged += self.on_search_changed

        if self.btn_fix_duplicates:
            self.btn_fix_duplicates.Click += self.on_fix_duplicates
        if self.btn_fix_offaxis:
            self.btn_fix_offaxis.Click += self.on_fix_offaxis
        if self.btn_fix_ghost_join:
            self.btn_fix_ghost_join.Click += self.on_fix_ghost_join
        if self.btn_fix_duplicate_marks:
            self.btn_fix_duplicate_marks.Click += self.on_fix_duplicate_marks
        if self.btn_fix_mep_calc:
            self.btn_fix_mep_calc.Click += self.on_fix_mep_calc

        if self.btn_prev_isolate:
            self.btn_prev_isolate.Click += lambda s, e: self.on_step_isolate(-1)
        if self.btn_next_isolate:
            self.btn_next_isolate.Click += lambda s, e: self.on_step_isolate(1)
        if self.btn_select_revit:
            self.btn_select_revit.Click += self.on_select_in_revit
        if self.btn_isolate_3d:
            self.btn_isolate_3d.Click += self.on_isolate_3d
        if self.btn_copy_ids:
            self.btn_copy_ids.Click += self.on_copy_ids
        if self.btn_export_csv:
            self.btn_export_csv.Click += self.on_export_csv
        if self.btn_refresh:
            self.btn_refresh.Click += self.on_refresh
        if self.btn_close:
            self.btn_close.Click += self.on_close

        if self.grid_warnings:
            self.grid_warnings.MouseDoubleClick += self.on_grid_double_click
            self.grid_warnings.PreviewKeyDown += self.on_grid_key_down
            self.grid_warnings.SelectionChanged += self.on_grid_selection_changed
            try:
                from System.Windows.Controls.Primitives import ButtonBase
                self.grid_warnings.AddHandler(
                    ButtonBase.ClickEvent,
                    System.Windows.RoutedEventHandler(lambda s, e: self._update_selection_summary())
                )
            except Exception:
                pass

    def Show(self):
        self.window.Show()

    def Activate(self):
        self.window.Activate()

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

    def _update_revit_context(self, uiapp):
        try:
            act_uidoc = uiapp.ActiveUIDocument if uiapp else None
            if act_uidoc:
                self.uidoc = act_uidoc
                self.doc = act_uidoc.Document
        except Exception:
            pass

    def _get_doc(self):
        try:
            u = _get_live_uidoc()
            if u and u.Document:
                self.uidoc = u
                self.doc = u.Document
        except Exception:
            pass
        return self.doc

    def _raise_revit_action(self, action):
        if not hasattr(self, 'revit_event') or not self.revit_event or not self.revit_handler:
            return
        if self.revit_handler.action:
            return
        self.revit_handler.action = action
        try:
            req = self.revit_event.Raise()
            if req != UI.ExternalEventRequest.Accepted:
                self.revit_handler.action = None
        except Exception:
            self.revit_handler.action = None

    def _zoom_to_elements(self, elem_ids, act_doc, act_uidoc):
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
                pad = 5.0
                uiview.ZoomAndCenterRectangle(
                    XYZ(min_x - pad, min_y - pad, min_z - pad),
                    XYZ(max_x + pad, max_y + pad, max_z + pad)
                )
        except Exception:
            pass

    def load_data(self, target_doc=None):
        if not target_doc:
            target_doc = self._get_doc()
        if not target_doc:
            return
        self.all_rows = []

        try:
            for warn in target_doc.GetWarnings():
                try:
                    self.all_rows.append(WarningRow(warn, target_doc))
                except Exception as ex:
                    print("Warning CHK: Row parse error: {0}".format(ex))

            self.all_rows.sort(key=lambda r: (
                0 if (r.IsDuplicate and r.IsVerifiedSafe) else (
                    1 if r.IsDuplicate else (
                        2 if r.IsGhostJoin else (
                            3 if r.IsOffAxis else (
                                4 if r.IsDuplicateValue else (
                                    5 if r.IsMepDisconnect else (
                                        6 if r.IsCadFar else 7
                                    )
                                )
                            )
                        )
                    )
                ),
                r.CategoryGroup,
                r.Description
            ))
        except Exception as ex:
            _show_error(u"เกิดข้อผิดพลาดในการดึงข้อมูล Warnings: {0}".format(unicode(ex)))

        total_count = len(self.all_rows)
        dup_rows = [r for r in self.all_rows if r.IsDuplicate]
        dup_safe = sum(1 for r in dup_rows if r.IsVerifiedSafe)
        dup_review = len(dup_rows) - dup_safe
        ghost_join_count = sum(1 for r in self.all_rows if r.IsGhostJoin)
        offaxis_count = sum(1 for r in self.all_rows if r.IsOffAxis)
        dup_val_count = sum(1 for r in self.all_rows if r.IsDuplicateValue)
        mep_count = sum(1 for r in self.all_rows if r.IsMepDisconnect)
        cad_count = sum(1 for r in self.all_rows if r.IsCadFar)
        other_count = sum(1 for r in self.all_rows if r.IsOther)
        safe_total = sum(1 for r in self.all_rows if r.IsVerifiedSafe)
        assisted_total = offaxis_count + ghost_join_count + dup_val_count + mep_count

        # KPI Cards
        if hasattr(self, 'lbl_kpi_total'):
            self.lbl_kpi_total.Text = unicode(total_count)
        if hasattr(self, 'lbl_kpi_duplicates'):
            self.lbl_kpi_duplicates.Text = unicode(len(dup_rows))
        if hasattr(self, 'lbl_kpi_dup_sub'):
            self.lbl_kpi_dup_sub.Text = u"ปลอดภัย {0} • ต้องตรวจเอง {1}".format(dup_safe, dup_review)
        if hasattr(self, 'lbl_kpi_assisted'):
            self.lbl_kpi_assisted.Text = unicode(assisted_total)
        if hasattr(self, 'lbl_kpi_assisted_sub'):
            self.lbl_kpi_assisted_sub.Text = u"Off-Axis {0} • Unjoin {1} • Mark {2} • MEP {3}".format(
                offaxis_count, ghost_join_count, dup_val_count, mep_count
            )
        if hasattr(self, 'lbl_kpi_autofix'):
            self.lbl_kpi_autofix.Text = unicode(safe_total)

        # Filter Chip Labels
        chip_labels = [
            ('btn_filter_all',           u"ทั้งหมด ({0})".format(total_count)),
            ('btn_filter_safe',          u"✅ Safe 100% ({0})".format(safe_total)),
            ('btn_filter_duplicates',    u"👥 Duplicate ({0})".format(len(dup_rows))),
            ('btn_filter_offaxis',       u"📏 Off-Axis ({0})".format(offaxis_count)),
            ('btn_filter_ghost_join',    u"🔗 Ghost Join ({0})".format(ghost_join_count)),
            ('btn_filter_duplicate_val', u"🏷️ Dup Values ({0})".format(dup_val_count)),
            ('btn_filter_mep',           u"🔌 MEP ({0})".format(mep_count)),
            ('btn_filter_cad',           u"📐 CAD >20mi ({0})".format(cad_count)),
            ('btn_filter_other',         u"⚪ อื่นๆ ({0})".format(other_count)),
        ]
        for attr_name, text in chip_labels:
            btn = getattr(self, attr_name, None)
            if btn:
                btn.Content = text

        # Assisted Fix Button Badges
        fix_badges = [
            ('btn_fix_duplicates',      u"⚡ ลบตัวซ้ำ ({0})".format(len(dup_rows)),       bool(dup_rows)),
            ('btn_fix_offaxis',         u"📏 ดึงตรง Off-Axis ({0})".format(offaxis_count), bool(offaxis_count)),
            ('btn_fix_ghost_join',      u"🔗 Unjoin ไม่ชน ({0})".format(ghost_join_count), bool(ghost_join_count)),
            ('btn_fix_duplicate_marks', u"🏷️ แก้/ล้าง Mark ({0})".format(dup_val_count),  bool(dup_val_count)),
            ('btn_fix_mep_calc',        u"💨 จัดการ Calc ท่อ ({0})".format(mep_count),     True),
        ]
        for attr_name, text, active in fix_badges:
            btn = getattr(self, attr_name, None)
            if btn:
                btn.Content = text
                btn.Opacity = 1.0 if active else 0.5

        # Banner
        if hasattr(self, 'banner_status'):
            if total_count == 0:
                self.banner_status.Background = BRUSH_BANNER_OK_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_OK_BORDER
                self.banner_icon.Text = u"✅"
                self.banner_title.Text = u"โมเดลสะอาดสมบูรณ์แบบ! ไม่พบ Warning ใดๆ ในโครงการ"
                self.banner_title.Foreground = BRUSH_BANNER_OK_TITLE
                self.banner_desc.Text = u"โครงการผ่านเกณฑ์ BIM QA/QC Model Checker ด้าน Warnings เรียบร้อยแล้ว"
                self.banner_desc.Foreground = BRUSH_BANNER_OK_DESC
            else:
                self.banner_status.Background = BRUSH_BANNER_WARN_BG
                self.banner_status.BorderBrush = BRUSH_BANNER_WARN_BORDER
                self.banner_icon.Text = u"🛡️"
                self.banner_title.Text = (
                    u"พบ {0} Warnings — Duplicate {1} (Safe {2}/Review {3}) • Off-Axis {4} • "
                    u"Ghost Join {5} • Dup Values {6} • MEP {7}"
                ).format(total_count, len(dup_rows), dup_safe, dup_review, offaxis_count, ghost_join_count, dup_val_count, mep_count)
                self.banner_title.Foreground = BRUSH_BANNER_WARN_TITLE
                self.banner_desc.Text = (
                    u"เลือกใช้เครื่องมือช่วยแก้แถวด้านล่าง (มีหน้าต่าง Preview ทุกตัว) หรือกด 'ถัดไป & Isolate ▶' "
                    u"เพื่อเดินไล่ซูมแก้รายการที่ต้องทำเองทีละจุดได้อย่างรวดเร็ว"
                )
                self.banner_desc.Foreground = BRUSH_BANNER_WARN_DESC

        self.apply_filter()

    def set_filter(self, filter_name):
        self.current_filter = filter_name
        btn_map = {
            "ALL":        getattr(self, 'btn_filter_all', None),
            "SAFE":       getattr(self, 'btn_filter_safe', None),
            "DUPLICATES": getattr(self, 'btn_filter_duplicates', None),
            "OFFAXIS":    getattr(self, 'btn_filter_offaxis', None),
            "GHOST_JOIN": getattr(self, 'btn_filter_ghost_join', None),
            "DUP_VAL":    getattr(self, 'btn_filter_duplicate_val', None),
            "MEP":        getattr(self, 'btn_filter_mep', None),
            "CAD":        getattr(self, 'btn_filter_cad', None),
            "OTHER":      getattr(self, 'btn_filter_other', None),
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
        if hasattr(self, 'lbl_search_hint'):
            query = self.txt_search.Text.strip()
            self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if query else WpfVisibility.Visible
        self.apply_filter()

    def apply_filter(self):
        query = self.txt_search.Text.strip().lower() if (hasattr(self, 'txt_search') and self.txt_search.Text) else ""
        filtered = []
        for r in self.all_rows:
            if self.current_filter == "SAFE" and not r.IsVerifiedSafe:
                continue
            elif self.current_filter == "DUPLICATES" and not r.IsDuplicate:
                continue
            elif self.current_filter == "OFFAXIS" and not r.IsOffAxis:
                continue
            elif self.current_filter == "GHOST_JOIN" and not r.IsGhostJoin:
                continue
            elif self.current_filter == "DUP_VAL" and not r.IsDuplicateValue:
                continue
            elif self.current_filter == "MEP" and not r.IsMepDisconnect:
                continue
            elif self.current_filter == "CAD" and not r.IsCadFar:
                continue
            elif self.current_filter == "OTHER" and not r.IsOther:
                continue
            if query and query not in r.SearchIndex:
                continue
            filtered.append(r)

        if hasattr(self, 'grid_warnings'):
            self.grid_warnings.ItemsSource = filtered
        if hasattr(self, 'lbl_grid_count'):
            self.lbl_grid_count.Text = u"แสดง {0} / {1} รายการ".format(len(filtered), len(self.all_rows))
        self._update_selection_summary()

    def _update_selection_summary(self):
        try:
            items = self.grid_warnings.ItemsSource or []
            checked_cnt = sum(1 for r in items if getattr(r, "IsChecked", False))
            sel_cnt = len(list(self.grid_warnings.SelectedItems or []))
            if hasattr(self, 'lbl_selection_summary'):
                self.lbl_selection_summary.Text = u"ไฮไลต์: {0} • ติ๊ก: {1}".format(sel_cnt, checked_cnt)
        except Exception:
            pass

    def on_grid_selection_changed(self, sender, args):
        self._update_selection_summary()
        try:
            sel = list(self.grid_warnings.SelectedItems or [])
            if not sel:
                return
            r = sel[0]
            if hasattr(self, 'lbl_inspector_tag'):
                self.lbl_inspector_tag.Text = r.StatusIcon
            if hasattr(self, 'inspector_badge'):
                self.inspector_badge.Background = r.StatusBg
                self.lbl_inspector_tag.Foreground = r.StatusColor
            if hasattr(self, 'lbl_inspector_title'):
                extra = u" (+อีก {0} แถว)".format(len(sel) - 1) if len(sel) > 1 else u""
                self.lbl_inspector_title.Text = u"[{0}] {1}{2}".format(r.CategoryGroup, r.Description, extra)
            if hasattr(self, 'lbl_inspector_detail'):
                self.lbl_inspector_detail.Text = u"{0}  |  IDs: {1}  |  Workset: {2}".format(
                    r.SafetyDetail, r.FailingIdsStr, r.WorksetsStr
                )
        except Exception:
            pass

    def on_check_safe(self, sender, args):
        items = self.grid_warnings.ItemsSource
        if items:
            cnt = 0
            for item in items:
                if item.IsVerifiedSafe:
                    item.IsChecked = True
                    cnt += 1
                else:
                    item.IsChecked = False
            self.grid_warnings.Items.Refresh()
            self._update_selection_summary()
            if cnt == 0:
                _show_info(u"ไม่พบรายการ Safe 100% ในหน้านี้ครับ")

    def on_check_all(self, sender, args):
        items = self.grid_warnings.ItemsSource
        if items:
            for item in items:
                item.IsChecked = True
            self.grid_warnings.Items.Refresh()
            self._update_selection_summary()

    def on_uncheck_all(self, sender, args):
        items = self.grid_warnings.ItemsSource
        if items:
            for item in items:
                item.IsChecked = False
            self.grid_warnings.Items.Refresh()
            self._update_selection_summary()

    def on_check_selected(self, sender, args):
        selected_rows = list(self.grid_warnings.SelectedItems or [])
        if not selected_rows:
            _show_info(u"กรุณาคลิกเลือกแถวในตารางก่อนครับ")
            return
        for r in selected_rows:
            r.IsChecked = True
        self.grid_warnings.Items.Refresh()
        self._update_selection_summary()

    def on_grid_key_down(self, sender, args):
        try:
            from System.Windows.Input import Key
            if args.Key == Key.Space:
                selected_rows = list(self.grid_warnings.SelectedItems or [])
                if selected_rows:
                    any_unchecked = any(not getattr(r, 'IsChecked', False) for r in selected_rows)
                    for r in selected_rows:
                        r.IsChecked = any_unchecked
                    self.grid_warnings.Items.Refresh()
                    self._update_selection_summary()
                    args.Handled = True
        except Exception:
            pass

    def get_selected_or_checked_rows(self):
        items = self.grid_warnings.ItemsSource or []
        checked = [r for r in items if getattr(r, "IsChecked", False)]
        selected_grid = list(self.grid_warnings.SelectedItems or [])
        if len(selected_grid) > 1:
            combined = list(selected_grid)
            for r in checked:
                if r not in combined:
                    combined.append(r)
            return combined
        if checked:
            return checked
        if selected_grid:
            return selected_grid
        return []

    def on_grid_double_click(self, sender, args):
        self.on_select_in_revit(sender, args)

    # -----------------------------------------------------------------------
    # ASSISTED FIX 1: Duplicate Instances (+ Workset Priority Rule)
    # -----------------------------------------------------------------------
    def on_fix_duplicates(self, sender, args):
        target_doc = self._get_doc()
        if not target_doc:
            return

        items = self.grid_warnings.ItemsSource or []
        checked_dups = [r for r in items if getattr(r, "IsChecked", False) and r.IsDuplicate]
        selected_dups = [r for r in list(self.grid_warnings.SelectedItems or []) if getattr(r, "IsDuplicate", False)]

        targets = []
        seen = set()
        for r in (checked_dups + selected_dups):
            if id(r) not in seen:
                seen.add(id(r))
                targets.append(r)

        all_dups = [r for r in self.all_rows if r.IsDuplicate]
        if not all_dups:
            _show_info(u"ไม่พบ Warning ประเภท Duplicate Instances ในโมเดลนี้ครับ")
            return
        if not targets:
            targets = all_dups

        preview_items = []
        for r in targets:
            audit = analyze_duplicate_group(r.FailingElementIds, target_doc)
            if audit["keep"] and audit["deletes"]:
                preview_items.append(DuplicatePreviewItem(r, audit))

        if not preview_items:
            _show_info(u"ไม่พบคู่ซ้ำที่ลบได้ (กรุณากด Refresh)")
            return

        preview_items.sort(key=lambda x: (0 if x.IsSafe else (1 if x.CanFix else 2), x.KeepSummary))

        dlg = DuplicateFixPreviewDialog(preview_items, owner_hwnd=self.owner_hwnd)
        dlg.ShowDialog()
        if not dlg.confirmed or not dlg.selected_delete_ids:
            return

        ids_to_delete = list(dlg.selected_delete_ids)

        def _do_fix_dups(uiapp):
            self._update_revit_context(uiapp)
            act_doc = self.doc
            if not act_doc:
                return
            deleted_count = 0
            failed_count = 0
            t = Transaction(act_doc, "Warning CHK - Safe Delete Duplicates")
            try:
                t.Start()
                for eid in ids_to_delete:
                    try:
                        el = act_doc.GetElement(eid)
                        if not el:
                            continue
                        if getattr(el, "Pinned", False):
                            el.Pinned = False
                        act_doc.Delete(eid)
                        deleted_count += 1
                    except Exception:
                        failed_count += 1
                t.Commit()

                msg = u"ลบวัตถุซ้อนทับสำเร็จเรียบร้อยจำนวน {0} ชิ้น!".format(deleted_count)
                if failed_count:
                    msg += u"\n(ข้าม {0} ชิ้นที่ไม่สามารถลบได้ เช่น อยู่ใน Group หรือถูก Lock)".format(failed_count)
                msg += u"\n\n💡 สามารถกด Ctrl+Z (Undo) ใน Revit ได้ทันที"
                _show_info(msg, title=u"Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                if t.HasStarted():
                    t.RollBack()
                _show_error(u"เกิดข้อผิดพลาดในการลบวัตถุ: {0}".format(unicode(ex)))

        self._raise_revit_action(_do_fix_dups)

    # -----------------------------------------------------------------------
    # ASSISTED FIX 2: Off-Axis Straightener (Snap to X / Y / Project Grid)
    # -----------------------------------------------------------------------
    def on_fix_offaxis(self, sender, args):
        target_doc = self._get_doc()
        if not target_doc:
            return

        items = self.grid_warnings.ItemsSource or []
        checked = [r for r in items if getattr(r, "IsChecked", False) and r.IsOffAxis]
        selected = [r for r in list(self.grid_warnings.SelectedItems or []) if getattr(r, "IsOffAxis", False)]

        targets = []
        seen = set()
        for r in (checked + selected):
            if id(r) not in seen:
                seen.add(id(r))
                targets.append(r)

        if not targets:
            targets = [r for r in self.all_rows if r.IsOffAxis]
        if not targets:
            _show_info(u"ไม่พบ Warning ประเภท Off-Axis ในโมเดลนี้ครับ")
            return

        ref_axes = collect_reference_axes(target_doc)
        preview_items = []
        seen_eids = set()
        for r in targets:
            for eid in r.FailingElementIds:
                iv = get_id_value(eid)
                if iv in seen_eids:
                    continue
                seen_eids.add(iv)
                el = target_doc.GetElement(eid)
                if not el:
                    continue
                info = analyze_offaxis_element(el, target_doc, ref_axes)
                preview_items.append(OffAxisPreviewItem(info))

        if not preview_items:
            _show_info(u"ไม่พบชิ้นงาน Off-Axis ในโมเดลปัจจุบัน")
            return

        preview_items.sort(key=lambda x: (0 if x.IsSafe else (1 if x.CanFix else 2), x.Info["shift_mm"]))

        dlg = OffAxisFixPreviewDialog(preview_items, owner_hwnd=self.owner_hwnd)
        dlg.ShowDialog()
        if not dlg.confirmed or not dlg.selected_items:
            return

        fix_specs = [x.Info for x in dlg.selected_items]

        def _do_fix_offaxis(uiapp):
            self._update_revit_context(uiapp)
            act_doc = self.doc
            if not act_doc:
                return
            fixed_count = 0
            failed_count = 0
            t = Transaction(act_doc, "Warning CHK - Straighten Off-Axis Elements")
            try:
                t.Start()
                for info in fix_specs:
                    try:
                        el = act_doc.GetElement(info["eid"])
                        if not el:
                            continue
                        was_pinned = bool(getattr(el, "Pinned", False))
                        if was_pinned:
                            el.Pinned = False

                        done = False
                        if info["mode"] == "location_curve":
                            try:
                                el.Location.Curve = Line.CreateBound(info["new_p0"], info["new_p1"])
                                done = True
                            except Exception:
                                done = False

                        if not done:
                            mid = info["mid"]
                            axis_line = Line.CreateBound(
                                XYZ(mid.X, mid.Y, mid.Z),
                                XYZ(mid.X, mid.Y, mid.Z + 10.0)
                            )
                            ElementTransformUtils.RotateElement(act_doc, el.Id, axis_line, info["delta_rad"])
                            done = True

                        if was_pinned:
                            try:
                                el.Pinned = True
                            except Exception:
                                pass

                        if done:
                            fixed_count += 1
                    except Exception:
                        failed_count += 1
                t.Commit()

                msg = u"ดึงตรงชิ้นงาน Off-Axis สำเร็จเรียบร้อยจำนวน {0} ชิ้น!".format(fixed_count)
                if failed_count:
                    msg += u"\n(ข้าม {0} ชิ้นที่ติดข้อจำกัดของ Revit เช่น Constrained / Joined)".format(failed_count)
                msg += u"\n\n💡 หากต้องการย้อนกลับสามารถกด Ctrl+Z (Undo) ใน Revit ได้ทันที"
                _show_info(msg, title=u"Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                if t.HasStarted():
                    t.RollBack()
                _show_error(u"เกิดข้อผิดพลาดในการดึงตรง Off-Axis: {0}".format(unicode(ex)))

        self._raise_revit_action(_do_fix_offaxis)

    # -----------------------------------------------------------------------
    # ASSISTED FIX 3: Ghost Join Cleaner (100% Safe Unjoin)
    # -----------------------------------------------------------------------
    def on_fix_ghost_join(self, sender, args):
        """Safely unjoin elements that are joined but no longer intersect (zero geometry impact)."""
        target_doc = self._get_doc()
        if not target_doc:
            return

        items = self.grid_warnings.ItemsSource or []
        checked = [r for r in items if getattr(r, "IsChecked", False) and r.IsGhostJoin]
        selected = [r for r in list(self.grid_warnings.SelectedItems or []) if getattr(r, "IsGhostJoin", False)]

        targets = []
        seen = set()
        for r in (checked + selected):
            if id(r) not in seen:
                seen.add(id(r))
                targets.append(r)

        if not targets:
            targets = [r for r in self.all_rows if r.IsGhostJoin]
        if not targets:
            _show_info(u"ไม่พบ Warning ประเภท 'Elements are joined but do not intersect' ในโมเดลนี้ครับ")
            return

        pairs_to_unjoin = []
        seen_pairs = set()
        for r in targets:
            fids = r.FailingElementIds
            for i in range(len(fids)):
                for j in range(i + 1, len(fids)):
                    e1 = target_doc.GetElement(fids[i])
                    e2 = target_doc.GetElement(fids[j])
                    if not e1 or not e2:
                        continue
                    if is_owned_by_other_user(e1.Id, target_doc) or is_owned_by_other_user(e2.Id, target_doc):
                        continue
                    g1 = getattr(e1, "GroupId", ElementId.InvalidElementId)
                    g2 = getattr(e2, "GroupId", ElementId.InvalidElementId)
                    if (g1 and g1 != ElementId.InvalidElementId) or (g2 and g2 != ElementId.InvalidElementId):
                        continue
                    try:
                        if JoinGeometryUtils.AreElementsJoined(target_doc, e1, e2):
                            key = tuple(sorted((get_id_value(e1.Id), get_id_value(e2.Id))))
                            if key not in seen_pairs:
                                seen_pairs.add(key)
                                pairs_to_unjoin.append((e1.Id, e2.Id))
                    except Exception:
                        pass

        if not pairs_to_unjoin:
            _show_info(u"ไม่พบคู่ Join ที่สามารถ Unjoin ได้ (อาจอยู่ใน Group หรือถูกแก้ไปแล้ว)")
            return

        ok = _show_confirm(
            u"พบคู่ชิ้นงานที่ Join ค้างไว้แต่ไม่ได้ตัดกันแล้วจำนวน {0} คู่\n\n"
            u"การสั่ง Unjoin ปลอดภัย 100% (ไม่ขยับ ไม่ลบ และไม่เปลี่ยนรูปทรงชิ้นงานใดๆ)\n"
            u"ต้องการ Unjoin เพื่อเคลียร์ Warning ทั้งหมดหรือไม่?".format(len(pairs_to_unjoin)),
            title=u"ยืนยัน Unjoin ชิ้นงานที่ไม่ชนกัน"
        )
        if not ok:
            return

        def _do_unjoin(uiapp):
            self._update_revit_context(uiapp)
            act_doc = self.doc
            if not act_doc:
                return
            unjoined = 0
            t = Transaction(act_doc, "Warning CHK - Unjoin Non-Intersecting Elements")
            try:
                t.Start()
                for id1, id2 in pairs_to_unjoin:
                    try:
                        el1 = act_doc.GetElement(id1)
                        el2 = act_doc.GetElement(id2)
                        if el1 and el2 and JoinGeometryUtils.AreElementsJoined(act_doc, el1, el2):
                            JoinGeometryUtils.UnjoinGeometry(act_doc, el1, el2)
                            unjoined += 1
                    except Exception:
                        pass
                t.Commit()
                _show_info(u"Unjoin สำเร็จเรียบร้อยจำนวน {0} คู่! (กด Ctrl+Z ย้อนกลับได้)".format(unjoined), title=u"Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                if t.HasStarted():
                    t.RollBack()
                _show_error(u"เกิดข้อผิดพลาดในการ Unjoin: {0}".format(unicode(ex)))

        self._raise_revit_action(_do_unjoin)

    # -----------------------------------------------------------------------
    # ASSISTED FIX 4: Duplicate Values (Renumber OR Clear Duplicate Marks)
    # -----------------------------------------------------------------------
    def on_fix_duplicate_marks(self, sender, args):
        target_doc = self._get_doc()
        if not target_doc:
            return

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
            _show_info(u"ไม่พบ Warning ประเภท Duplicate Values ในโมเดลนี้ครับ")
            return

        existing_values_cache = {}

        def get_existing_set(cat_id, param_name):
            key = (get_id_value(cat_id), param_name.lower())
            if key in existing_values_cache:
                return existing_values_cache[key]
            vals = set()
            try:
                if cat_id and cat_id != ElementId.InvalidElementId:
                    collector = FilteredElementCollector(target_doc).OfCategoryId(cat_id).WhereElementIsNotElementType()
                    for el in collector:
                        p = get_param_for_duplicate_value(el, param_name)
                        if p:
                            s = p.AsString()
                            if s:
                                vals.add(unicode(s).strip())
            except Exception:
                pass
            existing_values_cache[key] = vals
            return vals

        preview_items = []
        skipped_type_marks = 0
        seen_eids = set()

        for r in targets:
            param_name = extract_duplicate_param_name(r.Description)
            if param_name.lower() == "type mark":
                skipped_type_marks += 1
                continue

            fids = sorted(r.FailingElementIds, key=lambda x: get_id_value(x))
            if len(fids) <= 1:
                continue

            for eid in fids[1:]:
                iv = get_id_value(eid)
                if iv in seen_eids:
                    continue
                seen_eids.add(iv)

                el = target_doc.GetElement(eid)
                if not el:
                    continue

                cat_fam = u"{0} • {1}".format(get_element_category(el), get_element_family_type(el))
                gid = getattr(el, "GroupId", ElementId.InvalidElementId)
                in_group = (gid is not None and gid != ElementId.InvalidElementId)
                owned_other = is_owned_by_other_user(eid, target_doc)

                p = get_param_for_duplicate_value(el, param_name)
                if not p:
                    preview_items.append(MarkPreviewItem(
                        eid, param_name, u"-", u"-", cat_fam, False,
                        u"ไม่พบ Instance Parameter '{0}' บนวัตถุนี้".format(param_name)
                    ))
                    continue
                if p.IsReadOnly:
                    preview_items.append(MarkPreviewItem(
                        eid, param_name, unicode(p.AsString() or u""), u"-", cat_fam, False,
                        u"พารามิเตอร์ Read-Only"
                    ))
                    continue
                if in_group:
                    preview_items.append(MarkPreviewItem(
                        eid, param_name, unicode(p.AsString() or u""), u"-", cat_fam, False,
                        u"อยู่ใน Group (ข้าม)"
                    ))
                    continue
                if owned_other:
                    preview_items.append(MarkPreviewItem(
                        eid, param_name, unicode(p.AsString() or u""), u"-", cat_fam, False,
                        u"ถูก Checkout โดยคนอื่น"
                    ))
                    continue

                cur_val = unicode(p.AsString() or u"").strip()
                cat_id = el.Category.Id if el.Category else ElementId.InvalidElementId
                used_set = get_existing_set(cat_id, param_name)

                idx = 1
                while True:
                    candidate = u"{0}_{1}".format(cur_val, idx) if cur_val else u"M_{0}".format(idx)
                    if candidate not in used_set:
                        used_set.add(candidate)
                        break
                    idx += 1

                preview_items.append(MarkPreviewItem(
                    eid, param_name, cur_val, candidate, cat_fam, True,
                    u"ไม่ซ้ำกับชิ้นงานอื่นในหมวดเดียวกันทั้งโมเดล"
                ))

        if not preview_items:
            if skipped_type_marks:
                _show_info(
                    u"Warning Duplicate Values ที่พบทั้งหมด ({0} รายการ) เป็นประเภท 'Type Mark'\n"
                    u"แนะนำคลิก Select ใน Revit แล้วไปแก้ใน Edit Type ครับ".format(skipped_type_marks),
                    title=u"Warning CHK - Type Mark"
                )
            else:
                _show_info(u"ไม่พบรายการ Duplicate Values ที่แก้ไขได้ครับ")
            return

        dlg = MarkFixPreviewDialog(preview_items, skipped_type_marks, owner_hwnd=self.owner_hwnd)
        dlg.ShowDialog()
        if not dlg.confirmed or not dlg.selected_changes:
            return

        changes_to_apply = [(c.ElementId, c.ParamName, c.NewValue) for c in dlg.selected_changes]

        def _do_fix_marks(uiapp):
            self._update_revit_context(uiapp)
            act_doc = self.doc
            if not act_doc:
                return
            fixed_count = 0
            t = Transaction(act_doc, "Warning CHK - Safe Fix Duplicate Values")
            try:
                t.Start()
                for eid, pname, new_val in changes_to_apply:
                    try:
                        el = act_doc.GetElement(eid)
                        if not el:
                            continue
                        p = get_param_for_duplicate_value(el, pname)
                        if p and not p.IsReadOnly:
                            p.Set(new_val)
                            fixed_count += 1
                    except Exception:
                        pass
                t.Commit()
                _show_info(u"แก้ไขค่าพารามิเตอร์ที่ซ้ำสำเร็จจำนวน {0} รายการ! (Ctrl+Z ย้อนกลับได้)".format(fixed_count), title=u"Warning CHK สำเร็จ")
                self.load_data(act_doc)
            except Exception as ex:
                if t.HasStarted():
                    t.RollBack()
                _show_error(u"เกิดข้อผิดพลาดในการแก้ไขค่า: {0}".format(unicode(ex)))

        self._raise_revit_action(_do_fix_marks)

    # -----------------------------------------------------------------------
    # ASSISTED FIX 5: Selective MEP System Calculations Manager
    # -----------------------------------------------------------------------
    def on_fix_mep_calc(self, sender, args):
        try:
            target_doc = self._get_doc()
            if not target_doc:
                return

            warn_count_by_sys_type = {}
            for r in self.all_rows:
                if not r.IsMepDisconnect:
                    continue
                sys_types_in_row = set()
                for eid in r.FailingElementIds:
                    el = target_doc.GetElement(eid)
                    if not el:
                        continue
                    try:
                        mep_sys = None
                        if hasattr(el, "MEPSystem") and el.MEPSystem:
                            mep_sys = el.MEPSystem
                        elif el.Category and get_id_value(el.Category.Id) in (
                            int(BuiltInCategory.OST_DuctSystem),
                            int(BuiltInCategory.OST_PipingSystem)
                        ):
                            mep_sys = el
                        if mep_sys:
                            tid = mep_sys.GetTypeId()
                            if tid and tid != ElementId.InvalidElementId:
                                sys_types_in_row.add(get_id_value(tid))
                    except Exception:
                        pass
                for st_val in sys_types_in_row:
                    warn_count_by_sys_type[st_val] = warn_count_by_sys_type.get(st_val, 0) + 1

            duct_types = list(FilteredElementCollector(target_doc).OfCategory(
                BuiltInCategory.OST_DuctSystem).WhereElementIsElementType().ToElements())
            pipe_types = list(FilteredElementCollector(target_doc).OfCategory(
                BuiltInCategory.OST_PipingSystem).WhereElementIsElementType().ToElements())

            sys_items = []
            for kind, col, bip in (
                ("Duct", duct_types, BuiltInParameter.RBS_DUCT_SYSTEM_CALCULATION_PARAM),
                ("Pipe", pipe_types, BuiltInParameter.RBS_PIPING_SYSTEM_CALCULATION_PARAM),
            ):
                for st in col:
                    try:
                        p = st.get_Parameter(bip) or st.LookupParameter("Calculations") or st.LookupParameter(u"การคำนวณ")
                        if not p or p.IsReadOnly:
                            continue
                        cur_int = p.AsInteger()
                        cur_str = unicode(p.AsValueString() or (u"None" if cur_int == 0 else str(cur_int)))
                        wcnt = warn_count_by_sys_type.get(get_id_value(st.Id), 0)
                        sys_items.append(MepSystemItem(st.Id, kind, get_element_name(st), cur_int, cur_str, wcnt))
                    except Exception:
                        pass

            if not sys_items:
                _show_info(u"ไม่พบ Duct System หรือ Piping System ในโมเดลนี้ครับ")
                return

            sys_items.sort(key=lambda x: (-x.WarningCount, 0 if x.CanDisable else 1, x.KindLabel, x.SystemName))

            dlg = MepCalcManagerDialog(sys_items, owner_hwnd=self.owner_hwnd)
            dlg.ShowDialog()
            if not dlg.confirmed or not dlg.selected_systems:
                return

            chosen_specs = [(x.ElementId, x.Kind, x.SystemName) for x in dlg.selected_systems]

            def _do_fix_calc(uiapp):
                self._update_revit_context(uiapp)
                act_doc = self.doc
                if not act_doc:
                    return
                modified_count = 0
                t = Transaction(act_doc, "Warning CHK - Selective Disable MEP Calc")
                try:
                    t.Start()
                    for eid, kind, name in chosen_specs:
                        try:
                            el = act_doc.GetElement(eid)
                            if not el:
                                continue
                            bip = (BuiltInParameter.RBS_DUCT_SYSTEM_CALCULATION_PARAM
                                   if kind == "Duct"
                                   else BuiltInParameter.RBS_PIPING_SYSTEM_CALCULATION_PARAM)
                            param = el.get_Parameter(bip) or el.LookupParameter("Calculations") or el.LookupParameter(u"การคำนวณ")
                            if param and not param.IsReadOnly:
                                param.Set(0)
                                modified_count += 1
                            if hasattr(el, "CalculationLevel"):
                                try:
                                    el.CalculationLevel = System.Enum.ToObject(el.CalculationLevel.GetType(), 0)
                                except Exception:
                                    pass
                        except Exception:
                            pass
                    t.Commit()
                    _show_info(
                        u"ปรับค่า Calculations เป็น None สำเร็จจำนวน {0} ระบบที่เลือก! (Ctrl+Z ย้อนกลับได้)".format(modified_count),
                        title=u"Warning CHK สำเร็จ"
                    )
                    self.load_data(act_doc)
                except Exception as ex:
                    if t.HasStarted():
                        t.RollBack()
                    _show_error(u"เกิดข้อผิดพลาดในการปรับค่า Calculations: {0}".format(unicode(ex)))

            self._raise_revit_action(_do_fix_calc)
        except Exception as ex:
            _show_error(u"เกิดข้อผิดพลาดในการตรวจสอบระบบท่อ: {0}".format(unicode(ex)))

    # -----------------------------------------------------------------------
    # Guided Review Navigator (Prev / Next & Auto-Isolate)
    # -----------------------------------------------------------------------
    def on_step_isolate(self, delta):
        """Step forward/backward through the filtered warnings list and auto-isolate in Revit."""
        items = list(self.grid_warnings.ItemsSource or [])
        if not items:
            return
        cur_idx = self.grid_warnings.SelectedIndex
        if cur_idx < 0:
            new_idx = 0 if delta >= 0 else len(items) - 1
        else:
            new_idx = max(0, min(len(items) - 1, cur_idx + delta))

        target_row = items[new_idx]
        self.grid_warnings.SelectedItems.Clear()
        self.grid_warnings.SelectedIndex = new_idx
        self.grid_warnings.ScrollIntoView(target_row)
        self._isolate_rows([target_row])

    def _isolate_rows(self, rows):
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
            self._update_revit_context(uiapp)
            act_uidoc = self.uidoc
            act_doc = self.doc
            if not act_uidoc or not act_doc:
                return
            cur_view = act_doc.ActiveView
            if not cur_view:
                return
            id_list = List[ElementId](ids_to_isolate)
            try:
                act_uidoc.Selection.SetElementIds(id_list)
            except Exception:
                pass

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
                    t = Transaction(act_doc, "Warning CHK - 3D Section Box")
                    try:
                        t.Start()
                        cur_view.IsSectionBoxActive = True
                        cur_view.SetSectionBox(new_box)
                        t.Commit()
                    except Exception:
                        if t.HasStarted():
                            t.RollBack()
            else:
                t = Transaction(act_doc, "Warning CHK - Temporary Isolate")
                try:
                    t.Start()
                    cur_view.IsolateElementsTemporary(id_list)
                    t.Commit()
                except Exception:
                    if t.HasStarted():
                        t.RollBack()

            self._zoom_to_elements(ids_to_isolate, act_doc, act_uidoc)

        self._raise_revit_action(_do_isolate)

    def on_select_in_revit(self, sender, args):
        rows = self.get_selected_or_checked_rows()
        if not rows:
            _show_info(u"กรุณาคลิกเลือกหรือติ๊กแถวที่ต้องการ Select ใน Revit ครับ")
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
            return

        def _do_select(uiapp):
            self._update_revit_context(uiapp)
            act_uidoc = self.uidoc
            act_doc = self.doc
            if not act_uidoc or not act_doc:
                return
            id_list = List[ElementId](ids_to_select)
            act_uidoc.Selection.SetElementIds(id_list)
            self._zoom_to_elements(ids_to_select, act_doc, act_uidoc)

        self._raise_revit_action(_do_select)

    def on_isolate_3d(self, sender, args):
        rows = self.get_selected_or_checked_rows()
        if not rows:
            _show_info(u"กรุณาคลิกเลือกแถวที่ต้องการ Isolate ครับ")
            return
        self._isolate_rows(rows)

    def on_copy_ids(self, sender, args):
        rows = self.get_selected_or_checked_rows()
        if not rows:
            rows = self.grid_warnings.ItemsSource or []
        if not rows:
            _show_info(u"ไม่มีรายการให้คัดลอก")
            return

        unique_ids = []
        seen = set()
        for r in rows:
            for v in r.FailingIdValues:
                if v not in seen:
                    seen.add(v)
                    unique_ids.append(str(v))

        id_text = u", ".join(unique_ids)
        Clipboard.SetText(id_text)
        _show_info(
            u"คัดลอก Element IDs จำนวน {0} ชิ้นลง Clipboard เรียบร้อย!\n\n{1}\n\n"
            u"💡 นำไปวางใน Revit > Manage > Select by ID ได้ทันทีครับ".format(
                len(unique_ids), id_text[:200] + (u"..." if len(id_text) > 200 else u"")
            ),
            title=u"Warning CHK - Copy IDs"
        )

    def on_export_csv(self, sender, args):
        items = self.grid_warnings.ItemsSource
        if not items:
            _show_info(u"ไม่มีข้อมูลสำหรับส่งออก")
            return
        filepath = _save_csv_path(u"Revit_Warnings_Safety_Report.csv")
        if not filepath:
            return

        headers = [
            'Category Group', 'Safety Status', 'Verified Safe', 'Description',
            'Safety Audit & Advice', 'Element Count', 'Element IDs',
            'Revit Category', 'Family & Type', 'Workset', 'Level', 'Failure GUID',
        ]
        try:
            if sys.version_info[0] >= 3:
                with open(filepath, 'w', encoding='utf-8-sig', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    for r in items:
                        writer.writerow([
                            str(r.CategoryGroup), str(r.StatusIcon), 'YES' if r.IsVerifiedSafe else 'NO',
                            str(r.Description), str(r.SafetyDetail), str(r.ElementCount),
                            str(r.FailingIdsStr), str(r.CategoryNamesStr), str(r.FamilyTypesStr),
                            str(r.WorksetsStr), str(r.LevelsStr), str(r.FailureGuid),
                        ])
            else:
                def enc(val):
                    return val.encode('utf-8') if isinstance(val, unicode) else str(val)
                with open(filepath, 'wb') as f:
                    f.write(b'\xef\xbb\xbf')
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    for r in items:
                        writer.writerow([
                            enc(r.CategoryGroup), enc(r.StatusIcon), 'YES' if r.IsVerifiedSafe else 'NO',
                            enc(r.Description), enc(r.SafetyDetail), str(r.ElementCount),
                            enc(r.FailingIdsStr), enc(r.CategoryNamesStr), enc(r.FamilyTypesStr),
                            enc(r.WorksetsStr), enc(r.LevelsStr), enc(r.FailureGuid),
                        ])
            _show_info(u"ส่งออกรายงานเรียบร้อยที่:\n{0}".format(filepath), title=u"Warning CHK สำเร็จ")
        except Exception as ex:
            _show_error(u"เกิดข้อผิดพลาดในการบันทึกไฟล์: {0}".format(unicode(ex)))

    def on_refresh(self, sender, args):
        def _do_refresh(uiapp):
            self._update_revit_context(uiapp)
            if self.doc:
                self.load_data(self.doc)
        self._raise_revit_action(_do_refresh)

    def on_close(self, sender, args):
        self.window.Close()


def main(xaml_path=None):
    cur_uidoc = _get_live_uidoc()
    cur_doc = cur_uidoc.Document if cur_uidoc else None
    if not cur_doc:
        _show_info(u"กรุณาเปิดไฟล์โครงการ Revit ก่อนใช้งาน")
        return

    try:
        for f in list(OPEN_WARNING_CHK):
            try:
                f.Activate()
                return
            except Exception:
                try:
                    OPEN_WARNING_CHK.remove(f)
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
            _show_error(u"ไม่พบไฟล์ ui.xaml สำหรับ Warning CHK")
            return

        form = WarningChkWindow(cur_doc, cur_uidoc, xaml_path)
        OPEN_WARNING_CHK.append(form)
        form.Show()

    except Exception as ex:
        err_msg = traceback.format_exc()
        try:
            log_dir = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit')
            log_file = os.path.join(log_dir, 'warning_chk_error.log')
            with open(log_file, 'w') as f:
                f.write(err_msg)
        except Exception:
            pass
        _show_error(u"เกิดข้อผิดพลาดในการเปิด Warning CHK:\n\n{0}".format(unicode(ex)))


if __name__ == "__main__":
    main()
