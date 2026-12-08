"""Timestamped, color-coded activity and post-offload script console log."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class LogPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        lbl = QLabel("ACTIVITY & POST-SCRIPT CONSOLE")
        lbl.setObjectName("SectionTitle")
        header.addWidget(lbl, 1)

        copy_btn = QPushButton("Copy Log")
        copy_btn.setFixedHeight(24)
        copy_btn.clicked.connect(self._copy_log)
        header.addWidget(copy_btn)

        clear_btn = QPushButton("Clear")
        clear_btn.setFixedHeight(24)
        clear_btn.clicked.connect(self._clear_log)
        header.addWidget(clear_btn)
        layout.addLayout(header)

        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setStyleSheet(
            "font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px; "
            "background-color: #080d16; border: 1px solid #1e293b; border-radius: 8px;"
        )
        layout.addWidget(self.text_edit, 1)

    def append_log(self, level: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        colors = {
            "info": "#cbd5e1",
            "success": "#4ade80",
            "warning": "#fbbf24",
            "error": "#f87171",
        }
        color = colors.get(level.lower(), "#cbd5e1")
        safe_msg = (
            message.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        html_line = (
            f"<span style='color:#64748b'>[{ts}]</span> "
            f"<span style='color:{color}'>{safe_msg}</span>"
        )
        self.text_edit.append(html_line)
        self.text_edit.moveCursor(QTextCursor.End)

    def _clear_log(self) -> None:
        self.text_edit.clear()

    def _copy_log(self) -> None:
        QApplication.clipboard().setText(self.text_edit.toPlainText())
