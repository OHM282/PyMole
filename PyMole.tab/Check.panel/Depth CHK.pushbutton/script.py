# -*- coding: utf-8 -*-
"""
Depth CHK - Underground Duct & Conduit Burial Depth Inspector
==============================================================
Location in Revit: Check Tools Panel -> Depth CHK
Author: Permpong Taweekun (P13)
Architecture: Modeless WPF QA/QC UI + ExternalEvent + Dynamic Model Scan & Mapping

Features:
- Select Source MEP Model (e.g. sdt-ele) & Reference Surface Model (e.g. sdt-campus)
  supporting both Active Document and Revit Links with full TotalTransform alignment.
- Dynamic Scan & Map (model-agnostic): scans actual Surface Categories/Types (Road vs Other)
  and MEP Worksets + Conduit System Parameters/Values (ELV vs LV).
- Multi-point sampling along Duct & Conduit LocationCurves using Top-of-Pipe/Duct elevation.
- Thresholds (customizable):
  * Road Crossing (Duct & Conduit): >= 600 mm
  * Duct (Non-Road): >= 500 mm
  * Conduit ELV (Non-Road): >= 450 mm
  * Conduit LV (Non-Road): >= 500 mm
- Temporary Red Highlight in Revit model for failing elements (supports both Active Doc
  SetElementOverrides and Linked Elements via temporary Red DirectShape overlay).
- Focus / Zoom, 3D Section Box, Isolate Failed, Save/Load Preset JSON, Export CSV.
"""
from __future__ import print_function, division, unicode_literals

__title__ = "Depth\nCHK"
__author__ = "Permpong Taweekun (P13)"
__doc__ = """ตรวจสอบความลึกการฝัง Duct และ Conduit ใต้ดินเทียบผิวถนน/พื้นผิว
รองรับไฟล์ลิงก์แยกกัน สแกนโครงสร้างโมเดลอัตโนมัติ และขึ้นสีแดงชั่วคราวบนตัวที่ไม่ผ่านเกณฑ์"""

import os
import sys
import json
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
from System.Windows.Forms import SaveFileDialog, OpenFileDialog, DialogResult
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader

from Autodesk.Revit.DB import *  # noqa
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import revit, DB, UI, forms, script

IS_PY3 = sys.version_info[0] >= 3
try:
    unicode
except NameError:
    unicode = str

doc = revit.doc
uidoc = revit.uidoc
OPEN_FORMS = []
TEMP_MARKER = "__DEPTH_CHK_TEMP_RED__"
FEET_TO_M = 0.3048
FEET_TO_MM = 304.8
MM_TO_FEET = 1.0 / 304.8
M_TO_FEET = 1.0 / 0.3048

# Pre-cached Brushes
_bc = BrushConverter()


def make_brush(hex_str):
    try:
        b = _bc.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent


BRUSH_ERR_BG = make_brush("#FEE2E2")
BRUSH_ERR_FG = make_brush("#DC2626")
BRUSH_WARN_BG = make_brush("#FEF3C7")
BRUSH_WARN_FG = make_brush("#D97706")
BRUSH_INFO_BG = make_brush("#E0E7FF")
BRUSH_INFO_FG = make_brush("#4338CA")
BRUSH_OK_BG = make_brush("#DCFCE7")
BRUSH_OK_FG = make_brush("#16A34A")
BRUSH_GRAY_BG = make_brush("#F1F5F9")
BRUSH_GRAY_FG = make_brush("#64748B")

BRUSH_ROAD_BG = make_brush("#FEE2E2")
BRUSH_ROAD_FG = make_brush("#B91C1C")
BRUSH_OTHER_BG = make_brush("#DCFCE7")
BRUSH_OTHER_FG = make_brush("#15803D")
BRUSH_ELV_BG = make_brush("#E0F2FE")
BRUSH_ELV_FG = make_brush("#0369A1")
BRUSH_LV_BG = make_brush("#FEF3C7")
BRUSH_LV_FG = make_brush("#B45309")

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

BRUSH_BANNER_INFO_BG = make_brush("#EFF6FF")
BRUSH_BANNER_INFO_BORDER = make_brush("#BFDBFE")
BRUSH_BANNER_INFO_TITLE = make_brush("#1E40AF")
BRUSH_BANNER_INFO_DESC = make_brush("#1D4ED8")


# ======================================================================
# Compatibility & Utility Helpers (Revit 2020 - 2026+)
# ======================================================================
def get_id_val(element_id):
    if element_id is None:
        return -1
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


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


def to_text(val):
    if val is None:
        return u""
    try:
        return unicode(val)
    except Exception:
        return u""


def csv_cell(val):
    s = to_text(val)
    if IS_PY3:
        return s
    return s.encode("utf-8")


def parse_float(text, default_val):
    try:
        return float(to_text(text).strip())
    except Exception:
        return default_val


def get_param_display(elem, param_name):
    """Get clean string value of a parameter (instance first, then type)."""
    if not elem or not param_name:
        return u""
    if param_name == "<Workset>":
        try:
            ws = elem.Document.GetWorksetTable().GetWorkset(elem.WorksetId)
            return to_text(ws.Name) if ws else u""
        except Exception:
            return u""
    if param_name == "<Type Name>":
        try:
            tid = elem.GetTypeId()
            if tid and tid != ElementId.InvalidElementId:
                te = elem.Document.GetElement(tid)
                if te:
                    p = te.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
                    if p and p.HasValue:
                        return to_text(p.AsString())
                    return to_text(te.Name)
            return to_text(elem.Name)
        except Exception:
            return u""
    if param_name == "<Family : Type>":
        return get_element_type_display(elem)

    p = elem.LookupParameter(param_name)
    if (not p or not p.HasValue) and elem.GetTypeId() != ElementId.InvalidElementId:
        te = elem.Document.GetElement(elem.GetTypeId())
        if te:
            tp = te.LookupParameter(param_name)
            if tp and tp.HasValue:
                p = tp
    if p and p.HasValue:
        val = p.AsValueString()
        if val:
            return to_text(val)
        if p.StorageType == StorageType.String:
            return to_text(p.AsString())
        elif p.StorageType == StorageType.Integer:
            return to_text(p.AsInteger())
        elif p.StorageType == StorageType.Double:
            return u"{:.3f}".format(p.AsDouble())
    return u""


def get_element_type_display(elem):
    try:
        doc_ref = elem.Document
        tid = elem.GetTypeId()
        type_name = u""
        fam_name = u""
        if tid and tid != ElementId.InvalidElementId:
            te = doc_ref.GetElement(tid)
            if te:
                p_name = te.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
                type_name = to_text(p_name.AsString()) if (p_name and p_name.HasValue) else to_text(te.Name)
                p_fam = te.get_Parameter(BuiltInParameter.SYMBOL_FAMILY_NAME_PARAM)
                if p_fam and p_fam.HasValue:
                    fam_name = to_text(p_fam.AsString())
                elif hasattr(te, "FamilyName") and te.FamilyName:
                    fam_name = to_text(te.FamilyName)
        if not type_name:
            type_name = to_text(elem.Name)
        if fam_name and fam_name != type_name:
            return u"{} : {}".format(fam_name, type_name)
        return type_name
    except Exception:
        return to_text(getattr(elem, "Name", u"Unknown"))


def get_solid_fill_pattern_id(target_doc):
    try:
        for fp in FilteredElementCollector(target_doc).OfClass(FillPatternElement):
            pat = fp.GetFillPattern()
            if pat and pat.IsSolidFill:
                return fp.Id
    except Exception:
        pass
    return ElementId.InvalidElementId


# ======================================================================
# Model Discovery & Mapping Data Models
# ======================================================================
class ModelOption(object):
    def __init__(self, label, model_doc, link_inst=None):
        self.Label = to_text(label)
        self.Doc = model_doc
        self.LinkInstance = link_inst
        self.IsLink = (link_inst is not None)
        self.Transform = link_inst.GetTotalTransform() if link_inst is not None else Transform.Identity
        self.Title = to_text(model_doc.Title) if model_doc else u""

    def ToString(self):
        return self.Label

    def __str__(self):
        return self.Label

    def __unicode__(self):
        return self.Label


class SurfaceTypeItem(object):
    """Represents a scanned (Category, Type) group from the Surface/Site model."""
    ROLE_CYCLE = ("ROAD", "OTHER", "IGNORE")

    def __init__(self, cat_id_val, cat_name, type_display, count, role):
        self.CatIdVal = cat_id_val
        self.CategoryName = to_text(cat_name)
        self.TypeDisplay = to_text(type_display)
        self.Key = (cat_id_val, self.TypeDisplay)
        self.Count = int(count)
        self.Role = role  # ROAD / OTHER / IGNORE
        self._refresh_visuals()

    def _refresh_visuals(self):
        if self.Role == "ROAD":
            self.RoleDisplay = u"🛣️ ถนน (Road)"
            self.RoleBg = BRUSH_ROAD_BG
            self.RoleFg = BRUSH_ROAD_FG
        elif self.Role == "OTHER":
            self.RoleDisplay = u"🌿 พื้นผิวอื่น"
            self.RoleBg = BRUSH_OTHER_BG
            self.RoleFg = BRUSH_OTHER_FG
        else:
            self.RoleDisplay = u"🚫 ข้าม"
            self.RoleBg = BRUSH_GRAY_BG
            self.RoleFg = BRUSH_GRAY_FG

    def cycle_role(self):
        idx = self.ROLE_CYCLE.index(self.Role) if self.Role in self.ROLE_CYCLE else 0
        self.Role = self.ROLE_CYCLE[(idx + 1) % len(self.ROLE_CYCLE)]
        self._refresh_visuals()

    def set_role(self, role):
        self.Role = role
        self._refresh_visuals()


class SystemValueItem(object):
    """Represents a scanned parameter value for Conduit ELV/LV mapping."""
    ROLE_CYCLE = ("ELV", "LV", "DEFAULT", "IGNORE")

    def __init__(self, raw_val, count, role):
        self.RawValue = to_text(raw_val)
        self.ValueDisplay = self.RawValue if self.RawValue else u"<ค่าว่าง (Empty)>"
        self.Count = int(count)
        self.Role = role  # ELV / LV / DEFAULT / IGNORE
        self._refresh_visuals()

    def _refresh_visuals(self):
        if self.Role == "ELV":
            self.RoleDisplay = u"ELV (450/600)"
            self.RoleBg = BRUSH_ELV_BG
            self.RoleFg = BRUSH_ELV_FG
        elif self.Role == "LV":
            self.RoleDisplay = u"LV (500/600)"
            self.RoleBg = BRUSH_LV_BG
            self.RoleFg = BRUSH_LV_FG
        elif self.Role == "DEFAULT":
            self.RoleDisplay = u"Default (500)"
            self.RoleBg = BRUSH_WARN_BG
            self.RoleFg = BRUSH_WARN_FG
        else:
            self.RoleDisplay = u"🚫 ข้าม"
            self.RoleBg = BRUSH_GRAY_BG
            self.RoleFg = BRUSH_GRAY_FG

    def cycle_role(self):
        idx = self.ROLE_CYCLE.index(self.Role) if self.Role in self.ROLE_CYCLE else 0
        self.Role = self.ROLE_CYCLE[(idx + 1) % len(self.ROLE_CYCLE)]
        self._refresh_visuals()

    def set_role(self, role):
        self.Role = role
        self._refresh_visuals()


class DepthAuditItem(object):
    """Audit result row for one Duct or Conduit segment."""
    def __init__(self, elem_id_val, cat_name, system_role, type_size, workset_name,
                 status, surface_role, surface_name, pipe_top_z_m, surface_z_m,
                 actual_depth_mm, min_req_mm, detail_text, world_bbox, crit_world_pt):
        self.Id = to_text(elem_id_val)
        self.ElemIdVal = int(elem_id_val)
        self.CategoryName = to_text(cat_name)
        self.SystemRole = to_text(system_role)
        self.TypeSizeDisplay = to_text(type_size)
        self.WorksetName = to_text(workset_name)
        self.Status = status  # FAIL, ABOVE, NO_SURF, PASS
        self.SurfaceRole = surface_role  # ROAD, OTHER, NONE
        self.SurfaceName = to_text(surface_name)
        self.WorldBBox = world_bbox
        self.CritWorldPt = crit_world_pt

        if surface_role == "ROAD":
            self.SurfaceRoleDisplay = u"🛣️ ถนน"
        elif surface_role == "OTHER":
            self.SurfaceRoleDisplay = u"🌿 พื้นผิวอื่น"
        else:
            self.SurfaceRoleDisplay = u"❓ ไม่พบผิว"

        self.PipeTopZStr = u"{:.3f}".format(pipe_top_z_m) if pipe_top_z_m is not None else u"-"
        self.SurfaceZStr = u"{:.3f}".format(surface_z_m) if surface_z_m is not None else u"-"
        self.ActualDepthStr = u"{:.0f}".format(actual_depth_mm) if actual_depth_mm is not None else u"-"
        self.MinReqStr = u"{:.0f}".format(min_req_mm) if min_req_mm is not None else u"-"

        self.ActualDepthMm = actual_depth_mm
        self.MinReqMm = min_req_mm
        if actual_depth_mm is not None and min_req_mm is not None:
            diff = actual_depth_mm - min_req_mm
            self.DiffMm = diff
            self.DiffStr = u"{:+.0f}".format(diff)
            self.DiffFg = BRUSH_ERR_FG if diff < -0.5 else BRUSH_OK_FG
        else:
            self.DiffMm = None
            self.DiffStr = u"-"
            self.DiffFg = BRUSH_GRAY_FG

        if status == "FAIL":
            self.StatusText = u"🔴 ไม่ผ่าน"
            self.StatusBg = BRUSH_ERR_BG
            self.StatusFg = BRUSH_ERR_FG
        elif status == "ABOVE":
            self.StatusText = u"⚠️ โผล่พ้นผิว"
            self.StatusBg = BRUSH_WARN_BG
            self.StatusFg = BRUSH_WARN_FG
        elif status == "NO_SURF":
            self.StatusText = u"❓ ไม่พบผิว"
            self.StatusBg = BRUSH_INFO_BG
            self.StatusFg = BRUSH_INFO_FG
        else:
            self.StatusText = u"✅ ผ่าน"
            self.StatusBg = BRUSH_OK_BG
            self.StatusFg = BRUSH_OK_FG

        self.DetailText = to_text(detail_text)


# ======================================================================
# Heuristics for Auto-Classification (Model-Agnostic)
# ======================================================================
ROAD_KEYWORDS = (
    u"road", u"asphalt", u"pave", u"paving", u"driveway", u"street",
    u"lane", u"highway", u"carpark", u"parking", u"roadway", u"ac_",
    u"ถนน", u"ลาดยาง"
)
IGNORE_SURF_KEYWORDS = (
    u"tree", u"plant", u"shrub", u"bush", u"pole", u"lamp", u"light",
    u"sign", u"fence", u"railing", u"gate", u"bench", u"bollard",
    u"vehicle", u"car_", u"manhole", u"catch", u"curb", u"kerb",
    u"roof", u"canopy", u"building", u"bldg", u"column", u"beam",
    u"wall", u"door", u"window", u"furniture", u"equipment",
    u"เสา", u"ต้นไม้", u"รั้ว", u"อาคาร", u"หลังคา", u"ขอบทาง"
)
PRIMARY_SURFACE_CATS = set([
    u"floors", u"toposolid", u"topography", u"roads", u"site", u"pads", u"parking"
])


def auto_classify_surface(cat_name, type_display):
    c_low = to_text(cat_name).lower()
    t_low = to_text(type_display).lower()
    combined = c_low + u" " + t_low

    for kw in ROAD_KEYWORDS:
        if kw in combined:
            if u"curb" in t_low or u"kerb" in t_low or u"marking" in t_low or u"line" in t_low:
                return "IGNORE"
            return "ROAD"

    for kw in IGNORE_SURF_KEYWORDS:
        if kw in combined:
            return "IGNORE"

    if c_low in PRIMARY_SURFACE_CATS or u"floor" in c_low or u"topo" in c_low or u"road" in c_low:
        return "OTHER"

    return "IGNORE"


def auto_classify_conduit_system(val_text):
    v = to_text(val_text).lower()
    if not v:
        return "DEFAULT"
    # Check ELV / Comm / Data first (before LV substring check)
    elv_kws = (
        u"elv", u"extra low", u"extra-low", u"comm", u"ict", u"data", u"cctv",
        u"tel", u"telecom", u"fiber", u"fibre", u"fo", u"fire", u"fa",
        u"security", u"sec", u"bms", u"bas", u"access", u"pa", u"av", u"network", u"lan"
    )
    for kw in elv_kws:
        if kw in v:
            return "ELV"

    lv_kws = (
        u"lv", u"low voltage", u"low-voltage", u"power", u"pwr", u"lighting",
        u"ltg", u"mv", u"hv", u"main", u"feeder", u"elec", u"ไฟฟ้า", u"กำลัง"
    )
    for kw in lv_kws:
        if kw in v:
            return "LV"

    return "DEFAULT"


# ======================================================================
# Geometry & 2D Spatial Grid Surface Index
# ======================================================================
def extract_geometry_objects(geom_elem, solids_out, meshes_out):
    if geom_elem is None:
        return
    for g in geom_elem:
        try:
            if isinstance(g, Solid):
                if g.Faces.Size > 0 and g.Volume > 1e-7:
                    solids_out.append(g)
                elif g.Faces.Size > 0:
                    # Thin sheet solid
                    solids_out.append(g)
            elif isinstance(g, Mesh):
                if g.NumTriangles > 0:
                    meshes_out.append(g)
            elif isinstance(g, GeometryInstance):
                inst_geom = g.GetInstanceGeometry()
                extract_geometry_objects(inst_geom, solids_out, meshes_out)
        except Exception:
            pass


class SurfaceSpatialIndex(object):
    """2D XY grid hash of triangulated upward surface faces for fast vertical cover queries."""
    CELL_SIZE = 6.56168  # 2.0 meters in feet

    def __init__(self):
        self.grid = {}
        self.tri_count = 0

    def _add_triangle(self, p0, p1, p2, role, label):
        x0, y0, z0 = p0.X, p0.Y, p0.Z
        x1, y1, z1 = p1.X, p1.Y, p1.Z
        x2, y2, z2 = p2.X, p2.Y, p2.Z

        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-10:
            return

        min_x = min(x0, x1, x2)
        max_x = max(x0, x1, x2)
        min_y = min(y0, y1, y2)
        max_y = max(y0, y1, y2)

        tri = (x0, y0, z0, x1, y1, z1, x2, y2, z2, min_x, max_x, min_y, max_y, denom, role, label)

        cs = self.CELL_SIZE
        gx0 = int(math.floor(min_x / cs))
        gx1 = int(math.floor(max_x / cs))
        gy0 = int(math.floor(min_y / cs))
        gy1 = int(math.floor(max_y / cs))

        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                key = (gx, gy)
                bucket = self.grid.get(key)
                if bucket is None:
                    self.grid[key] = [tri]
                else:
                    bucket.append(tri)
        self.tri_count += 1

    def add_element(self, elem, role, label, geom_opt):
        solids = []
        meshes = []
        try:
            geom = elem.get_Geometry(geom_opt)
            extract_geometry_objects(geom, solids, meshes)
        except Exception:
            return

        for s in solids:
            try:
                for face in s.Faces:
                    is_up = False
                    try:
                        if isinstance(face, PlanarFace):
                            is_up = (face.FaceNormal.Z > 0.05)
                        else:
                            uv_bb = face.GetBoundingBox()
                            uv_mid = (uv_bb.Min + uv_bb.Max) * 0.5
                            n = face.ComputeNormal(uv_mid)
                            is_up = (n.Z > 0.05)
                    except Exception:
                        is_up = True

                    if not is_up:
                        continue

                    try:
                        m = face.Triangulate()
                        if m:
                            for i in range(m.NumTriangles):
                                t = m.get_Triangle(i)
                                p0 = t.get_Vertex(0)
                                p1 = t.get_Vertex(1)
                                p2 = t.get_Vertex(2)
                                self._add_triangle(p0, p1, p2, role, label)
                    except Exception:
                        pass
            except Exception:
                pass

        for m in meshes:
            try:
                for i in range(m.NumTriangles):
                    t = m.get_Triangle(i)
                    p0 = t.get_Vertex(0)
                    p1 = t.get_Vertex(1)
                    p2 = t.get_Vertex(2)
                    # Check triangle 3D normal upward (skip vertical skirts)
                    ux, uy, uz = p1.X - p0.X, p1.Y - p0.Y, p1.Z - p0.Z
                    vx, vy, vz = p2.X - p0.X, p2.Y - p0.Y, p2.Z - p0.Z
                    nx = uy * vz - uz * vy
                    ny = uz * vx - ux * vz
                    nz = ux * vy - uy * vx
                    n_len = math.sqrt(nx * nx + ny * ny + nz * nz)
                    if n_len > 1e-9 and (abs(nz) / n_len) > 0.05:
                        self._add_triangle(p0, p1, p2, role, label)
            except Exception:
                pass

    def query_at(self, x, y, z_pipe_top, above_cutoff_ft):
        """
        Query surface elevation and role at (x, y) relative to z_pipe_top.
        Returns: (state, z_surf, role, label)
          state in ("HIT", "ABOVE_GROUND", "INDOOR_ABOVE", "NO_SURFACE")
        """
        cs = self.CELL_SIZE
        key = (int(math.floor(x / cs)), int(math.floor(y / cs)))
        bucket = self.grid.get(key)
        if not bucket:
            return ("NO_SURFACE", None, "NONE", u"")

        above_hits = []
        below_hits = []
        tol = 1e-4

        for tri in bucket:
            x0, y0, z0, x1, y1, z1, x2, y2, z2, min_x, max_x, min_y, max_y, denom, role, label = tri
            if x < min_x - tol or x > max_x + tol or y < min_y - tol or y > max_y + tol:
                continue

            a = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / denom
            if a < -1e-4 or a > 1.0001:
                continue
            b = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / denom
            if b < -1e-4 or b > 1.0001:
                continue
            c = 1.0 - a - b
            if c < -1e-4 or c > 1.0001:
                continue

            z_hit = a * z0 + b * z1 + c * z2
            if z_hit >= z_pipe_top - 1e-4:
                above_hits.append((z_hit, role, label))
            else:
                below_hits.append((z_hit, role, label))

        if above_hits:
            above_hits.sort(key=lambda h: h[0])
            z_base = above_hits[0][0]
            # Group ground/paving stack within 0.6 m (1.9685 ft) of lowest surface above pipe
            # so a Road floor modeled on top of Toposolid wins over Toposolid!
            stack_limit = z_base + 1.9685
            cluster = [h for h in above_hits if h[0] <= stack_limit]
            road_hits = [h for h in cluster if h[1] == "ROAD"]
            if road_hits:
                best = road_hits[-1]
            else:
                best = cluster[-1]
            return ("HIT", best[0], best[1], best[2])

        if below_hits:
            below_hits.sort(key=lambda h: h[0])
            best = below_hits[-1]
            above_dist = z_pipe_top - best[0]
            if above_dist > above_cutoff_ft:
                return ("INDOOR_ABOVE", best[0], best[1], best[2])
            return ("ABOVE_GROUND", best[0], best[1], best[2])

        return ("NO_SURFACE", None, "NONE", u"")


# ======================================================================
# MEP Geometry Helpers
# ======================================================================
def get_pipe_half_height_ft(elem, is_duct):
    """Get half outer height/diameter in feet for top-of-pipe elevation."""
    if is_duct:
        for bip in (BuiltInParameter.RBS_CURVE_HEIGHT_PARAM, BuiltInParameter.RBS_CURVE_DIAMETER_PARAM):
            try:
                p = elem.get_Parameter(bip)
                if p and p.HasValue and p.AsDouble() > 0:
                    return p.AsDouble() * 0.5
            except Exception:
                pass
    else:
        for bip in (BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM, BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM):
            try:
                p = elem.get_Parameter(bip)
                if p and p.HasValue and p.AsDouble() > 0:
                    return p.AsDouble() * 0.5
            except Exception:
                pass

    try:
        bb = elem.get_BoundingBox(None)
        if bb:
            return max(0.0, (bb.Max.Z - bb.Min.Z) * 0.5)
    except Exception:
        pass
    return 0.0


def get_size_display(elem, is_duct):
    try:
        p = elem.get_Parameter(BuiltInParameter.RBS_CALCULATED_SIZE)
        if p and p.HasValue and p.AsString():
            return to_text(p.AsString())
    except Exception:
        pass
    if not is_duct:
        try:
            p = elem.get_Parameter(BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
            if p and p.HasValue:
                return u"{:.0f}mm".format(p.AsDouble() * FEET_TO_MM)
        except Exception:
            pass
    return u""


def sample_curve_points(curve, step_ft):
    """Return list of XYZ points along LocationCurve in MEP local coordinates."""
    pts = []
    try:
        length = curve.Length
        if length < 1e-5:
            return [curve.GetEndPoint(0)]
        n_seg = int(math.ceil(length / max(step_ft, 0.328)))
        n_seg = max(2, min(n_seg, 80))
        for i in range(n_seg + 1):
            frac = float(i) / float(n_seg)
            pts.append(curve.Evaluate(frac, True))
    except Exception:
        try:
            p0 = curve.GetEndPoint(0)
            p1 = curve.GetEndPoint(1)
            pts = [p0, (p0 + p1) * 0.5, p1]
        except Exception:
            pass
    return pts


def transform_bbox(bb, trf):
    if bb is None:
        return None
    if trf is None or trf.IsIdentity:
        return bb
    corners = [
        XYZ(bb.Min.X, bb.Min.Y, bb.Min.Z),
        XYZ(bb.Max.X, bb.Min.Y, bb.Min.Z),
        XYZ(bb.Min.X, bb.Max.Y, bb.Min.Z),
        XYZ(bb.Max.X, bb.Max.Y, bb.Min.Z),
        XYZ(bb.Min.X, bb.Min.Y, bb.Max.Z),
        XYZ(bb.Max.X, bb.Min.Y, bb.Max.Z),
        XYZ(bb.Min.X, bb.Max.Y, bb.Max.Z),
        XYZ(bb.Max.X, bb.Max.Y, bb.Max.Z),
    ]
    xs, ys, zs = [], [], []
    for c in corners:
        tc = trf.OfPoint(c)
        xs.append(tc.X)
        ys.append(tc.Y)
        zs.append(tc.Z)
    out = BoundingBoxXYZ()
    out.Min = XYZ(min(xs), min(ys), min(zs))
    out.Max = XYZ(max(xs), max(ys), max(zs))
    return out


def build_fallback_solid_for_curve(elem, is_duct, trf):
    """Create a simple extruded prism solid in host coords if solid extraction yields nothing."""
    try:
        loc = elem.Location
        if not isinstance(loc, LocationCurve) or not loc.Curve:
            return None
        p0 = trf.OfPoint(loc.Curve.GetEndPoint(0))
        p1 = trf.OfPoint(loc.Curve.GetEndPoint(1))
        vec = p1 - p0
        length = vec.GetLength()
        if length < 1e-4:
            return None
        r = max(get_pipe_half_height_ft(elem, is_duct), 0.1)
        direction = vec.Normalize()
        up = XYZ.BasisZ if abs(direction.DotProduct(XYZ.BasisZ)) < 0.99 else XYZ.BasisX
        side = direction.CrossProduct(up).Normalize()
        ortho_up = side.CrossProduct(direction).Normalize()

        c0 = p0 + side * (-r) + ortho_up * (-r)
        c1 = p0 + side * r + ortho_up * (-r)
        c2 = p0 + side * r + ortho_up * r
        c3 = p0 + side * (-r) + ortho_up * r

        loop = CurveLoop()
        loop.Append(Line.CreateBound(c0, c1))
        loop.Append(Line.CreateBound(c1, c2))
        loop.Append(Line.CreateBound(c2, c3))
        loop.Append(Line.CreateBound(c3, c0))
        loops = List[CurveLoop]()
        loops.Add(loop)
        return GeometryCreationUtilities.CreateExtrusionGeometry(loops, direction, length)
    except Exception:
        return None


# ======================================================================
# External Event Handler
# ======================================================================
class DepthChkActionHandler(IExternalEventHandler):
    def __init__(self):
        self.action = None
        self.owner = None

    def Execute(self, ui_application):
        try:
            if self.action:
                self.action(ui_application)
        except Exception:
            forms.alert(traceback.format_exc(), title="Depth CHK Error")
        finally:
            self.action = None
            if self.owner:
                self.owner.set_busy(False)

    def GetName(self):
        return "Depth CHK Revit Action"


# ======================================================================
# Main Modeless WPF Window Controller
# ======================================================================
class DepthChkForm(object):
    def __init__(self, document, ui_document, xaml_path):
        self.doc = document
        self.uidoc = ui_document
        self.all_items = []
        self.surface_items = []
        self.filtered_surface_items = []
        self.sys_value_items = []
        self.model_options = []
        self.current_filter = "ALL"
        self.is_auditing = False
        self._suppress_scan = False

        # Tracking temporary red highlights
        self.overridden_view_id = None
        self.overridden_elem_ids = []
        self.temp_ds_ids = []

        # Scanned caches
        self.conduit_elements_cache = []
        self.duct_elements_cache = []
        self.surface_elements_by_key = {}

        with codecs.open(xaml_path, "r", "utf-8") as f:
            xaml_text = f.read()
        self.window = XamlReader.Parse(xaml_text)

        self.revit_handler = DepthChkActionHandler()
        self.revit_handler.owner = self
        self.revit_event = ExternalEvent.Create(self.revit_handler)

        self._bind_controls()
        self._wire_events()

        try:
            WindowInteropHelper(self.window).Owner = ui_document.Application.MainWindowHandle
        except Exception:
            pass

        self.populate_models()
        self.scan_selected_models()

    def _bind_controls(self):
        w = self.window
        self.cb_mep_model = w.FindName("cb_mep_model")
        self.cb_surf_model = w.FindName("cb_surf_model")
        self.btn_scan_models = w.FindName("btn_scan_models")
        self.btn_toggle_setup = w.FindName("btn_toggle_setup")
        self.btn_run_audit = w.FindName("btn_run_audit")
        self.panel_setup = w.FindName("panel_setup")

        # Setup - Surface
        self.txt_surf_search = w.FindName("txt_surf_search")
        self.btn_surf_auto = w.FindName("btn_surf_auto")
        self.btn_surf_all_road = w.FindName("btn_surf_all_road")
        self.btn_surf_all_other = w.FindName("btn_surf_all_other")
        self.grid_surface_map = w.FindName("grid_surface_map")

        # Setup - MEP & System Mapping
        self.chk_duct = w.FindName("chk_duct")
        self.chk_conduit = w.FindName("chk_conduit")
        self.cb_workset_filter = w.FindName("cb_workset_filter")
        self.cb_sys_param = w.FindName("cb_sys_param")
        self.grid_sys_map = w.FindName("grid_sys_map")

        # Setup - Thresholds & Presets
        self.txt_min_road = w.FindName("txt_min_road")
        self.txt_min_duct_other = w.FindName("txt_min_duct_other")
        self.txt_min_elv_other = w.FindName("txt_min_elv_other")
        self.txt_min_lv_other = w.FindName("txt_min_lv_other")
        self.txt_sample_step = w.FindName("txt_sample_step")
        self.txt_above_cutoff = w.FindName("txt_above_cutoff")
        self.chk_auto_red = w.FindName("chk_auto_red")
        self.btn_save_preset = w.FindName("btn_save_preset")
        self.btn_load_preset = w.FindName("btn_load_preset")

        # KPI Cards
        self.card_total = w.FindName("card_total")
        self.card_fail = w.FindName("card_fail")
        self.card_above = w.FindName("card_above")
        self.card_nosurf = w.FindName("card_nosurf")
        self.card_passed = w.FindName("card_passed")

        self.lbl_kpi_total = w.FindName("lbl_kpi_total")
        self.lbl_kpi_fail = w.FindName("lbl_kpi_fail")
        self.lbl_kpi_above = w.FindName("lbl_kpi_above")
        self.lbl_kpi_nosurf = w.FindName("lbl_kpi_nosurf")
        self.lbl_kpi_passed = w.FindName("lbl_kpi_passed")

        # Banner
        self.banner_status = w.FindName("banner_status")
        self.banner_icon = w.FindName("banner_icon")
        self.banner_title = w.FindName("banner_title")
        self.banner_desc = w.FindName("banner_desc")

        # Filters & Grid
        self.btn_filter_all = w.FindName("btn_filter_all")
        self.btn_filter_fail = w.FindName("btn_filter_fail")
        self.btn_filter_above = w.FindName("btn_filter_above")
        self.btn_filter_nosurf = w.FindName("btn_filter_nosurf")
        self.btn_filter_passed = w.FindName("btn_filter_passed")
        self.btn_filter_duct = w.FindName("btn_filter_duct")
        self.btn_filter_conduit = w.FindName("btn_filter_conduit")
        self.btn_filter_road = w.FindName("btn_filter_road")
        self.txt_search = w.FindName("txt_search")
        self.lbl_search_hint = w.FindName("lbl_search_hint")
        self.lbl_showing_count = w.FindName("lbl_showing_count")
        self.grid_results = w.FindName("grid_results")

        # Footer
        self.btn_focus = w.FindName("btn_focus")
        self.btn_section_box = w.FindName("btn_section_box")
        self.btn_apply_red = w.FindName("btn_apply_red")
        self.btn_clear_red = w.FindName("btn_clear_red")
        self.btn_isolate_fail = w.FindName("btn_isolate_fail")
        self.btn_export_csv = w.FindName("btn_export_csv")
        self.btn_close = w.FindName("btn_close")

    def _wire_events(self):
        self.btn_scan_models.Click += lambda s, e: self.scan_selected_models()
        self.btn_toggle_setup.Click += self.toggle_setup_click
        self.btn_run_audit.Click += self.run_audit_click

        self.cb_mep_model.SelectionChanged += self._on_mep_model_changed
        self.cb_surf_model.SelectionChanged += self._on_surf_model_changed
        self.cb_sys_param.SelectionChanged += self._on_sys_param_changed

        self.txt_surf_search.TextChanged += lambda s, e: self.refresh_surface_grid()
        self.btn_surf_auto.Click += self.surf_auto_click
        self.btn_surf_all_road.Click += lambda s, e: self.bulk_set_filtered_surface("ROAD")
        self.btn_surf_all_other.Click += lambda s, e: self.bulk_set_filtered_surface("OTHER")

        self.grid_surface_map.AddHandler(ButtonBase.ClickEvent, RoutedEventHandler(self.on_surface_grid_btn))
        self.grid_sys_map.AddHandler(ButtonBase.ClickEvent, RoutedEventHandler(self.on_sys_grid_btn))

        self.btn_save_preset.Click += self.save_preset_click
        self.btn_load_preset.Click += self.load_preset_click

        # KPI cards
        self.card_total.MouseLeftButtonUp += lambda s, e: self.set_filter("ALL")
        self.card_fail.MouseLeftButtonUp += lambda s, e: self.set_filter("FAIL")
        self.card_above.MouseLeftButtonUp += lambda s, e: self.set_filter("ABOVE")
        self.card_nosurf.MouseLeftButtonUp += lambda s, e: self.set_filter("NO_SURF")
        self.card_passed.MouseLeftButtonUp += lambda s, e: self.set_filter("PASSED")

        # Filter chips
        self.btn_filter_all.Click += lambda s, e: self.set_filter("ALL")
        self.btn_filter_fail.Click += lambda s, e: self.set_filter("FAIL")
        self.btn_filter_above.Click += lambda s, e: self.set_filter("ABOVE")
        self.btn_filter_nosurf.Click += lambda s, e: self.set_filter("NO_SURF")
        self.btn_filter_passed.Click += lambda s, e: self.set_filter("PASSED")
        self.btn_filter_duct.Click += lambda s, e: self.set_filter("DUCT")
        self.btn_filter_conduit.Click += lambda s, e: self.set_filter("CONDUIT")
        self.btn_filter_road.Click += lambda s, e: self.set_filter("ROAD")

        self.txt_search.TextChanged += self.search_changed

        # Results Grid
        self.grid_results.AddHandler(ButtonBase.ClickEvent, RoutedEventHandler(self.on_results_grid_btn))
        self.grid_results.MouseDoubleClick += self.results_double_click

        # Footer buttons
        self.btn_focus.Click += self.focus_selected_click
        self.btn_section_box.Click += self.section_box_click
        self.btn_apply_red.Click += self.apply_red_click
        self.btn_clear_red.Click += self.clear_red_click
        self.btn_isolate_fail.Click += self.isolate_fail_click
        self.btn_export_csv.Click += self.export_csv_click
        self.btn_close.Click += lambda s, e: self.window.Close()

        self.window.Closed += self.on_closed

    def show(self):
        self.window.Show()

    def set_busy(self, is_busy):
        pass

    def on_closed(self, sender, args):
        try:
            if self.revit_handler:
                self.revit_handler.action = None
                self.revit_handler.owner = None
            self.revit_event = None
        except Exception:
            pass
        if self in OPEN_FORMS:
            OPEN_FORMS.remove(self)

    def _update_revit_context(self, ui_application):
        active_uidoc = ui_application.ActiveUIDocument
        if active_uidoc:
            self.uidoc = active_uidoc
            self.doc = active_uidoc.Document

    def _raise_revit_action(self, action):
        if self.revit_handler.action:
            forms.alert(u"ระบบกำลังทำงานคำสั่งก่อนหน้าอยู่ กรุณารอสักครู่แล้วลองใหม่ครับ", title="Depth CHK")
            return
        self.revit_handler.action = action
        self.set_busy(True)
        req = self.revit_event.Raise()
        try:
            if req != UI.ExternalEventRequest.Accepted:
                self.revit_handler.action = None
                self.set_busy(False)
                forms.alert(
                    u"Revit ยังไม่พร้อมรับคำสั่ง (สถานะ: {})\n"
                    u"กรุณากด ESC เพื่อออกจากคำสั่งที่ค้างอยู่ในหน้าจอ Revit แล้วกดใหม่อีกครั้งครับ".format(to_text(req)),
                    title="Depth CHK"
                )
        except Exception:
            pass

    def _on_mep_model_changed(self, sender, e):
        if not self._suppress_scan:
            self.scan_mep_model()

    def _on_surf_model_changed(self, sender, e):
        if not self._suppress_scan:
            self.scan_surface_model()

    def _on_sys_param_changed(self, sender, e):
        if not self._suppress_scan:
            self.scan_conduit_param_values()

    def toggle_setup_click(self, sender, e):
        if self.panel_setup.Visibility == WpfVisibility.Visible:
            self.panel_setup.Visibility = WpfVisibility.Collapsed
        else:
            self.panel_setup.Visibility = WpfVisibility.Visible

    # ------------------------------------------------------------------
    # 1. Populate & Scan Models
    # ------------------------------------------------------------------
    def populate_models(self):
        self.model_options = []
        active_opt = ModelOption(u"[Active] {}".format(self.doc.Title), self.doc, None)
        self.model_options.append(active_opt)

        raw_links = []
        title_counts = {}
        links = FilteredElementCollector(self.doc).OfClass(RevitLinkInstance).ToElements()
        for inst in links:
            try:
                ldoc = inst.GetLinkDocument()
                if ldoc:
                    t = to_text(ldoc.Title)
                    title_counts[t] = title_counts.get(t, 0) + 1
                    raw_links.append((t, ldoc, inst))
            except Exception:
                pass

        link_opts = []
        for t, ldoc, inst in raw_links:
            if title_counts.get(t, 0) > 1:
                label = u"[Link] {} ({})".format(t, inst.Name)
            else:
                label = u"[Link] {}".format(t)
            link_opts.append(ModelOption(label, ldoc, inst))
        link_opts.sort(key=lambda o: o.Label.lower())
        self.model_options.extend(link_opts)

        self._suppress_scan = True
        try:
            self.cb_mep_model.ItemsSource = self.model_options
            self.cb_surf_model.ItemsSource = self.model_options

            # Smart initial selection (prefer ele for MEP, campus/site/topo/road for Surface)
            mep_idx = 0
            surf_idx = 0
            for idx, opt in enumerate(self.model_options):
                low = opt.Label.lower()
                if mep_idx == 0 and (u"ele" in low or u"mep" in low):
                    mep_idx = idx
                if surf_idx == 0 and (u"campus" in low or u"site" in low or u"civil" in low or u"topo" in low or u"road" in low):
                    surf_idx = idx

            if surf_idx == 0 and len(self.model_options) > 1:
                surf_idx = 1 if mep_idx == 0 else 0

            self.cb_mep_model.SelectedIndex = mep_idx
            self.cb_surf_model.SelectedIndex = surf_idx
        finally:
            self._suppress_scan = False

    def scan_selected_models(self):
        self.scan_surface_model()
        self.scan_mep_model()

    def _get_selected_mep_model(self):
        return self.cb_mep_model.SelectedItem

    def _get_selected_surf_model(self):
        return self.cb_surf_model.SelectedItem

    def scan_surface_model(self):
        surf_opt = self._get_selected_surf_model()
        if not surf_opt or not surf_opt.Doc:
            return
        sdoc = surf_opt.Doc

        bics = [
            BuiltInCategory.OST_Floors,
            BuiltInCategory.OST_Topography,
            BuiltInCategory.OST_Roads,
            BuiltInCategory.OST_Site,
            BuiltInCategory.OST_GenericModel,
            BuiltInCategory.OST_StructuralFoundation,
            BuiltInCategory.OST_Parking,
            BuiltInCategory.OST_Roofs,
        ]
        for extra_name in ("OST_Toposolid", "OST_Pads"):
            ebic = getattr(BuiltInCategory, extra_name, None)
            if ebic is not None:
                bics.append(ebic)

        bic_list = List[BuiltInCategory]()
        for b in bics:
            bic_list.Add(b)

        self.surface_elements_by_key = {}
        meta = {}
        try:
            multi_filter = ElementMulticategoryFilter(bic_list)
            elems = FilteredElementCollector(sdoc).WherePasses(multi_filter).WhereElementIsNotElementType().ToElements()
            for el in elems:
                try:
                    cat = el.Category
                    if not cat:
                        continue
                    cat_id_val = get_id_val(cat.Id)
                    cat_name = to_text(cat.Name)
                    type_disp = get_element_type_display(el)
                    key = (cat_id_val, type_disp)
                    if key not in self.surface_elements_by_key:
                        self.surface_elements_by_key[key] = []
                        meta[key] = (cat_id_val, cat_name, type_disp)
                    self.surface_elements_by_key[key].append(el)
                except Exception:
                    pass
        except Exception:
            pass

        items = []
        for key, el_list in self.surface_elements_by_key.items():
            cid, cname, tdisp = meta[key]
            role = auto_classify_surface(cname, tdisp)
            items.append(SurfaceTypeItem(cid, cname, tdisp, len(el_list), role))

        role_rank = {"ROAD": 0, "OTHER": 1, "IGNORE": 2}
        items.sort(key=lambda it: (role_rank.get(it.Role, 9), it.CategoryName.lower(), it.TypeDisplay.lower()))
        self.surface_items = items
        self.refresh_surface_grid()

    def refresh_surface_grid(self):
        q = to_text(self.txt_surf_search.Text).strip().lower() if self.txt_surf_search else u""
        if q:
            self.filtered_surface_items = [
                it for it in self.surface_items
                if q in it.CategoryName.lower() or q in it.TypeDisplay.lower() or q in it.Role.lower()
            ]
        else:
            self.filtered_surface_items = list(self.surface_items)
        self.grid_surface_map.ItemsSource = self.filtered_surface_items
        self.grid_surface_map.Items.Refresh()

    def on_surface_grid_btn(self, sender, e):
        btn = self._find_button_with_tag(e.OriginalSource, "SURF_ROLE_BTN")
        if btn and hasattr(btn, "DataContext") and isinstance(btn.DataContext, SurfaceTypeItem):
            btn.DataContext.cycle_role()
            self.grid_surface_map.Items.Refresh()
            e.Handled = True

    def surf_auto_click(self, sender, e):
        for it in self.surface_items:
            it.set_role(auto_classify_surface(it.CategoryName, it.TypeDisplay))
        self.refresh_surface_grid()

    def bulk_set_filtered_surface(self, role):
        for it in self.filtered_surface_items:
            it.set_role(role)
        self.grid_surface_map.Items.Refresh()

    def scan_mep_model(self):
        mep_opt = self._get_selected_mep_model()
        if not mep_opt or not mep_opt.Doc:
            return
        mdoc = mep_opt.Doc

        self.duct_elements_cache = list(
            FilteredElementCollector(mdoc).OfCategory(BuiltInCategory.OST_DuctCurves).WhereElementIsNotElementType().ToElements()
        )
        self.conduit_elements_cache = list(
            FilteredElementCollector(mdoc).OfCategory(BuiltInCategory.OST_Conduit).WhereElementIsNotElementType().ToElements()
        )

        # Scan Worksets from elements
        ws_names = set()
        for el in self.duct_elements_cache + self.conduit_elements_cache:
            try:
                ws = mdoc.GetWorksetTable().GetWorkset(el.WorksetId)
                if ws and ws.Name:
                    ws_names.add(to_text(ws.Name))
            except Exception:
                pass

        ws_list = [u"<ทั้งหมด (All Worksets)>"] + sorted(ws_names, key=lambda x: x.lower())
        self.cb_workset_filter.ItemsSource = ws_list
        self.cb_workset_filter.SelectedIndex = 0

        # Scan Parameters available on Conduits (sample up to 250 conduits for speed)
        param_names = set([u"<Workset>", u"<Type Name>", u"<Family : Type>"])
        sample_conduits = self.conduit_elements_cache[:250]
        type_cache = {}
        for el in sample_conduits:
            try:
                for p in el.Parameters:
                    if p.HasValue and p.Definition and p.Definition.Name:
                        if p.StorageType in (StorageType.String, StorageType.Integer):
                            val = p.AsString() if p.StorageType == StorageType.String else p.AsValueString()
                            if val:
                                param_names.add(to_text(p.Definition.Name))
                tid = el.GetTypeId()
                tid_v = get_id_val(tid)
                if tid_v > 0 and tid_v not in type_cache:
                    te = mdoc.GetElement(tid)
                    type_cache[tid_v] = te
                    if te:
                        for p in te.Parameters:
                            if p.HasValue and p.Definition and p.Definition.Name:
                                if p.StorageType in (StorageType.String, StorageType.Integer):
                                    val = p.AsString() if p.StorageType == StorageType.String else p.AsValueString()
                                    if val:
                                        param_names.add(to_text(p.Definition.Name))
            except Exception:
                pass

        sorted_params = sorted(param_names, key=lambda x: x.lower())
        self.cb_sys_param.ItemsSource = sorted_params

        # Smart pick default parameter for Conduit ELV/LV
        preferred = [u"Service Type", u"System Type", u"Conduit Type", u"<Workset>", u"<Type Name>", u"Comments"]
        chosen_idx = 0
        for pref in preferred:
            for idx, pname in enumerate(sorted_params):
                if pname.lower() == pref.lower():
                    # Verify if it actually has non-empty values on conduits
                    if self._param_has_meaningful_values(sample_conduits, pname):
                        chosen_idx = idx
                        break
            if chosen_idx != 0:
                break

        self._suppress_scan = True
        try:
            self.cb_sys_param.SelectedIndex = chosen_idx
        finally:
            self._suppress_scan = False
        self.scan_conduit_param_values()

    def _param_has_meaningful_values(self, sample_elems, param_name):
        for el in sample_elems[:50]:
            v = get_param_display(el, param_name).strip()
            if v:
                return True
        return False

    def scan_conduit_param_values(self):
        param_name = self.cb_sys_param.SelectedItem
        if not param_name:
            self.sys_value_items = []
            self.grid_sys_map.ItemsSource = []
            return

        counts = {}
        for el in self.conduit_elements_cache:
            val = get_param_display(el, param_name).strip()
            counts[val] = counts.get(val, 0) + 1

        items = []
        for val, cnt in counts.items():
            role = auto_classify_conduit_system(val)
            items.append(SystemValueItem(val, cnt, role))

        items.sort(key=lambda it: (it.Role, -it.Count, it.ValueDisplay.lower()))
        self.sys_value_items = items
        self.grid_sys_map.ItemsSource = self.sys_value_items
        self.grid_sys_map.Items.Refresh()

    def on_sys_grid_btn(self, sender, e):
        btn = self._find_button_with_tag(e.OriginalSource, "SYS_ROLE_BTN")
        if btn and hasattr(btn, "DataContext") and isinstance(btn.DataContext, SystemValueItem):
            btn.DataContext.cycle_role()
            self.grid_sys_map.Items.Refresh()
            e.Handled = True

    def _find_button_with_tag(self, source, tag_name):
        try:
            cur = source
            while cur:
                if isinstance(cur, Button) and to_text(cur.Tag) == tag_name:
                    return cur
                cur = VisualTreeHelper.GetParent(cur)
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------
    # 2. Save / Load Presets (JSON)
    # ------------------------------------------------------------------
    def save_preset_click(self, sender, e):
        sfd = SaveFileDialog()
        sfd.Filter = "JSON Preset (*.json)|*.json"
        sfd.FileName = "Depth_CHK_Preset.json"
        if sfd.ShowDialog() == DialogResult.OK:
            data = {
                "thresholds": {
                    "road_mm": parse_float(self.txt_min_road.Text, 600.0),
                    "duct_other_mm": parse_float(self.txt_min_duct_other.Text, 500.0),
                    "elv_other_mm": parse_float(self.txt_min_elv_other.Text, 450.0),
                    "lv_other_mm": parse_float(self.txt_min_lv_other.Text, 500.0),
                    "sample_step_m": parse_float(self.txt_sample_step.Text, 0.5),
                    "above_cutoff_m": parse_float(self.txt_above_cutoff.Text, 1.0),
                },
                "chk_duct": bool(self.chk_duct.IsChecked),
                "chk_conduit": bool(self.chk_conduit.IsChecked),
                "workset": to_text(self.cb_workset_filter.SelectedItem),
                "sys_param": to_text(self.cb_sys_param.SelectedItem),
                "surface_roles": {
                    u"{}|{}".format(it.CategoryName, it.TypeDisplay): it.Role
                    for it in self.surface_items
                },
                "sys_roles": {
                    it.RawValue: it.Role for it in self.sys_value_items
                },
            }
            try:
                with codecs.open(sfd.FileName, "w", "utf-8") as f:
                    f.write(json.dumps(data, ensure_ascii=False, indent=2))
                forms.alert(u"บันทึก Preset เรียบร้อยแล้ว:\n{}".format(sfd.FileName), title="Save Preset")
            except Exception as ex:
                forms.alert(u"ไม่สามารถบันทึก Preset ได้: {}".format(to_text(ex)), title="Error")

    def load_preset_click(self, sender, e):
        ofd = OpenFileDialog()
        ofd.Filter = "JSON Preset (*.json)|*.json"
        if ofd.ShowDialog() == DialogResult.OK:
            try:
                with codecs.open(ofd.FileName, "r", "utf-8") as f:
                    data = json.loads(f.read())
                th = data.get("thresholds", {})
                if "road_mm" in th:
                    self.txt_min_road.Text = to_text(int(th["road_mm"]))
                if "duct_other_mm" in th:
                    self.txt_min_duct_other.Text = to_text(int(th["duct_other_mm"]))
                if "elv_other_mm" in th:
                    self.txt_min_elv_other.Text = to_text(int(th["elv_other_mm"]))
                if "lv_other_mm" in th:
                    self.txt_min_lv_other.Text = to_text(int(th["lv_other_mm"]))
                if "sample_step_m" in th:
                    self.txt_sample_step.Text = to_text(th["sample_step_m"])
                if "above_cutoff_m" in th:
                    self.txt_above_cutoff.Text = to_text(th["above_cutoff_m"])

                if "chk_duct" in data:
                    self.chk_duct.IsChecked = bool(data["chk_duct"])
                if "chk_conduit" in data:
                    self.chk_conduit.IsChecked = bool(data["chk_conduit"])

                ws = data.get("workset")
                if ws and self.cb_workset_filter.ItemsSource:
                    for idx, item in enumerate(self.cb_workset_filter.ItemsSource):
                        if to_text(item) == ws:
                            self.cb_workset_filter.SelectedIndex = idx
                            break

                sp = data.get("sys_param")
                if sp and self.cb_sys_param.ItemsSource:
                    for idx, item in enumerate(self.cb_sys_param.ItemsSource):
                        if to_text(item) == sp:
                            self.cb_sys_param.SelectedIndex = idx
                            break
                    self.scan_conduit_param_values()

                surf_roles = data.get("surface_roles", {})
                for it in self.surface_items:
                    k = u"{}|{}".format(it.CategoryName, it.TypeDisplay)
                    if k in surf_roles:
                        it.set_role(surf_roles[k])
                self.refresh_surface_grid()

                sys_roles = data.get("sys_roles", {})
                for it in self.sys_value_items:
                    if it.RawValue in sys_roles:
                        it.set_role(sys_roles[it.RawValue])
                self.grid_sys_map.Items.Refresh()

                forms.alert(u"โหลด Preset เรียบร้อยแล้ว", title="Load Preset")
            except Exception as ex:
                forms.alert(u"ไม่สามารถโหลด Preset ได้: {}".format(to_text(ex)), title="Error")

    # ------------------------------------------------------------------
    # 3. Core Audit Engine
    # ------------------------------------------------------------------
    def run_audit_click(self, sender, e):
        self._raise_revit_action(self._run_audit_in_revit)

    def _run_audit_in_revit(self, ui_application):
        self._update_revit_context(ui_application)
        if self.is_auditing:
            return
        self.is_auditing = True
        try:
            # Always clean previous temporary red highlights before auditing
            self._clear_red_highlights_tx()

            mep_opt = self._get_selected_mep_model()
            surf_opt = self._get_selected_surf_model()
            if not mep_opt or not surf_opt:
                forms.alert(u"กรุณาเลือกไฟล์ MEP และไฟล์ Surface ให้ครบก่อนครับ", title="Depth CHK")
                return

            # Parse thresholds
            min_road_mm = parse_float(self.txt_min_road.Text, 600.0)
            min_duct_other_mm = parse_float(self.txt_min_duct_other.Text, 500.0)
            min_elv_other_mm = parse_float(self.txt_min_elv_other.Text, 450.0)
            min_lv_other_mm = parse_float(self.txt_min_lv_other.Text, 500.0)
            step_m = max(0.1, parse_float(self.txt_sample_step.Text, 0.5))
            cutoff_m = max(0.05, parse_float(self.txt_above_cutoff.Text, 1.0))

            step_ft = step_m * M_TO_FEET
            cutoff_ft = cutoff_m * M_TO_FEET

            # 1. Build Surface Spatial Index in Surface Doc coordinates
            surf_index = SurfaceSpatialIndex()
            geom_opt = Options()
            geom_opt.DetailLevel = ViewDetailLevel.Medium
            geom_opt.ComputeReferences = False

            active_surf_count = 0
            for sit in self.surface_items:
                if sit.Role in ("ROAD", "OTHER"):
                    elems = self.surface_elements_by_key.get(sit.Key, [])
                    for el in elems:
                        surf_index.add_element(el, sit.Role, sit.TypeDisplay, geom_opt)
                        active_surf_count += 1

            if surf_index.tri_count == 0:
                forms.alert(
                    u"ไม่พบพื้นผิว (Road / Other Surface) ที่ถูกเลือกไว้ในไฟล์ '{}'\n"
                    u"กรุณาตรวจสอบการจับคู่พื้นผิวในช่อง '1. จำแนกพื้นผิวจากไฟล์ Site'".format(surf_opt.Label),
                    title="Depth CHK"
                )
                return

            # Coordinate Transform: MEP local -> World -> Surface local
            mep_trf = mep_opt.Transform
            surf_trf = surf_opt.Transform
            mep_to_surf = surf_trf.Inverse.Multiply(mep_trf)

            # Build System Value Map for Conduits
            sys_param = self.cb_sys_param.SelectedItem
            sys_role_map = {it.RawValue: it.Role for it in self.sys_value_items}

            ws_selected = to_text(self.cb_workset_filter.SelectedItem)
            filter_by_ws = bool(ws_selected and not ws_selected.startswith(u"<"))

            targets = []
            if self.chk_duct.IsChecked:
                for el in self.duct_elements_cache:
                    targets.append((el, True))
            if self.chk_conduit.IsChecked:
                for el in self.conduit_elements_cache:
                    targets.append((el, False))

            results = []
            mdoc = mep_opt.Doc

            for el, is_duct in targets:
                try:
                    ws_name = get_param_display(el, u"<Workset>")
                    if filter_by_ws and ws_name != ws_selected:
                        continue

                    if is_duct:
                        sys_role = "Duct"
                    else:
                        raw_sys = get_param_display(el, sys_param).strip() if sys_param else u""
                        sys_role = sys_role_map.get(raw_sys, "DEFAULT")
                        if sys_role == "IGNORE":
                            continue

                    loc = el.Location
                    if not isinstance(loc, LocationCurve) or not loc.Curve:
                        continue

                    sample_pts = sample_curve_points(loc.Curve, step_ft)
                    if not sample_pts:
                        continue

                    half_h_ft = get_pipe_half_height_ft(el, is_duct)

                    # Evaluate all sample points
                    valid_evals = []
                    indoor_count = 0
                    no_surf_count = 0

                    for p_mep in sample_pts:
                        p_surf = mep_to_surf.OfPoint(p_mep)
                        p_world = mep_trf.OfPoint(p_mep)
                        z_pipe_top_surf = p_surf.Z + half_h_ft
                        z_pipe_top_world = p_world.Z + half_h_ft

                        state, z_surf_local, s_role, s_label = surf_index.query_at(
                            p_surf.X, p_surf.Y, z_pipe_top_surf, cutoff_ft
                        )

                        if state == "INDOOR_ABOVE":
                            indoor_count += 1
                            continue
                        elif state == "NO_SURFACE":
                            no_surf_count += 1
                            continue

                        # Compute actual cover depth in mm
                        depth_mm = (z_surf_local - z_pipe_top_surf) * FEET_TO_MM
                        # Surface world Z for display
                        p_surf_world = surf_trf.OfPoint(XYZ(p_surf.X, p_surf.Y, z_surf_local))
                        pipe_top_m = z_pipe_top_world * FEET_TO_M
                        surf_top_m = p_surf_world.Z * FEET_TO_M

                        if s_role == "ROAD":
                            min_req = min_road_mm
                        else:
                            if is_duct:
                                min_req = min_duct_other_mm
                            elif sys_role == "ELV":
                                min_req = min_elv_other_mm
                            else:
                                min_req = min_lv_other_mm

                        diff = depth_mm - min_req
                        valid_evals.append({
                            "diff": diff,
                            "depth_mm": depth_mm,
                            "min_req": min_req,
                            "s_role": s_role,
                            "s_label": s_label,
                            "pipe_top_m": pipe_top_m,
                            "surf_top_m": surf_top_m,
                            "world_pt": p_world,
                        })

                    # Skip indoor/above-ground pipes cleanly
                    if not valid_evals and indoor_count > 0:
                        continue

                    el_id_val = get_id_val(el.Id)
                    cat_name = u"Duct" if is_duct else u"Conduit"
                    type_disp = get_element_type_display(el)
                    size_str = get_size_display(el, is_duct)
                    type_size = u"{} ({})".format(type_disp, size_str) if size_str else type_disp
                    world_bb = transform_bbox(el.get_BoundingBox(None), mep_trf)

                    if not valid_evals:
                        # All sample points fell outside campus surfaces
                        p_mid_world = mep_trf.OfPoint(sample_pts[len(sample_pts) // 2])
                        z_mid_m = (p_mid_world.Z + half_h_ft) * FEET_TO_M
                        results.append(DepthAuditItem(
                            el_id_val, cat_name, sys_role, type_size, ws_name,
                            "NO_SURF", "NONE", u"", z_mid_m, None, None, None,
                            u"อยู่นอกขอบเขตพื้นผิวในไฟล์ Site ({0}/{1} จุด)".format(no_surf_count, len(sample_pts)),
                            world_bb, p_mid_world
                        ))
                        continue

                    # Worst-case point = smallest diff (most deficient or tightest)
                    valid_evals.sort(key=lambda v: v["diff"])
                    worst = valid_evals[0]

                    road_cross = any(v["s_role"] == "ROAD" for v in valid_evals)
                    if worst["depth_mm"] < -0.5:
                        status = "ABOVE"
                        detail = u"โผล่พ้น '{}' {:.0f} mm (พิกัด {:.1f}, {:.1f})".format(
                            worst["s_label"], abs(worst["depth_mm"]),
                            worst["world_pt"].X * FEET_TO_M, worst["world_pt"].Y * FEET_TO_M
                        )
                    elif worst["diff"] < -0.5:
                        status = "FAIL"
                        detail = u"ตื้นกว่าเกณฑ์ {:.0f} mm ใต้ '{}' (ตรวจ {} จุด)".format(
                            abs(worst["diff"]), worst["s_label"], len(valid_evals)
                        )
                    else:
                        status = "PASS"
                        extra = u" (มีช่วงลอดถนน)" if road_cross and worst["s_role"] != "ROAD" else u""
                        detail = u"ผ่านทุกจุด ({} จุด) ต่ำสุดใต้ '{}'{}".format(
                            len(valid_evals), worst["s_label"], extra
                        )

                    results.append(DepthAuditItem(
                        el_id_val, cat_name, sys_role, type_size, ws_name,
                        status, worst["s_role"], worst["s_label"],
                        worst["pipe_top_m"], worst["surf_top_m"],
                        worst["depth_mm"], worst["min_req"],
                        detail, world_bb, worst["world_pt"]
                    ))
                except Exception:
                    pass

            # Sort: FAIL & ABOVE first (worst deficiency at top), then NO_SURF, then PASS
            status_rank = {"FAIL": 0, "ABOVE": 1, "NO_SURF": 2, "PASS": 3}
            results.sort(key=lambda r: (
                status_rank.get(r.Status, 9),
                r.DiffMm if r.DiffMm is not None else 999999.0,
                r.ElemIdVal
            ))
            self.all_items = results

            self._update_kpis_and_banner()
            self.apply_filter()

            # Apply temporary red highlights automatically if enabled
            if self.chk_auto_red.IsChecked:
                fail_items = [r for r in self.all_items if r.Status in ("FAIL", "ABOVE")]
                if fail_items:
                    self._apply_red_highlights_tx(fail_items, mep_opt)

        finally:
            self.is_auditing = False

    def _update_kpis_and_banner(self):
        total = len(self.all_items)
        fail_cnt = sum(1 for r in self.all_items if r.Status == "FAIL")
        above_cnt = sum(1 for r in self.all_items if r.Status == "ABOVE")
        nosurf_cnt = sum(1 for r in self.all_items if r.Status == "NO_SURF")
        pass_cnt = sum(1 for r in self.all_items if r.Status == "PASS")
        bad_total = fail_cnt + above_cnt

        self.lbl_kpi_total.Text = to_text(total)
        self.lbl_kpi_fail.Text = to_text(fail_cnt)
        self.lbl_kpi_above.Text = to_text(above_cnt)
        self.lbl_kpi_nosurf.Text = to_text(nosurf_cnt)
        self.lbl_kpi_passed.Text = to_text(pass_cnt)

        if bad_total > 0:
            self.banner_status.Background = BRUSH_BANNER_ERR_BG
            self.banner_status.BorderBrush = BRUSH_BANNER_ERR_BORDER
            self.banner_icon.Text = u"🚨"
            self.banner_title.Text = u"พบท่อใต้ดินความลึกไม่ผ่านเกณฑ์ {} รายการ (ไม่ผ่าน {} / โผล่พ้นผิว {})".format(
                bad_total, fail_cnt, above_cnt
            )
            self.banner_title.Foreground = BRUSH_BANNER_ERR_TITLE
            red_note = u"และขึ้นสีแดงชั่วคราวในโมเดลให้แล้ว" if self.chk_auto_red.IsChecked else u"(กดปุ่ม 'ไฮไลต์สีแดง' เพื่อดูในโมเดล)"
            self.banner_desc.Text = u"ตรวจทั้งหมด {} รายการ | ผ่าน {} รายการ {} | ดับเบิลคลิกแถวเพื่อ Focus ได้ทันที".format(
                total, pass_cnt, red_note
            )
            self.banner_desc.Foreground = BRUSH_BANNER_ERR_DESC
        elif total > 0:
            self.banner_status.Background = BRUSH_BANNER_OK_BG
            self.banner_status.BorderBrush = BRUSH_BANNER_OK_BORDER
            self.banner_icon.Text = u"🎉"
            self.banner_title.Text = u"ท่อใต้ดินทั้งหมดผ่านเกณฑ์ความลึกเรียบร้อยแล้ว! (0 Issues)"
            self.banner_title.Foreground = BRUSH_BANNER_OK_TITLE
            self.banner_desc.Text = u"ตรวจสอบทั้งหมด {} รายการ (ผ่าน {} | นอกขอบเขตพื้นผิว {})".format(
                total, pass_cnt, nosurf_cnt
            )
            self.banner_desc.Foreground = BRUSH_BANNER_OK_DESC
        else:
            self.banner_status.Background = BRUSH_BANNER_INFO_BG
            self.banner_status.BorderBrush = BRUSH_BANNER_INFO_BORDER
            self.banner_icon.Text = u"ℹ️"
            self.banner_title.Text = u"ไม่พบท่อใต้ดินตามเงื่อนไขที่กรองไว้"
            self.banner_title.Foreground = BRUSH_BANNER_INFO_TITLE
            self.banner_desc.Text = u"ลองตรวจสอบตัวกรอง Workset หรือค่า 'ตัดท่อสูงกว่าผิวเกิน (m)' ในแผงตั้งค่าด้านบน"
            self.banner_desc.Foreground = BRUSH_BANNER_INFO_DESC

    # ------------------------------------------------------------------
    # 4. Filter & Search
    # ------------------------------------------------------------------
    def set_filter(self, filter_name):
        self.current_filter = filter_name
        btns = {
            "ALL": self.btn_filter_all,
            "FAIL": self.btn_filter_fail,
            "ABOVE": self.btn_filter_above,
            "NO_SURF": self.btn_filter_nosurf,
            "PASSED": self.btn_filter_passed,
            "DUCT": self.btn_filter_duct,
            "CONDUIT": self.btn_filter_conduit,
            "ROAD": self.btn_filter_road,
        }
        for key, btn in btns.items():
            if not btn:
                continue
            if key == filter_name:
                btn.Background = BRUSH_ACTIVE_FILTER
                btn.Foreground = BRUSH_TEXT_ACTIVE
                btn.BorderThickness = System.Windows.Thickness(0)
            else:
                btn.Background = BRUSH_INACTIVE_FILTER
                btn.Foreground = BRUSH_TEXT_INACTIVE
                btn.BorderBrush = BRUSH_BORDER
                btn.BorderThickness = System.Windows.Thickness(1)
        self.apply_filter()

    def search_changed(self, sender, e):
        q = to_text(self.txt_search.Text)
        self.lbl_search_hint.Visibility = WpfVisibility.Collapsed if q else WpfVisibility.Visible
        self.apply_filter()

    def apply_filter(self):
        q = to_text(self.txt_search.Text).strip().lower() if self.txt_search else u""
        f = self.current_filter

        filtered = []
        for it in self.all_items:
            if f == "FAIL" and it.Status != "FAIL":
                continue
            elif f == "ABOVE" and it.Status != "ABOVE":
                continue
            elif f == "NO_SURF" and it.Status != "NO_SURF":
                continue
            elif f == "PASSED" and it.Status != "PASS":
                continue
            elif f == "DUCT" and it.CategoryName != u"Duct":
                continue
            elif f == "CONDUIT" and it.CategoryName != u"Conduit":
                continue
            elif f == "ROAD" and it.SurfaceRole != "ROAD":
                continue

            if q:
                hay = u" ".join([
                    it.Id, it.CategoryName, it.SystemRole, it.TypeSizeDisplay,
                    it.SurfaceRoleDisplay, it.SurfaceName, it.DetailText, it.WorksetName
                ]).lower()
                if q not in hay:
                    continue
            filtered.append(it)

        self.grid_results.ItemsSource = filtered
        self.lbl_showing_count.Text = u"แสดง {} จาก {} รายการ".format(len(filtered), len(self.all_items))

    # ------------------------------------------------------------------
    # 5. Temporary Red Highlighting in Model (Active & Linked Support!)
    # ------------------------------------------------------------------
    def apply_red_click(self, sender, e):
        selected = list(self.grid_results.SelectedItems) if self.grid_results.SelectedItems else []
        if selected:
            targets = selected
        else:
            targets = [r for r in self.all_items if r.Status in ("FAIL", "ABOVE")]

        if not targets:
            forms.alert(u"ไม่พบรายการที่ไม่ผ่านเกณฑ์สำหรับขึ้นสีแดง", title="Depth CHK")
            return
        self._raise_revit_action(lambda uiapp: self._apply_red_action(uiapp, targets))

    def _apply_red_action(self, ui_application, targets):
        self._update_revit_context(ui_application)
        mep_opt = self._get_selected_mep_model()
        if not mep_opt:
            return
        self._clear_red_highlights_tx()
        self._apply_red_highlights_tx(targets, mep_opt)

    def clear_red_click(self, sender, e):
        self._raise_revit_action(self._clear_red_action)

    def _clear_red_action(self, ui_application):
        self._update_revit_context(ui_application)
        cleared_ds, cleared_ov = self._clear_red_highlights_tx()
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass
        if cleared_ds > 0 or cleared_ov > 0:
            self.banner_status.Background = BRUSH_BANNER_INFO_BG
            self.banner_status.BorderBrush = BRUSH_BANNER_INFO_BORDER
            self.banner_icon.Text = u"🧹"
            self.banner_title.Text = u"ล้างสีแดงชั่วคราวเรียบร้อยแล้ว"
            self.banner_title.Foreground = BRUSH_BANNER_INFO_TITLE
            self.banner_desc.Text = u"ลบ Overlay สีแดง {} ชิ้น และรีเซ็ตการแสดงผล {} รายการ".format(cleared_ds, cleared_ov)
            self.banner_desc.Foreground = BRUSH_BANNER_INFO_DESC
        else:
            forms.alert(
                u"ไม่พบไฮไลต์สีแดงชั่วคราวของ Depth CHK ในมุมมองปัจจุบัน\n"
                u"(หากยังเห็นสีแดงอยู่ อาจเกิดจาก Filter ของ View หรือไฟล์ Link ถูกลงสีมาจากต้นทางครับ)",
                title="Depth CHK"
            )

    def _build_red_override_settings(self):
        ogs = OverrideGraphicSettings()
        red = Color(220, 38, 38)
        solid_id = get_solid_fill_pattern_id(self.doc)

        try:
            ogs.SetProjectionLineColor(red)
            ogs.SetCutLineColor(red)
            ogs.SetProjectionLineWeight(6)
        except Exception:
            pass

        if solid_id != ElementId.InvalidElementId:
            try:
                ogs.SetSurfaceForegroundPatternId(solid_id)
                ogs.SetSurfaceForegroundPatternColor(red)
                ogs.SetCutForegroundPatternId(solid_id)
                ogs.SetCutForegroundPatternColor(red)
            except Exception:
                try:
                    ogs.SetProjectionFillPatternId(solid_id)
                    ogs.SetProjectionFillColor(red)
                    ogs.SetCutFillPatternId(solid_id)
                    ogs.SetCutFillColor(red)
                except Exception:
                    pass
        return ogs

    def _apply_red_highlights_tx(self, fail_items, mep_opt):
        active_view = self.uidoc.ActiveView if self.uidoc else None
        if not active_view or active_view.ViewType in (ViewType.DrawingSheet, ViewType.Schedule, ViewType.ProjectBrowser):
            return

        ogs = self._build_red_override_settings()
        t = Transaction(self.doc, "Depth CHK - Temporary Red Highlight")
        try:
            t.Start()
            if not mep_opt.IsLink:
                # Active Document: direct Element Override in Active View
                self.overridden_view_id = active_view.Id
                self.overridden_elem_ids = []
                for it in fail_items:
                    eid = make_elem_id(it.ElemIdVal)
                    if self.doc.GetElement(eid):
                        active_view.SetElementOverrides(eid, ogs)
                        self.overridden_elem_ids.append(eid)
            else:
                # Linked Document: create temporary Red DirectShape overlays in Host Doc
                mep_doc = mep_opt.Doc
                mep_trf = mep_opt.Transform
                geom_opt = Options()
                geom_opt.DetailLevel = ViewDetailLevel.Medium
                geom_opt.ComputeReferences = False

                self.overridden_view_id = active_view.Id
                self.temp_ds_ids = []

                for it in fail_items:
                    src_el = mep_doc.GetElement(make_elem_id(it.ElemIdVal))
                    if not src_el:
                        continue
                    solids = []
                    meshes = []
                    extract_geometry_objects(src_el.get_Geometry(geom_opt), solids, meshes)

                    geom_list = List[GeometryObject]()
                    for s in solids:
                        try:
                            ts = SolidUtils.CreateTransformed(s, mep_trf)
                            if ts:
                                geom_list.Add(ts)
                        except Exception:
                            pass

                    if geom_list.Count == 0:
                        is_duct = (it.CategoryName == u"Duct")
                        fb = build_fallback_solid_for_curve(src_el, is_duct, mep_trf)
                        if fb:
                            geom_list.Add(fb)

                    if geom_list.Count > 0:
                        try:
                            ds = DirectShape.CreateElement(self.doc, ElementId(BuiltInCategory.OST_GenericModel))
                            ds.ApplicationId = "DepthCHK"
                            ds.ApplicationDataId = u"{}:{}".format(TEMP_MARKER, it.Id)
                            ds.SetShape(geom_list)
                            try:
                                ds.Name = TEMP_MARKER
                            except Exception:
                                pass
                            for bip in (BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS, BuiltInParameter.ALL_MODEL_MARK):
                                try:
                                    p_tag = ds.get_Parameter(bip)
                                    if p_tag and not p_tag.IsReadOnly:
                                        p_tag.Set(TEMP_MARKER)
                                except Exception:
                                    pass
                            active_view.SetElementOverrides(ds.Id, ogs)
                            self.temp_ds_ids.append(ds.Id)
                        except Exception:
                            pass
            t.Commit()
            try:
                self.uidoc.RefreshActiveView()
            except Exception:
                pass
        except Exception as ex:
            if t.HasStarted():
                t.RollBack()
            forms.alert(u"ไม่สามารถขึ้นสีแดงชั่วคราวได้:\n{}".format(to_text(ex)), title="Depth CHK")

    def _is_our_red_override(self, ogs):
        if not ogs:
            return False
        try:
            c1 = ogs.ProjectionLineColor
            if c1 and c1.IsValid and c1.Red == 220 and c1.Green == 38 and c1.Blue == 38:
                return True
        except Exception:
            pass
        try:
            c2 = ogs.SurfaceForegroundPatternColor
            if c2 and c2.IsValid and c2.Red == 220 and c2.Green == 38 and c2.Blue == 38:
                return True
        except Exception:
            pass
        return False

    def _is_our_temp_directshape(self, ds):
        try:
            if getattr(ds, "ApplicationId", u"") == u"DepthCHK":
                return True
        except Exception:
            pass
        try:
            app_data = to_text(getattr(ds, "ApplicationDataId", u""))
            if app_data.startswith(TEMP_MARKER):
                return True
        except Exception:
            pass
        try:
            if to_text(ds.Name) == TEMP_MARKER:
                return True
        except Exception:
            pass
        for bip in (BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS, BuiltInParameter.ALL_MODEL_MARK):
            try:
                p = ds.get_Parameter(bip)
                if p and p.HasValue and to_text(p.AsString()) == TEMP_MARKER:
                    return True
            except Exception:
                pass
        return False

    def _clear_red_highlights_tx(self):
        # Collect all candidate views (stored view, active view, open UI views)
        views_map = {}
        if self.overridden_view_id:
            v = self.doc.GetElement(self.overridden_view_id)
            if v:
                views_map[get_id_val(v.Id)] = v
        if self.uidoc and self.uidoc.ActiveView:
            av = self.uidoc.ActiveView
            views_map[get_id_val(av.Id)] = av
        if self.uidoc:
            try:
                for uv in self.uidoc.GetOpenUIViews():
                    v = self.doc.GetElement(uv.ViewId)
                    if v:
                        views_map[get_id_val(v.Id)] = v
            except Exception:
                pass

        # 1. Find all temporary DirectShape overlays created by Depth CHK
        leftover_ds_ids = set(get_id_val(eid) for eid in self.temp_ds_ids)
        try:
            for ds in FilteredElementCollector(self.doc).OfClass(DirectShape).WhereElementIsNotElementType():
                if self._is_our_temp_directshape(ds):
                    leftover_ds_ids.add(get_id_val(ds.Id))
        except Exception:
            pass

        # 2. Find all overridden element IDs per view (tracked + color-matched on Duct/Conduit)
        view_clear_ids = {}
        if self.overridden_elem_ids:
            for vid_key, v in views_map.items():
                view_clear_ids[vid_key] = set(get_id_val(eid) for eid in self.overridden_elem_ids)

        for vid_key, v in views_map.items():
            try:
                if v.ViewType in (ViewType.DrawingSheet, ViewType.Schedule, ViewType.ProjectBrowser):
                    continue
                s = view_clear_ids.get(vid_key, set())
                for bic in (BuiltInCategory.OST_DuctCurves, BuiltInCategory.OST_Conduit):
                    for el in FilteredElementCollector(self.doc, v.Id).OfCategory(bic).WhereElementIsNotElementType():
                        try:
                            if self._is_our_red_override(v.GetElementOverrides(el.Id)):
                                s.add(get_id_val(el.Id))
                        except Exception:
                            pass
                if s:
                    view_clear_ids[vid_key] = s
            except Exception:
                pass

        if not view_clear_ids and not leftover_ds_ids:
            self.overridden_elem_ids = []
            self.overridden_view_id = None
            self.temp_ds_ids = []
            return 0, 0

        cleared_ds = 0
        cleared_ov = 0
        t = Transaction(self.doc, "Depth CHK - Clear Temporary Red Highlight")
        try:
            t.Start()
            blank_ogs = OverrideGraphicSettings()
            for vid_key, id_set in view_clear_ids.items():
                v = views_map.get(vid_key)
                if not v:
                    continue
                for raw_id in id_set:
                    try:
                        v.SetElementOverrides(make_elem_id(raw_id), blank_ogs)
                        cleared_ov += 1
                    except Exception:
                        pass

            if leftover_ds_ids:
                del_ids = List[ElementId]()
                for vid in leftover_ds_ids:
                    eid = make_elem_id(vid)
                    if self.doc.GetElement(eid):
                        del_ids.Add(eid)
                if del_ids.Count > 0:
                    try:
                        self.doc.Delete(del_ids)
                        cleared_ds = del_ids.Count
                    except Exception:
                        # Fallback delete one-by-one if a single element cannot be deleted
                        for eid in del_ids:
                            try:
                                if self.doc.GetElement(eid):
                                    self.doc.Delete(eid)
                                    cleared_ds += 1
                            except Exception:
                                pass

            t.Commit()
        except Exception as ex:
            if t.HasStarted():
                t.RollBack()
            forms.alert(u"เกิดข้อผิดพลาดขณะล้างสีแดงชั่วคราว:\n{}".format(to_text(ex)), title="Depth CHK")
        finally:
            self.overridden_elem_ids = []
            self.overridden_view_id = None
            self.temp_ds_ids = []
        return cleared_ds, cleared_ov

    # ------------------------------------------------------------------
    # 6. Focus, 3D Section Box, Isolate & Export CSV
    # ------------------------------------------------------------------
    def on_results_grid_btn(self, sender, e):
        btn = self._find_button_with_tag(e.OriginalSource, "ROW_FOCUS")
        if btn and hasattr(btn, "DataContext") and isinstance(btn.DataContext, DepthAuditItem):
            self._raise_revit_action(lambda uiapp: self._focus_items_in_revit(uiapp, [btn.DataContext], use_section_box=False))
            e.Handled = True

    def results_double_click(self, sender, e):
        selected = list(self.grid_results.SelectedItems) if self.grid_results.SelectedItems else []
        if selected:
            self._raise_revit_action(lambda uiapp: self._focus_items_in_revit(uiapp, selected, use_section_box=False))

    def focus_selected_click(self, sender, e):
        selected = list(self.grid_results.SelectedItems) if self.grid_results.SelectedItems else []
        if not selected:
            forms.alert(u"กรุณาคลิกเลือกรายการในตารางก่อนครับ", title="Depth CHK")
            return
        self._raise_revit_action(lambda uiapp: self._focus_items_in_revit(uiapp, selected, use_section_box=False))

    def section_box_click(self, sender, e):
        selected = list(self.grid_results.SelectedItems) if self.grid_results.SelectedItems else []
        if not selected:
            forms.alert(u"กรุณาคลิกเลือกรายการในตารางก่อนครับ", title="Depth CHK")
            return
        self._raise_revit_action(lambda uiapp: self._focus_items_in_revit(uiapp, selected, use_section_box=True))

    def _focus_items_in_revit(self, ui_application, items, use_section_box=False):
        self._update_revit_context(ui_application)
        mep_opt = self._get_selected_mep_model()
        active_view = self.uidoc.ActiveView if self.uidoc else None
        if not active_view:
            return

        # Select in Active Doc if MEP is Active Doc
        if mep_opt and not mep_opt.IsLink:
            elem_ids = List[ElementId]()
            for it in items:
                eid = make_elem_id(it.ElemIdVal)
                if self.doc.GetElement(eid):
                    elem_ids.Add(eid)
            if elem_ids.Count > 0:
                try:
                    self.uidoc.Selection.SetElementIds(elem_ids)
                except Exception:
                    pass
        elif mep_opt and mep_opt.IsLink and mep_opt.LinkInstance:
            # In Revit 2023+, try SetReferences with Link Reference for exact highlight
            try:
                if hasattr(self.uidoc.Selection, "SetReferences"):
                    refs = List[Reference]()
                    for it in items:
                        src_el = mep_opt.Doc.GetElement(make_elem_id(it.ElemIdVal))
                        if src_el:
                            r = Reference(src_el).CreateLinkReference(mep_opt.LinkInstance)
                            refs.Add(r)
                    if refs.Count > 0:
                        self.uidoc.Selection.SetReferences(refs)
            except Exception:
                pass

        # Compute combined world bounding box
        min_x, min_y, min_z = float("inf"), float("inf"), float("inf")
        max_x, max_y, max_z = float("-inf"), float("-inf"), float("-inf")
        found = False
        for it in items:
            bb = it.WorldBBox
            if bb:
                found = True
                min_x = min(min_x, bb.Min.X)
                min_y = min(min_y, bb.Min.Y)
                min_z = min(min_z, bb.Min.Z)
                max_x = max(max_x, bb.Max.X)
                max_y = max(max_y, bb.Max.Y)
                max_z = max(max_z, bb.Max.Z)
            elif it.CritWorldPt:
                found = True
                p = it.CritWorldPt
                min_x = min(min_x, p.X - 3.0)
                min_y = min(min_y, p.Y - 3.0)
                min_z = min(min_z, p.Z - 3.0)
                max_x = max(max_x, p.X + 3.0)
                max_y = max(max_y, p.Y + 3.0)
                max_z = max(max_z, p.Z + 3.0)

        if not found:
            return

        if use_section_box:
            if not isinstance(active_view, View3D):
                forms.alert(u"กรุณาเปิดมุมมอง 3D View ก่อนกดตีกรอบ Section Box ครับ", title="Depth CHK")
                return
            pad_xy = 5.0  # ~1.5m
            pad_z = 5.0
            sb = BoundingBoxXYZ()
            sb.Min = XYZ(min_x - pad_xy, min_y - pad_xy, min_z - pad_z)
            sb.Max = XYZ(max_x + pad_xy, max_y + pad_xy, max_z + pad_z)
            t = Transaction(self.doc, "Depth CHK - 3D Section Box")
            try:
                t.Start()
                active_view.IsSectionBoxActive = True
                active_view.SetSectionBox(sb)
                t.Commit()
            except Exception:
                if t.HasStarted():
                    t.RollBack()

        # Smooth zoom via UIView
        try:
            uiview = None
            for uv in self.uidoc.GetOpenUIViews():
                if uv.ViewId == active_view.Id:
                    uiview = uv
                    break
            if uiview:
                pad = 4.92  # 1.5 m
                uiview.ZoomAndCenterRectangle(
                    XYZ(min_x - pad, min_y - pad, min_z - pad),
                    XYZ(max_x + pad, max_y + pad, max_z + pad)
                )
        except Exception:
            pass

    def isolate_fail_click(self, sender, e):
        fail_items = [r for r in self.all_items if r.Status in ("FAIL", "ABOVE")]
        if not fail_items:
            forms.alert(u"ไม่พบรายการที่ไม่ผ่านเกณฑ์", title="Depth CHK")
            return
        self._raise_revit_action(lambda uiapp: self._isolate_fail_in_revit(uiapp, fail_items))

    def _isolate_fail_in_revit(self, ui_application, fail_items):
        self._update_revit_context(ui_application)
        active_view = self.uidoc.ActiveView if self.uidoc else None
        if not active_view:
            return
        mep_opt = self._get_selected_mep_model()
        if not mep_opt:
            return

        elem_ids = List[ElementId]()
        if not mep_opt.IsLink:
            for it in fail_items:
                eid = make_elem_id(it.ElemIdVal)
                if self.doc.GetElement(eid):
                    elem_ids.Add(eid)
        else:
            # Isolate temporary red DirectShape overlays if created
            if not self.temp_ds_ids:
                self._apply_red_highlights_tx(fail_items, mep_opt)
            for ds_id in self.temp_ds_ids:
                if self.doc.GetElement(ds_id):
                    elem_ids.Add(ds_id)

        if elem_ids.Count == 0:
            forms.alert(u"ไม่สามารถ Isolate ได้ในมุมมองนี้", title="Depth CHK")
            return

        try:
            active_view.IsolateElementsTemporary(elem_ids)
        except Exception:
            t = Transaction(self.doc, "Depth CHK - Isolate")
            try:
                t.Start()
                active_view.IsolateElementsTemporary(elem_ids)
                t.Commit()
            except Exception:
                if t.HasStarted():
                    t.RollBack()

    def export_csv_click(self, sender, e):
        if not self.all_items:
            forms.alert(u"ยังไม่มีผลการตรวจสอบสำหรับส่งออก", title="Depth CHK")
            return
        sfd = SaveFileDialog()
        sfd.Filter = "CSV Files (*.csv)|*.csv"
        sfd.FileName = "Depth_CHK_Report.csv"
        if sfd.ShowDialog() == DialogResult.OK:
            try:
                headers = [
                    "Element ID", "Status", "Category", "System", "Type / Size", "Workset",
                    "Surface Type", "Surface Name", "Pipe Top EL (m)", "Surface EL (m)",
                    "Actual Depth (mm)", "Min Required (mm)", "Diff (mm)", "Detail"
                ]
                if IS_PY3:
                    with open(sfd.FileName, "w", encoding="utf-8-sig", newline="") as f:
                        writer = csv.writer(f)
                        writer.writerow(headers)
                        for it in self.all_items:
                            writer.writerow([
                                it.Id, it.Status, it.CategoryName, it.SystemRole, it.TypeSizeDisplay,
                                it.WorksetName, it.SurfaceRole, it.SurfaceName, it.PipeTopZStr,
                                it.SurfaceZStr, it.ActualDepthStr, it.MinReqStr, it.DiffStr, it.DetailText
                            ])
                else:
                    with open(sfd.FileName, "wb") as f:
                        f.write(b"\xef\xbb\xbf")
                        writer = csv.writer(f)
                        writer.writerow([csv_cell(h) for h in headers])
                        for it in self.all_items:
                            writer.writerow([csv_cell(x) for x in [
                                it.Id, it.Status, it.CategoryName, it.SystemRole, it.TypeSizeDisplay,
                                it.WorksetName, it.SurfaceRole, it.SurfaceName, it.PipeTopZStr,
                                it.SurfaceZStr, it.ActualDepthStr, it.MinReqStr, it.DiffStr, it.DetailText
                            ]])
                forms.alert(u"ส่งออกไฟล์ CSV เรียบร้อยแล้ว:\n{}".format(sfd.FileName), title="Export CSV")
            except Exception as ex:
                forms.alert(u"ไม่สามารถส่งออก CSV ได้: {}".format(to_text(ex)), title="Error")


def main():
    if not doc:
        forms.alert("No active Revit document found.", exitscript=True)
        return

    try:
        output = script.get_output()
        output.close()
    except Exception:
        pass

    xaml_path = script.get_bundle_file("ui.xaml")
    if not xaml_path or not os.path.exists(xaml_path):
        bundle_dir = os.path.dirname(__file__) if "__file__" in globals() and __file__ else ""
        if bundle_dir:
            alt = os.path.join(bundle_dir, "ui.xaml")
            if os.path.exists(alt):
                xaml_path = alt

    if not xaml_path or not os.path.exists(xaml_path):
        forms.alert(u"ไม่พบไฟล์ ui.xaml", title="Depth CHK Error", exitscript=True)
        return

    for f in OPEN_FORMS:
        try:
            f.window.Activate()
            return
        except Exception:
            pass

    form = DepthChkForm(doc, uidoc, xaml_path)
    OPEN_FORMS.append(form)
    form.show()


if __name__ == "__main__":
    main()
