# -*- coding: utf-8 -*-
"""
P13 Duct Bank — Visual Profile Editor UI (Live 2D Cross-Section Preview)
- พรีวิวหน้าตัดกล่อง Duct + หวี (Spacer) + วงกลมท่อ Conduit ทุกเส้นแบบ To-Scale 2D สด ๆ ทุกครั้งที่พิมพ์
- แสดงค่า Cover ซ้าย/ขวา/ล่าง/บน, Vbot, Pitch, และระยะห่างผิวท่อ พร้อมแจ้งเตือนสีแดงทันทีหากท่อทะลุขอบหรือซ้อนกัน
- รองรับครบทั้ง 3 โหมด: Grid (ตาราง), Layers (หลายชั้น/หลายขนาด เช่น MV 2x2 Ø200 + 4x1 Ø110), และ Coords (พิกัดอิสระ)
- แก้ไข / ก๊อปปี้ / สร้าง Profile ใหม่ และบันทึกลง duct_bank_custom.json ได้ทันทีโดยไม่ต้องแก้ JSON/CSV
Compatible with IronPython 2.7 & CPython 3 on Autodesk Revit 2020 - 2026+
"""

import math
import copy

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from System.Windows import (
    MessageBox, MessageBoxButton, MessageBoxImage, Visibility,
    Thickness, HorizontalAlignment, VerticalAlignment, FontWeights
)
from System.Windows.Controls import Canvas, TextBlock, Border
from System.Windows.Shapes import Rectangle, Ellipse, Line
from System.Windows.Media import Brushes, BrushConverter, DoubleCollection
from System.Windows.Markup import XamlReader
from System.Windows.Interop import WindowInteropHelper

from pyrevit import HOST_APP

_BC = BrushConverter()


def _brush(hex_str):
    try:
        b = _BC.ConvertFromString(hex_str)
        b.Freeze()
        return b
    except Exception:
        return Brushes.Transparent


SYSTEM_COLORS = {
    "LV": "#F59E0B",
    "ELV": "#A855F7",
    "ICT": "#38BDF8",
    "LT": "#FACC15",
    "MV-A": "#EF4444",
    "MV-B": "#F97316",
    "FIBER": "#EC4899",
}

EDITOR_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="P13 Duct Bank — Visual Profile Editor (2D Live Cross-Section)"
        Width="980"
        Height="690"
        MinWidth="880"
        MinHeight="620"
        ResizeMode="CanResizeWithGrip"
        WindowStyle="SingleBorderWindow"
        WindowStartupLocation="CenterScreen"
        Background="#141920"
        Foreground="#F1F5F9"
        FontFamily="Segoe UI">

    <Window.Resources>
        <Style TargetType="TextBlock">
            <Setter Property="Foreground" Value="#E2E8F0"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
        </Style>
        <Style TargetType="TextBox">
            <Setter Property="Background" Value="#0F141A"/>
            <Setter Property="Foreground" Value="#F8FAFC"/>
            <Setter Property="BorderBrush" Value="#334155"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="7,4"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="CaretBrush" Value="#38BDF8"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
        </Style>
        <Style TargetType="CheckBox">
            <Setter Property="Foreground" Value="#E2E8F0"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
        </Style>
        <Style x:Key="Card" TargetType="Border">
            <Setter Property="Background" Value="#1D242E"/>
            <Setter Property="BorderBrush" Value="#2D3748"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="CornerRadius" Value="7"/>
            <Setter Property="Padding" Value="12,10"/>
            <Setter Property="Margin" Value="0,0,0,8"/>
        </Style>
        <Style x:Key="SecHeader" TargetType="TextBlock">
            <Setter Property="Foreground" Value="#38BDF8"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Margin" Value="0,0,0,6"/>
        </Style>
        <Style x:Key="MetricPill" TargetType="Border">
            <Setter Property="Background" Value="#161D26"/>
            <Setter Property="BorderBrush" Value="#2B3646"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="CornerRadius" Value="5"/>
            <Setter Property="Padding" Value="8,5"/>
            <Setter Property="Margin" Value="0,0,6,0"/>
        </Style>
    </Window.Resources>

    <Grid Margin="14,12,14,12">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <!-- TOP BAR: Profile Filter + Selector + Prev/Next + Quick Actions -->
        <Border Grid.Row="0" Style="{StaticResource Card}" Margin="0,0,0,10" Padding="12,9">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>

                <TextBlock Grid.Column="0" Text="📐 ดู/แก้หน้าตัด:" FontWeight="SemiBold" FontSize="13" Foreground="#38BDF8" Margin="0,0,8,0"/>
                <ComboBox x:Name="cmbFilterKind" Grid.Column="1" Width="155" Height="30" FontSize="12" Padding="6,3"
                          Background="#F8FAFC" Foreground="#0F172A" Margin="0,0,6,0"/>
                <StackPanel Grid.Column="2" Orientation="Horizontal" Margin="0,0,6,0">
                    <Button x:Name="btnPrevProf" Content="◀" Width="28" Height="30" Background="#1E293B" Foreground="#E2E8F0" BorderBrush="#334155" FontSize="12" Margin="0,0,3,0"/>
                    <Button x:Name="btnNextProf" Content="▶" Width="28" Height="30" Background="#1E293B" Foreground="#E2E8F0" BorderBrush="#334155" FontSize="12"/>
                </StackPanel>
                <ComboBox x:Name="cmbProfiles" Grid.Column="3" Height="30" FontSize="12.5" Padding="6,3"
                          Background="#F8FAFC" Foreground="#0F172A"/>

                <Button x:Name="btnNew" Grid.Column="4" Content="+ สร้างใหม่" Margin="8,0,0,0" Padding="12,5"
                        Background="#0EA5E9" Foreground="#082F49" FontWeight="SemiBold" BorderBrush="#0284C7" FontSize="12"/>
                <Button x:Name="btnDup" Grid.Column="5" Content="📋 ก๊อปปี้" Margin="6,0,0,0" Padding="10,5"
                        Background="#334155" Foreground="#F1F5F9" BorderBrush="#475569" FontSize="12"/>
                <Button x:Name="btnDelete" Grid.Column="6" Content="🗑️ ลบ Custom" Margin="6,0,0,0" Padding="10,5"
                        Background="#451A2B" Foreground="#FDA4AF" BorderBrush="#881337" FontSize="12"/>
            </Grid>
        </Border>

        <!-- MAIN 2-COLUMN BODY -->
        <Grid Grid.Row="1">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="460"/>
                <ColumnDefinition Width="12"/>
                <ColumnDefinition Width="*"/>
            </Grid.ColumnDefinitions>

            <!-- LEFT PANE: Live 2D Cross-Section Blueprint -->
            <Border Grid.Column="0" Style="{StaticResource Card}" Margin="0" Padding="12,10">
                <Grid>
                    <Grid.RowDefinitions>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="*"/>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                    </Grid.RowDefinitions>

                    <Grid Grid.Row="0" Margin="0,0,0,8">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="Auto"/>
                        </Grid.ColumnDefinitions>
                        <StackPanel Grid.Column="0">
                            <TextBlock x:Name="txtCanvasTitle" Text="D2 | 810 × 560 mm" FontSize="14.5" FontWeight="Bold" Foreground="#F8FAFC"/>
                            <TextBlock x:Name="txtCanvasSub" Text="6 ท่อ (3C×2R Ø110mm)" FontSize="11.5" Foreground="#94A3B8"/>
                        </StackPanel>
                        <Border x:Name="brdStatus" Grid.Column="1" Background="#064E3B" BorderBrush="#10B981" BorderThickness="1"
                                CornerRadius="12" Padding="10,4" VerticalAlignment="Center">
                            <TextBlock x:Name="txtStatusBadge" Text="✓ หน้าตัดปกติ" FontSize="11.5" FontWeight="SemiBold" Foreground="#6EE7B7"/>
                        </Border>
                    </Grid>

                    <!-- Interactive Blueprint Canvas -->
                    <Border Grid.Row="1" Background="#0B1016" BorderBrush="#263244" BorderThickness="1" CornerRadius="6" ClipToBounds="True">
                        <Canvas x:Name="canvasPreview" Background="#0B1016" ClipToBounds="True"/>
                    </Border>

                    <!-- Legend -->
                    <StackPanel Grid.Row="2" Orientation="Horizontal" Margin="0,7,0,6" HorizontalAlignment="Center">
                        <Rectangle Width="12" Height="12" Fill="#1E293B" Stroke="#38BDF8" StrokeThickness="1.5" Margin="0,0,4,0"/>
                        <TextBlock Text="กล่อง Duct" FontSize="11" Foreground="#94A3B8" Margin="0,0,12,0"/>
                        <Rectangle Width="12" Height="12" Fill="Transparent" Stroke="#F59E0B" StrokeDashArray="2,1" StrokeThickness="1.5" Margin="0,0,4,0"/>
                        <TextBlock Text="หวี Spacer (-50/-25)" FontSize="11" Foreground="#94A3B8" Margin="0,0,12,0"/>
                        <Ellipse Width="12" Height="12" Fill="#0B1016" Stroke="#A855F7" StrokeThickness="2" Margin="0,0,4,0"/>
                        <TextBlock Text="ท่อ Conduit" FontSize="11" Foreground="#94A3B8"/>
                    </StackPanel>

                    <!-- Live Engineering Metrics -->
                    <Grid Grid.Row="3">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <Border Grid.Column="0" Style="{StaticResource MetricPill}">
                            <StackPanel>
                                <TextBlock Text="Cover ซ้าย / ขวา" FontSize="10.5" Foreground="#94A3B8"/>
                                <TextBlock x:Name="txtCovLR" Text="100 / 100 mm" FontSize="12.5" FontWeight="SemiBold" Foreground="#F8FAFC"/>
                            </StackPanel>
                        </Border>
                        <Border Grid.Column="1" Style="{StaticResource MetricPill}">
                            <StackPanel>
                                <TextBlock Text="Cover ล่าง / บน" FontSize="10.5" Foreground="#94A3B8"/>
                                <TextBlock x:Name="txtCovTB" Text="100 / 100 mm" FontSize="12.5" FontWeight="SemiBold" Foreground="#F8FAFC"/>
                            </StackPanel>
                        </Border>
                        <Border Grid.Column="2" Style="{StaticResource MetricPill}" Margin="0">
                            <StackPanel>
                                <TextBlock Text="ช่องว่างผิวท่อ (Clear)" FontSize="10.5" Foreground="#94A3B8"/>
                                <TextBlock x:Name="txtMinClear" Text="140 mm" FontSize="12.5" FontWeight="SemiBold" Foreground="#34D399"/>
                            </StackPanel>
                        </Border>
                    </Grid>
                </Grid>
            </Border>

            <!-- RIGHT PANE: Scrollable Profile Form -->
            <ScrollViewer Grid.Column="2" VerticalScrollBarVisibility="Auto">
                <StackPanel>
                    <!-- Identity Card -->
                    <Border Style="{StaticResource Card}">
                        <StackPanel>
                            <TextBlock Text="1. ข้อมูลทั่วไปของ Profile" Style="{StaticResource SecHeader}"/>
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="115"/>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="75"/>
                                    <ColumnDefinition Width="115"/>
                                </Grid.ColumnDefinitions>
                                <Grid.RowDefinitions>
                                    <RowDefinition Height="32"/>
                                    <RowDefinition Height="32"/>
                                    <RowDefinition Height="32"/>
                                </Grid.RowDefinitions>

                                <TextBlock Grid.Row="0" Grid.Column="0" Text="รหัส (Code):" FontSize="12"/>
                                <TextBox x:Name="txtCode" Grid.Row="0" Grid.Column="1" Height="26" Margin="0,0,8,0"/>
                                <TextBlock Grid.Row="0" Grid.Column="2" Text="ระบบ:" FontSize="12"/>
                                <TextBox x:Name="txtSystems" Grid.Row="0" Grid.Column="3" Height="26" ToolTip="เช่น LV, ELV หรือ ICT"/>

                                <TextBlock Grid.Row="1" Grid.Column="0" Text="ชื่อแบบ (Name):" FontSize="12"/>
                                <TextBox x:Name="txtTypeName" Grid.Row="1" Grid.Column="1" Grid.ColumnSpan="3" Height="26"/>

                                <TextBlock Grid.Row="2" Grid.Column="0" Text="จับคู่ Duct Type:" FontSize="12"/>
                                <TextBox x:Name="txtMatchTypes" Grid.Row="2" Grid.Column="1" Grid.ColumnSpan="3" Height="26" ToolTip="คั่นด้วย ; เช่น D2-Duct Bank 3x2; 810x560"/>
                            </Grid>
                        </StackPanel>
                    </Border>

                    <!-- Duct Box Size & Layout Mode -->
                    <Border Style="{StaticResource Card}">
                        <StackPanel>
                            <TextBlock Text="2. ขนาดกล่อง Duct &amp; การจัดเรียงท่อ" Style="{StaticResource SecHeader}"/>
                            <Grid Margin="0,0,0,8">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="115"/>
                                    <ColumnDefinition Width="95"/>
                                    <ColumnDefinition Width="32"/>
                                    <ColumnDefinition Width="65"/>
                                    <ColumnDefinition Width="95"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <TextBlock Grid.Column="0" Text="กว้าง W (mm):" FontSize="12"/>
                                <TextBox x:Name="txtWidth" Grid.Column="1" Height="26" TextAlignment="Right"/>
                                <TextBlock Grid.Column="2" Text="×" HorizontalAlignment="Center" FontWeight="Bold" Foreground="#94A3B8"/>
                                <TextBlock Grid.Column="3" Text="สูง H:" FontSize="12"/>
                                <TextBox x:Name="txtHeight" Grid.Column="4" Height="26" TextAlignment="Right"/>
                                <TextBlock Grid.Column="5" Text="mm" Margin="6,0,0,0" Foreground="#94A3B8"/>
                            </Grid>

                            <Grid Margin="0,0,0,8">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="115"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <TextBlock Grid.Column="0" Text="โหมดจัดเรียง:" FontSize="12"/>
                                <ComboBox x:Name="cmbLayoutMode" Grid.Column="1" Height="28" FontSize="12" Padding="6,2"
                                          Background="#F8FAFC" Foreground="#0F172A"/>
                            </Grid>

                            <!-- Mode A: GRID -->
                            <Grid x:Name="pnlGrid">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="115"/>
                                    <ColumnDefinition Width="95"/>
                                    <ColumnDefinition Width="16"/>
                                    <ColumnDefinition Width="105"/>
                                    <ColumnDefinition Width="95"/>
                                </Grid.ColumnDefinitions>
                                <Grid.RowDefinitions>
                                    <RowDefinition Height="32"/>
                                    <RowDefinition Height="32"/>
                                    <RowDefinition Height="32"/>
                                </Grid.RowDefinitions>

                                <TextBlock Grid.Row="0" Grid.Column="0" Text="คอลัมน์ (Cols):" FontSize="12"/>
                                <TextBox x:Name="txtCols" Grid.Row="0" Grid.Column="1" Height="26" TextAlignment="Right"/>
                                <TextBlock Grid.Row="0" Grid.Column="3" Text="แถว (Rows):" FontSize="12"/>
                                <TextBox x:Name="txtRows" Grid.Row="0" Grid.Column="4" Height="26" TextAlignment="Right"/>

                                <TextBlock Grid.Row="1" Grid.Column="0" Text="Pitch X (mm):" FontSize="12"/>
                                <TextBox x:Name="txtPitchX" Grid.Row="1" Grid.Column="1" Height="26" TextAlignment="Right"/>
                                <TextBlock Grid.Row="1" Grid.Column="3" Text="Pitch Y (mm):" FontSize="12"/>
                                <TextBox x:Name="txtPitchY" Grid.Row="1" Grid.Column="4" Height="26" TextAlignment="Right"/>

                                <TextBlock Grid.Row="2" Grid.Column="0" Text="ขนาดท่อ Ø (mm):" FontSize="12"/>
                                <TextBox x:Name="txtDia" Grid.Row="2" Grid.Column="1" Height="26" TextAlignment="Right"/>
                                <TextBlock Grid.Row="2" Grid.Column="3" Text="Vbot จากก้น (mm):" FontSize="12"/>
                                <TextBox x:Name="txtVbot" Grid.Row="2" Grid.Column="4" Height="26" TextAlignment="Right"/>
                            </Grid>

                            <!-- Mode B: LAYERS -->
                            <StackPanel x:Name="pnlLayers" Visibility="Collapsed">
                                <TextBlock Text="รูปแบบแต่ละชั้น (1 บรรทัดต่อ 1 ชั้น):  Vbot_mm, Columns, PitchX_mm, Diameter_mm"
                                           FontSize="11" Foreground="#94A3B8" Margin="0,0,0,4"/>
                                <TextBox x:Name="txtLayersText" Height="96" AcceptsReturn="True" TextWrapping="NoWrap"
                                         VerticalScrollBarVisibility="Auto" VerticalContentAlignment="Top"
                                         FontFamily="Consolas" FontSize="12"/>
                            </StackPanel>

                            <!-- Mode C: COORDS -->
                            <StackPanel x:Name="pnlCoords" Visibility="Collapsed">
                                <TextBlock Text="พิกัดอิสระทีละเส้น (1 บรรทัดต่อ 1 ท่อ):  u_mm (จากแกนกลาง), v_from_bottom_mm, Diameter_mm"
                                           FontSize="11" Foreground="#94A3B8" Margin="0,0,0,4"/>
                                <TextBox x:Name="txtCoordsText" Height="110" AcceptsReturn="True" TextWrapping="NoWrap"
                                         VerticalScrollBarVisibility="Auto" VerticalContentAlignment="Top"
                                         FontFamily="Consolas" FontSize="12"/>
                            </StackPanel>
                        </StackPanel>
                    </Border>

                    <!-- Conduit & Spacer Mapping -->
                    <Border Style="{StaticResource Card}" Margin="0">
                        <StackPanel>
                            <TextBlock Text="3. ท่อ Conduit &amp; หวี Spacer Block" Style="{StaticResource SecHeader}"/>
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="115"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <Grid.RowDefinitions>
                                    <RowDefinition Height="30"/>
                                    <RowDefinition Height="30"/>
                                    <RowDefinition Height="30"/>
                                    <RowDefinition Height="26"/>
                                </Grid.RowDefinitions>

                                <TextBlock Grid.Row="0" Grid.Column="0" Text="Conduit Type:" FontSize="12"/>
                                <TextBox x:Name="txtConduitType" Grid.Row="0" Grid.Column="1" Height="25"/>

                                <TextBlock Grid.Row="1" Grid.Column="0" Text="Spacer Family:" FontSize="12"/>
                                <TextBox x:Name="txtSpacerFam" Grid.Row="1" Grid.Column="1" Height="25"/>

                                <TextBlock Grid.Row="2" Grid.Column="0" Text="Spacer Type:" FontSize="12"/>
                                <TextBox x:Name="txtSpacerType" Grid.Row="2" Grid.Column="1" Height="25"/>

                                <CheckBox x:Name="chkWithoutDuct" Grid.Row="3" Grid.Column="1"
                                          Content="ใช้ Conduit Type แบบ Without Duct (เช่น EV / Lighting 50mm)"/>
                            </Grid>
                        </StackPanel>
                    </Border>
                </StackPanel>
            </ScrollViewer>
        </Grid>

        <!-- FOOTER BAR -->
        <Grid Grid.Row="2" Margin="0,10,0,0">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
                <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <TextBlock x:Name="txtFooterMsg" Grid.Column="0" Text="พร้อมใช้งาน — แก้ไขตัวเลขด้านขวาเพื่อดูพรีวิว 2D สด ๆ ด้านซ้าย"
                       FontSize="12" Foreground="#94A3B8"/>
            <Button x:Name="btnClose" Grid.Column="1" Content="ปิด" Padding="18,7" Margin="0,0,8,0"
                    Background="#334155" Foreground="#E2E8F0" BorderBrush="#475569" FontSize="12.5" IsCancel="True"/>
            <Button x:Name="btnSaveProfile" Grid.Column="2" Content="💾 บันทึก Profile (Custom)" Padding="20,7"
                    Background="#10B981" Foreground="#052E16" BorderBrush="#059669" FontWeight="Bold" FontSize="13"/>
        </Grid>
    </Grid>
</Window>
"""


def _safe_float(text, default_val):
    try:
        return float((text or "").strip())
    except Exception:
        return float(default_val)


def _safe_int(text, default_val, min_v=1):
    try:
        v = int(round(float((text or "").strip())))
        return v if v >= min_v else min_v
    except Exception:
        return int(default_val)


def _parse_layers_text(text):
    layers = []
    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = [p.strip() for p in ln.replace(";", ",").split(",") if p.strip()]
        if len(parts) < 4:
            continue
        try:
            ld = {
                "v_from_bottom_mm": float(parts[0]),
                "columns": max(1, int(round(float(parts[1])))),
                "pitch_x_mm": float(parts[2]),
                "diameter_mm": float(parts[3]),
            }
            if len(parts) >= 5:
                ld["u_offset_mm"] = float(parts[4])
            layers.append(ld)
        except Exception:
            continue
    return layers


def _format_layers_text(layers):
    lines = []
    for l in (layers or []):
        u_off = float(l.get("u_offset_mm", 0.0))
        if abs(u_off) > 0.1:
            lines.append(u"{:.0f}, {:d}, {:.0f}, {:.0f}, {:.0f}".format(
                float(l.get("v_from_bottom_mm", 155.0)),
                int(l.get("columns", 1)),
                float(l.get("pitch_x_mm", 250.0)),
                float(l.get("diameter_mm", 110.0)),
                u_off
            ))
        else:
            lines.append(u"{:.0f}, {:d}, {:.0f}, {:.0f}".format(
                float(l.get("v_from_bottom_mm", 155.0)),
                int(l.get("columns", 1)),
                float(l.get("pitch_x_mm", 250.0)),
                float(l.get("diameter_mm", 110.0))
            ))
    return u"\n".join(lines)


def _parse_coords_text(text):
    coords = []
    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = [p.strip() for p in ln.replace(";", ",").split(",") if p.strip()]
        if len(parts) < 3:
            continue
        try:
            coords.append({
                "u_mm": float(parts[0]),
                "v_from_bottom_mm": float(parts[1]),
                "diameter_mm": float(parts[2]),
            })
        except Exception:
            continue
    return coords


def _format_coords_text(coords):
    lines = []
    for c in (coords or []):
        lines.append(u"{:.1f}, {:.1f}, {:.0f}".format(
            float(c.get("u_mm", 0.0)),
            float(c.get("v_from_bottom_mm", 155.0)),
            float(c.get("diameter_mm", 110.0))
        ))
    return u"\n".join(lines)


def show_profile_editor_dialog(cfg_cache, eng_module, base_dir):
    """เปิดหน้าต่าง Visual Profile Editor (2D Live Cross-Section) คืนค่า True หากมีการบันทึก/ลบ"""
    win = XamlReader.Parse(EDITOR_XAML)
    try:
        WindowInteropHelper(win).Owner = HOST_APP.proc_window
    except Exception:
        pass

    cmb_filter = win.FindName("cmbFilterKind")
    btn_prev = win.FindName("btnPrevProf")
    btn_next = win.FindName("btnNextProf")
    cmb_profiles = win.FindName("cmbProfiles")
    btn_new = win.FindName("btnNew")
    btn_dup = win.FindName("btnDup")
    btn_del = win.FindName("btnDelete")

    txt_canvas_title = win.FindName("txtCanvasTitle")
    txt_canvas_sub = win.FindName("txtCanvasSub")
    brd_status = win.FindName("brdStatus")
    txt_status_badge = win.FindName("txtStatusBadge")
    canvas = win.FindName("canvasPreview")
    txt_cov_lr = win.FindName("txtCovLR")
    txt_cov_tb = win.FindName("txtCovTB")
    txt_min_clear = win.FindName("txtMinClear")

    txt_code = win.FindName("txtCode")
    txt_systems = win.FindName("txtSystems")
    txt_type_name = win.FindName("txtTypeName")
    txt_match_types = win.FindName("txtMatchTypes")
    txt_width = win.FindName("txtWidth")
    txt_height = win.FindName("txtHeight")
    cmb_mode = win.FindName("cmbLayoutMode")

    pnl_grid = win.FindName("pnlGrid")
    txt_cols = win.FindName("txtCols")
    txt_rows = win.FindName("txtRows")
    txt_px = win.FindName("txtPitchX")
    txt_py = win.FindName("txtPitchY")
    txt_dia = win.FindName("txtDia")
    txt_vbot = win.FindName("txtVbot")

    pnl_layers = win.FindName("pnlLayers")
    txt_layers = win.FindName("txtLayersText")
    pnl_coords = win.FindName("pnlCoords")
    txt_coords = win.FindName("txtCoordsText")

    txt_ctype = win.FindName("txtConduitType")
    txt_sp_fam = win.FindName("txtSpacerFam")
    txt_sp_type = win.FindName("txtSpacerType")
    chk_wo = win.FindName("chkWithoutDuct")

    txt_footer = win.FindName("txtFooterMsg")
    btn_close = win.FindName("btnClose")
    btn_save = win.FindName("btnSaveProfile")

    mode_keys = ["grid", "layers", "coords"]
    cmb_mode.Items.Add(u"Grid — ตารางแถว × คอลัมน์ขนาดเท่ากัน")
    cmb_mode.Items.Add(u"Layers — หลายชั้น/หลายขนาด (เช่น MV 2×2 Ø200 + 4×1 Ø110)")
    cmb_mode.Items.Add(u"Coords — พิกัดอิสระทีละเส้น (u, v_bot, Ø)")

    filter_keys = ["all", "duct_bank", "conduit_only"]
    cmb_filter.Items.Add(u"ทั้งหมด (All Profiles)")
    cmb_filter.Items.Add(u"มีกรอบ Duct Bank")
    cmb_filter.Items.Add(u"ท่อเพียวๆ (Conduit-Only)")
    cmb_filter.SelectedIndex = 0

    state = {
        "cfg_cache": cfg_cache,
        "profiles": list(cfg_cache.get("types", [])),
        "loading": False,
        "changed": False,
    }

    def get_active_mode():
        idx = cmb_mode.SelectedIndex
        return mode_keys[idx] if 0 <= idx < len(mode_keys) else "grid"

    def build_profile_from_form():
        w_mm = max(100.0, _safe_float(txt_width.Text, 810.0))
        h_mm = max(100.0, _safe_float(txt_height.Text, 560.0))
        lmode = get_active_mode()
        syss = [s.strip().upper() for s in (txt_systems.Text or "").replace(";", ",").split(",") if s.strip()]
        matches = [m.strip() for m in (txt_match_types.Text or "").replace(",", ";").split(";") if m.strip()]

        prof = {
            "code": (txt_code.Text or "CUSTOM").strip(),
            "type_name": (txt_type_name.Text or u"CUSTOM ({:.0f}x{:.0f}mm)".format(w_mm, h_mm)).strip(),
            "systems": syss,
            "match_duct_types": matches,
            "width_mm": w_mm,
            "height_mm": h_mm,
            "layout_mode": lmode,
            "columns": _safe_int(txt_cols.Text, 3, 1),
            "rows": _safe_int(txt_rows.Text, 2, 1),
            "conduit_diameter_mm": max(16.0, _safe_float(txt_dia.Text, 110.0)),
            "pitch_x_mm": max(20.0, _safe_float(txt_px.Text, 250.0)),
            "pitch_y_mm": max(20.0, _safe_float(txt_py.Text, 250.0)),
            "v_from_bottom_mm": max(10.0, _safe_float(txt_vbot.Text, 155.0)),
            "conduit_type": (txt_ctype.Text or u"LV - HDPE Class I SN16").strip(),
            "spacer_family": (txt_sp_fam.Text or u"g-ELE_Spacer Block").strip(),
            "spacer_type": (txt_sp_type.Text or u"").strip(),
            "use_without_duct_conduit": bool(chk_wo.IsChecked),
            "align_z": "bottom_flush",
        }
        if lmode == "layers":
            lyrs = _parse_layers_text(txt_layers.Text)
            prof["layers"] = lyrs
            if lyrs:
                prof["columns"] = max(l["columns"] for l in lyrs)
                prof["rows"] = len(lyrs)
                prof["conduit_diameter_mm"] = max(l["diameter_mm"] for l in lyrs)
                prof["pitch_x_mm"] = lyrs[0]["pitch_x_mm"]
                prof["v_from_bottom_mm"] = lyrs[0]["v_from_bottom_mm"]
        elif lmode == "coords":
            crds = _parse_coords_text(txt_coords.Text)
            prof["coords"] = crds
            if crds:
                prof["columns"] = len(crds)
                prof["rows"] = 1
                prof["conduit_diameter_mm"] = max(c["diameter_mm"] for c in crds)
        return prof

    def _add_line(x1, y1, x2, y2, color_hex, thickness=1.0, dashed=False):
        ln = Line()
        ln.X1 = float(x1)
        ln.Y1 = float(y1)
        ln.X2 = float(x2)
        ln.Y2 = float(y2)
        ln.Stroke = _brush(color_hex)
        ln.StrokeThickness = float(thickness)
        if dashed:
            dc = DoubleCollection()
            dc.Add(4.0)
            dc.Add(3.0)
            ln.StrokeDashArray = dc
        canvas.Children.Add(ln)

    def _add_text(x, y, text, color_hex="#E2E8F0", size=11.0, bold=False):
        tb = TextBlock()
        tb.Text = text
        tb.Foreground = _brush(color_hex)
        tb.FontSize = float(size)
        if bold:
            tb.FontWeight = FontWeights.SemiBold
        Canvas.SetLeft(tb, float(x))
        Canvas.SetTop(tb, float(y))
        canvas.Children.Add(tb)

    def draw_cross_section(*args):
        if state["loading"]:
            return
        canvas.Children.Clear()
        prof = build_profile_from_form()
        w_mm = prof["width_mm"]
        h_mm = prof["height_mm"]
        specs = eng_module.expand_profile_conduits(prof, w_mm, h_mm)

        cw = canvas.ActualWidth if canvas.ActualWidth > 100 else 434.0
        ch = canvas.ActualHeight if canvas.ActualHeight > 100 else 360.0

        pad_l = 66.0
        pad_r = 68.0
        pad_t = 48.0
        pad_b = 42.0
        avail_w = max(80.0, cw - pad_l - pad_r)
        avail_h = max(80.0, ch - pad_t - pad_b)
        scale = min(avail_w / max(w_mm, 1.0), avail_h / max(h_mm, 1.0))

        box_w = w_mm * scale
        box_h = h_mm * scale
        ox = pad_l + (avail_w - box_w) * 0.5
        oy = pad_t + (avail_h - box_h) * 0.5
        bot_y = oy + box_h
        mid_x = ox + box_w * 0.5

        # 1. Blueprint 100mm background grid
        step_px = max(18.0, 100.0 * scale)
        gx = ox % step_px
        while gx < cw:
            _add_line(gx, 0, gx, ch, "#131C26", 1.0)
            gx += step_px
        gy = oy % step_px
        while gy < ch:
            _add_line(0, gy, cw, gy, "#131C26", 1.0)
            gy += step_px

        # 2. Outer Concrete Duct Envelope (หรือเส้นประอ้างอิงหากเป็นท่อเพียวๆ Without Duct!)
        is_wo = bool(prof.get("use_without_duct_conduit", False))
        rect = Rectangle()
        rect.Width = box_w
        rect.Height = box_h
        if is_wo:
            rect.Fill = _brush("#080E16")
            rect.Stroke = _brush("#475569")
            rect.StrokeThickness = 1.2
            dc_env = DoubleCollection()
            dc_env.Add(4.0)
            dc_env.Add(4.0)
            rect.StrokeDashArray = dc_env
        else:
            rect.Fill = _brush("#1A2433")
            rect.Stroke = _brush("#38BDF8")
            rect.StrokeThickness = 2.0
        Canvas.SetLeft(rect, ox)
        Canvas.SetTop(rect, oy)
        canvas.Children.Add(rect)
        if is_wo:
            _add_text(ox + 6, oy + 4, u"[ท่อเพียวๆ - Conduit Only]", "#94A3B8", size=10.0, bold=True)

        # Center vertical axis dashed
        _add_line(mid_x, oy - 8, mid_x, bot_y + 8, "#334155", 1.0, dashed=True)

        # 3. Spacer Block Preview (bottom-flush, width -50, height -25)
        sp_w_mm = max(w_mm - 50.0, 40.0)
        sp_h_mm = max(h_mm - 25.0, 40.0)
        sp_w = sp_w_mm * scale
        sp_h = sp_h_mm * scale
        sp_rect = Rectangle()
        sp_rect.Width = sp_w
        sp_rect.Height = sp_h
        sp_rect.Fill = _brush("#1CF59E0B")
        sp_rect.Stroke = _brush("#F59E0B")
        sp_rect.StrokeThickness = 1.4
        dc_sp = DoubleCollection()
        dc_sp.Add(5.0)
        dc_sp.Add(3.0)
        sp_rect.StrokeDashArray = dc_sp
        Canvas.SetLeft(sp_rect, mid_x - sp_w * 0.5)
        Canvas.SetTop(sp_rect, bot_y - sp_h)
        canvas.Children.Add(sp_rect)

        # 4. CAD Dimension Lines: Width (top) & Height (left)
        dim_y = oy - 18.0
        _add_line(ox, oy - 4, ox, dim_y - 5, "#475569", 1.0)
        _add_line(ox + box_w, oy - 4, ox + box_w, dim_y - 5, "#475569", 1.0)
        _add_line(ox, dim_y, ox + box_w, dim_y, "#38BDF8", 1.2)
        _add_text(mid_x - 32, dim_y - 17, u"W = {:.0f} mm".format(w_mm), "#38BDF8", 11.5, bold=True)

        dim_x = ox - 18.0
        _add_line(ox - 4, oy, dim_x - 5, oy, "#475569", 1.0)
        _add_line(ox - 4, bot_y, dim_x - 5, bot_y, "#475569", 1.0)
        _add_line(dim_x, oy, dim_x, bot_y, "#38BDF8", 1.2)
        _add_text(max(4.0, dim_x - 42), oy + box_h * 0.5 - 8, u"{:.0f}".format(h_mm), "#38BDF8", 11.0, bold=True)

        # 5. Conduits + Live Cover & Overlap Analysis
        sys_list = prof.get("systems") or []
        pipe_hex = SYSTEM_COLORS.get(sys_list[0], "#2DD4BF") if sys_list else "#2DD4BF"

        min_cov_l = 1e9
        min_cov_r = 1e9
        min_cov_b = 1e9
        min_cov_t = 1e9
        min_clear = 1e9
        has_overflow = False
        has_overlap = False

        # Pre-check overlaps
        overlap_idx = set()
        for i in range(len(specs)):
            ci = specs[i]
            for j in range(i + 1, len(specs)):
                cj = specs[j]
                dist = math.hypot(ci["u_mm"] - cj["u_mm"], ci["v_from_bottom_mm"] - cj["v_from_bottom_mm"])
                clr_mm = dist - (ci["dia_mm"] * 0.5 + cj["dia_mm"] * 0.5)
                if clr_mm < min_clear:
                    min_clear = clr_mm
                if clr_mm < -0.5:
                    has_overlap = True
                    overlap_idx.add(i)
                    overlap_idx.add(j)

        lowest_v = None
        for idx_c, cs in enumerate(specs):
            u_mm = cs["u_mm"]
            v_bot = cs["v_from_bottom_mm"]
            dia = cs["dia_mm"]
            r_mm = dia * 0.5

            if lowest_v is None or v_bot < lowest_v:
                lowest_v = v_bot

            cov_l = (w_mm * 0.5 + u_mm) - r_mm
            cov_r = (w_mm * 0.5 - u_mm) - r_mm
            cov_b = v_bot - r_mm
            cov_t = h_mm - (v_bot + r_mm)
            min_cov_l = min(min_cov_l, cov_l)
            min_cov_r = min(min_cov_r, cov_r)
            min_cov_b = min(min_cov_b, cov_b)
            min_cov_t = min(min_cov_t, cov_t)

            is_bad = (cov_l < -0.5 or cov_r < -0.5 or cov_b < -0.5 or cov_t < -0.5 or idx_c in overlap_idx)
            if cov_l < -0.5 or cov_r < -0.5 or cov_b < -0.5 or cov_t < -0.5:
                has_overflow = True

            cx = mid_x + (u_mm * scale)
            cy = bot_y - (v_bot * scale)
            d_px = max(6.0, dia * scale)
            r_px = d_px * 0.5

            stroke_hex = "#F43F5E" if is_bad else pipe_hex
            outer_c = Ellipse()
            outer_c.Width = d_px
            outer_c.Height = d_px
            outer_c.Fill = _brush("#33F43F5E" if is_bad else "#0D1520")
            outer_c.Stroke = _brush(stroke_hex)
            outer_c.StrokeThickness = 2.4 if d_px >= 18 else 1.6
            Canvas.SetLeft(outer_c, cx - r_px)
            Canvas.SetTop(outer_c, cy - r_px)
            canvas.Children.Add(outer_c)

            # Crosshair + diameter label inside pipe if space allows
            if d_px >= 24:
                _add_text(cx - 12, cy - 7, u"Ø{:.0f}".format(dia), "#F8FAFC" if not is_bad else "#FDA4AF", 9.5, bold=True)
            else:
                _add_line(cx - 2.5, cy, cx + 2.5, cy, stroke_hex, 1.0)
                _add_line(cx, cy - 2.5, cx, cy + 2.5, stroke_hex, 1.0)

        # 6. Vbot marker on right side
        if lowest_v is not None:
            vy = bot_y - (lowest_v * scale)
            vx = ox + box_w + 16.0
            _add_line(ox + box_w + 4, bot_y, vx + 6, bot_y, "#475569", 1.0)
            _add_line(ox + box_w + 4, vy, vx + 6, vy, "#475569", 1.0)
            _add_line(vx, bot_y, vx, vy, "#34D399", 1.3)
            _add_text(vx + 5, (bot_y + vy) * 0.5 - 8, u"V:{:.0f}".format(lowest_v), "#34D399", 10.5, bold=True)

        # 7. Update Header & Engineering Metrics Pills
        txt_canvas_title.Text = u"{} | {:.0f} × {:.0f} mm".format(prof["code"] or u"NEW", w_mm, h_mm)
        txt_canvas_sub.Text = eng_module.get_profile_summary_badge(prof)

        if specs:
            txt_cov_lr.Text = u"{:.0f} / {:.0f} mm".format(min_cov_l, min_cov_r)
            txt_cov_tb.Text = u"{:.0f} / {:.0f} mm".format(min_cov_b, min_cov_t)
            txt_min_clear.Text = u"{:.0f} mm".format(min_clear) if len(specs) > 1 else u"-"
        else:
            txt_cov_lr.Text = u"-"
            txt_cov_tb.Text = u"-"
            txt_min_clear.Text = u"-"

        min_cov_all = min(min_cov_l, min_cov_r, min_cov_b, min_cov_t) if specs else 0.0
        if not specs:
            brd_status.Background = _brush("#451A2B")
            brd_status.BorderBrush = _brush("#F43F5E")
            txt_status_badge.Foreground = _brush("#FDA4AF")
            txt_status_badge.Text = u"⚠ ยังไม่มีท่อ"
        elif has_overflow or has_overlap:
            brd_status.Background = _brush("#451A2B")
            brd_status.BorderBrush = _brush("#F43F5E")
            txt_status_badge.Foreground = _brush("#FDA4AF")
            txt_status_badge.Text = u"❌ ท่อทะลุขอบ/ซ้อนกัน!"
        elif min_cov_all < 50.0 or (len(specs) > 1 and min_clear < 25.0):
            brd_status.Background = _brush("#451A03")
            brd_status.BorderBrush = _brush("#F59E0B")
            txt_status_badge.Foreground = _brush("#FCD34D")
            txt_status_badge.Text = u"⚠ Cover/Clear ชิดขอบ"
        else:
            brd_status.Background = _brush("#064E3B")
            brd_status.BorderBrush = _brush("#10B981")
            txt_status_badge.Foreground = _brush("#6EE7B7")
            txt_status_badge.Text = u"✓ หน้าตัดผ่านเกณฑ์"

    def sync_mode_panels():
        lmode = get_active_mode()
        pnl_grid.Visibility = Visibility.Visible if lmode == "grid" else Visibility.Collapsed
        pnl_layers.Visibility = Visibility.Visible if lmode == "layers" else Visibility.Collapsed
        pnl_coords.Visibility = Visibility.Visible if lmode == "coords" else Visibility.Collapsed

    def load_profile_to_form(prof):
        state["loading"] = True
        w_mm, h_mm = eng_module.get_config_dimensions_mm(prof)
        w_mm = w_mm or 810
        h_mm = h_mm or 560

        txt_code.Text = eng_module.unicode_safe(prof.get("code", u""))
        txt_type_name.Text = eng_module.unicode_safe(prof.get("type_name", u""))
        txt_systems.Text = u", ".join(prof.get("systems", []))
        txt_match_types.Text = u"; ".join(prof.get("match_duct_types", []))
        txt_width.Text = u"{:.0f}".format(float(w_mm))
        txt_height.Text = u"{:.0f}".format(float(h_mm))

        txt_cols.Text = u"{:d}".format(int(prof.get("columns", 3)))
        txt_rows.Text = u"{:d}".format(int(prof.get("rows", 2)))
        txt_px.Text = u"{:.0f}".format(float(prof.get("pitch_x_mm", 250.0)))
        txt_py.Text = u"{:.0f}".format(float(prof.get("pitch_y_mm", 250.0)))
        txt_dia.Text = u"{:.0f}".format(float(prof.get("conduit_diameter_mm", 110.0)))
        vbot_val = prof.get("v_from_bottom_mm")
        txt_vbot.Text = u"{:.0f}".format(float(vbot_val if vbot_val is not None else 155.0))

        lmode = eng_module.safe_lower(prof.get("layout_mode", "grid"))
        cmb_mode.SelectedIndex = mode_keys.index(lmode) if lmode in mode_keys else 0
        sync_mode_panels()

        if prof.get("layers"):
            txt_layers.Text = _format_layers_text(prof["layers"])
        else:
            # เตรียมตัวอย่าง Layers จาก Grid ปัจจุบันไว้ให้พร้อมสลับใช้งาน
            rows_n = int(prof.get("rows", 2))
            cols_n = int(prof.get("columns", 3))
            px_v = float(prof.get("pitch_x_mm", 250.0))
            py_v = float(prof.get("pitch_y_mm", 250.0))
            vb_v = float(vbot_val if vbot_val is not None else 155.0)
            dia_v = float(prof.get("conduit_diameter_mm", 110.0))
            gen_l = [{"v_from_bottom_mm": vb_v + r * py_v, "columns": cols_n, "pitch_x_mm": px_v, "diameter_mm": dia_v} for r in range(rows_n)]
            txt_layers.Text = _format_layers_text(gen_l)

        if prof.get("coords"):
            txt_coords.Text = _format_coords_text(prof["coords"])
        else:
            specs_now = eng_module.expand_profile_conduits(prof, w_mm, h_mm)
            txt_coords.Text = _format_coords_text([
                {"u_mm": s["u_mm"], "v_from_bottom_mm": s["v_from_bottom_mm"], "diameter_mm": s["dia_mm"]}
                for s in specs_now
            ])

        txt_ctype.Text = eng_module.unicode_safe(prof.get("conduit_type", u"LV - HDPE Class I SN16"))
        txt_sp_fam.Text = eng_module.unicode_safe(prof.get("spacer_family", u"g-ELE_Spacer Block"))
        txt_sp_type.Text = eng_module.unicode_safe(prof.get("spacer_type", u""))
        chk_wo.IsChecked = bool(prof.get("use_without_duct_conduit", False))

        is_custom = (prof.get("_source") == "custom")
        btn_del.IsEnabled = is_custom
        btn_del.Opacity = 1.0 if is_custom else 0.4

        state["loading"] = False
        draw_cross_section()

    def reload_profiles_dropdown(select_code=None):
        state["loading"] = True
        state["cfg_cache"] = eng_module.load_config_database(base_dir)
        all_profs = list(state["cfg_cache"].get("types", []))
        f_idx = cmb_filter.SelectedIndex if cmb_filter.SelectedIndex >= 0 else 0
        f_key = filter_keys[f_idx]
        if f_key == "duct_bank":
            state["profiles"] = [p for p in all_profs if not bool(p.get("use_without_duct_conduit", False))]
        elif f_key == "conduit_only":
            state["profiles"] = [p for p in all_profs if bool(p.get("use_without_duct_conduit", False))]
        else:
            state["profiles"] = all_profs

        cmb_profiles.Items.Clear()
        target_idx = 0
        for idx, p in enumerate(state["profiles"]):
            src_tag = u" [Custom]" if p.get("_source") == "custom" else u""
            wo_tag = u" [ท่อเพียวๆ]" if p.get("use_without_duct_conduit") else u""
            cmb_profiles.Items.Add(u"{} — {}{}{}".format(p.get("code", u""), p.get("type_name", u""), wo_tag, src_tag))
            if select_code and eng_module.safe_lower(p.get("code", u"")) == eng_module.safe_lower(select_code):
                target_idx = idx
        state["loading"] = False
        if state["profiles"]:
            cmb_profiles.SelectedIndex = target_idx
            load_profile_to_form(state["profiles"][target_idx])

    def on_filter_changed(sender, args):
        if state["loading"]:
            return
        reload_profiles_dropdown()

    def on_prev_prof(sender, args):
        if not state["profiles"]:
            return
        cur = cmb_profiles.SelectedIndex
        nxt = (cur - 1) % len(state["profiles"])
        cmb_profiles.SelectedIndex = nxt

    def on_next_prof(sender, args):
        if not state["profiles"]:
            return
        cur = cmb_profiles.SelectedIndex
        nxt = (cur + 1) % len(state["profiles"])
        cmb_profiles.SelectedIndex = nxt

    def on_profile_selected(sender, args):
        if state["loading"]:
            return
        idx = cmb_profiles.SelectedIndex
        if 0 <= idx < len(state["profiles"]):
            load_profile_to_form(state["profiles"][idx])

    def on_mode_changed(sender, args):
        if state["loading"]:
            return
        sync_mode_panels()
        draw_cross_section()

    def on_new_profile(sender, args):
        blank = {
            "code": u"CUSTOM-1",
            "type_name": u"CUSTOM-1 | 3x2 - 110mm @200mm (760x560mm)",
            "systems": ["LV", "ELV"],
            "match_duct_types": [u"CUSTOM-1"],
            "width_mm": 760.0,
            "height_mm": 560.0,
            "layout_mode": "grid",
            "columns": 3,
            "rows": 2,
            "conduit_diameter_mm": 110.0,
            "pitch_x_mm": 200.0,
            "pitch_y_mm": 200.0,
            "v_from_bottom_mm": 155.0,
            "conduit_type": u"LV - HDPE Class I SN16",
            "spacer_family": u"g-ELE_Spacer Block",
            "spacer_type": u"",
            "use_without_duct_conduit": False,
            "_source": "new",
        }
        load_profile_to_form(blank)
        txt_footer.Text = u"กำลังสร้าง Profile ใหม่ — แก้ไขขนาดและกด 'บันทึก Profile (Custom)'"

    def on_dup_profile(sender, args):
        cur = build_profile_from_form()
        cur["code"] = (cur["code"] or "CUSTOM") + u"-COPY"
        cur["type_name"] = cur["code"] + u" | " + cur["type_name"]
        cur["_source"] = "new"
        load_profile_to_form(cur)
        txt_footer.Text = u"ก๊อปปี้ Profile แล้ว — ปรับแต่งเพิ่มเติมแล้วกดบันทึกได้เลย"

    def on_delete_custom(sender, args):
        code_val = (txt_code.Text or "").strip()
        if not code_val:
            return
        ans = MessageBox.Show(
            u"ต้องการลบ Custom Profile '{}' ออกจากเครื่องหรือไม่?".format(code_val),
            u"ยืนยันการลบ", MessageBoxButton.YesNo, MessageBoxImage.Question
        )
        if str(ans) != "Yes":
            return
        removed = eng_module.delete_custom_profile(code_val)
        if removed > 0:
            state["changed"] = True
            reload_profiles_dropdown()
            txt_footer.Text = u"🗑️ ลบ Custom Profile '{}' เรียบร้อยแล้ว".format(code_val)

    def on_save_profile(sender, args):
        prof = build_profile_from_form()
        if not prof["code"]:
            MessageBox.Show(u"กรุณาระบุรหัส Profile (Code)", u"ข้อมูลไม่ครบ", MessageBoxButton.OK, MessageBoxImage.Warning)
            return
        specs = eng_module.expand_profile_conduits(prof, prof["width_mm"], prof["height_mm"])
        if not specs:
            MessageBox.Show(u"ยังไม่มีนิยามท่อ Conduit ใน Profile นี้ กรุณาตรวจข้อมูล", u"ข้อมูลไม่ครบ", MessageBoxButton.OK, MessageBoxImage.Warning)
            return
        saved_path, replaced = eng_module.upsert_custom_profile(prof)
        state["changed"] = True
        reload_profiles_dropdown(select_code=prof["code"])
        act = u"อัปเดต" if replaced else u"เพิ่มใหม่"
        txt_footer.Text = u"✅ {} Profile '{}' เรียบร้อยแล้ว! ({} ท่อ)".format(act, prof["code"], len(specs))

    def on_close(sender, args):
        win.DialogResult = state["changed"]
        win.Close()

    # Bind live events
    cmb_filter.SelectionChanged += on_filter_changed
    btn_prev.Click += on_prev_prof
    btn_next.Click += on_next_prof
    cmb_profiles.SelectionChanged += on_profile_selected
    cmb_mode.SelectionChanged += on_mode_changed
    chk_wo.Checked += draw_cross_section
    chk_wo.Unchecked += draw_cross_section
    btn_new.Click += on_new_profile
    btn_dup.Click += on_dup_profile
    btn_del.Click += on_delete_custom
    btn_save.Click += on_save_profile
    btn_close.Click += on_close
    canvas.SizeChanged += draw_cross_section

    for tb in (txt_code, txt_systems, txt_width, txt_height, txt_cols, txt_rows, txt_px, txt_py, txt_dia, txt_vbot, txt_layers, txt_coords):
        tb.TextChanged += draw_cross_section

    reload_profiles_dropdown()
    win.ShowDialog()
    return state["changed"]
