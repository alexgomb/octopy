"""Light and Dark clinical-scientific themes for PySide6 and PyQtGraph."""

from __future__ import annotations

from dataclasses import dataclass

SUPPORTED_THEMES = ("light", "dark")


@dataclass(frozen=True)
class ThemePalette:
    """Color tokens shared across PyQtGraph plots, overlays, and status badges."""

    plot_bg: str
    bscan_bg: str
    axis: str
    grid: str
    ilm_color: str
    bm_color: str
    profile_line: str
    mean_line: str
    window_fill: tuple[int, int, int, int]
    window_border: str
    roi_border: str
    roi_fill: tuple[int, int, int, int]
    sector_fills: tuple[tuple[int, int, int, int], ...]
    sector_text: str
    sector_label_bg: tuple[int, int, int, int]
    ok_bg: str
    ok_fg: str
    warn_bg: str
    warn_fg: str
    muted_bg: str
    muted_fg: str
    text_primary: str
    text_muted: str
    accent: str
    selected_border: str
    selected_fill: tuple[int, int, int, int]
    selected_bg: str
    selected_fg: str


LIGHT_PALETTE = ThemePalette(
    plot_bg="#FFFFFF",
    bscan_bg="#0B1120",
    axis="#1E293B",
    grid="#CBD5E1",
    ilm_color="#10B981",  # Emerald
    bm_color="#EF4444",  # Coral-Red
    profile_line="#1D4ED8",
    mean_line="#0F766E",
    window_fill=(56, 189, 248, 52),
    window_border="#0284C7",
    roi_border="#D97706",
    roi_fill=(245, 158, 11, 42),
    sector_fills=(
        (59, 130, 246, 26),
        (16, 185, 129, 26),
        (168, 85, 247, 26),
        (245, 158, 11, 26),
        (20, 184, 166, 26),
    ),
    sector_text="#F8FAFC",
    sector_label_bg=(15, 23, 42, 185),
    ok_bg="#DCFCE7",
    ok_fg="#166534",
    warn_bg="#FEF3C7",
    warn_fg="#92400E",
    muted_bg="#E2E8F0",
    muted_fg="#475569",
    text_primary="#0F172A",
    text_muted="#475569",
    accent="#1D4ED8",
    selected_border="#D97706",
    selected_fill=(245, 158, 11, 68),
    selected_bg="#FFFBEB",
    selected_fg="#92400E",
)

DARK_PALETTE = ThemePalette(
    plot_bg="#0F172A",
    bscan_bg="#020617",
    axis="#CBD5E1",
    grid="#334155",
    ilm_color="#34D399",  # Luminous Emerald
    bm_color="#F87171",  # Luminous Coral
    profile_line="#38BDF8",
    mean_line="#2DD4BF",
    window_fill=(56, 189, 248, 62),
    window_border="#38BDF8",
    roi_border="#FBBF24",
    roi_fill=(251, 191, 36, 46),
    sector_fills=(
        (56, 189, 248, 30),
        (52, 211, 153, 30),
        (192, 132, 252, 30),
        (251, 191, 36, 30),
        (45, 212, 191, 30),
    ),
    sector_text="#F8FAFC",
    sector_label_bg=(15, 23, 42, 200),
    ok_bg="#14532D",
    ok_fg="#BBF7D0",
    warn_bg="#78350F",
    warn_fg="#FEF3C7",
    muted_bg="#1E293B",
    muted_fg="#94A3B8",
    text_primary="#F1F5F9",
    text_muted="#94A3B8",
    accent="#38BDF8",
    selected_border="#FBBF24",
    selected_fill=(251, 191, 36, 72),
    selected_bg="#2A1F0A",
    selected_fg="#FDE68A",
)


def get_palette(theme: str) -> ThemePalette:
    return DARK_PALETTE if theme == "dark" else LIGHT_PALETTE


def get_stylesheet(theme: str) -> str:
    """Return complete cross-platform QSS stylesheet for 'light' or 'dark' mode."""
    return _DARK_QSS if theme == "dark" else _LIGHT_QSS


_FONT_STACK = '"Segoe UI", "-apple-system", "SF Pro Text", "Inter", "DejaVu Sans", sans-serif'

_LIGHT_QSS = f"""
QMainWindow, QDialog {{
    background-color: #EFF3F8;
    color: #0F172A;
    font-family: {_FONT_STACK};
    font-size: 12px;
}}

QWidget {{
    color: #0F172A;
    font-family: {_FONT_STACK};
}}

QMenuBar {{
    background-color: #FFFFFF;
    color: #0F172A;
    border-bottom: 1px solid #CBD5E1;
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 5px 10px;
    border-radius: 4px;
}}
QMenuBar::item:selected {{
    background-color: #E2E8F0;
}}
QMenu {{
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: #EFF6FF;
    color: #1D4ED8;
}}

QToolBar {{
    background-color: #FFFFFF;
    border-bottom: 1px solid #CBD5E1;
    spacing: 6px;
    padding: 5px 10px;
}}

QTabWidget::pane {{
    border: 1px solid #CBD5E1;
    background-color: #F8FAFC;
    border-radius: 6px;
}}
QTabBar::tab {{
    background-color: #E2E8F0;
    color: #334155;
    padding: 7px 16px;
    margin-right: 3px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    background-color: #FFFFFF;
    color: #1D4ED8;
    border: 1px solid #CBD5E1;
    border-bottom-color: #FFFFFF;
}}

QFrame#CardFrame, QGroupBox {{
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
}}
QFrame#CardFrame[selected="true"] {{
    background-color: #FFFBEB;
    border: 2px solid #D97706;
    border-radius: 8px;
}}
QFrame#SelectedMeasurementBar {{
    background-color: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
}}
QFrame#SelectedMeasurementBar[active="true"] {{
    background-color: #FFFBEB;
    border: 1.5px solid #D97706;
    border-radius: 8px;
}}
QGroupBox {{
    margin-top: 10px;
    padding-top: 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
    color: #1E3A5F;
}}

QLabel#AppBrandTitle {{
    font-size: 18px;
    font-weight: 800;
    color: #1E3A5F;
}}
QLabel#SectionHeading {{
    font-size: 12px;
    font-weight: 700;
    color: #1E3A5F;
}}
QLabel#MutedLabel {{
    color: #475569;
    font-size: 11px;
}}
QLabel#KpiTitle {{
    color: #475569;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#KpiValue {{
    color: #0F172A;
    font-size: 15px;
    font-weight: 800;
}}
QLabel#SelectedValueLabel {{
    color: #92400E;
    font-size: 14px;
    font-weight: 800;
}}
QLabel#ReadOnlyBadge {{
    background-color: #DCFCE7;
    color: #166534;
    border: 1px solid #86EFAC;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}}

QPushButton {{
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #F1F5F9;
    border-color: #94A3B8;
}}
QPushButton:pressed {{
    background-color: #E2E8F0;
}}
QPushButton:disabled {{
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}}
QPushButton#PrimaryButton {{
    background-color: #1D4ED8;
    color: #FFFFFF;
    border: 1px solid #1E40AF;
}}
QPushButton#PrimaryButton:hover {{
    background-color: #2563EB;
}}
QPushButton#AccentButton {{
    background-color: #0F766E;
    color: #FFFFFF;
    border: 1px solid #115E59;
}}
QPushButton#AccentButton:hover {{
    background-color: #0D9488;
}}
QPushButton#SelectFinalButton {{
    background-color: #F8FAFC;
    color: #334155;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 700;
}}
QPushButton#SelectFinalButton:hover {{
    background-color: #FEF3C7;
    color: #92400E;
    border-color: #F59E0B;
}}
QPushButton#SelectFinalButton[selected="true"] {{
    background-color: #D97706;
    color: #FFFFFF;
    border: 1px solid #B45309;
}}
QPushButton#SourceChipButton {{
    background-color: #FEF3C7;
    color: #92400E;
    border: 1px solid #F59E0B;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#SourceChipButton:hover {{
    background-color: #FDE68A;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 4px 8px;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: #1D4ED8;
}}

QTableView, QTableWidget, QTreeWidget, QListWidget, QPlainTextEdit {{
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    gridline-color: #E2E8F0;
    selection-background-color: #DBEAFE;
    selection-color: #1E3A8A;
}}
QHeaderView::section {{
    background-color: #F1F5F9;
    color: #334155;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #CBD5E1;
    font-weight: 700;
    font-size: 11px;
}}

QSlider::groove:horizontal {{
    height: 6px;
    background: #CBD5E1;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: #1D4ED8;
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: #1D4ED8;
    border: 2px solid #FFFFFF;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

QProgressBar {{
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    background-color: #E2E8F0;
    text-align: center;
    height: 16px;
    font-weight: 600;
}}
QProgressBar::chunk {{
    background-color: #1D4ED8;
    border-radius: 4px;
}}

QStatusBar {{
    background-color: #FFFFFF;
    color: #475569;
    border-top: 1px solid #CBD5E1;
}}

QSplitter::handle {{
    background-color: #CBD5E1;
}}
"""

_DARK_QSS = f"""
QMainWindow, QDialog {{
    background-color: #0B1120;
    color: #F1F5F9;
    font-family: {_FONT_STACK};
    font-size: 12px;
}}

QWidget {{
    color: #F1F5F9;
    font-family: {_FONT_STACK};
}}

QMenuBar {{
    background-color: #0F172A;
    color: #F1F5F9;
    border-bottom: 1px solid #1E293B;
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 5px 10px;
    border-radius: 4px;
}}
QMenuBar::item:selected {{
    background-color: #1E293B;
}}
QMenu {{
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: #0C4A6E;
    color: #38BDF8;
}}

QToolBar {{
    background-color: #0F172A;
    border-bottom: 1px solid #1E293B;
    spacing: 6px;
    padding: 5px 10px;
}}

QTabWidget::pane {{
    border: 1px solid #1E293B;
    background-color: #0F172A;
    border-radius: 6px;
}}
QTabBar::tab {{
    background-color: #1E293B;
    color: #94A3B8;
    padding: 7px 16px;
    margin-right: 3px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    background-color: #0F172A;
    color: #38BDF8;
    border: 1px solid #334155;
    border-bottom-color: #0F172A;
}}

QFrame#CardFrame, QGroupBox {{
    background-color: #111C33;
    border: 1px solid #1E293B;
    border-radius: 8px;
}}
QFrame#CardFrame[selected="true"] {{
    background-color: #2A1F0A;
    border: 2px solid #FBBF24;
    border-radius: 8px;
}}
QFrame#SelectedMeasurementBar {{
    background-color: #111C33;
    border: 1px solid #1E293B;
    border-radius: 8px;
}}
QFrame#SelectedMeasurementBar[active="true"] {{
    background-color: #2A1F0A;
    border: 1.5px solid #FBBF24;
    border-radius: 8px;
}}
QGroupBox {{
    margin-top: 10px;
    padding-top: 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
    color: #93C5FD;
}}

QLabel#AppBrandTitle {{
    font-size: 18px;
    font-weight: 800;
    color: #F8FAFC;
}}
QLabel#SectionHeading {{
    font-size: 12px;
    font-weight: 700;
    color: #93C5FD;
}}
QLabel#MutedLabel {{
    color: #94A3B8;
    font-size: 11px;
}}
QLabel#KpiTitle {{
    color: #94A3B8;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#KpiValue {{
    color: #F8FAFC;
    font-size: 15px;
    font-weight: 800;
}}
QLabel#SelectedValueLabel {{
    color: #FDE68A;
    font-size: 14px;
    font-weight: 800;
}}
QLabel#ReadOnlyBadge {{
    background-color: #14532D;
    color: #BBF7D0;
    border: 1px solid #15803D;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}}

QPushButton {{
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #334155;
    border-color: #475569;
}}
QPushButton:pressed {{
    background-color: #0F172A;
}}
QPushButton:disabled {{
    background-color: #0F172A;
    color: #475569;
    border-color: #1E293B;
}}
QPushButton#PrimaryButton {{
    background-color: #0284C7;
    color: #FFFFFF;
    border: 1px solid #0369A1;
}}
QPushButton#PrimaryButton:hover {{
    background-color: #0EA5E9;
}}
QPushButton#AccentButton {{
    background-color: #0D9488;
    color: #FFFFFF;
    border: 1px solid #0F766E;
}}
QPushButton#AccentButton:hover {{
    background-color: #14B8A6;
}}
QPushButton#SelectFinalButton {{
    background-color: #1E293B;
    color: #CBD5E1;
    border: 1px solid #334155;
    border-radius: 4px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 700;
}}
QPushButton#SelectFinalButton:hover {{
    background-color: #451A03;
    color: #FDE68A;
    border-color: #FBBF24;
}}
QPushButton#SelectFinalButton[selected="true"] {{
    background-color: #D97706;
    color: #FFFFFF;
    border: 1px solid #FBBF24;
}}
QPushButton#SourceChipButton {{
    background-color: #451A03;
    color: #FDE68A;
    border: 1px solid #F59E0B;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#SourceChipButton:hover {{
    background-color: #78350F;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: #0F172A;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 4px 8px;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: #38BDF8;
}}
QComboBox QAbstractItemView {{
    background-color: #1E293B;
    color: #F1F5F9;
    selection-background-color: #0C4A6E;
}}

QTableView, QTableWidget, QTreeWidget, QListWidget, QPlainTextEdit {{
    background-color: #0F172A;
    alternate-background-color: #111C33;
    color: #F1F5F9;
    border: 1px solid #1E293B;
    border-radius: 6px;
    gridline-color: #1E293B;
    selection-background-color: #0C4A6E;
    selection-color: #F8FAFC;
}}
QHeaderView::section {{
    background-color: #1E293B;
    color: #CBD5E1;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid #334155;
    border-bottom: 1px solid #334155;
    font-weight: 700;
    font-size: 11px;
}}

QSlider::groove:horizontal {{
    height: 6px;
    background: #334155;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: #38BDF8;
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: #38BDF8;
    border: 2px solid #0F172A;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

QProgressBar {{
    border: 1px solid #334155;
    border-radius: 5px;
    background-color: #1E293B;
    text-align: center;
    height: 16px;
    font-weight: 600;
}}
QProgressBar::chunk {{
    background-color: #38BDF8;
    border-radius: 4px;
}}

QStatusBar {{
    background-color: #0F172A;
    color: #94A3B8;
    border-top: 1px solid #1E293B;
}}

QSplitter::handle {{
    background-color: #1E293B;
}}

QScrollBar:vertical {{
    background: #0F172A;
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: #334155;
    border-radius: 5px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #475569;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: #0F172A;
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: #334155;
    border-radius: 5px;
    min-width: 24px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
"""
