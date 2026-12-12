"""Cinema Amber DIT studio theme stylesheet, semantic palette, and alert sound helpers."""

from __future__ import annotations

import sys
import threading

UI_FONT_FAMILY = (
    '".AppleSystemUIFont", "Helvetica Neue", "Inter", sans-serif'
    if sys.platform == "darwin"
    else '"Segoe UI", "Inter", sans-serif'
)
MONO_FONT_FAMILY = (
    '"Menlo", "Monaco", monospace'
    if sys.platform == "darwin"
    else '"Consolas", "Cascadia Code", monospace'
)

THEME = {
    "bg": "#11110f",
    "surface": "#1a1916",
    "surface_alt": "#22201c",
    "input_bg": "#141310",
    "console_bg": "#0d0d0b",
    "border": "#2f2c26",
    "border_strong": "#454037",
    "text": "#ebe6dc",
    "text_bright": "#faf6ee",
    "text_secondary": "#d6cfc2",
    "muted": "#9a9284",
    "dim": "#6b6459",
    "accent": "#f59e0b",
    "accent_bright": "#fbbf24",
    "accent_dark": "#d97706",
    "accent_text": "#14120e",
    "accent_soft_bg": "#292111",
    "accent_soft_border": "#664d19",
    "verify": "#2dd4bf",
    "post_action": "#f4a261",
    "success": "#34d399",
    "warning": "#f59e0b",
    "error": "#f87171",
    "error_bg": "#3b1414",
    "error_border": "#991b1b",
    "error_text": "#fca5a5",
}

STUDIO_QSS = f"""
QMainWindow, QDialog, QMessageBox {{
    background-color: #11110f;
    color: #ebe6dc;
    font-family: {UI_FONT_FAMILY};
    font-size: 13px;
}}

QWidget {{
    color: #ebe6dc;
}}

QSplitter::handle {{
    background-color: #25221d;
}}

QSplitter::handle:hover {{
    background-color: #d97706;
}}

QFrame#TopBar {{
    background-color: #1a1916;
    border-bottom: 1px solid #2f2c26;
}}

QFrame#Card, QFrame#Panel {{
    background-color: #1a1916;
    border: 1px solid #2f2c26;
    border-radius: 10px;
}}

QFrame#JobCard {{
    background-color: #1a1916;
    border: 1px solid #3a352d;
    border-radius: 10px;
}}

QFrame#CrashBanner {{
    background-color: #292111;
    border: 1px solid #f59e0b;
    border-radius: 8px;
}}

QFrame#DropZone {{
    background-color: #1c1a16;
    border: 2px dashed #454037;
    border-radius: 12px;
}}

QFrame#DropZone[dragActive="true"] {{
    background-color: #292111;
    border: 2px dashed #fbbf24;
}}

QLabel#TitleLabel {{
    font-size: 18px;
    font-weight: 700;
    color: #faf6ee;
}}

QLabel#SectionTitle {{
    font-size: 12px;
    font-weight: 700;
    color: #9a9284;
    letter-spacing: 1px;
}}

QLabel#MutedLabel {{
    color: #9a9284;
    font-size: 12px;
}}

QLabel#CodeLabel {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 12px;
    color: #fbbf24;
}}

QPushButton {{
    background-color: #26241f;
    color: #f5f0e6;
    border: 1px solid #3e3a32;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: #322f28;
    border-color: #565045;
}}

QPushButton:pressed {{
    background-color: #1e1c18;
}}

QPushButton:disabled {{
    background-color: #191815;
    color: #5c564c;
    border-color: #292620;
}}

QPushButton#PrimaryBtn {{
    background-color: #f59e0b;
    border: 1px solid #fbbf24;
    color: #14120e;
    font-weight: 700;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: #fbbf24;
    border-color: #fcd34d;
}}

QPushButton#PrimaryBtn:pressed {{
    background-color: #d97706;
    border-color: #f59e0b;
}}

QPushButton#SuccessBtn {{
    background-color: #059669;
    border: 1px solid #10b981;
    color: #ffffff;
}}

QPushButton#SuccessBtn:hover {{
    background-color: #047857;
}}

QPushButton#WarningBtn {{
    background-color: #b45309;
    border: 1px solid #f59e0b;
    color: #faf6ee;
}}

QPushButton#WarningBtn:hover {{
    background-color: #92400e;
}}

QPushButton#DangerBtn {{
    background-color: #991b1b;
    border: 1px solid #dc2626;
    color: #faf6ee;
}}

QPushButton#DangerBtn:hover {{
    background-color: #7f1d1d;
}}

QPushButton#TokenChip {{
    background-color: #292111;
    border: 1px solid #664d19;
    color: #fbbf24;
    border-radius: 12px;
    padding: 3px 9px;
    font-size: 11px;
    font-family: {MONO_FONT_FAMILY};
}}

QPushButton#TokenChip:hover {{
    background-color: #382c15;
    border-color: #f59e0b;
}}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: #141310;
    color: #faf6ee;
    border: 1px solid #35312a;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #d97706;
    selection-color: #14120e;
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: #f59e0b;
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView {{
    background-color: #1a1916;
    color: #faf6ee;
    border: 1px solid #454037;
    selection-background-color: #d97706;
    selection-color: #14120e;
}}

QTabWidget::pane {{
    border: 1px solid #2f2c26;
    border-radius: 8px;
    background-color: #1a1916;
    top: -1px;
}}

QTabBar::tab {{
    background-color: #151411;
    color: #9a9284;
    border: 1px solid #2f2c26;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 3px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: #1a1916;
    color: #fbbf24;
    border-color: #454037;
}}

QTabBar::tab:hover:!selected {{
    color: #ebe6dc;
}}

QProgressBar {{
    background-color: #141310;
    border: 1px solid #2f2c26;
    border-radius: 5px;
    text-align: center;
    color: #faf6ee;
    font-size: 11px;
    font-weight: 600;
    min-height: 16px;
}}

QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #b45309, stop:1 #f59e0b);
    border-radius: 4px;
}}

QProgressBar[state="verifying"]::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0f766e, stop:1 #14b8a6);
}}

QProgressBar[state="completed"]::chunk {{
    background-color: #10b981;
}}

QProgressBar[state="failed"]::chunk {{
    background-color: #dc2626;
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: #11110f;
    width: 10px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical {{
    background: #3a352d;
    min-height: 24px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical:hover {{
    background: #564f43;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QTableWidget, QListWidget {{
    background-color: #141310;
    border: 1px solid #2f2c26;
    border-radius: 6px;
    gridline-color: #2f2c26;
}}

QListWidget::item:selected {{
    background-color: #292111;
    color: #fbbf24;
}}

QHeaderView::section {{
    background-color: #1a1916;
    color: #9a9284;
    border: none;
    border-bottom: 1px solid #2f2c26;
    padding: 6px 8px;
    font-weight: 600;
}}

QCheckBox, QRadioButton {{
    spacing: 8px;
}}

QGroupBox {{
    border: 1px solid #2f2c26;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
    color: #d6cfc2;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}}
"""


def play_alert_sound(kind: str = "success") -> None:
    """Play a subtle non-blocking system alert sound on Windows."""
    def _play():
        try:
            if sys.platform == "win32":
                import winsound
                if kind == "success":
                    winsound.Beep(880, 110)
                    winsound.Beep(1175, 160)
                elif kind == "error":
                    winsound.Beep(330, 180)
                    winsound.Beep(240, 260)
                else:
                    winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass

    threading.Thread(target=_play, daemon=True).start()
