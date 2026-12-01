# -*- coding: utf-8 -*-
"""
P13 Duct Bank Settings UI (Native Modal WPF Dialog)
- ตั้งค่าระยะวางหวี: ระยะจากบ่อ (Pit Offset), ระยะจากจุดหักงอ (Bend Offset), ระยะห่างระหว่างหวี (@ Max Spacing)
  รองรับทั้งตั้งค่าบังคับใช้ทุกระบบ (Global Override) และตั้งแยกเฉพาะแต่ละระบบ (LV, ELV, LT, ICT, MV-A, MV-B, FIBER)
- ตั้งค่าโหมดวางหวี (Point-Based / Line-Based), Reference Level, และ Auto Bend Fittings
- ตั้งค่าการฝังและรักษาค่าพารามิเตอร์ไม่ให้หายเมื่อ Generate ซ้ำ (CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings + Custom)
Compatible with IronPython 2.7 & CPython 3 on Autodesk Revit 2020 - 2026+
"""

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from System.Windows.Markup import XamlReader
from System.Windows.Interop import WindowInteropHelper
from System.Windows import MessageBox, MessageBoxButton, MessageBoxImage, Visibility

from pyrevit import HOST_APP


SETTINGS_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="P13 Duct Bank — ตั้งค่าระยะหวี &amp; ค่าพารามิเตอร์"
        Width="560"
        SizeToContent="Height"
        ResizeMode="NoResize"
        WindowStyle="SingleBorderWindow"
        WindowStartupLocation="CenterScreen"
        Background="#1E242B"
        Foreground="#F1F5F9"
        FontFamily="Segoe UI">

    <Window.Resources>
        <Style TargetType="TextBlock">
            <Setter Property="Foreground" Value="#E2E8F0"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
        </Style>
        <Style TargetType="TextBox">
            <Setter Property="Background" Value="#14191F"/>
            <Setter Property="Foreground" Value="#F8FAFC"/>
            <Setter Property="BorderBrush" Value="#475569"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="8,5"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="CaretBrush" Value="#38BDF8"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
        </Style>
        <Style TargetType="CheckBox">
            <Setter Property="Foreground" Value="#E2E8F0"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
            <Setter Property="Margin" Value="0,4,0,4"/>
        </Style>
        <Style x:Key="CardBorder" TargetType="Border">
            <Setter Property="Background" Value="#262E37"/>
            <Setter Property="BorderBrush" Value="#374151"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="CornerRadius" Value="6"/>
            <Setter Property="Padding" Value="14,12"/>
            <Setter Property="Margin" Value="0,0,0,10"/>
        </Style>
        <Style x:Key="SectionTitle" TargetType="TextBlock">
            <Setter Property="Foreground" Value="#38BDF8"/>
            <Setter Property="FontSize" Value="13.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Margin" Value="0,0,0,8"/>
        </Style>
    </Window.Resources>

    <StackPanel Margin="16,14,16,14">
        <!-- Header -->
        <StackPanel Margin="0,0,0,12">
            <TextBlock Text="⚙️ ตั้งค่าระยะวางหวี &amp; การรักษาค่าพารามิเตอร์" FontSize="16" FontWeight="Bold" Foreground="#F8FAFC"/>
            <TextBlock Text="ค่าที่บันทึกจะมีผลทันทีกับทั้ง Generate Duct Bank และ Re-check All Duct Banks" FontSize="11.5" Foreground="#94A3B8" Margin="0,2,0,0"/>
        </StackPanel>

        <!-- Section 1: Spacer Spacing Rules -->
        <Border Style="{StaticResource CardBorder}">
            <StackPanel>
                <TextBlock Text="1. ระยะวางหวีรองท่อ (Spacer Spacing Rules)" Style="{StaticResource SectionTitle}"/>

                <Grid Margin="0,0,0,8">
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="155"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>
                    <TextBlock Grid.Column="0" Text="ขอบเขตที่ตั้งค่า (Scope):" FontSize="12.5"/>
                    <ComboBox x:Name="cmbScope" Grid.Column="1" Height="30" FontSize="12.5" Padding="6,3"
                              Background="#F8FAFC" Foreground="#0F172A"/>
                    <Button x:Name="btnClearSys" Grid.Column="2" Content="ใช้ค่ากลาง" Margin="8,0,0,0" Padding="10,4"
                            Background="#334155" Foreground="#F8FAFC" BorderBrush="#475569" FontSize="11.5" Visibility="Collapsed"/>
                </Grid>

                <CheckBox x:Name="chkOverrideAll" Content="บังคับใช้ค่าระยะหวีกลางนี้กับทุกระบบ (แทนค่าเริ่มต้นใน Profile)"/>
                <TextBlock x:Name="txtScopeNote" Text="" FontSize="11" Foreground="#94A3B8" Margin="0,0,0,8" TextWrapping="Wrap"/>

                <Grid Margin="0,2,0,4">
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="255"/>
                        <ColumnDefinition Width="110"/>
                        <ColumnDefinition Width="45"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <Grid.RowDefinitions>
                        <RowDefinition Height="36"/>
                        <RowDefinition Height="36"/>
                        <RowDefinition Height="36"/>
                    </Grid.RowDefinitions>

                    <TextBlock Grid.Row="0" Grid.Column="0" Text="ระยะห่างหวีจากบ่อ / ปลายเปิด (Pit Offset):" FontSize="12.5"/>
                    <TextBox x:Name="txtPitOffset" Grid.Row="0" Grid.Column="1" Height="28" Text="200" TextAlignment="Right"/>
                    <TextBlock Grid.Row="0" Grid.Column="2" Text="mm" Margin="8,0,0,0" Foreground="#94A3B8"/>

                    <TextBlock Grid.Row="1" Grid.Column="0" Text="ระยะห่างหวีจากจุดหักงอ (Bend Offset):" FontSize="12.5"/>
                    <TextBox x:Name="txtBendOffset" Grid.Row="1" Grid.Column="1" Height="28" Text="500" TextAlignment="Right"/>
                    <TextBlock Grid.Row="1" Grid.Column="2" Text="mm" Margin="8,0,0,0" Foreground="#94A3B8"/>

                    <TextBlock Grid.Row="2" Grid.Column="0" Text="ระยะห่างระหว่างหวีสูงสุด (Max Spacing @):" FontSize="12.5"/>
                    <TextBox x:Name="txtMaxSpacing" Grid.Row="2" Grid.Column="1" Height="28" Text="2000" TextAlignment="Right"/>
                    <TextBlock Grid.Row="2" Grid.Column="2" Text="mm" Margin="8,0,0,0" Foreground="#94A3B8"/>
                </Grid>

                <!-- Live Diagram Preview -->
                <Border Background="#14191F" BorderBrush="#334155" BorderThickness="1" CornerRadius="4" Padding="10,7" Margin="0,6,0,0">
                    <TextBlock x:Name="txtPreview"
                               Text="[บ่อ] ◄ 200mm ► [หวี] ◄── @ ≤ 2000mm ──► [หวี] ◄ 500mm ► [จุดหักงอ]"
                               FontFamily="Consolas" FontSize="11.5" Foreground="#34D399" HorizontalAlignment="Center"/>
                </Border>
            </StackPanel>
        </Border>

        <!-- Section 2: Placement & Bends -->
        <Border Style="{StaticResource CardBorder}">
            <StackPanel>
                <TextBlock Text="2. โหมดวางหวีและข้อต่อโค้ง (Placement &amp; Bends)" Style="{StaticResource SectionTitle}"/>
                <Grid Margin="0,0,0,6">
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="155"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <Grid.RowDefinitions>
                        <RowDefinition Height="34"/>
                        <RowDefinition Height="34"/>
                    </Grid.RowDefinitions>

                    <TextBlock Grid.Row="0" Grid.Column="0" Text="โหมดการวางหวี:" FontSize="12.5"/>
                    <ComboBox x:Name="cmbPlacementMode" Grid.Row="0" Grid.Column="1" Height="28" FontSize="12" Padding="6,3"
                              Background="#F8FAFC" Foreground="#0F172A"/>

                    <TextBlock Grid.Row="1" Grid.Column="0" Text="Reference Level:" FontSize="12.5"/>
                    <TextBox x:Name="txtRefLevel" Grid.Row="1" Grid.Column="1" Height="28" Text="ROAD LEVEL"/>
                </Grid>
                <CheckBox x:Name="chkAutoBends" Content="สร้างข้อต่อโค้ง / ข้อต่อตรง Conduits ข้ามจุดหักงออัตโนมัติ (Auto Bend Fittings)"/>
                <CheckBox x:Name="chkAutoTransitions" Content="เชื่อมท่อข้ามจุดเปลี่ยนขนาด Duct Transition อัตโนมัติ (ทดลอง/Beta)"/>
                <CheckBox x:Name="chkTrimManhole" Content="ยืด/ตัดปลายท่อ Conduits ให้เสมอผนังด้านในบ่อ Manhole พอดี"/>
            </StackPanel>
        </Border>

        <!-- Section 3: Parameter Preservation -->
        <Border Style="{StaticResource CardBorder}">
            <StackPanel>
                <TextBlock Text="3. การฝังและรักษาค่าพารามิเตอร์ไม่ให้หาย (Parameter Preservation)" Style="{StaticResource SectionTitle}"/>
                <CheckBox x:Name="chkAutoCntPs" Content="ดึงค่า CNT_* และ PS_* ที่มีค่าทั้งหมดจาก Duct แม่มาฝังให้ท่อ/หวี/ข้อต่ออัตโนมัติ"/>
                <CheckBox x:Name="chkPreserveOld" Content="รักษาค่าที่เคยกรอกไว้บน Conduit / หวี / ข้อต่อเดิม เมื่อ Generate ซ้ำ (Snapshot &amp; Restore)"/>

                <TextBlock Text="ชื่อพารามิเตอร์ที่ต้องการฝัง/รักษา (คั่นด้วยเครื่องหมาย ,):" FontSize="12" Foreground="#CBD5E1" Margin="0,6,0,4"/>
                <TextBox x:Name="txtPreserveParams" Height="46" TextWrapping="Wrap" AcceptsReturn="False"
                         VerticalContentAlignment="Top" Padding="8,6"
                         Text="CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings"/>
                <TextBlock Text="เช่น CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings, Mark (ระบบจะคงข้อความใน Comments เดิมไว้ด้วย)"
                           FontSize="11" Foreground="#94A3B8" Margin="0,4,0,0" TextWrapping="Wrap"/>
            </StackPanel>
        </Border>

        <!-- Action Buttons -->
        <Grid Margin="0,4,0,0">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="Auto"/>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>

            <Button x:Name="btnReset" Grid.Column="0" Content="↺ คืนค่ามาตรฐาน" Padding="12,7"
                    Background="#334155" Foreground="#E2E8F0" BorderBrush="#475569" FontSize="12.5"/>

            <Button x:Name="btnCancel" Grid.Column="2" Content="ยกเลิก" Padding="16,7" Margin="0,0,8,0"
                    Background="#334155" Foreground="#E2E8F0" BorderBrush="#475569" FontSize="12.5" IsCancel="True"/>

            <Button x:Name="btnSave" Grid.Column="3" Content="💾 บันทึกการตั้งค่า" Padding="18,7"
                    Background="#10B981" Foreground="#052E16" BorderBrush="#059669" FontWeight="Bold" FontSize="13" IsDefault="True"/>
        </Grid>
    </StackPanel>
</Window>
"""


def _parse_pos_float(text, label_th, min_val=0.0):
    try:
        val = float((text or "").strip())
    except Exception:
        raise ValueError(u"กรุณากรอกตัวเลขที่ถูกต้องสำหรับ '{}'".format(label_th))
    if val < min_val:
        raise ValueError(u"ค่า '{}' ต้องไม่น้อยกว่า {:.0f} mm".format(label_th, min_val))
    return val


def show_settings_dialog(cfg_cache, eng_module):
    """
    เปิดหน้าต่าง WPF Settings UI เพื่อให้ผู้ใช้ตั้งค่าระยะหวีและพารามิเตอร์ที่ต้องฝัง
    คืนค่า True หากผู้ใช้กดบันทึก, False หากกดยกเลิก
    """
    win = XamlReader.Parse(SETTINGS_XAML)
    try:
        helper = WindowInteropHelper(win)
        helper.Owner = HOST_APP.proc_window
    except Exception:
        pass

    cmb_scope = win.FindName("cmbScope")
    btn_clear_sys = win.FindName("btnClearSys")
    chk_override_all = win.FindName("chkOverrideAll")
    txt_scope_note = win.FindName("txtScopeNote")
    txt_pit = win.FindName("txtPitOffset")
    txt_bend = win.FindName("txtBendOffset")
    txt_max = win.FindName("txtMaxSpacing")
    txt_preview = win.FindName("txtPreview")

    cmb_mode = win.FindName("cmbPlacementMode")
    txt_ref_lvl = win.FindName("txtRefLevel")
    chk_auto_bends = win.FindName("chkAutoBends")
    chk_auto_trans = win.FindName("chkAutoTransitions")
    chk_trim_mh = win.FindName("chkTrimManhole")

    chk_auto_cnt_ps = win.FindName("chkAutoCntPs")
    chk_preserve_old = win.FindName("chkPreserveOld")
    txt_preserve_params = win.FindName("txtPreserveParams")

    btn_reset = win.FindName("btnReset")
    btn_cancel = win.FindName("btnCancel")
    btn_save = win.FindName("btnSave")

    # โหลดค่าปัจจุบันจาก user_settings + cfg_cache
    user_st = eng_module.load_user_settings()
    sp_st = cfg_cache.get("spacer_settings", {}) or {}
    systems_dict = cfg_cache.get("systems", {}) or {}
    sorted_sys = eng_module.get_sorted_system_codes(systems_dict)

    # Working copy ในหน่วยความจำ (สลับ Scope ไปมาแล้วเก็บครบทุกอันก่อนกด Save)
    state = {
        "current_scope": "__GLOBAL__",
        "override_all": bool(user_st.get("spacer_rules_override_all", False)),
        "global_rules": dict(user_st.get("global_spacer_rules") or {
            "pit_offset_mm": float(sp_st.get("pit_offset_mm", 200.0)),
            "bend_offset_mm": float(sp_st.get("bend_offset_mm", 500.0)),
            "max_spacing_mm": float(sp_st.get("max_spacing_mm", 2000.0)),
        }),
        "sys_overrides": {},
        "loading": False,
        "saved": False,
    }
    raw_sys_ov = user_st.get("system_spacer_overrides") or {}
    for k, v in raw_sys_ov.items():
        if isinstance(v, dict):
            state["sys_overrides"][k] = dict(v)

    # Populate Scope ComboBox
    scope_keys = ["__GLOBAL__"]
    cmb_scope.Items.Add(u"🌐 ค่ากลางทุกระบบ (Global)")
    for sc in sorted_sys:
        scope_keys.append(sc)
        sr = systems_dict.get(sc, {})
        cmb_scope.Items.Add(
            u"🔹 เฉพาะระบบ {} (มาตรฐาน: บ่อ {:.0f} / โค้ง {:.0f} / @{:.0f})".format(
                sc,
                float(sr.get("pit_offset_mm", 200.0)),
                float(sr.get("bend_offset_mm", 500.0)),
                float(sr.get("max_spacing_mm", 2000.0)),
            )
        )

    # Populate Placement Mode ComboBox
    mode_keys = ["point_unhosted", "line_based"]
    cmb_mode.Items.Add(u"Point-Based Unhosted (แนะนำ — รองรับท่อสโลปเอียง)")
    cmb_mode.Items.Add(u"Line-Based (CurveBased — ปรับ Offset ใน Properties ได้)")
    cur_mode = eng_module.safe_lower(sp_st.get("placement_mode", "point_unhosted"))
    cmb_mode.SelectedIndex = 1 if cur_mode == "line_based" else 0

    txt_ref_lvl.Text = eng_module.unicode_safe(sp_st.get("reference_level_name", "ROAD LEVEL"))
    chk_auto_bends.IsChecked = bool(sp_st.get("auto_connect_bends", True))
    chk_auto_trans.IsChecked = bool(sp_st.get("auto_connect_transitions", True))
    chk_trim_mh.IsChecked = bool(sp_st.get("trim_conduits_to_manhole_wall", True))
    chk_auto_cnt_ps.IsChecked = bool(sp_st.get("auto_inherit_cnt_ps", True))
    chk_preserve_old.IsChecked = bool(sp_st.get("preserve_existing_child_params", True))

    init_params = sp_st.get("inherit_parameters") or [
        "CNT_System Type", "CNT_Zone Element", "CNT_Remarks", "PS_Warnings"
    ]
    txt_preserve_params.Text = u", ".join(init_params)

    def update_preview(*args):
        p_txt = (txt_pit.Text or "200").strip()
        b_txt = (txt_bend.Text or "500").strip()
        m_txt = (txt_max.Text or "2000").strip()
        txt_preview.Text = u"[บ่อ] ◄ {}mm ► [หวี] ◄── @ ≤ {}mm ──► [หวี] ◄ {}mm ► [จุดหักงอ]".format(
            p_txt, m_txt, b_txt
        )

    def stash_current_scope():
        if state["loading"]:
            return
        sc = state["current_scope"]
        try:
            pit_v = float((txt_pit.Text or "").strip())
            bend_v = float((txt_bend.Text or "").strip())
            max_v = float((txt_max.Text or "").strip())
        except Exception:
            return
        if sc == "__GLOBAL__":
            state["override_all"] = bool(chk_override_all.IsChecked)
            state["global_rules"] = {
                "pit_offset_mm": pit_v,
                "bend_offset_mm": bend_v,
                "max_spacing_mm": max_v,
            }
        else:
            # บันทึกเป็น override เฉพาะระบบเมื่อค่าต่างจากมาตรฐานเดิม หรือเคยมี override อยู่แล้ว
            sr = systems_dict.get(sc, {})
            def_p = float(sr.get("pit_offset_mm", 200.0))
            def_b = float(sr.get("bend_offset_mm", 500.0))
            def_m = float(sr.get("max_spacing_mm", 2000.0))
            if (sc in state["sys_overrides"] or
                    abs(pit_v - def_p) > 0.1 or abs(bend_v - def_b) > 0.1 or abs(max_v - def_m) > 0.1):
                state["sys_overrides"][sc] = {
                    "pit_offset_mm": pit_v,
                    "bend_offset_mm": bend_v,
                    "max_spacing_mm": max_v,
                }

    def load_scope_to_fields(sc):
        state["loading"] = True
        state["current_scope"] = sc
        if sc == "__GLOBAL__":
            chk_override_all.Visibility = Visibility.Visible
            chk_override_all.IsChecked = state["override_all"]
            btn_clear_sys.Visibility = Visibility.Collapsed
            gr = state["global_rules"]
            txt_pit.Text = u"{:.0f}".format(float(gr.get("pit_offset_mm", 200.0)))
            txt_bend.Text = u"{:.0f}".format(float(gr.get("bend_offset_mm", 500.0)))
            txt_max.Text = u"{:.0f}".format(float(gr.get("max_spacing_mm", 2000.0)))
            txt_scope_note.Text = u"ติ๊กช่องด้านบนหากต้องการบังคับใช้ระยะนี้กับทุกระบบทันที (ยกเว้นระบบที่ตั้งค่าเฉพาะแยกไว้)"
        else:
            chk_override_all.Visibility = Visibility.Collapsed
            if sc in state["sys_overrides"]:
                ov = state["sys_overrides"][sc]
                txt_pit.Text = u"{:.0f}".format(float(ov.get("pit_offset_mm", 200.0)))
                txt_bend.Text = u"{:.0f}".format(float(ov.get("bend_offset_mm", 500.0)))
                txt_max.Text = u"{:.0f}".format(float(ov.get("max_spacing_mm", 2000.0)))
                btn_clear_sys.Visibility = Visibility.Visible
                txt_scope_note.Text = u"สถานะ: กำลังใช้ค่าที่ตั้งเฉพาะระบบ {} (มีผลเหนือค่ากลางและ Profile)".format(sc)
            else:
                sr = systems_dict.get(sc, {})
                txt_pit.Text = u"{:.0f}".format(float(sr.get("pit_offset_mm", 200.0)))
                txt_bend.Text = u"{:.0f}".format(float(sr.get("bend_offset_mm", 500.0)))
                txt_max.Text = u"{:.0f}".format(float(sr.get("max_spacing_mm", 2000.0)))
                btn_clear_sys.Visibility = Visibility.Collapsed
                txt_scope_note.Text = u"สถานะ: ใช้ค่ามาตรฐานของระบบ {} (แก้ไขตัวเลขด้านล่างเพื่อตั้งค่าเฉพาะระบบนี้)".format(sc)
        state["loading"] = False
        update_preview()

    def on_scope_changed(sender, args):
        if state["loading"]:
            return
        stash_current_scope()
        idx = cmb_scope.SelectedIndex
        if 0 <= idx < len(scope_keys):
            load_scope_to_fields(scope_keys[idx])

    def on_clear_sys(sender, args):
        sc = state["current_scope"]
        if sc in state["sys_overrides"]:
            del state["sys_overrides"][sc]
        load_scope_to_fields(sc)

    def on_reset(sender, args):
        state["override_all"] = False
        state["global_rules"] = {"pit_offset_mm": 200.0, "bend_offset_mm": 500.0, "max_spacing_mm": 2000.0}
        state["sys_overrides"] = {}
        cmb_scope.SelectedIndex = 0
        load_scope_to_fields("__GLOBAL__")
        cmb_mode.SelectedIndex = 0
        txt_ref_lvl.Text = u"ROAD LEVEL"
        chk_auto_bends.IsChecked = True
        chk_auto_trans.IsChecked = True
        chk_trim_mh.IsChecked = True
        chk_auto_cnt_ps.IsChecked = True
        chk_preserve_old.IsChecked = True
        txt_preserve_params.Text = u"CNT_System Type, CNT_Zone Element, CNT_Remarks, PS_Warnings"

    def on_save(sender, args):
        try:
            pit_v = _parse_pos_float(txt_pit.Text, u"ระยะห่างหวีจากบ่อ", min_val=0.0)
            bend_v = _parse_pos_float(txt_bend.Text, u"ระยะห่างหวีจากจุดหักงอ", min_val=0.0)
            max_v = _parse_pos_float(txt_max.Text, u"ระยะห่างระหว่างหวีสูงสุด (@)", min_val=100.0)
        except ValueError as ve:
            MessageBox.Show(eng_module.unicode_safe(ve), u"ค่าไม่ถูกต้อง", MessageBoxButton.OK, MessageBoxImage.Warning)
            return

        sc = state["current_scope"]
        if sc == "__GLOBAL__":
            # ถ้าผู้ใช้แก้ตัวเลขจากค่าเดิม 200/500/2000 โดยลืมติ๊ก Override All -> เปิดให้โดยอัตโนมัติถ้าติ๊กไว้
            state["override_all"] = bool(chk_override_all.IsChecked)
            if (not state["override_all"] and
                    (abs(pit_v - 200.0) > 0.1 or abs(bend_v - 500.0) > 0.1 or abs(max_v - 2000.0) > 0.1)):
                state["override_all"] = True
            state["global_rules"] = {
                "pit_offset_mm": pit_v,
                "bend_offset_mm": bend_v,
                "max_spacing_mm": max_v,
            }
        else:
            state["sys_overrides"][sc] = {
                "pit_offset_mm": pit_v,
                "bend_offset_mm": bend_v,
                "max_spacing_mm": max_v,
            }

        raw_p = (txt_preserve_params.Text or u"").replace(u";", u",")
        p_list = [x.strip() for x in raw_p.split(u",") if x.strip()]
        if not p_list:
            p_list = ["CNT_System Type", "CNT_Zone Element", "CNT_Remarks", "PS_Warnings"]

        new_st = eng_module.load_user_settings()
        new_st["placement_mode"] = mode_keys[cmb_mode.SelectedIndex] if 0 <= cmb_mode.SelectedIndex < len(mode_keys) else "point_unhosted"
        new_st["reference_level_name"] = (txt_ref_lvl.Text or u"ROAD LEVEL").strip() or u"ROAD LEVEL"
        new_st["auto_connect_bends"] = bool(chk_auto_bends.IsChecked)
        new_st["auto_connect_transitions"] = bool(chk_auto_trans.IsChecked)
        new_st["trim_conduits_to_manhole_wall"] = bool(chk_trim_mh.IsChecked)
        new_st["spacer_rules_override_all"] = bool(state["override_all"])
        new_st["global_spacer_rules"] = state["global_rules"]
        new_st["system_spacer_overrides"] = state["sys_overrides"]
        new_st["auto_inherit_cnt_ps"] = bool(chk_auto_cnt_ps.IsChecked)
        new_st["preserve_existing_child_params"] = bool(chk_preserve_old.IsChecked)
        new_st["preserve_parameters"] = p_list

        eng_module.save_user_settings(new_st)
        state["saved"] = True
        win.DialogResult = True
        win.Close()

    def on_cancel(sender, args):
        win.DialogResult = False
        win.Close()

    cmb_scope.SelectionChanged += on_scope_changed
    txt_pit.TextChanged += update_preview
    txt_bend.TextChanged += update_preview
    txt_max.TextChanged += update_preview
    btn_clear_sys.Click += on_clear_sys
    btn_reset.Click += on_reset
    btn_save.Click += on_save
    btn_cancel.Click += on_cancel

    cmb_scope.SelectedIndex = 0
    load_scope_to_fields("__GLOBAL__")

    res = win.ShowDialog()
    return bool(res and state["saved"])
