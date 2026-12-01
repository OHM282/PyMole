# -*- coding: utf-8 -*-
"""
Chamber Schedule (SCD) Generator — P13 Duct Bank Suite
Generates 3-tier grouped Chamber Schedules matching CHB1A_ELV / LV CHAMBER ZONE format:
  - Tier 1: NUMBER | TOP LEVEL | BOTTOM LEVEL | INSIDE DEPTH | OVERALL DEPTH |
            SERVICE CONNECTION (Pink 255,200,200) | LIGHTING / CCTV SERVICE CONNECTION (Cyan 200,255,255)
  - Tier 2: 1..4 under SERVICE CONNECTION | 1..4 under LIGHTING / CCTV SERVICE CONNECTION
  - Tier 3: TYPE / HEIGHT / (OFFSET)
  - Sets empty Connection Type parameters to "-" and preserves Calculated Value (Formula) fields
    when cloning an in-project template so 0-value HEIGHT/OFFSET cells render blank instead of 0.
"""

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Xml")

import System
from System import Guid
from System.IO import StringReader
from System.Xml import XmlReader
from System.Windows.Markup import XamlReader

from pyrevit import revit, DB, forms



# Shared Parameter GUIDs observed in CHB-SDT-ELE Chamber Schedules
PARAM_GUIDS = {
    "CNT_Zone": Guid("46f44462-f851-4c86-83dd-67e6f723303e"),
    "CNT_System Type": Guid("ab5e1c82-e4cd-4bda-a62c-cee2ae63c5a3"),
    "CNT_Base Level": Guid("1f15c1ac-8c43-43a0-945b-524abb0c5b8d"),
    "CNT_Number": Guid("cabd39b7-da3f-4aac-8e03-0a44fa4085cf"),
    "CNT_Depth": Guid("e1106f3a-5d4c-4903-bb0b-33299a0b3536"),
    "CNT_Inside Depth": Guid("53786199-281a-409c-be87-b089344affbb"),
    "CNT_Overall Depth": Guid("7ff231b2-f878-4160-a1f1-1c4fe77a928d"),
    "CNT_Connection 1 Type": Guid("ed9b791e-aad3-459c-badc-b4c2beec8008"),
    "CNT_Connection 1": Guid("465038ec-a2de-4892-b810-f44c23f13001"),
    "CNT_Connection 2 Type": Guid("d4a8ce47-cd63-4178-bed7-547f2caf50f1"),
    "CNT_Connection 2": Guid("d5996ffa-47ed-40f5-a31f-954cea6fe802"),
    "CNT_Connection 2 Offset": Guid("228edb4a-b24e-4101-8e3c-3f6d8ef9b3ca"),
    "CNT_Connection 3 Type": Guid("0e32af36-3118-4718-85c6-1a29d5da3c24"),
    "CNT_Connection 3": Guid("cfbb0708-ebb3-495a-81f6-5e80fce222d8"),
    "CNT_Connection 4 Type": Guid("42054c41-f19e-4612-b1d2-28f7c43213f6"),
    "CNT_Connection 4": Guid("31484902-6f8f-4f09-a6f3-e6febbbd8238"),
    "CNT_Connection 4 Offset": Guid("df9046e7-ef31-4cf8-bcc0-488e6c939a32"),
    "CNT_Connection 1 Type Extra": Guid("e3016c74-4dd8-457c-9794-9e443c77d5c8"),
    "CNT_Connection 1 Extra": Guid("2b7a1060-1775-43a9-ac5e-b237848067d1"),
    "CNT_Connection 1 Offset Extra": Guid("800a0d6d-b2af-4ed3-b89f-36d26085d783"),
    "CNT_Connection 2 Type Extra": Guid("e94891be-4697-4146-afb4-8a69a8ccaa18"),
    "CNT_Connection 2 Extra": Guid("59a3ffc6-eccc-4bfe-87c5-3b47898b5914"),
    "CNT_Connection 2 Offset Extra": Guid("3532deeb-e73f-4ad7-8314-4a34da092d65"),
    "CNT_Connection 3 Type Extra": Guid("c804e530-22e2-440b-9004-886264302ce5"),
    "CNT_Connection 3 Extra": Guid("1e6443bb-fd07-44e9-b11a-04f69c368158"),
    "CNT_Connection 3 Offset Extra": Guid("fe7094f3-c03c-4ddd-8c19-c9f8dbfa4bc2"),
    "CNT_Connection 4 Type Extra": Guid("d3b2c80e-1aee-4ed5-86f9-780fe840d6b6"),
    "CNT_Connection 4 Extra": Guid("4c538d11-77e3-43ab-9281-dada546ebea8"),
    "CNT_Connection 4 offset Extra": Guid("2a37683e-d9e2-4e33-b4d6-4e09518a4068"),
}

TYPE_PARAM_NAMES = [
    "CNT_Connection 1 Type",
    "CNT_Connection 2 Type",
    "CNT_Connection 3 Type",
    "CNT_Connection 4 Type",
    "CNT_Connection 1 Type Extra",
    "CNT_Connection 2 Type Extra",
    "CNT_Connection 3 Type Extra",
    "CNT_Connection 4 Type Extra",
]

# Visible column layout (from-scratch fallback uses raw instance params where Formula isn't supported by Revit API)
SCRATCH_VISIBLE_COLUMNS = [
    # (param_key, column_heading, align, width_mm, unit_mode)
    ("CNT_Number", "NUMBER", "Center", 25.0, "text"),
    ("__TOP_LEVEL__", "TOP LEVEL", "Right", 25.4, "level_m"),
    ("__BOTTOM_LEVEL__", "BOTTOM LEVEL", "Right", 25.4, "level_m"),
    ("CNT_Inside Depth", "INSIDE DEPTH", "Right", 25.4, "mm"),
    ("CNT_Overall Depth", "OVERALL DEPTH", "Right", 25.4, "mm"),
    # SERVICE CONNECTION 1..4 (Cols 5..14)
    ("CNT_Connection 1 Type", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 1", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 2 Type", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 2", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 2 Offset", "OFFSET", "Right", 20.0, "mm"),
    ("CNT_Connection 3 Type", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 3", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 4 Type", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 4", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 4 Offset", "OFFSET", "Right", 20.0, "mm"),
    # LIGHTING / CCTV SERVICE CONNECTION 1..4 (Cols 15..26)
    ("CNT_Connection 1 Type Extra", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 1 Extra", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 1 Offset Extra", "OFFSET", "Right", 20.0, "mm"),
    ("CNT_Connection 2 Type Extra", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 2 Extra", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 2 Offset Extra", "OFFSET", "Right", 20.0, "mm"),
    ("CNT_Connection 3 Type Extra", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 3 Extra", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 3 Offset Extra", "OFFSET", "Right", 20.0, "mm"),
    ("CNT_Connection 4 Type Extra", "TYPE", "Center", 20.0, "text"),
    ("CNT_Connection 4 Extra", "HEIGHT", "Right", 20.0, "mm"),
    ("CNT_Connection 4 offset Extra", "OFFSET", "Right", 20.0, "mm"),
]

SCD_WINDOW_XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="P13 Chamber Schedule Generator (SCD)"
        Width="560" Height="500"
        WindowStartupLocation="CenterScreen"
        ResizeMode="NoResize"
        Background="#0F172A" Foreground="#E2E8F0">
    <Grid Margin="18">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <!-- Header -->
        <StackPanel Grid.Row="0" Margin="0,0,0,14">
            <TextBlock Text="📋 Generate Chamber Schedule (SCD)"
                       FontSize="18" FontWeight="Bold" Foreground="#38BDF8"/>
            <TextBlock Text="สร้างตารางบ่อหัวข้อ 3 ชั้น (SERVICE CONNECTION / LIGHTING-CCTV) พร้อมซ่อนค่า 0 เป็น - หรือช่องว่าง"
                       FontSize="11.5" Foreground="#94A3B8" Margin="0,4,0,0" TextWrapping="Wrap"/>
        </StackPanel>

        <!-- Form -->
        <Border Grid.Row="1" Background="#1E293B" CornerRadius="8" Padding="14" BorderBrush="#334155" BorderThickness="1">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="155"/>
                    <ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition Height="34"/>
                    <RowDefinition Height="34"/>
                    <RowDefinition Height="34"/>
                    <RowDefinition Height="34"/>
                    <RowDefinition Height="34"/>
                </Grid.RowDefinitions>

                <TextBlock Grid.Row="0" Grid.Column="0" Text="ชื่อ Schedule:" VerticalAlignment="Center" Foreground="#CBD5E1"/>
                <TextBox x:Name="txtName" Grid.Row="0" Grid.Column="1" Height="26" Padding="6,3"
                         Background="#0F172A" Foreground="#F8FAFC" BorderBrush="#475569" VerticalContentAlignment="Center"/>

                <TextBlock Grid.Row="1" Grid.Column="0" Text="ระบบ (CNT_Number):" VerticalAlignment="Center" Foreground="#CBD5E1"/>
                <ComboBox x:Name="cmbPrefix" Grid.Row="1" Grid.Column="1" Height="26" IsEditable="True"
                          Background="#0F172A" Foreground="#0F172A"/>

                <TextBlock Grid.Row="2" Grid.Column="0" Text="โซน (CNT_Zone):" VerticalAlignment="Center" Foreground="#CBD5E1"/>
                <ComboBox x:Name="cmbZone" Grid.Row="2" Grid.Column="1" Height="26" IsEditable="True"
                          Background="#0F172A" Foreground="#0F172A"/>

                <TextBlock Grid.Row="3" Grid.Column="0" Text="Phase Created:" VerticalAlignment="Center" Foreground="#CBD5E1"/>
                <ComboBox x:Name="cmbPhase" Grid.Row="3" Grid.Column="1" Height="26"
                          Background="#0F172A" Foreground="#0F172A"/>

                <TextBlock Grid.Row="4" Grid.Column="0" Text="ต้นแบบ Formula (Template):" VerticalAlignment="Center" Foreground="#CBD5E1"/>
                <ComboBox x:Name="cmbTemplate" Grid.Row="4" Grid.Column="1" Height="26"
                          Background="#0F172A" Foreground="#0F172A"/>
            </Grid>
        </Border>

        <!-- Options -->
        <Border Grid.Row="2" Background="#1E293B" CornerRadius="8" Padding="14" Margin="0,12,0,12" BorderBrush="#334155" BorderThickness="1">
            <StackPanel>
                <CheckBox x:Name="chkFillDash" IsChecked="True" Foreground="#E2E8F0" Margin="0,0,0,8"
                          Content="เติม '-' ในช่อง TYPE ที่ว่าง (CNT_Connection 1..4 Type / Extra) ของบ่อที่ตรงเงื่อนไข"/>
                <CheckBox x:Name="chkOpenAfter" IsChecked="True" Foreground="#E2E8F0" Margin="0,0,0,8"
                          Content="เปิดหน้าต่าง Schedule ที่สร้างเสร็จขึ้นมาดูทันที"/>
                <TextBlock x:Name="lblHint" TextWrapping="Wrap" FontSize="11" Foreground="#94A3B8" Margin="0,4,0,0"/>
            </StackPanel>
        </Border>

        <!-- Buttons -->
        <StackPanel Grid.Row="3" Orientation="Horizontal" HorizontalAlignment="Right">
            <Button x:Name="btnCancel" Content="ยกเลิก" Width="95" Height="32" Margin="0,0,10,0"
                    Background="#334155" Foreground="#E2E8F0" BorderThickness="0"/>
            <Button x:Name="btnGenerate" Content="🚀 สร้าง Schedule (SCD)" Width="175" Height="32"
                    Background="#0284C7" Foreground="#FFFFFF" FontWeight="Bold" BorderThickness="0"/>
        </StackPanel>
    </Grid>
</Window>
"""


def _find_shared_param_id(doc, param_name):
    guid = PARAM_GUIDS.get(param_name)
    if guid is not None:
        sp = DB.SharedParameterElement.Lookup(doc, guid)
        if sp is not None:
            return sp.Id
    # Fallback by name among ParameterElement
    for pe in DB.FilteredElementCollector(doc).OfClass(DB.ParameterElement).ToElements():
        try:
            if pe.Name == param_name:
                return pe.Id
        except Exception:
            pass
    return DB.ElementId.InvalidElementId


def _find_chamber_template_schedules(doc):
    """Find existing ViewSchedules that already have the 27-col Chamber Formula layout."""
    templates = []
    for vs in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule).ToElements():
        try:
            if vs.IsTemplate:
                continue
            defn = vs.Definition
            if defn.CategoryId != DB.ElementId(DB.BuiltInCategory.OST_ElectricalEquipment):
                continue
            names = set()
            for i in range(defn.GetFieldCount()):
                names.add(defn.GetField(i).GetName())
            if "CNT_Connection 1 Display" in names and "CNT_Connection 1 Extra Display" in names:
                templates.append(vs)
        except Exception:
            pass
    templates.sort(key=lambda v: v.Name)
    return templates


def _collect_distinct_zones(doc):
    zones = set()
    for el in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType().ToElements():
        try:
            p = el.LookupParameter("CNT_Zone")
            if p and p.HasValue:
                val = (p.AsString() or u"").strip()
                if val:
                    for part in val.split("_"):
                        pt = part.strip()
                        if pt:
                            zones.add(pt)
                    zones.add(val)
        except Exception:
            pass
    return sorted(zones)


def _unique_schedule_name(doc, base_name):
    existing = set()
    for vs in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule).ToElements():
        existing.add(vs.Name)
    if base_name not in existing:
        return base_name
    idx = 2
    while u"{} ({})".format(base_name, idx) in existing:
        idx += 1
    return u"{} ({})".format(base_name, idx)


def _apply_three_tier_headers_and_colors(vs):
    """Apply exact 3-tier header hierarchy and Pink (255,200,200) / Cyan (200,255,255) shading."""
    td = vs.GetTableData()
    body = td.GetSectionData(DB.SectionType.Body)

    # Only group headers if not already 3 header rows
    if body.NumberOfColumns >= 27:
        # Check if Row 0 already has SERVICE CONNECTION
        r0_c5 = vs.GetCellText(DB.SectionType.Body, 0, 5)
        if r0_c5 != "SERVICE CONNECTION":
            # Top-Down grouping from 1-row header
            vs.GroupHeaders(0, 5, 0, 14, "SERVICE CONNECTION")
            vs.GroupHeaders(0, 15, 1, 26, "LIGHTING / CCTV SERVICE CONNECTION")
            vs.GroupHeaders(1, 5, 1, 6, "1")
            vs.GroupHeaders(1, 7, 2, 9, "2")
            vs.GroupHeaders(1, 10, 2, 11, "3")
            vs.GroupHeaders(1, 12, 2, 14, "4")
            vs.GroupHeaders(1, 15, 2, 17, "1")
            vs.GroupHeaders(1, 18, 2, 20, "2")
            vs.GroupHeaders(1, 21, 2, 23, "3")
            vs.GroupHeaders(1, 24, 2, 26, "4")

    # Re-fetch body and apply Pink / Cyan header cell colors
    td = vs.GetTableData()
    body = td.GetSectionData(DB.SectionType.Body)
    pink = DB.Color(255, 200, 200)
    cyan = DB.Color(200, 255, 255)

    for r in range(min(3, body.NumberOfRows)):
        for c in range(min(27, body.NumberOfColumns)):
            try:
                cs = body.GetTableCellStyle(r, c)
                cs.BackgroundColor = cyan if c >= 15 else pink
                body.SetCellStyle(r, c, cs)
            except Exception:
                pass


def _configure_filters_and_sorting(doc, vs, prefix_filter, zone_filter, phase_id):
    defn = vs.Definition
    defn.ClearFilters()
    defn.ClearSortGroupFields()

    # Build field lookup by GetName()
    field_by_name = {}
    for i in range(defn.GetFieldCount()):
        f = defn.GetField(i)
        field_by_name[f.GetName()] = f

    if prefix_filter and "CNT_Number" in field_by_name:
        defn.AddFilter(DB.ScheduleFilter(field_by_name["CNT_Number"].FieldId, DB.ScheduleFilterType.BeginsWith, prefix_filter))

    if phase_id is not None and phase_id != DB.ElementId.InvalidElementId and "Phase Created" in field_by_name:
        defn.AddFilter(DB.ScheduleFilter(field_by_name["Phase Created"].FieldId, DB.ScheduleFilterType.Equal, phase_id))

    if zone_filter and "CNT_Zone" in field_by_name:
        defn.AddFilter(DB.ScheduleFilter(field_by_name["CNT_Zone"].FieldId, DB.ScheduleFilterType.Contains, zone_filter))

    if "CNT_Number" in field_by_name:
        defn.AddSortGroupField(DB.ScheduleSortGroupField(field_by_name["CNT_Number"].FieldId, DB.ScheduleSortOrder.Ascending))


def _set_field_format(doc, field, unit_mode):
    try:
        fo = field.GetFormatOptions()
        fo.UseDefault = False
        if unit_mode == "mm":
            fo.SetUnitTypeId(DB.UnitTypeId.Millimeters)
            fo.Accuracy = 1.0
            fo.SuppressTrailingZeros = True
            fo.UsePlusPrefix = False
            if hasattr(fo, "UseDigitGrouping"):
                fo.UseDigitGrouping = True
        elif unit_mode == "level_m":
            fo.SetUnitTypeId(DB.UnitTypeId.Meters)
            fo.Accuracy = 0.001
            fo.SuppressTrailingZeros = False
            fo.UsePlusPrefix = True
            if hasattr(fo, "UseDigitGrouping"):
                fo.UseDigitGrouping = False
        field.SetFormatOptions(fo)
    except Exception:
        pass


def _create_schedule_from_scratch(doc, sched_name, prefix_filter, zone_filter, phase_id):
    vs = DB.ViewSchedule.CreateSchedule(doc, DB.ElementId(DB.BuiltInCategory.OST_ElectricalEquipment))
    vs.Name = sched_name
    defn = vs.Definition
    defn.IsItemized = True
    defn.ShowTitle = True
    defn.ShowHeaders = True
    defn.ShowGridLines = True

    # Hidden filter/sort fields first
    hidden_names = [
        ("CNT_Zone", None),
        ("Phase Created", DB.BuiltInParameter.PHASE_CREATED),
        ("CNT_System Type", None),
    ]
    added_pids = set()
    for pname, bip in hidden_names:
        pid = DB.ElementId(bip) if bip is not None else _find_shared_param_id(doc, pname)
        pid_val = (int(pid.Value) if hasattr(pid, "Value") else int(pid.IntegerValue))
        if pid != DB.ElementId.InvalidElementId and pid_val not in added_pids:
            try:
                sf = defn.AddField(DB.ScheduleFieldType.Instance, pid)
                sf.IsHidden = True
                added_pids.add(pid_val)
            except Exception:
                pass

    # Visible 27 columns
    for pname, heading, align, width_mm, unit_mode in SCRATCH_VISIBLE_COLUMNS:
        if pname == "__TOP_LEVEL__":
            pid = DB.ElementId(DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM)
        elif pname == "__BOTTOM_LEVEL__":
            pid = _find_shared_param_id(doc, "CNT_Base Level")
        else:
            pid = _find_shared_param_id(doc, pname)
        pid_val = (int(pid.Value) if hasattr(pid, "Value") else int(pid.IntegerValue))
        if pid == DB.ElementId.InvalidElementId or pid_val in added_pids:
            continue
        sf = defn.AddField(DB.ScheduleFieldType.Instance, pid)
        added_pids.add(pid_val)
        sf.ColumnHeading = heading
        sf.GridColumnWidth = width_mm / 304.8
        sf.HorizontalAlignment = DB.ScheduleHorizontalAlignment.Center if align == "Center" else DB.ScheduleHorizontalAlignment.Right
        if unit_mode in ("mm", "level_m"):
            _set_field_format(doc, sf, unit_mode)

    _configure_filters_and_sorting(doc, vs, prefix_filter, zone_filter, phase_id)
    doc.Regenerate()
    _apply_three_tier_headers_and_colors(vs)
    return vs


def _fill_empty_connection_types_with_dash(doc, prefix_filter, zone_filter, phase_id):
    updated_chambers = 0
    updated_fields = 0
    els = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType().ToElements()
    for el in els:
        try:
            p_num = el.LookupParameter("CNT_Number")
            num_val = (p_num.AsString() or u"").strip() if p_num else u""
            if prefix_filter and not num_val.startswith(prefix_filter):
                continue
            if zone_filter:
                p_zone = el.LookupParameter("CNT_Zone")
                z_val = (p_zone.AsString() or u"").strip() if p_zone else u""
                if zone_filter not in z_val:
                    continue
            if phase_id is not None and phase_id != DB.ElementId.InvalidElementId:
                p_ph = el.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
                if p_ph and p_ph.AsElementId() != phase_id:
                    continue
            # Only touch elements that actually look like chambers (have CNT_Connection 1 Type)
            p_c1t = el.LookupParameter("CNT_Connection 1 Type")
            if p_c1t is None:
                continue
            touched = False
            for tp_name in TYPE_PARAM_NAMES:
                p_t = el.LookupParameter(tp_name)
                if p_t and not p_t.IsReadOnly and p_t.StorageType == DB.StorageType.String:
                    cur = (p_t.AsString() or u"").strip()
                    if cur == u"":
                        p_t.Set(u"-")
                        updated_fields += 1
                        touched = True
            if touched:
                updated_chambers += 1
        except Exception:
            pass
    return updated_chambers, updated_fields


def run_chamber_schedule_generator(doc=None, uidoc=None):
    doc = doc or revit.doc
    uidoc = uidoc or revit.uidoc

    templates = _find_chamber_template_schedules(doc)
    zones = _collect_distinct_zones(doc)
    phases = list(doc.Phases)

    reader = XmlReader.Create(StringReader(SCD_WINDOW_XAML))
    win = XamlReader.Load(reader)

    txt_name = win.FindName("txtName")
    cmb_prefix = win.FindName("cmbPrefix")
    cmb_zone = win.FindName("cmbZone")
    cmb_phase = win.FindName("cmbPhase")
    cmb_template = win.FindName("cmbTemplate")
    chk_dash = win.FindName("chkFillDash")
    chk_open = win.FindName("chkOpenAfter")
    lbl_hint = win.FindName("lblHint")
    btn_cancel = win.FindName("btnCancel")
    btn_gen = win.FindName("btnGenerate")

    prefixes = ["ELV-", "LV-", "MV-A", "MV-B", "ICT-", "FIBER-", "LT-", "(ทั้งหมด)"]
    for p in prefixes:
        cmb_prefix.Items.Add(p)
    cmb_prefix.SelectedIndex = 0

    cmb_zone.Items.Add("(ทั้งหมด)")
    for z in zones:
        cmb_zone.Items.Add(z)
    cmb_zone.SelectedIndex = 0

    phase_map = {"(ทั้งหมด)": DB.ElementId.InvalidElementId}
    cmb_phase.Items.Add("(ทั้งหมด)")
    active_phase_idx = 0
    active_ph = None
    try:
        p_av = doc.ActiveView.get_Parameter(DB.BuiltInParameter.VIEW_PHASE)
        if p_av:
            active_ph = p_av.AsElementId()
    except Exception:
        pass
    for idx, ph in enumerate(phases):
        cmb_phase.Items.Add(ph.Name)
        phase_map[ph.Name] = ph.Id
        if active_ph is not None and ph.Id == active_ph:
            active_phase_idx = idx + 1
    cmb_phase.SelectedIndex = active_phase_idx

    tmpl_map = {}
    for tm in templates:
        label = u"[Template Formula] " + tm.Name
        cmb_template.Items.Add(label)
        tmpl_map[label] = tm
    scratch_label = u"[สร้างใหม่จากศูนย์ (API)]"
    cmb_template.Items.Add(scratch_label)
    tmpl_map[scratch_label] = None
    cmb_template.SelectedIndex = 0

    if templates:
        lbl_hint.Text = u"✅ พบตารางต้นแบบที่มีสูตรซ่อนค่า 0 ในโปรเจกต์แล้ว ({} ตาราง) — แนะนำใช้โหมด Clone Template เพื่อให้ค่า 0 ใน HEIGHT/OFFSET ออกเป็นช่องว่างและ TOP/BOTTOM LEVEL คำนวณอัตโนมัติเป๊ะ".format(len(templates))
    else:
        lbl_hint.Text = u"ℹ️ ไม่พบตารางต้นแบบในโปรเจกต์ — จะสร้าง Schedule หัวข้อ 3 ชั้นใหม่จากศูนย์ด้วย Revit API และเติม '-' ในช่อง TYPE ที่ว่างให้"

    def _update_default_name(sender=None, args=None):
        pfx = (cmb_prefix.Text or u"").replace("(ทั้งหมด)", "").strip("-")
        zn = (cmb_zone.Text or u"").replace("(ทั้งหมด)", "").strip()
        parts = [u"P13"]
        if pfx:
            parts.append(pfx)
        parts.append(u"CHAMBER")
        if zn:
            parts.append(zn)
        txt_name.Text = u"_".join(parts)

    _update_default_name()
    cmb_prefix.SelectionChanged += _update_default_name
    cmb_zone.SelectionChanged += _update_default_name

    result = {"ok": False}

    def on_cancel(s, e):
        win.Close()

    def on_gen(s, e):
        result["ok"] = True
        win.Close()

    btn_cancel.Click += on_cancel
    btn_gen.Click += on_gen

    win.ShowDialog()
    if not result["ok"]:
        return

    raw_name = (txt_name.Text or u"").strip() or u"P13_CHAMBER_SCHEDULE"
    sched_name = _unique_schedule_name(doc, raw_name)
    pfx = (cmb_prefix.Text or u"").strip()
    if pfx == "(ทั้งหมด)":
        pfx = u""
    zn = (cmb_zone.Text or u"").strip()
    if zn == "(ทั้งหมด)":
        zn = u""
    ph_id = phase_map.get(cmb_phase.SelectedItem, DB.ElementId.InvalidElementId)
    tmpl_vs = tmpl_map.get(cmb_template.SelectedItem)

    t = DB.Transaction(doc, "Generate Chamber Schedule (SCD)")
    t.Start()
    try:
        if tmpl_vs is not None:
            dup_id = tmpl_vs.Duplicate(DB.ViewDuplicateOption.Duplicate)
            new_vs = doc.GetElement(dup_id)
            new_vs.Name = sched_name
            # Detach ViewTemplate if any so filters & headers can be customized cleanly
            if new_vs.ViewTemplateId != DB.ElementId.InvalidElementId:
                new_vs.ViewTemplateId = DB.ElementId.InvalidElementId
            _configure_filters_and_sorting(doc, new_vs, pfx, zn, ph_id)
            # Fix typo HIGHT -> HEIGHT in col 16 if present
            try:
                defn = new_vs.Definition
                for i in range(defn.GetFieldCount()):
                    f = defn.GetField(i)
                    if f.ColumnHeading == "HIGHT":
                        f.ColumnHeading = "HEIGHT"
            except Exception:
                pass
            doc.Regenerate()
            _apply_three_tier_headers_and_colors(new_vs)
        else:
            new_vs = _create_schedule_from_scratch(doc, sched_name, pfx, zn, ph_id)

        ch_cnt, fld_cnt = (0, 0)
        if chk_dash.IsChecked:
            ch_cnt, fld_cnt = _fill_empty_connection_types_with_dash(doc, pfx, zn, ph_id)

        t.Commit()
    except Exception as ex:
        if t.HasStarted():
            t.RollBack()
        forms.alert(u"สร้าง Schedule ไม่สำเร็จ:\n{}".format(str(ex)), title=u"SCD Error")
        return

    if chk_open.IsChecked:
        try:
            uidoc.ActiveView = new_vs
        except Exception:
            pass

    forms.alert(
        u"สร้าง Chamber Schedule สำเร็จ!\n\n"
        u"• ชื่อตาราง: {}\n"
        u"• ตัวกรอง: Prefix='{}' | Zone='{}'\n"
        u"• เติม '-' ในช่อง TYPE ที่ว่าง: {} บ่อ ({} ช่อง)".format(
            new_vs.Name, pfx or u"ทั้งหมด", zn or u"ทั้งหมด", ch_cnt, fld_cnt
        ),
        title=u"Chamber Schedule (SCD)"
    )
