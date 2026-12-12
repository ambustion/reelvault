"""Drag-and-drop card/folder staging widget with live destination folder preview."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from core.models import DEFAULT_CUSTOM_TEMPLATE, EXACT_SOURCE_TEMPLATE, ProjectConfig
from core.templates import build_source_metadata, resolve_destination_folder
from ui.theme import MONO_FONT_FAMILY


class DropZoneWidget(QFrame):
    """Tactile drop zone accepting folders, drives, and camera cards."""

    sources_submitted = Signal(list, dict)  # (paths: List[str], metadata_overrides: Dict[str, str])
    folder_template_changed = Signal(str)   # Emitted when user toggles exact name vs custom template

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)

        self._project: Optional[ProjectConfig] = None
        self._last_custom_templates: Dict[str, str] = {}
        self._sample_exact_source: str = "My_Organized_Folder"
        self._sample_card_source: str = "A001R2EC"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        # Header row
        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        file_mgr = "Finder" if sys.platform == "darwin" else "Explorer"
        self.headline = QLabel("Drop Folders, Drives, or Camera Cards Here")
        self.headline.setStyleSheet("font-size: 16px; font-weight: 700; color: #faf6ee;")
        self.subhead = QLabel(
            f"Drag any folder, drive, or card from {file_mgr} — or select from Attached/Recent Drives on the left. "
            "Original folder structure and filenames are always preserved."
        )
        self.subhead.setObjectName("MutedLabel")
        self.subhead.setWordWrap(True)
        title_col.addWidget(self.headline)
        title_col.addWidget(self.subhead)
        top_row.addLayout(title_col, 1)

        btn_col = QHBoxLayout()
        btn_col.setSpacing(8)
        self.browse_folder_btn = QPushButton("Select Folder / Drive...")
        self.browse_folder_btn.setObjectName("PrimaryBtn")
        self.browse_folder_btn.clicked.connect(self._browse_folder)
        btn_col.addWidget(self.browse_folder_btn)
        top_row.addLayout(btn_col)
        layout.addLayout(top_row)

        # Prominent folder naming mode selector (default: keep exact folder name)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(14)

        mode_lbl = QLabel("Destination Folder:")
        mode_lbl.setStyleSheet("font-weight: 700; font-size: 12px; color: #d6cfc2;")
        mode_row.addWidget(mode_lbl)

        self.mode_group = QButtonGroup(self)
        self.rb_exact_name = QRadioButton("Keep exact folder name (Default)")
        self.rb_exact_name.setStyleSheet("font-weight: 700; color: #faf6ee;")
        self.rb_custom_tpl = QRadioButton("Use custom folder template")
        self.rb_custom_tpl.setStyleSheet("color: #9a9284;")
        self.mode_group.addButton(self.rb_exact_name)
        self.mode_group.addButton(self.rb_custom_tpl)
        self.rb_exact_name.setChecked(True)

        self.rb_exact_name.toggled.connect(self._on_mode_toggled)
        mode_row.addWidget(self.rb_exact_name)
        mode_row.addWidget(self.rb_custom_tpl)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        # Quick per-card metadata overrides bar (shown only when using custom folder template)
        self.meta_row_widget = QWidget()
        meta_row = QHBoxLayout(self.meta_row_widget)
        meta_row.setContentsMargins(0, 0, 0, 0)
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

        self.meta_row_widget.setVisible(False)
        layout.addWidget(self.meta_row_widget)

        # Live destination path preview
        self.preview_label = QLabel("")
        self.preview_label.setObjectName("CodeLabel")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

    @staticmethod
    def _is_exact_template(template: str) -> bool:
        return (template or "").strip() in ("", EXACT_SOURCE_TEMPLATE)

    def _on_mode_toggled(self, exact_checked: bool) -> None:
        self.meta_row_widget.setVisible(not exact_checked)
        self.rb_exact_name.setStyleSheet(
            "font-weight: 700; color: #faf6ee;" if exact_checked else "color: #9a9284;"
        )
        self.rb_custom_tpl.setStyleSheet(
            "font-weight: 700; color: #faf6ee;" if not exact_checked else "color: #9a9284;"
        )
        if not self._project:
            return

        if exact_checked:
            if not self._is_exact_template(self._project.folder_template):
                self._last_custom_templates[self._project.id] = self._project.folder_template
            new_tpl = EXACT_SOURCE_TEMPLATE
        else:
            new_tpl = self._last_custom_templates.get(self._project.id, DEFAULT_CUSTOM_TEMPLATE)

        if self._project.folder_template != new_tpl:
            self._project.folder_template = new_tpl
            self.folder_template_changed.emit(new_tpl)
        self.refresh_preview()

    def set_project(self, project: ProjectConfig) -> None:
        self._project = project
        if not self._is_exact_template(project.folder_template):
            self._last_custom_templates[project.id] = project.folder_template

        is_exact = self._is_exact_template(project.folder_template)
        self.rb_exact_name.blockSignals(True)
        self.rb_custom_tpl.blockSignals(True)
        self.rb_exact_name.setChecked(is_exact)
        self.rb_custom_tpl.setChecked(not is_exact)
        self.rb_exact_name.blockSignals(False)
        self.rb_custom_tpl.blockSignals(False)

        self.meta_row_widget.setVisible(not is_exact)
        self.rb_exact_name.setStyleSheet(
            "font-weight: 700; color: #faf6ee;" if is_exact else "color: #9a9284;"
        )
        self.rb_custom_tpl.setStyleSheet(
            "font-weight: 700; color: #faf6ee;" if not is_exact else "color: #9a9284;"
        )

        if not self.day_edit.text().strip():
            self.day_edit.setPlaceholderText(f"Day ({project.default_day or 'Day01'})")
        if not self.cam_edit.text().strip():
            self.cam_edit.setPlaceholderText(f"Cam (auto / {project.default_camera or 'A'})")
        self.refresh_preview()

    def current_overrides(self) -> Dict[str, str]:
        if self.rb_exact_name.isChecked():
            return {}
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
            f"font-family: {MONO_FONT_FAMILY}; font-size: 12px; color: #fbbf24;"
        )
        is_exact = self._is_exact_template(self._project.folder_template)
        sample_src = self._sample_exact_source if is_exact else self._sample_card_source
        meta = build_source_metadata(
            Path(sample_src),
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
        heading = (
            "Preview Destination Path (keeps exact source folder name):"
            if is_exact
            else f"Preview Destination Path (template: {self._project.folder_template}):"
        )
        self.preview_label.setText(heading + "\n" + "\n".join(lines))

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
