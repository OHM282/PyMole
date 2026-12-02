# -*- coding: utf-8 -*-
import os
import re
import csv
import codecs
import json
import traceback
import clr
import datetime

# Import WPF Libraries
clr.AddReference('System.Windows.Forms')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System.Windows.Forms import OpenFileDialog, SaveFileDialog, DialogResult

from pyrevit import revit, DB, forms, output, HOST_APP
from System.Collections.ObjectModel import ObservableCollection
from System.Collections.Generic import List
from System.Windows import (
    Window, WindowStartupLocation, WindowState, GridLength, GridUnitType, 
    Thickness, VerticalAlignment, HorizontalAlignment, FontWeight, FontWeights, Visibility, CornerRadius,
    FrameworkElementFactory, DataTemplate, RoutedEventHandler, FrameworkElement
)
from System.Windows.Data import Binding, UpdateSourceTrigger
from System.Windows.Controls import (
    Grid, RowDefinition, ColumnDefinition, StackPanel, Border,
    TextBlock, TextBox, Button, DataGrid, DataGridCheckBoxColumn, 
    DataGridTextColumn, Orientation, DataGridLength, DataGridLengthUnitType, 
    ComboBox, ListBox, CheckBox, DataGridSelectionMode, Expander, WrapPanel,
    DataGridTemplateColumn, ScrollViewer, ScrollBarVisibility, Canvas
)
from System.Windows.Controls.Primitives import ToggleButton, Popup, PlacementMode
from System.Windows.Input import KeyEventHandler, Key, Cursors
from System.Windows.Media import SolidColorBrush, ColorConverter, FontFamily, Geometry
from System.Windows.Shapes import Ellipse, Path as WpfPath

doc = revit.doc
THIS_DIR = os.path.dirname(__file__)
CONFIG_FILE = os.path.join(THIS_DIR, 'pymole_supersheet_config.json')
LAST_SETTING_FILE = os.path.join(THIS_DIR, 'pymole_last_settings.json')
LEGACY_CONFIG_FILE = os.path.join(THIS_DIR, 'p13_supersheet_config.json')
LEGACY_LAST_SETTING_FILE = os.path.join(THIS_DIR, 'p13_last_settings.json')

# --- MODERN LIGHT THEME COLORS ---
def hex_brush(hex_code):
    return SolidColorBrush(ColorConverter.ConvertFromString(hex_code))

BG_APP = hex_brush("#f1f5f9")       # Light Slate background
BG_CARD = hex_brush("#ffffff")      # White Card background
TEXT_MAIN = hex_brush("#0f172a")    # Dark Slate text
TEXT_MUTED = hex_brush("#64748b")   # Gray text
TEXT_INVERT = hex_brush("#ffffff")  # White text
ACCENT = hex_brush("#2563eb")       # Modern Blue
BTN_PRIMARY = hex_brush("#10b981")  # Emerald Green
BTN_DANGER = hex_brush("#ef4444")   # Red
BORDER_LINE = hex_brush("#cbd5e1")  # Light gray border

# Row & Badge Palettes
ROW_CHECKED_BG = hex_brush("#ecfdf5")    # Soft Emerald for checked rows
ROW_DUP_BG = hex_brush("#fef2f2")        # Soft Red for duplicate filenames
ROW_ALT_BG = hex_brush("#f8fafc")        # Subtle alternating row
DUP_TEXT_FG = hex_brush("#dc2626")       # Red text for duplicate preview

GROUP_PALETTE = [
    (hex_brush("#dbeafe"), hex_brush("#1d4ed8")),  # Blue
    (hex_brush("#ede9fe"), hex_brush("#6d28d9")),  # Purple
    (hex_brush("#ffedd5"), hex_brush("#c2410c")),  # Orange
    (hex_brush("#dcfce7"), hex_brush("#15803d")),  # Green
    (hex_brush("#fce7f3"), hex_brush("#be185d")),  # Pink
    (hex_brush("#cffafe"), hex_brush("#0e7490")),  # Cyan
]
GROUP_UNKNOWN_COLORS = (hex_brush("#fef3c7"), hex_brush("#b45309"))  # Amber warning for ???

SUB_PALETTE = [
    (hex_brush("#e0f2fe"), hex_brush("#0369a1")),  # Sky
    (hex_brush("#f3e8ff"), hex_brush("#7e22ce")),  # Violet
    (hex_brush("#fef9c3"), hex_brush("#a16207")),  # Yellow
    (hex_brush("#d1fae5"), hex_brush("#047857")),  # Teal
    (hex_brush("#ffe4e6"), hex_brush("#be123c")),  # Rose
    (hex_brush("#f1f5f9"), hex_brush("#475569")),  # Slate
]
SUB_EMPTY_COLORS = (hex_brush("#ffffff00"), hex_brush("#94a3b8"))
REV_BADGE_BG = hex_brush("#e2e8f0")
REV_BADGE_FG = hex_brush("#334155")
REV_EMPTY_BG = hex_brush("#00000000")

def _pick_palette_colors(name, palette):
    if not name:
        return palette[-1]
    h = sum((idx + 1) * ord(ch) for idx, ch in enumerate(name))
    return palette[h % len(palette)]

# --- DATA CLASS ---
class ExportItem(object):
    def __init__(self, obj, browser_org=None):
        self.Include = False
        self.item_obj = obj
        self.Id = obj.Id
        self.Number = obj.SheetNumber or ""
        self.Name = obj.Name or ""
        self.Revision = self._get_rev()
        self.ViewGroup, self.SubGroup = self._get_groups(browser_org)
        self.PreviewName = ""
        self.IsDuplicate = False
        self.PreviewFg = TEXT_MAIN
        self.DupTooltip = None

        if self.ViewGroup == "???":
            self.GroupBg, self.GroupFg = GROUP_UNKNOWN_COLORS
        else:
            self.GroupBg, self.GroupFg = _pick_palette_colors(self.ViewGroup, GROUP_PALETTE)

        if self.SubGroup:
            self.SubBg, self.SubFg = _pick_palette_colors(self.SubGroup, SUB_PALETTE)
        else:
            self.SubBg, self.SubFg = SUB_EMPTY_COLORS

        self.RevBg = REV_BADGE_BG if self.Revision else REV_EMPTY_BG
        self.RevFg = REV_BADGE_FG if self.Revision else TEXT_MUTED

    def _get_rev(self):
        try:
            p = self.item_obj.get_Parameter(DB.BuiltInParameter.SHEET_CURRENT_REVISION)
            val = p.AsString() or p.AsValueString()
            return val if val else ""
        except: return ""

    def _get_sheet_collection(self):
        try:
            # 1. Native Revit 2025/2026 SheetCollectionId property
            if hasattr(self.item_obj, 'SheetCollectionId'):
                col_id = self.item_obj.SheetCollectionId
                if col_id and col_id != DB.ElementId.InvalidElementId:
                    elem = doc.GetElement(col_id)
                    if elem and elem.Name:
                        return elem.Name.strip()

            # 2. LookupParameter "Sheet Collection"
            p = self.item_obj.LookupParameter("Sheet Collection")
            if p:
                eid = p.AsElementId()
                if eid and eid != DB.ElementId.InvalidElementId:
                    elem = doc.GetElement(eid)
                    if elem and elem.Name:
                        return elem.Name.strip()
                val = p.AsValueString() or p.AsString()
                if val and val.strip() and val.strip() != "<None>":
                    return val.strip()

            # 3. BuiltInParameter SHEET_COLLECTION
            try:
                p_bip = self.item_obj.get_Parameter(DB.BuiltInParameter.SHEET_COLLECTION)
                if p_bip:
                    eid = p_bip.AsElementId()
                    if eid and eid != DB.ElementId.InvalidElementId:
                        elem = doc.GetElement(eid)
                        if elem and elem.Name:
                            return elem.Name.strip()
                    val = p_bip.AsValueString() or p_bip.AsString()
                    if val and val.strip() and val.strip() != "<None>":
                        return val.strip()
            except:
                pass
        except:
            pass
        return ""

    def _get_folder(self, browser_org):
        try:
            if browser_org and hasattr(browser_org, 'GetFolderItems'):
                items = browser_org.GetFolderItems(self.Id)
                if items and items.Count > 0:
                    name = items[0].Name
                    if name and name.strip():
                        return name.strip()
        except:
            pass
        for p_name in ["View Group", "View_Group", "SubGroup", "Sub Group", "Discipline"]:
            p = self.item_obj.LookupParameter(p_name)
            if p and p.HasValue:
                v = p.AsString() or p.AsValueString()
                if v and v.strip():
                    return v.strip()
        return ""

    def _get_groups(self, browser_org):
        col = self._get_sheet_collection()
        folder = self._get_folder(browser_org)
        
        if col:
            g1 = col
            g2 = folder
        else:
            g1 = "???"
            g2 = folder
            
        return g1 or "???", g2

    def get_param_val(self, p_name):
        mapping = {
            "SheetNumber": DB.BuiltInParameter.SHEET_NUMBER,
            "SheetName": DB.BuiltInParameter.SHEET_NAME,
            "Current Revision": DB.BuiltInParameter.SHEET_CURRENT_REVISION
        }
        clean_name = p_name.strip("{} ")
        if clean_name in ["ViewGroup", "Group", "SheetCollection", "Sheet Collection", "Collection"]:
            return self.ViewGroup
        if clean_name in ["SubGroup", "Sub", "Folder"]:
            return self.SubGroup
        p = self.item_obj.get_Parameter(mapping[clean_name]) if clean_name in mapping else self.item_obj.LookupParameter(clean_name)
        if not p: p = doc.ProjectInformation.LookupParameter(clean_name)
        return p.AsValueString() or p.AsString() or "" if p else ""

# --- MAIN APP ---
class SuperSheetsUltimate(Window):
    def __init__(self):
        self.Title = "PyMole SuperSheet 2026 | Professional Edition"
        self.Width = 1400 
        self.Height = 1050
        self.WindowStartupLocation = WindowStartupLocation.CenterScreen
        self.WindowState = WindowState.Maximized
        self.Background = BG_APP
        self.Foreground = TEXT_MAIN
        self.FontSize = 13
        
        self.FontFamily = FontFamily("Segoe UI")
        
        self._all_items = []
        self._profiles = {}
        self._all_params = []
        self._ignore_events = False 

        self._clear_revit_selection_for_export()

        self._setup_ui()
        self.ContentRendered += self._initial_load
        
        self.Closing += lambda s, e: self._save_current_as_last()
        self.Closed += self._cleanup_memory

    def _cleanup_memory(self, sender, e):
        self.dg.ItemsSource = None
        self._all_items = []
        import System
        System.GC.Collect()

    def _create_card(self, header_text, content):
        card = Border(Background=BG_CARD, CornerRadius=CornerRadius(8), 
                      Padding=Thickness(15), Margin=Thickness(0,0,0,15),
                      BorderBrush=BORDER_LINE, BorderThickness=Thickness(1))
        sp = StackPanel()
        sp.Children.Add(TextBlock(Text=header_text, FontWeight=FontWeights.Bold, 
                                  Foreground=ACCENT, Margin=Thickness(0,0,0,10), FontSize=14))
        sp.Children.Add(content)
        card.Child = sp
        return card

    def _make_badge_column(self, header, text_path, bg_path, fg_path, width, tooltip_path=None, align_center=True):
        border_factory = FrameworkElementFactory(Border)
        border_factory.SetBinding(Border.BackgroundProperty, Binding(bg_path))
        border_factory.SetValue(Border.CornerRadiusProperty, CornerRadius(4))
        border_factory.SetValue(Border.PaddingProperty, Thickness(6, 2, 6, 2))
        border_factory.SetValue(Border.MarginProperty, Thickness(2, 2, 2, 2))
        if align_center:
            border_factory.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center)
        border_factory.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center)
        if tooltip_path:
            border_factory.SetBinding(FrameworkElement.ToolTipProperty, Binding(tooltip_path))

        tb_factory = FrameworkElementFactory(TextBlock)
        tb_factory.SetBinding(TextBlock.TextProperty, Binding(text_path))
        tb_factory.SetBinding(TextBlock.ForegroundProperty, Binding(fg_path))
        tb_factory.SetValue(TextBlock.FontWeightProperty, FontWeights.SemiBold)
        tb_factory.SetValue(TextBlock.FontSizeProperty, 11.5)
        tb_factory.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center)
        border_factory.AppendChild(tb_factory)

        dt = DataTemplate()
        dt.VisualTree = border_factory

        col = DataGridTemplateColumn()
        col.Header = header
        col.CellTemplate = dt
        col.Width = DataGridLength(width)
        col.SortMemberPath = text_path
        return col

    def _create_mole_mascot(self):
        canvas = Canvas(Width=58, Height=46, Cursor=Cursors.Hand, ToolTip="Click me! 🐾")

        def add_ellipse(w, h, fill, left, top, stroke=None, stroke_t=0):
            el = Ellipse(Width=w, Height=h, Fill=hex_brush(fill))
            if stroke:
                el.Stroke = hex_brush(stroke)
                el.StrokeThickness = stroke_t
            Canvas.SetLeft(el, left)
            Canvas.SetTop(el, top)
            canvas.Children.Add(el)
            return el

        # Dirt mound
        add_ellipse(54, 18, "#92400e", 2, 30, "#78350f", 1)
        add_ellipse(46, 12, "#b45309", 6, 33)

        # Ears
        add_ellipse(13, 13, "#5c3a21", 8, 12)
        add_ellipse(7, 7, "#fbcfe8", 11, 15)
        add_ellipse(13, 13, "#5c3a21", 37, 12)
        add_ellipse(7, 7, "#fbcfe8", 40, 15)

        # Head / Body
        add_ellipse(36, 30, "#7c4d2b", 11, 10, "#451a03", 1.2)
        # Light belly/snout patch
        add_ellipse(24, 16, "#d6b89c", 17, 20)

        # Cute Yellow BIM Hard-Hat
        add_ellipse(26, 13, "#facc15", 16, 4, "#ca8a04", 1)
        hat_brim = Border(Width=32, Height=4, Background=hex_brush("#eab308"), CornerRadius=CornerRadius(2))
        Canvas.SetLeft(hat_brim, 13)
        Canvas.SetTop(hat_brim, 13)
        canvas.Children.Add(hat_brim)

        # Eyes + highlights
        self._mole_eye_l = add_ellipse(5, 5, "#0f172a", 19, 19)
        self._mole_eye_r = add_ellipse(5, 5, "#0f172a", 34, 19)
        add_ellipse(1.8, 1.8, "#ffffff", 20, 20)
        add_ellipse(1.8, 1.8, "#ffffff", 35, 20)

        # Rosy cheeks
        add_ellipse(6, 4, "#fda4af", 14, 24)
        add_ellipse(6, 4, "#fda4af", 38, 24)

        # Pink nose
        add_ellipse(7, 5, "#fb7185", 25.5, 23)

        # Cute smile
        smile = WpfPath(Stroke=hex_brush("#451a03"), StrokeThickness=1.4)
        smile.Data = Geometry.Parse("M 25,29 Q 29,33 33,29")
        canvas.Children.Add(smile)

        # Little paws gripping dirt
        add_ellipse(9, 7, "#7c4d2b", 12, 32, "#451a03", 1)
        add_ellipse(9, 7, "#7c4d2b", 37, 32, "#451a03", 1)

        canvas.MouseLeftButtonDown += self._on_mole_click
        return canvas

    def _on_mole_click(self, s, e):
        msgs = [
            "ขุดให้ไว ส่งแบบให้ทันนะ! 🐾",
            "อย่าลืมเช็คชื่อไฟล์ซ้ำก่อนปริ้นน้า~",
            "PyMole พร้อมลุย! กด Export ได้เลย ✨",
            "ติ๊กหลายแผ่นก็บ่ยั่น ตุ่นจัดให้! 💪"
        ]
        self._mole_msg_idx = (getattr(self, '_mole_msg_idx', 0) + 1) % len(msgs)
        if hasattr(self, 'lblMoleSpeech'):
            self.lblMoleSpeech.Text = msgs[self._mole_msg_idx]
        try:
            # Cute blink toggle
            h = 1.5 if self._mole_eye_l.Height > 2 else 5
            self._mole_eye_l.Height = h
            self._mole_eye_r.Height = h
        except:
            pass

    def _update_mole_speech(self, checked_count=None, dup_count=None):
        if not hasattr(self, 'lblMoleSpeech'):
            return
        if dup_count and dup_count > 0:
            self.lblMoleSpeech.Text = "อุ๊ย! เจอชื่อไฟล์ซ้ำ {} แผ่นนะ ⚠️".format(dup_count)
            if hasattr(self, 'borderMoleSpeech'):
                self.borderMoleSpeech.Background = ROW_DUP_BG
                self.borderMoleSpeech.BorderBrush = DUP_TEXT_FG
        elif checked_count and checked_count > 0:
            self.lblMoleSpeech.Text = "เลือกแล้ว {} แผ่น พร้อมขุด! 🐾".format(checked_count)
            if hasattr(self, 'borderMoleSpeech'):
                self.borderMoleSpeech.Background = hex_brush("#fefce8")
                self.borderMoleSpeech.BorderBrush = hex_brush("#fde047")
        else:
            self.lblMoleSpeech.Text = "สวัสดี! เลือกแบบที่จะ Export ได้เลย 🐾"
            if hasattr(self, 'borderMoleSpeech'):
                self.borderMoleSpeech.Background = hex_brush("#fefce8")
                self.borderMoleSpeech.BorderBrush = hex_brush("#fde047")

    def _setup_ui(self):
        root_grid = Grid()
        root_grid.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto)) 
        root_grid.RowDefinitions.Add(RowDefinition(Height=GridLength(1, GridUnitType.Star))) 
        root_grid.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto)) 
        self.Content = root_grid

        # 1. HEADER
        header_border = Border(Background=hex_brush("#ffffff"), Padding=Thickness(20, 10, 20, 10), 
                               BorderBrush=BORDER_LINE, BorderThickness=Thickness(0,0,0,1))
        header_grid = Grid()
        header_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))
        header_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength.Auto))

        header_sp = StackPanel(Orientation=Orientation.Horizontal, VerticalAlignment=VerticalAlignment.Center)
        
        header_sp.Children.Add(TextBlock(Text="🐾 PYMOLE SUPERSHEET", FontWeight=FontWeights.Bold, 
                                        FontSize=18, Foreground=TEXT_MAIN, 
                                        VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,25,0)))
        
        header_sp.Children.Add(TextBlock(Text="Profile: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center))
        self.cboProfile = ComboBox(Width=180, Height=30, VerticalContentAlignment=VerticalAlignment.Center)
        self.cboProfile.SelectionChanged += self._on_profile_select
        header_sp.Children.Add(self.cboProfile)
        
        self.txtProfileName = TextBox(Width=120, Height=30, Margin=Thickness(10,0,0,0), VerticalContentAlignment=VerticalAlignment.Center)
        header_sp.Children.Add(self.txtProfileName)
        
        btn_save = Button(Content="Save", Width=60, Height=30, Margin=Thickness(5,0,0,0), Background=ACCENT, Foreground=TEXT_INVERT, BorderThickness=Thickness(0))
        btn_save.Click += self._on_save_profile
        header_sp.Children.Add(btn_save)
        
        btn_del = Button(Content="Delete", Width=60, Height=30, Margin=Thickness(5,0,0,0), Background=BTN_DANGER, Foreground=TEXT_INVERT, BorderThickness=Thickness(0))
        btn_del.Click += self._on_delete_profile
        header_sp.Children.Add(btn_del)

        btn_exp_p = Button(Content="Export Config", Width=90, Height=30, Margin=Thickness(20,0,0,0), Background=hex_brush("#f1f5f9"))
        btn_exp_p.Click += self._on_export_config
        header_sp.Children.Add(btn_exp_p)

        btn_imp_p = Button(Content="Import Config", Width=90, Height=30, Margin=Thickness(5,0,0,0), Background=hex_brush("#f1f5f9"))
        btn_imp_p.Click += self._on_import_config
        header_sp.Children.Add(btn_imp_p)

        Grid.SetColumn(header_sp, 0)
        header_grid.Children.Add(header_sp)

        # Cute Peeking Mole Mascot + Speech Bubble on right side of Header
        mole_panel = StackPanel(Orientation=Orientation.Horizontal, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(15,0,0,0))
        self.borderMoleSpeech = Border(Background=hex_brush("#fefce8"), BorderBrush=hex_brush("#fde047"), BorderThickness=Thickness(1),
                                       CornerRadius=CornerRadius(10), Padding=Thickness(10, 5, 10, 5), Margin=Thickness(0,0,8,0),
                                       VerticalAlignment=VerticalAlignment.Center)
        self.lblMoleSpeech = TextBlock(Text="สวัสดี! เลือกแบบที่จะ Export ได้เลย 🐾", FontSize=12, FontWeight=FontWeights.SemiBold, Foreground=TEXT_MAIN)
        self.borderMoleSpeech.Child = self.lblMoleSpeech
        mole_panel.Children.Add(self.borderMoleSpeech)
        mole_panel.Children.Add(self._create_mole_mascot())

        Grid.SetColumn(mole_panel, 1)
        header_grid.Children.Add(mole_panel)
        
        header_border.Child = header_grid
        Grid.SetRow(header_border, 0); root_grid.Children.Add(header_border)

        # 2. MAIN LAYOUT
        main_layout = Grid(Margin=Thickness(20))
        for h in ["Auto", "Auto", "Auto", "*"]:
            main_layout.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto if h == "Auto" else GridLength(1, GridUnitType.Star)))
        Grid.SetRow(main_layout, 1); root_grid.Children.Add(main_layout)

        # -- Export Settings (Card 1) --
        main_format_panel = StackPanel()
        
        sp_f = WrapPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,0,0,10))
        self.chkPDF = CheckBox(Content="PDF", IsChecked=True, Foreground=TEXT_MAIN, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,15,0))
        self.chkDWG = CheckBox(Content="DWG", Foreground=TEXT_MAIN, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,15,0))
        
        self.chkIFC = CheckBox(Content="IFC", VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,15,0), Visibility=Visibility.Collapsed)
        self.chkNWC = CheckBox(Content="NWC", VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,15,0), Visibility=Visibility.Collapsed)
        sp_f.Children.Add(self.chkPDF); sp_f.Children.Add(self.chkDWG); sp_f.Children.Add(self.chkIFC); sp_f.Children.Add(self.chkNWC)
        
        sp_f.Children.Add(TextBlock(Text="| Color: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(5,0,5,0)))
        self.cboColor = ComboBox(Width=95, Height=28, VerticalContentAlignment=VerticalAlignment.Center)
        self.cboColor.Items.Add("Color"); self.cboColor.Items.Add("B&W"); self.cboColor.Items.Add("Grayscale"); self.cboColor.SelectedIndex = 0
        sp_f.Children.Add(self.cboColor)

        sp_f.Children.Add(TextBlock(Text="  Zoom: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(5,0,5,0)))
        self.cboZoom = ComboBox(Width=105, Height=28, VerticalContentAlignment=VerticalAlignment.Center)
        self.cboZoom.Items.Add("100%"); self.cboZoom.Items.Add("Fit to Page"); self.cboZoom.SelectedIndex = 0
        sp_f.Children.Add(self.cboZoom)

        sp_f.Children.Add(TextBlock(Text="  DWG Setup: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(10,0,5,0)))
        self.cboDwgSetup = ComboBox(Width=160, Height=28, VerticalContentAlignment=VerticalAlignment.Center)
        sp_f.Children.Add(self.cboDwgSetup)
        
        self.chkCombine = CheckBox(Content="Combine PDF", Foreground=TEXT_MAIN, Margin=Thickness(20,0,0,0), VerticalAlignment=VerticalAlignment.Center)
        self.chkCombine.Checked += self._toggle_ui; self.chkCombine.Unchecked += self._toggle_ui
        sp_f.Children.Add(self.chkCombine)

        self.chkCombinePerGroup = CheckBox(Content="Combine per Group", Foreground=ACCENT, FontWeight=FontWeights.SemiBold, Margin=Thickness(12,0,0,0), VerticalAlignment=VerticalAlignment.Center, Visibility=Visibility.Collapsed)
        sp_f.Children.Add(self.chkCombinePerGroup)
        main_format_panel.Children.Add(sp_f)
        
        # PDF Advanced Options
        pdf_expander = Expander(Header="PDF Advanced Options", Margin=Thickness(0,5,0,0), Foreground=TEXT_MAIN)
        pdf_options_panel = WrapPanel(Margin=Thickness(10,10,0,10))
        
        adv_options = [
            ("View links in blue (Color prints only)", "chkViewLinks"),
            ("Hide ref/workspaces", "chkHideRefWorksets"),
            ("Hide unreferenced view tags", "chkHideUnrefViewTags"),
            ("Hide scope boxes", "chkHideScopeBoxes"),
            ("Hide crop boundaries", "chkHideCropBoundaries"),
            ("Replace halftone with thin lines", "chkReplaceHalftone"),
            ("Region edges mask coincident lines", "chkRegionEdgesMask")
        ]
        
        for text, var_name in adv_options:
            cb = CheckBox(Content=text, Foreground=TEXT_MAIN, Margin=Thickness(0,0,20,5), VerticalAlignment=VerticalAlignment.Center)
            setattr(self, var_name, cb)
            pdf_options_panel.Children.Add(cb)
            
        pdf_expander.Content = pdf_options_panel
        main_format_panel.Children.Add(pdf_expander)
        
        card1 = self._create_card("EXPORT SETTINGS", main_format_panel)
        Grid.SetRow(card1, 0); main_layout.Children.Add(card1)

        # -- Naming & Destination (Card 2) --
        grid_n = Grid()
        grid_n.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.5, GridUnitType.Star)))
        grid_n.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))
        
        sp_n_left = StackPanel(Margin=Thickness(0,0,15,0))
        sp_path = StackPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,0,0,8))
        sp_path.Children.Add(TextBlock(Text="Folder: ", Foreground=TEXT_MUTED, Width=60, VerticalAlignment=VerticalAlignment.Center))
        self.txtPath = TextBox(Width=350, Height=28, VerticalContentAlignment=VerticalAlignment.Center)
        btn_br = Button(Content="...", Width=30, Margin=Thickness(5,0,0,0), Background=hex_brush("#f1f5f9")); btn_br.Click += self._on_browse
        btn_op = Button(Content="Open", Width=45, Margin=Thickness(5,0,0,0), Background=hex_brush("#f1f5f9")); btn_op.Click += self._on_open_folder
        sp_path.Children.Add(self.txtPath); sp_path.Children.Add(btn_br); sp_path.Children.Add(btn_op); sp_n_left.Children.Add(sp_path)
        
        sp_pre = StackPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,0,0,8))
        self.txtPrefix = TextBox(Width=80, Height=24, VerticalContentAlignment=VerticalAlignment.Center)
        self.txtSuffix = TextBox(Width=80, Height=24, VerticalContentAlignment=VerticalAlignment.Center)
        self.txtPrefix.TextChanged += self._on_text_change; self.txtSuffix.TextChanged += self._on_text_change
        sp_pre.Children.Add(TextBlock(Text="Prefix: ", Foreground=TEXT_MUTED, Width=60, VerticalAlignment=VerticalAlignment.Center))
        sp_pre.Children.Add(self.txtPrefix)
        sp_pre.Children.Add(TextBlock(Text="  Suffix: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center))
        sp_pre.Children.Add(self.txtSuffix)
        sp_n_left.Children.Add(sp_pre)

        self.spSingle = StackPanel()
        sp_pat = StackPanel(Orientation=Orientation.Horizontal)
        sp_pat.Children.Add(TextBlock(Text="Pattern: ", Foreground=TEXT_MUTED, Width=60, VerticalAlignment=VerticalAlignment.Center))
        self.txtPattern = TextBox(Width=415, Height=28, VerticalContentAlignment=VerticalAlignment.Center); self.txtPattern.TextChanged += self._on_text_change
        sp_pat.Children.Add(self.txtPattern); self.spSingle.Children.Add(sp_pat); sp_n_left.Children.Add(self.spSingle)

        self.spCombine = StackPanel(Visibility=Visibility.Collapsed)
        sp_c = StackPanel(Orientation=Orientation.Horizontal)
        sp_c.Children.Add(TextBlock(Text="Filename: ", Foreground=TEXT_MAIN, Width=65, FontWeight=FontWeights.Bold, VerticalAlignment=VerticalAlignment.Center))
        self.txtCombineName = TextBox(Width=290, Height=28, VerticalContentAlignment=VerticalAlignment.Center)
        btn_up = Button(Content="▲ Up", Width=55, Height=28, Margin=Thickness(8,0,0,0), Background=hex_brush("#f1f5f9"), ToolTip="Move selected sheet up in combine order")
        btn_up.Click += lambda s, e: self._move_selected_row(-1)
        btn_dn = Button(Content="▼ Down", Width=60, Height=28, Margin=Thickness(4,0,0,0), Background=hex_brush("#f1f5f9"), ToolTip="Move selected sheet down in combine order")
        btn_dn.Click += lambda s, e: self._move_selected_row(1)
        sp_c.Children.Add(self.txtCombineName); sp_c.Children.Add(btn_up); sp_c.Children.Add(btn_dn)
        self.spCombine.Children.Add(sp_c); sp_n_left.Children.Add(self.spCombine)
        
        sp_opt = StackPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,8,0,0))
        self.chkAutoFolder = CheckBox(Content="Auto Create Folders", Foreground=TEXT_MAIN, IsChecked=True, Margin=Thickness(0,0,8,0), VerticalAlignment=VerticalAlignment.Center)
        self.cboFolderMode = ComboBox(Width=145, Height=24, Margin=Thickness(0,0,15,0), VerticalContentAlignment=VerticalAlignment.Center)
        self.cboFolderMode.Items.Add("Format / Group")
        self.cboFolderMode.Items.Add("Format / Group / Sub")
        self.cboFolderMode.Items.Add("Group / Format")
        self.cboFolderMode.SelectedIndex = 0
        self.chkExcel = CheckBox(Content="Excel Transmittal", Foreground=BTN_PRIMARY, FontWeight=FontWeights.Bold, VerticalAlignment=VerticalAlignment.Center)
        sp_opt.Children.Add(self.chkAutoFolder); sp_opt.Children.Add(self.cboFolderMode); sp_opt.Children.Add(self.chkExcel); sp_n_left.Children.Add(sp_opt)

        Grid.SetColumn(sp_n_left, 0); grid_n.Children.Add(sp_n_left)
        
        sp_p_right = StackPanel()
        self.txtPSearch = TextBox(Height=24, Margin=Thickness(0,0,0,2)); self.txtPSearch.TextChanged += self._filter_params
        self.lstP = ListBox(Height=105, Background=hex_brush("#f8fafc"), Foreground=TEXT_MAIN, BorderBrush=BORDER_LINE)
        sp_p_right.Children.Add(self.txtPSearch); sp_p_right.Children.Add(self.lstP)
        btn_add_p = Button(Content="+ Insert Parameter", Height=24, Margin=Thickness(0,2,0,0), Background=hex_brush("#f1f5f9")); btn_add_p.Click += self._add_param
        sp_p_right.Children.Add(btn_add_p)
        Grid.SetColumn(sp_p_right, 1); grid_n.Children.Add(sp_p_right)
        
        card2 = self._create_card("NAMING & DESTINATION", grid_n)
        Grid.SetRow(card2, 1); main_layout.Children.Add(card2)

        # -- Filter Bar --
        sp_filter = WrapPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,5,0,10))
        
        self.cboViewGroup = ComboBox(Width=130, Height=30, VerticalContentAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,0,4))
        self.cboViewGroup.SelectionChanged += self._on_view_group_select
        sp_filter.Children.Add(self.cboViewGroup)

        # Sub Group Multi-Select Dropdown Button
        self._sub_checkboxes = []
        self.btnSubGroup = Button(Content="- All Subs - ▾", Width=135, Height=30, Margin=Thickness(8,0,0,4),
                                  Background=hex_brush("#ffffff"), BorderBrush=BORDER_LINE, BorderThickness=Thickness(1),
                                  VerticalContentAlignment=VerticalAlignment.Center, HorizontalContentAlignment=HorizontalAlignment.Left,
                                  Padding=Thickness(8,0,8,0), Foreground=TEXT_MAIN)
        self.btnSubGroup.Click += self._toggle_sub_popup
        sp_filter.Children.Add(self.btnSubGroup)

        # Sub Popup with Checkboxes
        self.popSub = Popup()
        self.popSub.PlacementTarget = self.btnSubGroup
        self.popSub.Placement = PlacementMode.Bottom
        self.popSub.StaysOpen = False
        self.popSub.AllowsTransparency = True

        pop_border = Border(Background=hex_brush("#ffffff"), BorderBrush=BORDER_LINE, BorderThickness=Thickness(1),
                            CornerRadius=CornerRadius(6), Padding=Thickness(10), Width=220, MaxHeight=320)
        pop_sp = StackPanel()

        top_row = StackPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0,0,0,8))
        btn_sub_all = Button(Content="Select All", Width=75, Height=24, Background=hex_brush("#f1f5f9"), BorderBrush=BORDER_LINE,
                             BorderThickness=Thickness(1), Margin=Thickness(0,0,6,0), FontSize=11)
        btn_sub_all.Click += self._on_sub_select_all
        btn_sub_none = Button(Content="Clear All", Width=75, Height=24, Background=hex_brush("#f1f5f9"), BorderBrush=BORDER_LINE,
                              BorderThickness=Thickness(1), FontSize=11)
        btn_sub_none.Click += self._on_sub_clear_all
        top_row.Children.Add(btn_sub_all)
        top_row.Children.Add(btn_sub_none)
        pop_sp.Children.Add(top_row)

        pop_sp.Children.Add(Border(Height=1, Background=BORDER_LINE, Margin=Thickness(0,0,0,6)))

        sv_sub = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, MaxHeight=230)
        self.spSubCheckboxes = StackPanel()
        sv_sub.Content = self.spSubCheckboxes
        pop_sp.Children.Add(sv_sub)

        pop_border.Child = pop_sp
        self.popSub.Child = pop_border
        sp_filter.Children.Add(self.popSub)
        
        self.txtSearch = TextBox(Width=145, Height=30, Margin=Thickness(8,0,0,4), VerticalContentAlignment=VerticalAlignment.Center, ToolTip="Search by number, name, group or sub-group")
        self.txtSearch.TextChanged += self._filter_grid
        sp_filter.Children.Add(self.txtSearch)

        self.btnShowChecked = ToggleButton(Content="✓ Checked Only", Height=30, Margin=Thickness(8,0,0,4), Padding=Thickness(10,0,10,0),
                                           Background=hex_brush("#f1f5f9"), Foreground=TEXT_MAIN, BorderBrush=BORDER_LINE, BorderThickness=Thickness(1),
                                           ToolTip="Show only checked sheets")
        self.btnShowChecked.Checked += self._on_show_checked_toggle
        self.btnShowChecked.Unchecked += self._on_show_checked_toggle
        sp_filter.Children.Add(self.btnShowChecked)
        
        btn_all = Button(Content="Check All", Height=30, Margin=Thickness(12,0,0,4), Background=hex_brush("#f1f5f9"), Padding=Thickness(10,0,10,0)); btn_all.Click += lambda s,e: self._set_all(True)
        btn_none = Button(Content="Uncheck All", Height=30, Margin=Thickness(5,0,0,4), Background=hex_brush("#f1f5f9"), Padding=Thickness(10,0,10,0)); btn_none.Click += lambda s,e: self._set_all(False)
        
        btn_chk_hi = Button(Content="Check Selected", Height=30, Margin=Thickness(12,0,0,4), Background=ACCENT, Foreground=TEXT_INVERT, BorderThickness=Thickness(0), Padding=Thickness(10,0,10,0)); btn_chk_hi.Click += self._on_check_high
        btn_un_hi = Button(Content="Uncheck Selected", Height=30, Margin=Thickness(5,0,0,4), Background=hex_brush("#e2e8f0"), Foreground=TEXT_MAIN, BorderThickness=Thickness(0), Padding=Thickness(10,0,10,0)); btn_un_hi.Click += self._on_uncheck_high
        
        sp_filter.Children.Add(btn_all); sp_filter.Children.Add(btn_none); sp_filter.Children.Add(btn_chk_hi); sp_filter.Children.Add(btn_un_hi)
        
        # Checked Counter Badge
        border_count = Border(Background=hex_brush("#eff6ff"), BorderBrush=ACCENT, BorderThickness=Thickness(1),
                              CornerRadius=CornerRadius(4), Padding=Thickness(10, 4, 10, 4), Margin=Thickness(12, 0, 0, 4),
                              VerticalAlignment=VerticalAlignment.Center)
        self.lblCheckedCount = TextBlock(Text="✓ Checked: 0 / 0", FontWeight=FontWeights.Bold, Foreground=ACCENT, FontSize=12, VerticalAlignment=VerticalAlignment.Center)
        border_count.Child = self.lblCheckedCount
        sp_filter.Children.Add(border_count)

        # Duplicate Filename Warning Badge
        self.borderDupWarn = Border(Background=ROW_DUP_BG, BorderBrush=DUP_TEXT_FG, BorderThickness=Thickness(1),
                                    CornerRadius=CornerRadius(4), Padding=Thickness(10, 4, 10, 4), Margin=Thickness(8, 0, 0, 4),
                                    VerticalAlignment=VerticalAlignment.Center, Visibility=Visibility.Collapsed)
        self.lblDupWarn = TextBlock(Text="⚠ Duplicate: 0", FontWeight=FontWeights.Bold, Foreground=DUP_TEXT_FG, FontSize=12, VerticalAlignment=VerticalAlignment.Center)
        self.borderDupWarn.Child = self.lblDupWarn
        sp_filter.Children.Add(self.borderDupWarn)
        
        # -- Custom Filters --
        self.wp_filters = WrapPanel(VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(10,0,0,4))
        self._filter_checkboxes = []
        
        lbl_add_filter = TextBlock(Text="Add Filter: ", Foreground=TEXT_MUTED, VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(12,0,0,4))
        self.txtAddFilter = TextBox(Width=80, Height=30, VerticalContentAlignment=VerticalAlignment.Center, Margin=Thickness(0,0,0,4))
        self.txtAddFilter.PreviewKeyDown += self._on_add_filter_keydown
        btn_add_filter = Button(Content="+", Height=30, Width=30, Background=ACCENT, Foreground=TEXT_INVERT, BorderThickness=Thickness(0), Margin=Thickness(2,0,0,4))
        btn_add_filter.Click += self._on_add_filter_click
        
        sp_filter.Children.Add(lbl_add_filter)
        sp_filter.Children.Add(self.txtAddFilter)
        sp_filter.Children.Add(btn_add_filter)
        sp_filter.Children.Add(self.wp_filters)
        
        Grid.SetRow(sp_filter, 2); main_layout.Children.Add(sp_filter)

        # -- DataGrid --
        self.dg = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, RowHeight=30, 
                           GridLinesVisibility=0, SelectionMode=DataGridSelectionMode.Extended,
                           Background=BG_APP, RowBackground=BG_CARD, AlternatingRowBackground=ROW_ALT_BG,
                           BorderBrush=BORDER_LINE, Foreground=TEXT_MAIN)
        self.dg.LoadingRow += self._on_dg_loading_row
        
        # --- Template Column สำหรับ Sync Checkbox + Spacebar ---
        chk_factory = FrameworkElementFactory(CheckBox)
        chk_factory.SetBinding(ToggleButton.IsCheckedProperty, Binding("Include", UpdateSourceTrigger=UpdateSourceTrigger.PropertyChanged))
        chk_factory.AddHandler(ToggleButton.ClickEvent, RoutedEventHandler(self._on_check_click))
        chk_factory.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center)
        chk_factory.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center)
        
        dt = DataTemplate()
        dt.VisualTree = chk_factory
        
        col_chk = DataGridTemplateColumn()
        col_chk.Header = "X"
        col_chk.CellTemplate = dt
        col_chk.Width = DataGridLength(35)
        self.dg.Columns.Add(col_chk)
        
        self.dg.PreviewKeyDown += self._on_dg_keydown # รองรับการกดสเปซบาร์
        
        self.dg.Columns.Add(self._make_badge_column("Group", "ViewGroup", "GroupBg", "GroupFg", 100))
        self.dg.Columns.Add(self._make_badge_column("Sub", "SubGroup", "SubBg", "SubFg", 110))
        self.dg.Columns.Add(DataGridTextColumn(Header="Number", Binding=Binding("Number"), Width=DataGridLength(170), IsReadOnly=True))
        self.dg.Columns.Add(DataGridTextColumn(Header="Sheet Name", Binding=Binding("Name"), Width=DataGridLength(1, DataGridLengthUnitType.Star), IsReadOnly=True))
        self.dg.Columns.Add(self._make_badge_column("Rev", "Revision", "RevBg", "RevFg", 70))

        # Preview Filename column with Duplicate color & tooltip
        pv_factory = FrameworkElementFactory(TextBlock)
        pv_factory.SetBinding(TextBlock.TextProperty, Binding("PreviewName"))
        pv_factory.SetBinding(TextBlock.ForegroundProperty, Binding("PreviewFg"))
        pv_factory.SetBinding(FrameworkElement.ToolTipProperty, Binding("DupTooltip"))
        pv_factory.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center)
        pv_factory.SetValue(FrameworkElement.MarginProperty, Thickness(6, 0, 6, 0))
        dt_pv = DataTemplate()
        dt_pv.VisualTree = pv_factory
        col_pv = DataGridTemplateColumn()
        col_pv.Header = "Preview Filename"
        col_pv.CellTemplate = dt_pv
        col_pv.Width = DataGridLength(340)
        col_pv.SortMemberPath = "PreviewName"
        self.dg.Columns.Add(col_pv)
        
        Grid.SetRow(self.dg, 3); main_layout.Children.Add(self.dg)

        # 3. FOOTER
        self.btnRun = Button(Content="START MULTI-EXPORT (0 SHEETS)", Height=60, Background=BTN_PRIMARY, 
                             Foreground=TEXT_INVERT, FontWeight=FontWeights.Bold, FontSize=16, BorderThickness=Thickness(0))
        self.btnRun.Click += self._on_run
        Grid.SetRow(self.btnRun, 2); root_grid.Children.Add(self.btnRun)

    # --- LOGIC ---
    def _initial_load(self, s, e):
        self._refresh_data()
        self._load_view_groups()
        self._load_dwg_setups()
        self._load_profiles_from_disk()
        self._load_project_params_list()
        self._load_all_params()
        self._load_last_settings() 
        self._update_all_previews()
        self._update_checked_count()

    def _on_dg_loading_row(self, sender, e):
        try:
            item = e.Row.Item
            if getattr(item, 'IsDuplicate', False):
                e.Row.Background = ROW_DUP_BG
            elif getattr(item, 'Include', False):
                e.Row.Background = ROW_CHECKED_BG
            else:
                e.Row.Background = BG_CARD if (e.Row.GetIndex() % 2 == 0) else ROW_ALT_BG
        except:
            pass

    def _load_dwg_setups(self):
        if not hasattr(self, 'cboDwgSetup'): return
        self._ignore_events = True
        self.cboDwgSetup.Items.Clear()
        self.cboDwgSetup.Items.Add("- Default -")
        try:
            setups = DB.FilteredElementCollector(doc).OfClass(DB.ExportDWGSettings).ToElements()
            names = sorted([s.Name for s in setups if s.Name])
            for n in names:
                self.cboDwgSetup.Items.Add(n)
        except:
            pass
        self.cboDwgSetup.SelectedIndex = 0
        self._ignore_events = False

    def _on_show_checked_toggle(self, s, e):
        if hasattr(self, 'btnShowChecked'):
            if self.btnShowChecked.IsChecked:
                self.btnShowChecked.Background = ACCENT
                self.btnShowChecked.Foreground = TEXT_INVERT
            else:
                self.btnShowChecked.Background = hex_brush("#f1f5f9")
                self.btnShowChecked.Foreground = TEXT_MAIN
        self._filter_grid(None, None)

    def _move_selected_row(self, delta):
        try:
            if not self.dg.SelectedItem:
                return
            item = self.dg.SelectedItem
            idx = self._all_items.index(item)
            new_idx = idx + delta
            if new_idx < 0 or new_idx >= len(self._all_items):
                return
            self._all_items[idx], self._all_items[new_idx] = self._all_items[new_idx], self._all_items[idx]
            self._filter_grid(None, None)
            self.dg.SelectedItem = item
            self.dg.ScrollIntoView(item)
        except:
            pass
        
    def _on_check_click(self, sender, e):
        try:
            if self._ignore_events: return
            item = sender.DataContext
            if item in self.dg.SelectedItems and self.dg.SelectedItems.Count > 1:
                is_checked = sender.IsChecked
                self._ignore_events = True
                for sel_item in self.dg.SelectedItems:
                    sel_item.Include = is_checked
                self.dg.Items.Refresh()
                self._ignore_events = False
            else:
                if item:
                    item.Include = bool(sender.IsChecked)
                self.dg.Items.Refresh()
            self._update_checked_count()
        except: pass

    def _on_dg_keydown(self, sender, e):
        try:
            if e.Key == Key.Space and self.dg.SelectedItems.Count > 0:
                self._ignore_events = True
                new_state = not self.dg.SelectedItems[0].Include
                for item in self.dg.SelectedItems:
                    item.Include = new_state
                self.dg.Items.Refresh()
                self._ignore_events = False
                self._update_checked_count()
                e.Handled = True
        except: pass

    def _toggle_sub_popup(self, s, e):
        self.popSub.IsOpen = not self.popSub.IsOpen

    def _on_sub_select_all(self, s, e):
        self._ignore_events = True
        for chk in self._sub_checkboxes:
            chk.IsChecked = True
        self._ignore_events = False
        self._update_sub_button_text()
        self._filter_grid(None, None)

    def _on_sub_clear_all(self, s, e):
        self._ignore_events = True
        for chk in self._sub_checkboxes:
            chk.IsChecked = False
        self._ignore_events = False
        self._update_sub_button_text()
        self._filter_grid(None, None)

    def _on_sub_check_changed(self, s, e):
        if self._ignore_events: return
        self._update_sub_button_text()
        self._filter_grid(None, None)

    def _update_sub_button_text(self):
        if not hasattr(self, '_sub_checkboxes') or not hasattr(self, 'btnSubGroup'): return
        checked = [chk for chk in self._sub_checkboxes if chk.IsChecked]
        total = len(self._sub_checkboxes)
        if len(checked) == 0 or len(checked) == total:
            self.btnSubGroup.Content = "- All Subs - ▾"
            self.btnSubGroup.ToolTip = "Showing all subs (no filter)"
        elif len(checked) == 1:
            self.btnSubGroup.Content = str(checked[0].Content) + " ▾"
            self.btnSubGroup.ToolTip = str(checked[0].Content)
        else:
            self.btnSubGroup.Content = "Subs (" + str(len(checked)) + ") ▾"
            self.btnSubGroup.ToolTip = ", ".join(str(c.Content) for c in checked)

    def _update_checked_count(self):
        try:
            total_items = len(self._all_items)
            checked_items = sum(1 for i in self._all_items if i.Include)
            visible_items = self.dg.Items.Count if (self.dg and self.dg.Items) else total_items

            if hasattr(self, 'lblCheckedCount'):
                if visible_items < total_items:
                    self.lblCheckedCount.Text = "✓ Checked: {} / {} (Filtered: {})".format(checked_items, total_items, visible_items)
                else:
                    self.lblCheckedCount.Text = "✓ Checked: {} / {} sheets".format(checked_items, total_items)

            if hasattr(self, 'btnRun'):
                self.btnRun.Content = "START MULTI-EXPORT ({} SHEETS SELECTED)".format(checked_items)

            dup_count = sum(1 for i in self._all_items if getattr(i, 'IsDuplicate', False))
            self._update_mole_speech(checked_items, dup_count)
        except:
            pass

    def _on_save_profile(self, s, e):
        n = self.txtProfileName.Text.strip()
        if not n: return
        self._profiles[n] = {
            'prefix': self.txtPrefix.Text, 'suffix': self.txtSuffix.Text, 'pattern': self.txtPattern.Text, 
            'path': self.txtPath.Text, 'color': self.cboColor.SelectedIndex,
            'zoom': self.cboZoom.SelectedIndex,
            'dwg_setup': str(self.cboDwgSetup.SelectedItem) if self.cboDwgSetup.SelectedItem else '- Default -',
            'pdf': self.chkPDF.IsChecked, 'dwg': self.chkDWG.IsChecked, 'ifc': self.chkIFC.IsChecked, 'nwc': self.chkNWC.IsChecked,
            'combine': self.chkCombine.IsChecked, 'combine_name': self.txtCombineName.Text,
            'combine_per_group': self.chkCombinePerGroup.IsChecked,
            'excel': self.chkExcel.IsChecked, 'auto_folder': self.chkAutoFolder.IsChecked,
            'folder_mode': self.cboFolderMode.SelectedIndex,
            'view_links': self.chkViewLinks.IsChecked,
            'hide_ref_worksets': self.chkHideRefWorksets.IsChecked,
            'hide_unref_view_tags': self.chkHideUnrefViewTags.IsChecked,
            'hide_scope_boxes': self.chkHideScopeBoxes.IsChecked,
            'hide_crop_boundaries': self.chkHideCropBoundaries.IsChecked,
            'replace_halftone': self.chkReplaceHalftone.IsChecked,
            'region_edges_mask': self.chkRegionEdgesMask.IsChecked
        }
        with open(CONFIG_FILE, 'w') as f: json.dump(self._profiles, f)
        self._load_profiles_from_disk()
        self._ignore_events = True
        self.cboProfile.SelectedItem = n
        self._ignore_events = False
        self._toast("Saved Profile: " + n)

    def _on_delete_profile(self, s, e):
        n = self.cboProfile.SelectedItem
        if n in self._profiles:
            del self._profiles[n]
            with open(CONFIG_FILE, 'w') as f: json.dump(self._profiles, f)
            self._load_profiles_from_disk(); self.txtProfileName.Text = ""
            self._toast("Deleted")

    def _profiles_to_xml(self, profiles):
        import xml.etree.ElementTree as ET
        root = ET.Element("Profiles")
        for name, data in profiles.items():
            prof_el = ET.SubElement(root, "Profile")
            name_el = ET.SubElement(prof_el, "Name")
            name_el.text = name
            
            for key, val in data.items():
                key_el = ET.SubElement(prof_el, key)
                if isinstance(val, bool):
                    key_el.text = "true" if val else "false"
                elif val is None:
                    key_el.text = ""
                else:
                    key_el.text = str(val)
        
        try:
            from xml.dom import minidom
            raw_xml = ET.tostring(root, "utf-8")
            parsed = minidom.parseString(raw_xml)
            return parsed.toprettyxml(indent="  ", encoding="utf-8")
        except Exception:
            return ET.tostring(root, "utf-8")

    def _xml_to_profiles(self, xml_path):
        import xml.etree.ElementTree as ET
        tree = ET.parse(xml_path)
        root = tree.getroot()
        
        profiles = {}
        profile_elements = root.findall(".//Profile")
        for p_el in profile_elements:
            name_el = p_el.find("Name")
            if name_el is None or not name_el.text:
                continue
            name = name_el.text.strip()
            
            p_data = {
                'prefix': '', 'suffix': '', 'pattern': '{SheetNumber}_{SheetName}', 
                'path': '', 'color': 0, 
                'pdf': True, 'dwg': False, 'ifc': False, 'nwc': False,
                'combine': False, 'combine_name': 'Combined_Set',
                'excel': False, 'auto_folder': True,
                'view_links': False, 'hide_ref_worksets': False,
                'hide_unref_view_tags': False, 'hide_scope_boxes': False,
                'hide_crop_boundaries': False, 'replace_halftone': False,
                'region_edges_mask': False
            }
            
            temp_info = p_el.find("TemplateInfo")
            if temp_info is not None:
                path_el = temp_info.find("CreateExportFolderPath")
                if path_el is not None and path_el.text:
                    p_data['path'] = path_el.text.strip()
                    
                pdf_el = temp_info.find("IsPDFChecked")
                if pdf_el is not None:
                    p_data['pdf'] = pdf_el.text.strip().lower() == "true"
                    
                dwg_el = temp_info.find("IsDWGChecked")
                if dwg_el is not None:
                    p_data['dwg'] = dwg_el.text.strip().lower() == "true"
                    
                ifc_el = temp_info.find("IsIFCChecked")
                if ifc_el is not None:
                    p_data['ifc'] = ifc_el.text.strip().lower() == "true"
                    
                nwc_el = temp_info.find("IsNWCChecked")
                if nwc_el is not None:
                    p_data['nwc'] = nwc_el.text.strip().lower() == "true"
                    
                sheet_params = temp_info.find("SelectSheetParameters")
                if sheet_params is not None:
                    comb_name_el = sheet_params.find("CombineParameterName")
                    if comb_name_el is not None and comb_name_el.text:
                        pattern = comb_name_el.text.strip()
                        pattern = pattern.replace("Sheet Number", "{SheetNumber}").replace("Sheet Name", "{SheetName}").replace("Current Revision", "{Current Revision}")
                        p_data['pattern'] = pattern
                
                color_el = temp_info.find("Color")
                if color_el is not None and color_el.text:
                    p_data['color'] = 1 if color_el.text.strip().lower() == "b&w" else 0
                    
                view_links_el = temp_info.find("ViewLink")
                if view_links_el is not None:
                    p_data['view_links'] = view_links_el.text.strip().lower() == "true"
                    
                hide_scope_el = temp_info.find("HideScopeBox")
                if hide_scope_el is not None:
                    p_data['hide_scope_boxes'] = hide_scope_el.text.strip().lower() == "true"
                    
                hide_unref_el = temp_info.find("HideUnreferencedTags")
                if hide_unref_el is not None:
                    p_data['hide_unref_view_tags'] = hide_unref_el.text.strip().lower() == "true"
                    
                hide_crop_el = temp_info.find("HideCropBoundaries")
                if hide_crop_el is not None:
                    p_data['hide_crop_boundaries'] = hide_crop_el.text.strip().lower() == "true"
                    
                replace_halftone_el = temp_info.find("ReplaceHalftone")
                if replace_halftone_el is not None:
                    p_data['replace_halftone'] = replace_halftone_el.text.strip().lower() == "true"
                    
                mask_coincident_el = temp_info.find("MaskCoincidentLines")
                if mask_coincident_el is not None:
                    p_data['region_edges_mask'] = mask_coincident_el.text.strip().lower() == "true"
            else:
                for key in p_data.keys():
                    child = p_el.find(key)
                    if child is not None and child.text is not None:
                        txt = child.text.strip()
                        if txt.lower() == "true":
                            p_data[key] = True
                        elif txt.lower() == "false":
                            p_data[key] = False
                        elif txt.isdigit():
                            p_data[key] = int(txt)
                        else:
                            p_data[key] = txt
                            
            profiles[name] = p_data
            
        return profiles

    def _on_export_config(self, s, e):
        dialog = SaveFileDialog()
        dialog.Title = "Export Profiles"
        dialog.Filter = "JSON Files (*.json)|*.json|XML Files (*.xml)|*.xml"
        dialog.FileName = "pymole_profiles_backup"
        if dialog.ShowDialog() == DialogResult.OK:
            dest = dialog.FileName
            ext = os.path.splitext(dest)[1].lower()
            try:
                if ext == ".json":
                    with open(dest, 'w') as f:
                        json.dump(self._profiles, f, indent=4)
                elif ext == ".xml":
                    xml_content = self._profiles_to_xml(self._profiles)
                    with open(dest, 'w') as f:
                        f.write(xml_content)
                self._toast("Config Exported!")
            except Exception as ex:
                forms.alert("Export Error:\n" + str(ex))

    def _on_import_config(self, s, e):
        dialog = OpenFileDialog()
        dialog.Title = "Import Profiles"
        dialog.Filter = "JSON and XML Files (*.json;*.xml)|*.json;*.xml|JSON Files (*.json)|*.json|XML Files (*.xml)|*.xml"
        if dialog.ShowDialog() == DialogResult.OK:
            src = dialog.FileName
            ext = os.path.splitext(src)[1].lower()
            try:
                if ext == ".json":
                    with open(src, 'r') as f:
                        self._profiles.update(json.load(f))
                elif ext == ".xml":
                    imported = self._xml_to_profiles(src)
                    self._profiles.update(imported)
                
                with open(CONFIG_FILE, 'w') as f:
                    json.dump(self._profiles, f, indent=4)
                self._load_profiles_from_disk()
                self._toast("Config Imported!")
            except Exception as ex:
                forms.alert("Import Error:\n" + str(ex))

    def _select_combo_by_text(self, cbo, text_val):
        if not cbo or not text_val:
            return
        for idx, item in enumerate(cbo.Items):
            if str(item) == str(text_val):
                cbo.SelectedIndex = idx
                return

    def _on_profile_select(self, s, e):
        if self._ignore_events: return
        n = self.cboProfile.SelectedItem
        if n in self._profiles:
            self._ignore_events = True
            p = self._profiles[n]
            self.txtProfileName.Text = n
            self.txtPrefix.Text = p.get('prefix', '')
            self.txtSuffix.Text = p.get('suffix', '')
            self.txtPattern.Text = p.get('pattern', '')
            self.txtPath.Text = p.get('path', '')
            self.cboColor.SelectedIndex = p.get('color', 0)
            self.cboZoom.SelectedIndex = p.get('zoom', 0)
            self._select_combo_by_text(self.cboDwgSetup, p.get('dwg_setup', '- Default -'))
            self.chkPDF.IsChecked = p.get('pdf', True)
            self.chkDWG.IsChecked = p.get('dwg', False)
            self.chkIFC.IsChecked = p.get('ifc', False)
            self.chkNWC.IsChecked = p.get('nwc', False)
            self.chkCombine.IsChecked = p.get('combine', False)
            self.txtCombineName.Text = p.get('combine_name', 'Combined_Set')
            self.chkCombinePerGroup.IsChecked = p.get('combine_per_group', False)
            self.chkExcel.IsChecked = p.get('excel', False)
            self.chkAutoFolder.IsChecked = p.get('auto_folder', True)
            self.cboFolderMode.SelectedIndex = p.get('folder_mode', 0)
            
            self.chkViewLinks.IsChecked = p.get('view_links', False)
            self.chkHideRefWorksets.IsChecked = p.get('hide_ref_worksets', False)
            self.chkHideUnrefViewTags.IsChecked = p.get('hide_unref_view_tags', False)
            self.chkHideScopeBoxes.IsChecked = p.get('hide_scope_boxes', False)
            self.chkHideCropBoundaries.IsChecked = p.get('hide_crop_boundaries', False)
            self.chkReplaceHalftone.IsChecked = p.get('replace_halftone', False)
            self.chkRegionEdgesMask.IsChecked = p.get('region_edges_mask', False)
            
            self._ignore_events = False
            self._toggle_ui(None, None); self._update_all_previews()

    def _save_current_as_last(self):
        try:
            data = {
                'last_profile': self.cboProfile.SelectedItem,
                'path': self.txtPath.Text, 
                'pattern': self.txtPattern.Text,
                'prefix': self.txtPrefix.Text,
                'suffix': self.txtSuffix.Text,
                'color': self.cboColor.SelectedIndex,
                'zoom': self.cboZoom.SelectedIndex,
                'dwg_setup': str(self.cboDwgSetup.SelectedItem) if self.cboDwgSetup.SelectedItem else '- Default -',
                'pdf': self.chkPDF.IsChecked,
                'dwg': self.chkDWG.IsChecked,
                'ifc': self.chkIFC.IsChecked,
                'nwc': self.chkNWC.IsChecked,
                'combine': self.chkCombine.IsChecked,
                'combine_name': self.txtCombineName.Text,
                'combine_per_group': self.chkCombinePerGroup.IsChecked,
                'excel': self.chkExcel.IsChecked,
                'auto_folder': self.chkAutoFolder.IsChecked,
                'folder_mode': self.cboFolderMode.SelectedIndex,
                'view_links': self.chkViewLinks.IsChecked,
                'hide_ref_worksets': self.chkHideRefWorksets.IsChecked,
                'hide_unref_view_tags': self.chkHideUnrefViewTags.IsChecked,
                'hide_scope_boxes': self.chkHideScopeBoxes.IsChecked,
                'hide_crop_boundaries': self.chkHideCropBoundaries.IsChecked,
                'replace_halftone': self.chkReplaceHalftone.IsChecked,
                'region_edges_mask': self.chkRegionEdgesMask.IsChecked,
                'custom_filters': [chk.Content for chk in self._filter_checkboxes],
                'selected_subs': [chk.Content for chk in self._sub_checkboxes if chk.IsChecked] if hasattr(self, '_sub_checkboxes') else []
            }
            with open(LAST_SETTING_FILE, 'w') as f: json.dump(data, f)
        except: pass

    def _load_last_settings(self):
        src_file = LAST_SETTING_FILE if os.path.exists(LAST_SETTING_FILE) else LEGACY_LAST_SETTING_FILE
        if os.path.exists(src_file):
            try:
                with open(src_file, 'r') as f: d = json.load(f)
                
                self._ignore_events = True
                
                self.txtPath.Text = d.get('path', '')
                self.txtPattern.Text = d.get('pattern', '{SheetNumber}_{SheetName}')
                self.txtPrefix.Text = d.get('prefix', '')
                self.txtSuffix.Text = d.get('suffix', '')
                self.cboColor.SelectedIndex = d.get('color', 0)
                self.cboZoom.SelectedIndex = d.get('zoom', 0)
                self._select_combo_by_text(self.cboDwgSetup, d.get('dwg_setup', '- Default -'))
                self.chkPDF.IsChecked = d.get('pdf', True)
                self.chkDWG.IsChecked = d.get('dwg', False)
                self.chkIFC.IsChecked = d.get('ifc', False)
                self.chkNWC.IsChecked = d.get('nwc', False)
                self.chkCombine.IsChecked = d.get('combine', False)
                self.txtCombineName.Text = d.get('combine_name', 'Combined_Set')
                self.chkCombinePerGroup.IsChecked = d.get('combine_per_group', False)
                self.chkExcel.IsChecked = d.get('excel', False)
                self.chkAutoFolder.IsChecked = d.get('auto_folder', True)
                self.cboFolderMode.SelectedIndex = d.get('folder_mode', 0)
                
                self.chkViewLinks.IsChecked = d.get('view_links', False)
                self.chkHideRefWorksets.IsChecked = d.get('hide_ref_worksets', False)
                self.chkHideUnrefViewTags.IsChecked = d.get('hide_unref_view_tags', False)
                self.chkHideScopeBoxes.IsChecked = d.get('hide_scope_boxes', False)
                self.chkHideCropBoundaries.IsChecked = d.get('hide_crop_boundaries', False)
                self.chkReplaceHalftone.IsChecked = d.get('replace_halftone', False)
                self.chkRegionEdgesMask.IsChecked = d.get('region_edges_mask', False)
                
                lp = d.get('last_profile')
                if lp and lp in self._profiles:
                    self.cboProfile.SelectedItem = lp
                    self.txtProfileName.Text = lp
                    
                custom_filters = d.get('custom_filters', [])
                for f_text in custom_filters:
                    self._add_filter_ui(f_text)
                    
                sel_subs = d.get('selected_subs', [])
                if hasattr(self, '_sub_checkboxes') and sel_subs:
                    for chk in self._sub_checkboxes:
                        if chk.Content in sel_subs:
                            chk.IsChecked = True
                    self._update_sub_button_text()
                    
                self._ignore_events = False
                self._toggle_ui(None, None)
            except: 
                self._ignore_events = False

    def _refresh_data(self):
        sheets = DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet).ToElements()
        browser_org = None
        try:
            browser_org = DB.BrowserOrganization.GetCurrentBrowserOrganizationForSheets(doc)
        except:
            pass
        self._all_items = [ExportItem(s, browser_org) for s in sheets if not s.IsPlaceholder]
        self._all_items.sort(key=lambda x: (x.ViewGroup, x.SubGroup, x.Number))
        self.dg.ItemsSource = ObservableCollection[ExportItem](self._all_items)
        self._update_checked_count()

    def _load_view_groups(self):
        if not hasattr(self, 'cboViewGroup'): return
        self._ignore_events = True
        self.cboViewGroup.Items.Clear()
        self.cboViewGroup.Items.Add("- All Groups -")
        groups = sorted(list(set(i.ViewGroup for i in self._all_items if i.ViewGroup)))
        for g in groups:
            self.cboViewGroup.Items.Add(g)
        self.cboViewGroup.SelectedIndex = 0
        
        # Populate Sub Checkboxes
        self._sub_checkboxes = []
        if hasattr(self, 'spSubCheckboxes'):
            self.spSubCheckboxes.Children.Clear()
            subs = sorted(list(set(i.SubGroup for i in self._all_items if i.SubGroup)))
            for s in subs:
                chk = CheckBox(Content=s, IsChecked=False, Foreground=TEXT_MAIN, Margin=Thickness(0,3,0,3), FontSize=12)
                chk.Checked += self._on_sub_check_changed
                chk.Unchecked += self._on_sub_check_changed
                self._sub_checkboxes.append(chk)
                self.spSubCheckboxes.Children.Add(chk)
            self._update_sub_button_text()
            
        self._ignore_events = False

    def _on_view_group_select(self, s, e):
        self._filter_grid(None, None)

    def _load_profiles_from_disk(self):
        src_cfg = CONFIG_FILE if os.path.exists(CONFIG_FILE) else LEGACY_CONFIG_FILE
        if os.path.exists(src_cfg):
            with open(src_cfg, 'r') as f: self._profiles = json.load(f)
            self.cboProfile.Items.Clear()
            for k in sorted(self._profiles.keys()): self.cboProfile.Items.Add(k)

    def _load_project_params_list(self):
        for p in ["SheetCollection", "ViewGroup", "SubGroup", "SheetNumber", "SheetName", "Current Revision", "Drawn By", "Checked By", "Approved By"]: self.lstP.Items.Add(p)

    def _update_all_previews(self):
        if self._ignore_events: return
        pat = self.txtPattern.Text; pre = self.txtPrefix.Text; suf = self.txtSuffix.Text
        seen_counts = {}
        for item in self._all_items:
            fn = pre + pat + suf
            fn = fn.replace("{SheetNumber}", item.Number).replace("{SheetName}", item.Name).replace("{Current Revision}", item.Revision)
            fn = fn.replace("{ViewGroup}", item.ViewGroup).replace("{SubGroup}", item.SubGroup)
            if "{" in fn:
                for p_name in [x.strip("{}") for x in re.findall(r'\{.*?\}', fn)]:
                    val = item.get_param_val(p_name)
                    fn = fn.replace("{" + p_name + "}", val)
            item.PreviewName = self._sanitize(fn)
            key = (item.ViewGroup, item.PreviewName.lower())
            seen_counts[key] = seen_counts.get(key, 0) + 1

        dup_count = 0
        for item in self._all_items:
            key = (item.ViewGroup, item.PreviewName.lower())
            is_dup = seen_counts.get(key, 0) > 1 and bool(item.PreviewName)
            item.IsDuplicate = is_dup
            item.PreviewFg = DUP_TEXT_FG if is_dup else TEXT_MAIN
            item.DupTooltip = "Duplicate filename in the same Group! Add {SheetNumber} to avoid overwrite." if is_dup else None
            if is_dup:
                dup_count += 1

        if hasattr(self, 'borderDupWarn') and hasattr(self, 'lblDupWarn'):
            if dup_count > 0:
                self.lblDupWarn.Text = "⚠ Duplicate: {}".format(dup_count)
                self.borderDupWarn.Visibility = Visibility.Visible
            else:
                self.borderDupWarn.Visibility = Visibility.Collapsed

        checked_items = sum(1 for i in self._all_items if i.Include)
        self._update_mole_speech(checked_items, dup_count)
        self.dg.Items.Refresh()

    def _on_check_high(self, s, e):
        for i in self.dg.SelectedItems: i.Include = True
        self.dg.Items.Refresh()
        self._update_checked_count()

    def _on_uncheck_high(self, s, e):
        for i in self.dg.SelectedItems: i.Include = False
        self.dg.Items.Refresh()
        self._update_checked_count()

    def _toggle_ui(self, s, e):
        is_comb = bool(self.chkCombine.IsChecked)
        self.spCombine.Visibility = Visibility.Visible if is_comb else Visibility.Collapsed
        self.spSingle.Visibility = Visibility.Collapsed if is_comb else Visibility.Visible
        if hasattr(self, 'chkCombinePerGroup'):
            self.chkCombinePerGroup.Visibility = Visibility.Visible if is_comb else Visibility.Collapsed

    def _on_text_change(self, s, e): self._update_all_previews()

    def _on_browse(self, s, e):
        p = forms.pick_folder()
        if p: self.txtPath.Text = p

    def _on_open_folder(self, s, e):
        if os.path.exists(self.txtPath.Text): os.startfile(self.txtPath.Text)

    def _set_all(self, val):
        for i in self.dg.ItemsSource: i.Include = val
        self.dg.Items.Refresh()
        self._update_checked_count()

    def _filter_grid(self, s, e):
        if self._ignore_events: return
        t = self.txtSearch.Text.lower().strip()
        active_filters = [chk.Content.lower() for chk in self._filter_checkboxes if chk.IsChecked]
        
        sel_group = None
        if hasattr(self, 'cboViewGroup') and self.cboViewGroup.SelectedItem:
            g_str = str(self.cboViewGroup.SelectedItem)
            if g_str != "- All Groups -":
                sel_group = g_str
                
        selected_subs = []
        if hasattr(self, '_sub_checkboxes'):
            selected_subs = [chk.Content for chk in self._sub_checkboxes if chk.IsChecked]
            if len(selected_subs) == len(self._sub_checkboxes):
                selected_subs = []
        
        show_checked_only = hasattr(self, 'btnShowChecked') and bool(self.btnShowChecked.IsChecked)
        
        filtered = []
        for i in self._all_items:
            if show_checked_only and not i.Include:
                continue
            if sel_group and i.ViewGroup != sel_group:
                continue
            if selected_subs and i.SubGroup not in selected_subs:
                continue
                
            num = i.Number.lower()
            name = i.Name.lower()
            vg = i.ViewGroup.lower()
            sg = i.SubGroup.lower()
            
            match_search = not t or (t in num or t in name or t in vg or t in sg)
            
            match_buttons = True
            for f in active_filters:
                if f not in num and f not in name and f not in vg and f not in sg:
                    match_buttons = False
                    break
                    
            if match_search and match_buttons:
                filtered.append(i)
                
        self.dg.ItemsSource = ObservableCollection[ExportItem](filtered)
        self._update_checked_count()

    def _on_add_filter_click(self, s, e):
        text = self.txtAddFilter.Text.strip()
        if text:
            if text.lower() not in [chk.Content.lower() for chk in self._filter_checkboxes]:
                self._add_filter_ui(text)
                self.txtAddFilter.Text = ""
                self._filter_grid(None, None)

    def _on_add_filter_keydown(self, s, e):
        if e.Key == Key.Enter:
            self._on_add_filter_click(None, None)
            e.Handled = True

    def _add_filter_ui(self, text):
        border = Border(Background=hex_brush("#f1f5f9"), BorderBrush=BORDER_LINE, BorderThickness=Thickness(1), CornerRadius=CornerRadius(4), Margin=Thickness(0,0,5,0), Padding=Thickness(5,0,2,0))
        sp = StackPanel(Orientation=Orientation.Horizontal)
        
        chk = CheckBox(Content=text, IsChecked=False, VerticalAlignment=VerticalAlignment.Center, Foreground=TEXT_MAIN, Margin=Thickness(0,0,5,0))
        chk.Checked += lambda s,e: self._filter_grid(None, None)
        chk.Unchecked += lambda s,e: self._filter_grid(None, None)
        
        btn_del = Button(Content="x", Background=hex_brush("#00000000"), Foreground=TEXT_MUTED, BorderThickness=Thickness(0), FontSize=10, Padding=Thickness(4,0,4,0), VerticalAlignment=VerticalAlignment.Center)
        btn_del.Click += lambda s,e: self._remove_filter(border, chk)
        
        sp.Children.Add(chk)
        sp.Children.Add(btn_del)
        border.Child = sp
        self.wp_filters.Children.Add(border)
        self._filter_checkboxes.append(chk)

    def _remove_filter(self, border, chk):
        self.wp_filters.Children.Remove(border)
        if chk in self._filter_checkboxes:
            self._filter_checkboxes.remove(chk)
        self._filter_grid(None, None)



    def _add_param(self, s, e):
        if self.lstP.SelectedItem:
            tk = "{" + self.lstP.SelectedItem + "}"
            if self.chkCombine.IsChecked: self.txtCombineName.AppendText(tk)
            else: self.txtPattern.AppendText(tk); self._update_all_previews()

    def _filter_params(self, s, e):
        t = self.txtPSearch.Text.lower()
        self.lstP.Items.Clear()
        for p in self._all_params:
            if t in p.lower(): self.lstP.Items.Add(p)

    def _load_all_params(self):
        p_names = set(["SheetCollection", "ViewGroup", "SubGroup"])
        for item in self._all_items:
            for p in item.item_obj.Parameters:
                if p.Definition: p_names.add(p.Definition.Name)
        for p in doc.ProjectInformation.Parameters:
            if p.Definition: p_names.add(p.Definition.Name)
        self._all_params = sorted(list(p_names))
        self._filter_params(None, None)

    def _toast(self, msg):
        try: output.get_output().toast(msg)
        except: pass

    def _sanitize(self, name):
        return re.sub(r'[\\/*?:"<>|]', "_", name).strip()

    # --- ฟังก์ชันนี้ถูกปรับเปลี่ยนให้ใช้ชื่อไฟล์เดิมเพื่อทำการเขียนทับแทนการเพิ่ม _01, _02 ---
    def _get_safe_filename(self, folder, base_name, ext):
        max_len = 250 - len(folder) - len(ext)
        if max_len <= 0: return base_name 
        
        if len(base_name) > max_len:
            base_name = base_name[:max_len].strip()
            
        return base_name

    def _csv_escape(self, val):
        s = u"{}".format(val if val is not None else "")
        if any(ch in s for ch in [',', '"', '\n', '\r']):
            s = u'"{}"'.format(s.replace(u'"', u'""'))
        return s

    def _create_excel(self, items, folder):
        try:
            csv_p = os.path.join(folder, "Transmittal_{}.csv".format(datetime.datetime.now().strftime("%Y%m%d_%H%M")))
            today_str = str(datetime.datetime.now().date())
            lines = [u"Group,Sub,Sheet Number,Sheet Name,Revision,Preview Filename,Export Date"]
            for i in items:
                row = [
                    self._csv_escape(i.ViewGroup),
                    self._csv_escape(i.SubGroup),
                    self._csv_escape(i.Number),
                    self._csv_escape(i.Name),
                    self._csv_escape(i.Revision),
                    self._csv_escape(i.PreviewName),
                    self._csv_escape(today_str)
                ]
                lines.append(u",".join(row))
            with codecs.open(csv_p, 'w', encoding='utf-8-sig') as f:
                f.write(u"\r\n".join(lines))
            return csv_p
        except Exception:
            return None

    def _apply_pdf_options(self, opt):
        color_idx = self.cboColor.SelectedIndex
        if color_idx == 1:
            opt.ColorDepth = DB.ColorDepthType.BlackLine
        elif color_idx == 2:
            opt.ColorDepth = DB.ColorDepthType.GrayScale
        else:
            opt.ColorDepth = DB.ColorDepthType.Color

        if hasattr(self, 'cboZoom') and self.cboZoom.SelectedIndex == 1:
            opt.ZoomType = DB.ZoomType.FitToPage
        else:
            opt.ZoomType = DB.ZoomType.Zoom
            opt.ZoomPercentage = 100

        try:
            if self.chkViewLinks.IsChecked: opt.ViewLinksInBlue = True
        except: pass
        try:
            if self.chkHideRefWorksets.IsChecked: opt.HideReferenceWorksets = True
        except: pass
        try:
            if self.chkHideUnrefViewTags.IsChecked: opt.HideUnreferencedViewTags = True
        except: pass
        try:
            if self.chkHideScopeBoxes.IsChecked: opt.HideScopeBoxes = True
        except: pass
        try:
            if self.chkHideCropBoundaries.IsChecked: opt.HideCropBoundaries = True
        except: pass
        try:
            if self.chkReplaceHalftone.IsChecked: opt.ReplaceHalftoneWithThinLines = True
        except: pass
        try:
            if self.chkRegionEdgesMask.IsChecked: opt.RegionEdgesMaskCoincidentLines = True
        except: pass

    def _build_dwg_options(self):
        opt_dwg = None
        setup_name = str(self.cboDwgSetup.SelectedItem) if (hasattr(self, 'cboDwgSetup') and self.cboDwgSetup.SelectedItem) else "- Default -"
        if setup_name and setup_name != "- Default -":
            try:
                opt_dwg = DB.DWGExportOptions.GetPredefinedOptions(doc, setup_name)
            except:
                opt_dwg = None
        if not opt_dwg:
            opt_dwg = DB.DWGExportOptions()
        opt_dwg.MergedViews = True
        return opt_dwg

    def _resolve_target_dir(self, base_folder, fmt_name, group_name, sub_name):
        if not self.chkAutoFolder.IsChecked:
            return base_folder
        vg_safe = self._sanitize(group_name) or "Ungrouped"
        sg_safe = self._sanitize(sub_name)
        mode = self.cboFolderMode.SelectedIndex if hasattr(self, 'cboFolderMode') else 0
        if mode == 1:
            target = os.path.join(base_folder, fmt_name, vg_safe, sg_safe) if sg_safe else os.path.join(base_folder, fmt_name, vg_safe)
        elif mode == 2:
            target = os.path.join(base_folder, vg_safe, fmt_name)
        else:
            target = os.path.join(base_folder, fmt_name, vg_safe)
        if not os.path.exists(target):
            os.makedirs(target)
        return target

    def _clear_revit_selection_for_export(self):
        try:
            uidoc = revit.uidoc
            if uidoc:
                uidoc.Selection.SetElementIds(List[DB.ElementId]())
                uidoc.RefreshActiveView()
        except:
            pass

    def _safe_dialog_handler(self, sender, args):
        try:
            is_update_dialog = False
            if hasattr(args, "Message") and args.Message:
                msg = args.Message
                if "resources are not up to date" in msg or "Update Resources" in msg:
                    is_update_dialog = True
            
            if hasattr(args, "DialogId") and args.DialogId:
                dialog_id = args.DialogId
                if "UpdateReferences" in dialog_id or "MissingResources" in dialog_id or "UpdateResources" in dialog_id:
                    is_update_dialog = True
                    
            if is_update_dialog:
                args.OverrideResult(1001) 
        except:
            pass

    def _on_run(self, s, e):
        self.chkIFC.IsChecked = False
        self.chkNWC.IsChecked = False
        
        selected = [i for i in self._all_items if i.Include]
        if not selected: 
            self._toast("Please select at least one sheet.")
            return

        if not (self.chkPDF.IsChecked or self.chkDWG.IsChecked):
            self._toast("Please select at least one export format (PDF or DWG).")
            return

        if not self.txtPath.Text:
            p = forms.pick_folder(title="Please select export destination folder")
            if p:
                self.txtPath.Text = p
            else:
                return 
        
        self._save_current_as_last()
        folder = self.txtPath.Text

        if not os.path.exists(folder):
            forms.alert("ไม่พบตำแหน่งโฟลเดอร์ปลายทาง หรือไดร์ฟอาจไม่พร้อมใช้งาน:\n{}".format(folder), title="Path Not Found")
            return

        uiapp = HOST_APP.uiapp
        self._clear_revit_selection_for_export()
        try: uiapp.DialogBoxShowing += self._safe_dialog_handler
        except: pass

        pdf_ok = 0
        dwg_ok = 0
        errors = []
        excel_path = None

        try:
            do_combine = bool(self.chkCombine.IsChecked and self.chkPDF.IsChecked)
            combine_per_group = bool(do_combine and hasattr(self, 'chkCombinePerGroup') and self.chkCombinePerGroup.IsChecked)

            combine_groups = {}
            if do_combine:
                if combine_per_group:
                    for item in selected:
                        combine_groups.setdefault(item.ViewGroup, []).append(item)
                else:
                    combine_groups["ALL"] = selected

            total = 0
            if self.chkPDF.IsChecked:
                total += len(combine_groups) if do_combine else len(selected)
            if self.chkDWG.IsChecked:
                total += len(selected)
            if total == 0:
                total = 1

            with forms.ProgressBar(title="PyMole SuperSheet Exporting...", total=total) as pb:
                c = 0
                if do_combine:
                    for grp_key, grp_items in combine_groups.items():
                        try:
                            raw_c_name = self.txtCombineName.Text
                            if not raw_c_name.strip():
                                raw_c_name = "Combined_Set"

                            if "{" in raw_c_name and grp_items:
                                for p_name in [x.strip("{}") for x in re.findall(r'\{.*?\}', raw_c_name)]:
                                    val = grp_items[0].get_param_val(p_name)
                                    raw_c_name = raw_c_name.replace("{" + p_name + "}", val)

                            final_c_name = self._sanitize(raw_c_name) or "Combined_Set"
                            if combine_per_group and "{ViewGroup}" not in raw_c_name and "{SheetCollection}" not in raw_c_name:
                                final_c_name = "{}_{}".format(self._sanitize(grp_key), final_c_name)

                            if self.chkAutoFolder.IsChecked:
                                out_pdf_dir = os.path.join(folder, "PDF", self._sanitize(grp_key)) if combine_per_group else os.path.join(folder, "PDF")
                                if not os.path.exists(out_pdf_dir):
                                    os.makedirs(out_pdf_dir)
                            else:
                                out_pdf_dir = folder

                            final_c_name = self._get_safe_filename(out_pdf_dir, final_c_name, ".pdf")
                            opt = DB.PDFExportOptions()
                            opt.Combine = True
                            opt.FileName = final_c_name
                            self._apply_pdf_options(opt)
                            doc.Export(out_pdf_dir, List[DB.ElementId]([i.Id for i in grp_items]), opt)
                            pdf_ok += len(grp_items)
                        except Exception as ex:
                            errors.append("Combine PDF ({}): {}".format(grp_key, ex))
                        c += 1
                        pb.update_progress(c, total)

                for item in selected:
                    fn = self._sanitize(item.PreviewName)
                    if not fn.strip():
                        fn = "Sheet_" + (item.Number if item.Number else str(item.Id))

                    if self.chkPDF.IsChecked and not do_combine:
                        try:
                            item_pdf_path = self._resolve_target_dir(folder, "PDF", item.ViewGroup, item.SubGroup)
                            safe_pdf_fn = self._get_safe_filename(item_pdf_path, fn, ".pdf")
                            opt = DB.PDFExportOptions()
                            opt.FileName = safe_pdf_fn
                            self._apply_pdf_options(opt)
                            doc.Export(item_pdf_path, List[DB.ElementId]([item.Id]), opt)
                            pdf_ok += 1
                        except Exception as ex:
                            errors.append("PDF [{}]: {}".format(item.Number or fn, ex))
                        c += 1
                        pb.update_progress(c, total)
                    
                    if self.chkDWG.IsChecked:
                        try:
                            item_dwg_path = self._resolve_target_dir(folder, "DWG", item.ViewGroup, item.SubGroup)
                            clean_fn = fn.replace(".dwg", "")
                            safe_dwg_fn = self._get_safe_filename(item_dwg_path, clean_fn, ".dwg")
                            opt_dwg = self._build_dwg_options()
                            doc.Export(item_dwg_path, safe_dwg_fn, List[DB.ElementId]([item.Id]), opt_dwg)
                            dwg_ok += 1
                        except Exception as ex: 
                            errors.append("DWG [{}]: {}".format(item.Number or fn, ex))
                        c += 1
                        pb.update_progress(c, total)
            
            if self.chkExcel.IsChecked: 
                excel_path = self._create_excel(selected, folder)

            summary_lines = ["✅ Export Complete!"]
            if self.chkPDF.IsChecked:
                summary_lines.append("• PDF: {} sheets".format(pdf_ok))
            if self.chkDWG.IsChecked:
                summary_lines.append("• DWG: {} sheets".format(dwg_ok))
            if excel_path:
                summary_lines.append("• Excel CSV: {}".format(os.path.basename(excel_path)))
            if errors:
                summary_lines.append("\n⚠ Errors ({}):".format(len(errors)))
                for err in errors[:10]:
                    summary_lines.append("  - " + err)
                if len(errors) > 10:
                    summary_lines.append("  ... and {} more".format(len(errors) - 10))

            self.Close()
            os.startfile(folder)
            forms.alert("\n".join(summary_lines), title="PyMole SuperSheet — Export Summary")
            
        except Exception as ex: 
            forms.alert("Critical Error:\n" + str(ex))
            traceback.print_exc()
        finally:
            try: uiapp.DialogBoxShowing -= self._safe_dialog_handler
            except: pass

if __name__ == '__main__':
    SuperSheetsUltimate().ShowDialog()
