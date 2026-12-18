"""Sidebar panel showing live Attached Drives and Recent Drives/Transfers."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.drives import DriveInfo, format_bytes, list_attached_drives
from core.models import RecentSourceEntry


class DriveRowWidget(QFrame):
    offload_clicked = Signal(str)

    def __init__(self, drive: DriveInfo, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.drive = drive
        self.setObjectName("Card")
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(5)

        top = QHBoxLayout()
        name_lbl = QLabel(drive.display_name)
        name_lbl.setStyleSheet("font-weight: 700; font-size: 13px; color: #faf6ee;")
        top.addWidget(name_lbl, 1)

        badge_text = "CARD / REM" if drive.is_removable else drive.drive_type.upper()
        badge_color = "#f59e0b" if drive.is_removable else "#9a9284"
        badge = QLabel(badge_text)
        badge.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {badge_color}; "
            f"background-color: {badge_color}22; border: 1px solid {badge_color}55; "
            f"border-radius: 4px; padding: 1px 6px;"
        )
        top.addWidget(badge)
        layout.addLayout(top)

        meta = QLabel(
            f"{drive.filesystem or 'RAW'} • Used {format_bytes(drive.used_bytes)} / "
            f"{format_bytes(drive.total_bytes)} ({format_bytes(drive.free_bytes)} free)"
        )
        meta.setObjectName("MutedLabel")
        layout.addWidget(meta)

        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(int(round(drive.used_percent)))
        bar.setMaximumHeight(10)
        bar.setTextVisible(False)
        layout.addWidget(bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addStretch(1)

        self.browse_btn = QPushButton("Browse Folder...")
        self.browse_btn.setFixedHeight(26)
        self.browse_btn.setToolTip(f"Select a folder starting at {drive.mountpoint} to offload")
        self.browse_btn.clicked.connect(self._browse_folder)
        btn_row.addWidget(self.browse_btn)

        self.offload_btn = QPushButton("Offload Drive")
        self.offload_btn.setObjectName("PrimaryBtn" if drive.is_removable else "")
        self.offload_btn.setFixedHeight(26)
        self.offload_btn.clicked.connect(lambda: self.offload_clicked.emit(drive.mountpoint))
        btn_row.addWidget(self.offload_btn)
        layout.addLayout(btn_row)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            f"Select Folder to Offload — {self.drive.display_name}",
            self.drive.mountpoint,
        )
        if folder:
            self.offload_clicked.emit(folder)

    def mouseDoubleClickEvent(self, event):
        self.offload_clicked.emit(self.drive.mountpoint)
        super().mouseDoubleClickEvent(event)


class RecentRowWidget(QFrame):
    offload_clicked = Signal(str)

    def __init__(self, entry: RecentSourceEntry, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("Card")
        exists = Path(entry.path).exists()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(4)

        top = QHBoxLayout()
        title = QLabel(entry.label or Path(entry.path).name or entry.path)
        title.setStyleSheet("font-weight: 700; font-size: 13px; color: #faf6ee;")
        top.addWidget(title, 1)

        status_text = (entry.last_status or ("ONLINE" if exists else "OFFLINE")).upper()
        status_color = "#34d399" if status_text == "COMPLETED" else (
            "#f59e0b" if exists else "#6b6459"
        )
        pill = QLabel(status_text)
        pill.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {status_color}; "
            f"background-color: {status_color}22; border: 1px solid {status_color}55; "
            f"border-radius: 4px; padding: 1px 6px;"
        )
        top.addWidget(pill)
        layout.addLayout(top)

        path_lbl = QLabel(entry.path)
        path_lbl.setObjectName("CodeLabel")
        path_lbl.setWordWrap(True)
        layout.addWidget(path_lbl)

        sub_parts = []
        if entry.last_project_name:
            sub_parts.append(entry.last_project_name)
        if entry.total_bytes > 0:
            sub_parts.append(f"{format_bytes(entry.total_bytes)} ({entry.total_files} files)")
        if entry.last_transferred:
            sub_parts.append(entry.last_transferred[:19].replace("T", " "))
        sub = QLabel(" • ".join(sub_parts) if sub_parts else "Previously detected")
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        requeue_btn = QPushButton("Offload / Resume" if exists else "Offline")
        requeue_btn.setEnabled(exists)
        requeue_btn.setFixedHeight(26)
        requeue_btn.clicked.connect(lambda: self.offload_clicked.emit(entry.path))
        btn_row.addWidget(requeue_btn)
        layout.addLayout(btn_row)


class DrivesPanel(QWidget):
    """Left sidebar with Attached Drives (auto-polling) and Recent Transfers/Drives."""

    source_selected = Signal(str)
    removable_drives_seen = Signal(list)  # Emits newly seen DriveInfo objects

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._last_drive_signature = ""
        self._known_removable_mounts: set[str] = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header = QHBoxLayout()
        lbl = QLabel("SOURCES & DRIVES")
        lbl.setObjectName("SectionTitle")
        header.addWidget(lbl, 1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setFixedHeight(26)
        refresh_btn.clicked.connect(lambda: self.refresh_drives(force=True))
        header.addWidget(refresh_btn)
        layout.addLayout(header)

        self.tabs = QTabWidget()

        # Tab 1: Attached Drives
        self._attached_container = QWidget()
        self._attached_layout = QVBoxLayout(self._attached_container)
        self._attached_layout.setContentsMargins(6, 6, 6, 6)
        self._attached_layout.setSpacing(8)
        self._attached_layout.addStretch(1)

        attached_scroll = QScrollArea()
        attached_scroll.setWidgetResizable(True)
        attached_scroll.setWidget(self._attached_container)
        self.tabs.addTab(attached_scroll, "Attached Drives")

        # Tab 2: Recent Drives & Transfers
        self._recent_container = QWidget()
        self._recent_layout = QVBoxLayout(self._recent_container)
        self._recent_layout.setContentsMargins(6, 6, 6, 6)
        self._recent_layout.setSpacing(8)
        self._recent_layout.addStretch(1)

        recent_scroll = QScrollArea()
        recent_scroll.setWidgetResizable(True)
        recent_scroll.setWidget(self._recent_container)
        self.tabs.addTab(recent_scroll, "Recent")

        layout.addWidget(self.tabs, 1)

        # Auto-poll attached drives every 3 seconds
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self.refresh_drives)
        self._timer.start()

        self.refresh_drives(force=True)

    @staticmethod
    def _clear_layout(layout: QVBoxLayout) -> None:
        while layout.count() > 1:
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def refresh_drives(self, force: bool = False) -> None:
        drives = list_attached_drives(include_system_drive=True)
        sig = "|".join(f"{d.mountpoint}:{d.volume_label}:{d.used_bytes}:{d.free_bytes}" for d in drives)

        # Notify newly inserted removable drives so app can log & record in Recent
        newly_attached: List[DriveInfo] = []
        current_rem = set()
        for d in drives:
            if d.is_removable:
                current_rem.add(d.mountpoint)
                if d.mountpoint not in self._known_removable_mounts:
                    newly_attached.append(d)
        self._known_removable_mounts = current_rem
        if newly_attached:
            self.removable_drives_seen.emit(newly_attached)

        if not force and sig == self._last_drive_signature:
            return
        self._last_drive_signature = sig

        self._clear_layout(self._attached_layout)
        if not drives:
            empty = QLabel("No mounted drives detected.")
            empty.setObjectName("MutedLabel")
            self._attached_layout.insertWidget(0, empty)
            return

        for idx, d in enumerate(drives):
            row = DriveRowWidget(d)
            row.offload_clicked.connect(self.source_selected.emit)
            self._attached_layout.insertWidget(idx, row)

    def set_recent_entries(self, entries: List[RecentSourceEntry]) -> None:
        self._clear_layout(self._recent_layout)
        if not entries:
            empty = QLabel("No recent transfers or drives yet.")
            empty.setObjectName("MutedLabel")
            self._recent_layout.insertWidget(0, empty)
            return

        for idx, entry in enumerate(entries):
            row = RecentRowWidget(entry)
            row.offload_clicked.connect(self.source_selected.emit)
            self._recent_layout.insertWidget(idx, row)
