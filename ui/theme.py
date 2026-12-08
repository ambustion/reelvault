"""Dark DIT / Cinema Studio theme stylesheet and alert sound helpers."""

from __future__ import annotations

import sys
import threading

STUDIO_QSS = """
QMainWindow, QDialog {
    background-color: #0b0f17;
    color: #e2e8f0;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #e2e8f0;
}

QFrame#TopBar {
    background-color: #111827;
    border-bottom: 1px solid #1e293b;
}

QFrame#Card, QFrame#Panel {
    background-color: #111827;
    border: 1px solid #1e293b;
    border-radius: 10px;
}

QFrame#JobCard {
    background-color: #111827;
    border: 1px solid #243249;
    border-radius: 10px;
}

QFrame#CrashBanner {
    background-color: #2c1d07;
    border: 1px solid #f59e0b;
    border-radius: 8px;
}

QFrame#DropZone {
    background-color: #0e1624;
    border: 2px dashed #334155;
    border-radius: 12px;
}

QFrame#DropZone[dragActive="true"] {
    background-color: #0d2238;
    border: 2px dashed #38bdf8;
}

QLabel#TitleLabel {
    font-size: 18px;
    font-weight: 700;
    color: #f8fafc;
}

QLabel#SectionTitle {
    font-size: 12px;
    font-weight: 700;
    color: #94a3b8;
    letter-spacing: 1px;
}

QLabel#MutedLabel {
    color: #94a3b8;
    font-size: 12px;
}

QLabel#CodeLabel {
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 12px;
    color: #7dd3fc;
}

QPushButton {
    background-color: #1e293b;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #273449;
    border-color: #475569;
}

QPushButton:pressed {
    background-color: #172030;
}

QPushButton:disabled {
    background-color: #141b29;
    color: #475569;
    border-color: #1e293b;
}

QPushButton#PrimaryBtn {
    background-color: #0284c7;
    border: 1px solid #0ea5e9;
    color: #ffffff;
}

QPushButton#PrimaryBtn:hover {
    background-color: #0369a1;
}

QPushButton#SuccessBtn {
    background-color: #15803d;
    border: 1px solid #22c55e;
    color: #ffffff;
}

QPushButton#SuccessBtn:hover {
    background-color: #166534;
}

QPushButton#WarningBtn {
    background-color: #b45309;
    border: 1px solid #f59e0b;
    color: #ffffff;
}

QPushButton#WarningBtn:hover {
    background-color: #92400e;
}

QPushButton#DangerBtn {
    background-color: #991b1b;
    border: 1px solid #ef4444;
    color: #ffffff;
}

QPushButton#DangerBtn:hover {
    background-color: #7f1d1d;
}

QPushButton#TokenChip {
    background-color: #172338;
    border: 1px solid #263b5e;
    color: #7dd3fc;
    border-radius: 12px;
    padding: 3px 9px;
    font-size: 11px;
    font-family: "Cascadia Code", "Consolas", monospace;
}

QPushButton#TokenChip:hover {
    background-color: #1e3252;
    border-color: #38bdf8;
}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #0b1220;
    color: #f1f5f9;
    border: 1px solid #28354b;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #0284c7;
}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #38bdf8;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    selection-background-color: #0284c7;
}

QTabWidget::pane {
    border: 1px solid #1e293b;
    border-radius: 8px;
    background-color: #111827;
    top: -1px;
}

QTabBar::tab {
    background-color: #0f172a;
    color: #94a3b8;
    border: 1px solid #1e293b;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 3px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #111827;
    color: #38bdf8;
    border-color: #243249;
}

QTabBar::tab:hover:!selected {
    color: #e2e8f0;
}

QProgressBar {
    background-color: #0b1220;
    border: 1px solid #1e293b;
    border-radius: 5px;
    text-align: center;
    color: #f8fafc;
    font-size: 11px;
    font-weight: 600;
    min-height: 16px;
}

QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #38bdf8);
    border-radius: 4px;
}

QProgressBar[state="verifying"]::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c3aed, stop:1 #a78bfa);
}

QProgressBar[state="completed"]::chunk {
    background-color: #22c55e;
}

QProgressBar[state="failed"]::chunk {
    background-color: #ef4444;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: #0b0f17;
    width: 10px;
    border-radius: 5px;
}

QScrollBar::handle:vertical {
    background: #28354b;
    min-height: 24px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #3d4f6e;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QTableWidget, QListWidget {
    background-color: #0b1220;
    border: 1px solid #1e293b;
    border-radius: 6px;
    gridline-color: #1e293b;
}

QHeaderView::section {
    background-color: #0f172a;
    color: #94a3b8;
    border: none;
    border-bottom: 1px solid #1e293b;
    padding: 6px 8px;
    font-weight: 600;
}

QCheckBox, QRadioButton {
    spacing: 8px;
}

QGroupBox {
    border: 1px solid #1e293b;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
    color: #cbd5e1;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}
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
