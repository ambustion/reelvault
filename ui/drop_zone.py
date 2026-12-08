"""Drag-and-drop card/folder staging widget with live destination folder preview."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import ProjectConfig
from core.templates import build_source_metadata, resolve_destination_folder


class DropZoneWidget(QFrame):
    """Tactile drop zone accepting camera cards, drives, and folders."""

    sources_submitted = Signal(list, dict)  # (paths: List[str], metadata_overrides: Dict[str, str])

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)

        self._project: Optional[ProjectConfig] = None
        self._sample_source: str = "A001R2EC"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        # Header row
        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        self.headline = QLabel("Drop Camera Cards, Drives, or Folders Here")
        self.headline.setStyleSheet("font-size: 16px; font-weight: 700; color: #f8fafc;")
        self.subhead = QLabel(
            "Drag any card or folder from Explorer — or select from Attached/Recent Drives on the left. "
            "Original camera filenames are always preserved."
        )
        self.subhead.setObjectName("MutedLabel")
        self.subhead.setWordWrap(True)
        title_col.addWidget(self.headline)
        title_col.addWidget(self.subhead)
        top_row.addLayout(title_col, 1)

        btn_col = QHBoxLayout()
        btn_col.setSpacing(8)
        self.browse_folder_btn = QPushButton("Select Folder / Card...")
        self.browse_folder_btn.setObjectName("PrimaryBtn")
        self.browse_folder_btn.clicked.connect(self._browse_folder)
        btn_col.addWidget(self.browse_folder_btn)
        top_row.addLayout(btn_col)
        layout.addLayout(top_row)

        # Quick per-card metadata overrides bar (Day / Camera / Roll / Custom Tag)
        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)

        self.day_edit = QLineEdit()
        self.day_edit.setPlaceholderText("Shoot Day (e.g. Day01)")
        self.day_edit.setMaximumWidth(130)

        self.cam_edit = QLineEdit()
        self.cam_edit.setPlaceholderText("Camera (auto / A)")
        self.cam_edit.setMaximumWidth(120)

        self.roll_edit = QLineEdit()
        self.roll_edit.setPlaceholderText("Roll / Card (auto from folder)")
        self.roll_edit.setMaximumWidth(190)

        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText("Custom tag (optional)")

        for lbl_text, widget in [
            ("Day:", self.day_edit),
            ("Cam:", self.cam_edit),
            ("Roll:", self.roll_edit),
            ("Tag:", self.custom_edit),
        ]:
            lbl = QLabel(lbl_text)
            lbl.setObjectName("MutedLabel")
            meta_row.addWidget(lbl)
            meta_row.addWidget(widget)
            widget.textChanged.connect(self.refresh_preview)

        layout.addLayout(meta_row)

        # Live destination path preview
        self.preview_label = QLabel("")
        self.preview_label.setObjectName("CodeLabel")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

    def set_project(self, project: ProjectConfig) -> None:
        self._project = project
        if not self.day_edit.text().strip():
            self.day_edit.setPlaceholderText(f"Day ({project.default_day or 'Day01'})")
        if not self.cam_edit.text().strip():
            self.cam_edit.setPlaceholderText(f"Cam (auto / {project.default_camera or 'A'})")
        self.refresh_preview()

    def current_overrides(self) -> Dict[str, str]:
        return {
            "day": self.day_edit.text().strip(),
            "camera": self.cam_edit.text().strip(),
            "roll": self.roll_edit.text().strip(),
            "custom": self.custom_edit.text().strip(),
        }

    def refresh_preview(self) -> None:
        if not self._project:
            self.preview_label.setText("")
            return
        enabled_dests = [d for d in self._project.destinations if d.enabled and d.path.strip()]
        if not enabled_dests:
            self.preview_label.setStyleSheet("color: #f59e0b; font-size: 12px;")
            self.preview_label.setText(
                "No enabled destinations configured for this project yet — click 'Project Settings' to add backup drives."
            )
            return

        self.preview_label.setStyleSheet(
            "font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px; color: #7dd3fc;"
        )
        meta = build_source_metadata(
            Path(self._sample_source),
            self._project,
            overrides=self.current_overrides(),
        )
        lines = []
        for d in enabled_dests[:3]:
            tpl = d.folder_template_override.strip() or self._project.folder_template
            resolved = resolve_destination_folder(d.path, tpl, meta)
            lines.append(f"→ [{d.label}] {resolved}")
        if len(enabled_dests) > 3:
            lines.append(f"   ... and {len(enabled_dests) - 3} more destination(s)")
        self.preview_label.setText("Preview Folder Path:\n" + "\n".join(lines))

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Camera Card, Drive, or Source Folder")
        if folder:
            self.sources_submitted.emit([folder], self.current_overrides())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if urls:
                self.setProperty("dragActive", True)
                self.style().unpolish(self)
                self.style().polish(self)
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.setProperty("dragActive", False)
        self.style().unpolish(self)
        self.style().polish(self)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.setProperty("dragActive", False)
        self.style().unpolish(self)
        self.style().polish(self)
        paths: List[str] = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if Path(local).exists():
                    paths.append(local)
        if paths:
            self.sources_submitted.emit(paths, self.current_overrides())
            event.acceptProposedAction()
        else:
            event.ignore()
