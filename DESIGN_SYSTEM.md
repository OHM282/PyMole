# PyMole UI Design System (OHM282)

All pyRevit add-ins in `PyMole.extension` (`https://github.com/OHM282/PyMole.git`) MUST follow this unified UI standard so every tool feels like a single cohesive suite:

## 1. Color Palette
- **Window Background**: `#F4F5F7` (Soft Slate Gray)
- **Card / Panel Surface**: `#FFFFFF` (White), Border `#E2E8F0` / `#CBD5E1`, `CornerRadius="6"`
- **Top Header Bar**: `#1B365D` (Deep Navy), `CornerRadius="6"`, `Padding="16,12"`
  - **Left Tool Tag Pill**: `#0EA5E9` (Sky Blue), `CornerRadius="3"`, bold white uppercase tag
  - **Main Title**: `Foreground="White"`, `FontSize="15"`, `FontWeight="Bold"`
  - **Subtitle**: `Foreground="#CBD5E1"`, `FontSize="11"`
  - **Right Panel Badge**: `#2C3E50`, `CornerRadius="4"`, text `PyMole <Panel>` (e.g., `PyMole Check Tools`, `PyMole MEP Tools`, `PyMole Manager`) in `#E0E0E0`
- **Primary Action Button**: `#0EA5E9` or `#0284C7` (Sky Blue), white `SemiBold` text
- **Secondary / Neutral Button**: `#FFFFFF` with `#CBD5E1` border or `#2C3E50` dark slate
- **Semantic Status Colors**:
  - Success: `#10B981` / `#16A34A` (bg `#ECFDF5`)
  - Warning: `#D97706` / `#F59E0B` (bg `#FFFBEB`)
  - Danger / Error: `#DC2626` / `#EF4444` (bg `#FEF2F2`)

## 2. Typography & Branding
- **Font Family**: `Segoe UI`
- **Window Title**: Prefix or tag with `PyMole` (never `P13`)
- **Author in `bundle.yaml`**: `OHM282` (with detailed `[TH]` and `[EN]` tooltips)
- **Ribbon Icons**: Minimalist Duotone (`96x96`), both `icon.png` (Light Theme) and `icon.dark.png` (Dark Theme).
