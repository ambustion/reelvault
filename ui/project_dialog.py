"""Per-project backup, naming, hashing, concurrency, MHL, and post-action settings dialog."""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.drives import format_bytes, get_disk_usage_for_destination
from core.hashing import HASH_ALGORITHMS
from core.models import (
    ActionScope,
    ActionTrigger,
    DEFAULT_CUSTOM_TEMPLATE,
    DestinationConfig,
    EXACT_SOURCE_TEMPLATE,
    PostActionConfig,
    ProjectConfig,
    VerificationOrder,
)
from core.templates import TEMPLATE_TOKENS, build_source_metadata, resolve_destination_folder


class DestinationEditorDialog(QDialog):
    def __init__(self, dest: Optional[DestinationConfig] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Destination Drive / Folder")
        self.setMinimumWidth(520)
        self._dest = copy.deepcopy(dest) if dest else DestinationConfig()

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.label_edit = QLineEdit(self._dest.label)
        self.label_edit.setPlaceholderText("e.g. Primary RAID, Shuttle SSD B, LTO Staging")
        form.addRow("Label:", self.label_edit)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self._dest.path)
        self.path_edit.setPlaceholderText(
            "e.g. /Volumes/RAID_A/Offloads" if sys.platform == "darwin" else "e.g. D:\\Offloads or G:\\"
        )
        self.path_edit.textChanged.connect(self._update_space_info)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)
        form.addRow("Base Path:", path_row)

        self.space_lbl = QLabel("")
        self.space_lbl.setObjectName("MutedLabel")
        form.addRow("Disk Status:", self.space_lbl)

        self.reserve_spin = QDoubleSpinBox()
        self.reserve_spin.setRange(0.0, 5000.0)
        self.reserve_spin.setDecimals(2)
        self.reserve_spin.setSuffix(" GB")
        self.reserve_spin.setValue(self._dest.min_free_gb)
        form.addRow("Min Free Reserve:", self.reserve_spin)

        self.tpl_override_edit = QLineEdit(self._dest.folder_template_override)
        self.tpl_override_edit.setPlaceholderText("(Optional) Leave empty to use project folder template")
        form.addRow("Folder Template Override:", self.tpl_override_edit)

        self.enabled_chk = QCheckBox("Enabled for offload")
        self.enabled_chk.setChecked(self._dest.enabled)
        form.addRow("", self.enabled_chk)

        layout.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Save Destination")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.clicked.connect(self._accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        layout.addLayout(btns)

        self._update_space_info()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Destination Drive or Folder")
        if folder:
            self.path_edit.setText(folder)
            if not self.label_edit.text().strip() or self.label_edit.text().strip() == "Primary Drive":
                p = Path(folder)
                self.label_edit.setText(p.name or f"Drive {p.drive}")

    def _update_space_info(self) -> None:
        p = self.path_edit.text().strip()
        if not p:
            self.space_lbl.setText("Enter or browse a destination path.")
            return
        usage = get_disk_usage_for_destination(p)
        if usage is None:
            self.space_lbl.setStyleSheet("color: #f59e0b; font-size: 12px;")
            self.space_lbl.setText("Drive/path currently not mounted or reachable.")
        else:
            total, used, free = usage
            self.space_lbl.setStyleSheet("color: #34d399; font-size: 12px;")
            self.space_lbl.setText(
                f"Online — {format_bytes(free)} free of {format_bytes(total)} ({format_bytes(used)} used)"
            )

    def _accept(self) -> None:
        if not self.path_edit.text().strip():
            QMessageBox.warning(self, "Missing Path", "Please select a destination base path.")
            return
        self._dest.label = self.label_edit.text().strip() or "Destination"
        self._dest.path = self.path_edit.text().strip()
        self._dest.min_free_gb = float(self.reserve_spin.value())
        self._dest.folder_template_override = self.tpl_override_edit.text().strip()
        self._dest.enabled = self.enabled_chk.isChecked()
        self.accept()

    def result_destination(self) -> DestinationConfig:
        return self._dest


class PostActionEditorDialog(QDialog):
    def __init__(self, action: Optional[PostActionConfig] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Post-Offload Action Script")
        self.setMinimumWidth(560)
        self._action = copy.deepcopy(action) if action else PostActionConfig()

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit(self._action.name)
        self.name_edit.setPlaceholderText("e.g. Import into DaVinci Resolve")
        form.addRow("Action Name:", self.name_edit)

        script_row = QHBoxLayout()
        self.script_edit = QLineEdit(self._action.script_path)
        self.script_edit.setPlaceholderText(r"Path to .py, .bat, .ps1, or executable")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_script)
        script_row.addWidget(self.script_edit, 1)
        script_row.addWidget(browse_btn)
        form.addRow("Script Path:", script_row)

        self.interp_edit = QLineEdit(self._action.interpreter)
        self.interp_edit.setPlaceholderText("(Optional) Leave empty to use active Python for .py scripts")
        form.addRow("Interpreter Override:", self.interp_edit)

        self.args_edit = QLineEdit(self._action.arguments)
        self.args_edit.setPlaceholderText("Optional args, e.g. --create-timeline (tokens: {manifest} {dest} {project} {roll} {camera} {day})")
        form.addRow("Extra Arguments:", self.args_edit)

        self.trigger_combo = QComboBox()
        self.trigger_combo.addItem("On Offload Success Only", ActionTrigger.ON_SUCCESS.value)
        self.trigger_combo.addItem("On Any Completion (Success or Error)", ActionTrigger.ON_COMPLETE.value)
        self.trigger_combo.addItem("On Error / Failure Only", ActionTrigger.ON_ERROR.value)
        idx = self.trigger_combo.findData(self._action.trigger)
        if idx >= 0:
            self.trigger_combo.setCurrentIndex(idx)
        form.addRow("Trigger Condition:", self.trigger_combo)

        self.scope_combo = QComboBox()
        self.scope_combo.addItem("After All Destinations Finish", ActionScope.AFTER_ALL.value)
        self.scope_combo.addItem("After Each Individual Destination Finishes", ActionScope.PER_DESTINATION.value)
        sidx = self.scope_combo.findData(self._action.scope)
        if sidx >= 0:
            self.scope_combo.setCurrentIndex(sidx)
        form.addRow("Execution Scope:", self.scope_combo)

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(5, 86400)
        self.timeout_spin.setSuffix(" sec")
        self.timeout_spin.setValue(self._action.timeout_seconds)
        form.addRow("Timeout:", self.timeout_spin)

        self.enabled_chk = QCheckBox("Enabled")
        self.enabled_chk.setChecked(self._action.enabled)
        form.addRow("", self.enabled_chk)

        layout.addLayout(form)

        hint = QLabel(
            "Note: Python scripts automatically receive '--manifest <json_path>' and REELVAULT_* "
            "environment variables containing all verified files, hashes, MHL paths, and destination roots."
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Save Action")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.clicked.connect(self._accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        layout.addLayout(btns)

    def _browse_script(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Post-Offload Script",
            "",
            "Scripts (*.py *.bat *.cmd *.ps1 *.exe);;All Files (*)",
        )
        if path:
            self.script_edit.setText(path)
            if not self.name_edit.text().strip() or self.name_edit.text().strip() == "Post-Offload Script":
                self.name_edit.setText(Path(path).stem.replace("_", " ").title())

    def _accept(self) -> None:
        if not self.script_edit.text().strip():
            QMessageBox.warning(self, "Missing Script", "Please select a script file.")
            return
        self._action.name = self.name_edit.text().strip() or "Post-Offload Script"
        self._action.script_path = self.script_edit.text().strip()
        self._action.interpreter = self.interp_edit.text().strip()
        self._action.arguments = self.args_edit.text().strip()
        self._action.trigger = self.trigger_combo.currentData()
        self._action.scope = self.scope_combo.currentData()
        self._action.timeout_seconds = int(self.timeout_spin.value())
        self._action.enabled = self.enabled_chk.isChecked()
        self.accept()

    def result_action(self) -> PostActionConfig:
        return self._action


class ProjectSettingsDialog(QDialog):
    """Complete per-project configuration dialog."""

    def __init__(
        self,
        project: ProjectConfig,
        app_root: Path,
        is_new: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("New Project" if is_new else f"Project Settings — {project.name}")
        self.setMinimumSize(780, 620)
        self._project = copy.deepcopy(project)
        self._app_root = app_root

        root_layout = QVBoxLayout(self)
        root_layout.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_general_tab(), "1. General & Folder Naming")
        self.tabs.addTab(self._build_destinations_tab(), "2. Destinations")
        self.tabs.addTab(self._build_hashing_tab(), "3. Hashing & Order")
        self.tabs.addTab(self._build_mhl_reports_tab(), "4. ASC MHL & Reports")
        self.tabs.addTab(self._build_post_actions_tab(), "5. Post-Offload Actions")
        root_layout.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Project Settings")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root_layout.addLayout(btn_row)

        self._refresh_template_preview()

    # ----- Tab 1: General & Folder Naming -----

    def _build_general_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        meta_box = QGroupBox("Production Metadata")
        form = QGridLayout(meta_box)
        form.setSpacing(10)

        self.name_edit = QLineEdit(self._project.name)
        self.code_edit = QLineEdit(self._project.code)
        self.dit_edit = QLineEdit(self._project.dit_name)
        self.loc_edit = QLineEdit(self._project.location)
        self.day_edit = QLineEdit(self._project.default_day)
        self.cam_edit = QLineEdit(self._project.default_camera)

        form.addWidget(QLabel("Project Name:"), 0, 0)
        form.addWidget(self.name_edit, 0, 1)
        form.addWidget(QLabel("Project Code:"), 0, 2)
        form.addWidget(self.code_edit, 0, 3)

        form.addWidget(QLabel("DIT / Operator:"), 1, 0)
        form.addWidget(self.dit_edit, 1, 1)
        form.addWidget(QLabel("Location:"), 1, 2)
        form.addWidget(self.loc_edit, 1, 3)

        form.addWidget(QLabel("Default Day:"), 2, 0)
        form.addWidget(self.day_edit, 2, 1)
        form.addWidget(QLabel("Default Camera:"), 2, 2)
        form.addWidget(self.cam_edit, 2, 3)
        layout.addWidget(meta_box)

        # Folder Naming Mode (Default: exact source folder name)
        tpl_box = QGroupBox("Destination Folder Naming (Original Files Are Never Renamed)")
        tpl_layout = QVBoxLayout(tpl_box)
        tpl_layout.setSpacing(8)

        is_exact_mode = (self._project.folder_template or "").strip() in ("", EXACT_SOURCE_TEMPLATE)
        initial_custom = (
            DEFAULT_CUSTOM_TEMPLATE if is_exact_mode else self._project.folder_template.strip()
        )

        self.folder_mode_group = QButtonGroup(self)
        self.rb_exact_folder = QRadioButton(
            "Keep exact source folder name (Default) — Copy selected folder directly using its exact name"
        )
        self.rb_exact_folder.setStyleSheet("font-weight: 700; color: #faf6ee;")
        self.rb_custom_template = QRadioButton(
            "Organize with custom folder naming template (project / date / camera subfolders)"
        )
        self.folder_mode_group.addButton(self.rb_exact_folder)
        self.folder_mode_group.addButton(self.rb_custom_template)
        self.rb_exact_folder.setChecked(is_exact_mode)
        self.rb_custom_template.setChecked(not is_exact_mode)

        tpl_layout.addWidget(self.rb_exact_folder)
        tpl_layout.addWidget(self.rb_custom_template)

        # Custom template controls (enabled/shown when custom template mode is selected)
        self.custom_tpl_container = QWidget()
        custom_layout = QVBoxLayout(self.custom_tpl_container)
        custom_layout.setContentsMargins(20, 4, 0, 0)
        custom_layout.setSpacing(8)

        tpl_input_row = QHBoxLayout()
        self.template_edit = QLineEdit(initial_custom)
        self.template_edit.setPlaceholderText(DEFAULT_CUSTOM_TEMPLATE)
        tpl_input_row.addWidget(self.template_edit, 1)

        card_preset_btn = QPushButton("Camera Card Preset")
        card_preset_btn.setToolTip(f"Reset to {DEFAULT_CUSTOM_TEMPLATE}")
        card_preset_btn.clicked.connect(
            lambda: self.template_edit.setText(DEFAULT_CUSTOM_TEMPLATE)
        )
        tpl_input_row.addWidget(card_preset_btn)
        custom_layout.addLayout(tpl_input_row)

        # Clickable token chips
        chip_grid = QGridLayout()
        chip_grid.setSpacing(6)
        cols = 5
        for idx, (tok, desc) in enumerate(TEMPLATE_TOKENS):
            btn = QPushButton(tok)
            btn.setObjectName("TokenChip")
            btn.setToolTip(desc)
            btn.clicked.connect(lambda _checked=False, t=tok: self._insert_token(t))
            chip_grid.addWidget(btn, idx // cols, idx % cols)
        custom_layout.addLayout(chip_grid)

        self.custom_tpl_container.setVisible(not is_exact_mode)
        tpl_layout.addWidget(self.custom_tpl_container)

        self.rb_exact_folder.toggled.connect(self._on_folder_mode_toggled)
        for field in (self.name_edit, self.code_edit, self.dit_edit, self.day_edit, self.cam_edit, self.template_edit):
            field.textChanged.connect(self._refresh_template_preview)

        self.tpl_preview_lbl = QLabel("")
        self.tpl_preview_lbl.setObjectName("CodeLabel")
        self.tpl_preview_lbl.setWordWrap(True)
        tpl_layout.addWidget(self.tpl_preview_lbl)

        safety_note = QLabel(
            "Safety Guarantee: This only controls the destination folder path. "
            "All files and sub-folders inside the source remain 100% untouched."
        )
        safety_note.setObjectName("MutedLabel")
        safety_note.setWordWrap(True)
        tpl_layout.addWidget(safety_note)

        layout.addWidget(tpl_box)

        self.notes_edit = QPlainTextEdit(self._project.notes)
        self.notes_edit.setPlaceholderText("Project / camera notes (included in reports & MHL metadata)...")
        self.notes_edit.setMaximumHeight(75)
        layout.addWidget(self.notes_edit)

        layout.addStretch(1)
        return w

    def _on_folder_mode_toggled(self, exact_checked: bool) -> None:
        self.custom_tpl_container.setVisible(not exact_checked)
        self._refresh_template_preview()

    def _insert_token(self, token: str) -> None:
        cur = self.template_edit.text()
        pos = self.template_edit.cursorPosition()
        new_text = cur[:pos] + token + cur[pos:]
        self.template_edit.setText(new_text)
        self.template_edit.setCursorPosition(pos + len(token))
        self.template_edit.setFocus()

    def _refresh_template_preview(self) -> None:
        temp_proj = copy.deepcopy(self._project)
        temp_proj.name = self.name_edit.text().strip() or "Project"
        temp_proj.code = self.code_edit.text().strip() or "PROJ"
        temp_proj.dit_name = self.dit_edit.text().strip() or "DIT"
        temp_proj.default_day = self.day_edit.text().strip() or "Day01"
        temp_proj.default_camera = self.cam_edit.text().strip() or "A"

        exact_mode = self.rb_exact_folder.isChecked()
        sample_name = "My_Organized_Folder" if exact_mode else "A001R2EC"
        active_tpl = EXACT_SOURCE_TEMPLATE if exact_mode else self.template_edit.text()

        meta = build_source_metadata(Path(sample_name), temp_proj)
        default_base = "/Volumes/Offloads" if sys.platform == "darwin" else r"D:\Offloads"
        sample_base = self._project.destinations[0].path if self._project.destinations else default_base
        resolved = resolve_destination_folder(sample_base, active_tpl, meta)
        self.tpl_preview_lbl.setText(
            f"Live Preview (folder '{sample_name}'):  {resolved}{os.sep}<original files>"
        )

    # ----- Tab 2: Destinations -----

    def _build_destinations_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        info = QLabel(
            "Configure one or more backup destinations for this project. "
            "Pre-flight disk space checks validate every enabled destination before any transfer starts."
        )
        info.setObjectName("MutedLabel")
        info.setWordWrap(True)
        layout.addWidget(info)

        self.dest_list = QListWidget()
        self.dest_list.itemDoubleClicked.connect(self._edit_destination)
        layout.addWidget(self.dest_list, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("+ Add Destination")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self._add_destination)

        edit_btn = QPushButton("Edit")
        edit_btn.clicked.connect(self._edit_destination)

        toggle_btn = QPushButton("Enable / Disable")
        toggle_btn.clicked.connect(self._toggle_destination)

        up_btn = QPushButton("Move Up")
        up_btn.clicked.connect(lambda: self._move_destination(-1))

        down_btn = QPushButton("Move Down")
        down_btn.clicked.connect(lambda: self._move_destination(1))

        rem_btn = QPushButton("Remove")
        rem_btn.setObjectName("DangerBtn")
        rem_btn.clicked.connect(self._remove_destination)

        for b in (add_btn, edit_btn, toggle_btn, up_btn, down_btn, rem_btn):
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self._refresh_dest_list()
        return w

    def _refresh_dest_list(self) -> None:
        self.dest_list.clear()
        for idx, d in enumerate(self._project.destinations, start=1):
            usage = get_disk_usage_for_destination(d.path) if d.path else None
            if usage:
                space = f"{format_bytes(usage[2])} free"
            else:
                space = "OFFLINE / UNMOUNTED"
            state = "ENABLED" if d.enabled else "DISABLED"
            override = f"  |  Override: {d.folder_template_override}" if d.folder_template_override else ""
            item = QListWidgetItem(
                f"#{idx} [{state}]  {d.label}  —  {d.path}  ({space}, reserve {d.min_free_gb:.1f} GB){override}"
            )
            if not d.enabled:
                item.setForeground(Qt.gray)
            self.dest_list.addItem(item)

    def _add_destination(self) -> None:
        dlg = DestinationEditorDialog(parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._project.destinations.append(dlg.result_destination())
            self._refresh_dest_list()
            self._refresh_template_preview()

    def _edit_destination(self) -> None:
        row = self.dest_list.currentRow()
        if row < 0 or row >= len(self._project.destinations):
            return
        dlg = DestinationEditorDialog(self._project.destinations[row], parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._project.destinations[row] = dlg.result_destination()
            self._refresh_dest_list()
            self._refresh_template_preview()

    def _toggle_destination(self) -> None:
        row = self.dest_list.currentRow()
        if row < 0 or row >= len(self._project.destinations):
            return
        self._project.destinations[row].enabled = not self._project.destinations[row].enabled
        self._refresh_dest_list()

    def _move_destination(self, delta: int) -> None:
        row = self.dest_list.currentRow()
        nxt = row + delta
        if row < 0 or nxt < 0 or nxt >= len(self._project.destinations):
            return
        self._project.destinations[row], self._project.destinations[nxt] = (
            self._project.destinations[nxt],
            self._project.destinations[row],
        )
        self._refresh_dest_list()
        self.dest_list.setCurrentRow(nxt)

    def _remove_destination(self) -> None:
        row = self.dest_list.currentRow()
        if row < 0 or row >= len(self._project.destinations):
            return
        self._project.destinations.pop(row)
        self._refresh_dest_list()

    # ----- Tab 3: Hashing, Verification Order, Destination Concurrency -----

    def _build_hashing_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        # Hashing algorithms (Primary + Dual-Hash Secondary)
        hash_box = QGroupBox("Checksums & Dual-Hash Verification")
        hform = QFormLayout(hash_box)
        hform.setSpacing(10)

        self.primary_hash_combo = QComboBox()
        self.secondary_hash_combo = QComboBox()
        self.secondary_hash_combo.addItem("None (Single Hash)", "")

        for key, info in HASH_ALGORITHMS.items():
            if not info.available:
                continue
            label = f"{info.display_name}  [{info.speed_tier}]"
            self.primary_hash_combo.addItem(label, key)
            self.secondary_hash_combo.addItem(label, key)

        pidx = self.primary_hash_combo.findData(self._project.primary_hash)
        if pidx >= 0:
            self.primary_hash_combo.setCurrentIndex(pidx)
        sidx = self.secondary_hash_combo.findData(self._project.secondary_hash)
        if sidx >= 0:
            self.secondary_hash_combo.setCurrentIndex(sidx)

        hform.addRow("Primary Hash Algorithm:", self.primary_hash_combo)
        hform.addRow("Secondary Hash (Dual-Hash Pass):", self.secondary_hash_combo)

        dual_hint = QLabel(
            "Dual-hash computes both checksums in a single read pass (e.g. xxHash64 + MD5), "
            "verifies both on readback, and writes both into ASC MHL v2.0."
        )
        dual_hint.setObjectName("MutedLabel")
        dual_hint.setWordWrap(True)
        hform.addRow("", dual_hint)
        layout.addWidget(hash_box)

        # Verification Order of Operations
        ver_box = QGroupBox("Verification Order of Operations")
        vlayout = QVBoxLayout(ver_box)
        vlayout.setSpacing(6)

        self.ver_group = QButtonGroup(self)
        self.rb_post_drive = QRadioButton(
            "After Entire Drive Offloads (Post-Drive) — Copy all files first, then read back & verify entire drive"
        )
        self.rb_per_file = QRadioButton(
            "During Transfer (Per-File Inline) — Read back & verify each individual file right after it copies"
        )
        self.rb_source_only = QRadioButton(
            "Source Hash Only (No Readback) — Compute source hashes during copy; skip destination readback"
        )
        self.ver_group.addButton(self.rb_post_drive)
        self.ver_group.addButton(self.rb_per_file)
        self.ver_group.addButton(self.rb_source_only)

        if self._project.verification_order == VerificationOrder.PER_FILE.value:
            self.rb_per_file.setChecked(True)
        elif self._project.verification_order == VerificationOrder.SOURCE_ONLY.value:
            self.rb_source_only.setChecked(True)
        else:
            self.rb_post_drive.setChecked(True)

        vlayout.addWidget(self.rb_post_drive)
        vlayout.addWidget(self.rb_per_file)
        vlayout.addWidget(self.rb_source_only)
        layout.addWidget(ver_box)

        # Destination Concurrency
        conc_box = QGroupBox("Destination Transfer Concurrency & Crash Recovery")
        cform = QFormLayout(conc_box)
        cform.setSpacing(10)

        self.concurrency_combo = QComboBox()
        self.concurrency_combo.addItem("All Destinations Simultaneously (Single Source Read Fan-Out)", 0)
        self.concurrency_combo.addItem("1 Destination at a Time (Sequential: Drive 1 -> Drive 2 -> ...)", 1)
        self.concurrency_combo.addItem("2 Destinations Simultaneously per Batch", 2)
        self.concurrency_combo.addItem("3 Destinations Simultaneously per Batch", 3)
        self.concurrency_combo.addItem("4 Destinations Simultaneously per Batch", 4)
        cidx = self.concurrency_combo.findData(self._project.max_concurrent_destinations)
        if cidx >= 0:
            self.concurrency_combo.setCurrentIndex(cidx)
        cform.addRow("Active Destinations at Once:", self.concurrency_combo)

        self.chunk_spin = QSpinBox()
        self.chunk_spin.setRange(1, 64)
        self.chunk_spin.setSuffix(" MB")
        self.chunk_spin.setValue(self._project.chunk_size_mb)
        cform.addRow("I/O Buffer Chunk Size:", self.chunk_spin)

        self.resume_scan_chk = QCheckBox(
            "Scan destinations before copying (skip already-verified files & cleanly resume after crashes)"
        )
        self.resume_scan_chk.setChecked(self._project.resume_scan_destination)
        cform.addRow("", self.resume_scan_chk)

        self.verify_ascmhl_chk = QCheckBox(
            "Check existing ASC MHL v2.0 manifest on destination (verify chain C4 & skip re-hashing matching files)"
        )
        self.verify_ascmhl_chk.setChecked(self._project.verify_existing_ascmhl)
        self.verify_ascmhl_chk.setEnabled(self._project.resume_scan_destination)
        self.resume_scan_chk.toggled.connect(self.verify_ascmhl_chk.setEnabled)
        cform.addRow("", self.verify_ascmhl_chk)

        ascmhl_resume_hint = QLabel(
            "When an intact ASC MHL v2.0 chain exists on the destination, files matching manifest size, timestamp, "
            "and required hash algorithm(s) skip re-hashing. Modified, missing, or unverified files automatically fall back to live hashing."
        )
        ascmhl_resume_hint.setObjectName("MutedLabel")
        ascmhl_resume_hint.setWordWrap(True)
        cform.addRow("", ascmhl_resume_hint)

        layout.addWidget(conc_box)
        layout.addStretch(1)
        return w

    # ----- Tab 4: ASC MHL & Reports -----

    def _build_mhl_reports_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        mhl_box = QGroupBox("Media Hash List (MHL) Standards")
        mlayout = QVBoxLayout(mhl_box)
        mlayout.setSpacing(8)

        self.ascmhl_v2_chk = QCheckBox(
            "Generate ASC MHL v2.0 (creates 'ascmhl/' folder, numbered .mhl, directory hashes, and ascmhl_chain.xml with C4 IDs)"
        )
        self.ascmhl_v2_chk.setChecked(self._project.generate_ascmhl_v2)
        mlayout.addWidget(self.ascmhl_v2_chk)

        self.legacy_mhl_v1_chk = QCheckBox(
            "Also generate Legacy MHL v1.1 (.mhl manifest at offload root for older tools)"
        )
        self.legacy_mhl_v1_chk.setChecked(self._project.generate_legacy_mhl_v1)
        mlayout.addWidget(self.legacy_mhl_v1_chk)

        mlayout.addWidget(QLabel("Ignore Patterns (one glob per line — excluded from copy & MHL):"))
        self.ignore_edit = QPlainTextEdit("\n".join(self._project.mhl_ignore_patterns))
        self.ignore_edit.setMaximumHeight(95)
        mlayout.addWidget(self.ignore_edit)
        layout.addWidget(mhl_box)

        rep_box = QGroupBox("Transfer Reports & Alerts")
        rlayout = QVBoxLayout(rep_box)
        rlayout.setSpacing(8)

        self.export_reports_chk = QCheckBox("Export Transfer Reports upon job completion")
        self.export_reports_chk.setChecked(self._project.export_reports)
        rlayout.addWidget(self.export_reports_chk)

        fmt_row = QHBoxLayout()
        self.fmt_html = QCheckBox("HTML Visual Report")
        self.fmt_csv = QCheckBox("CSV Checksum Table")
        self.fmt_json = QCheckBox("JSON Full Manifest")
        fmts = {f.lower() for f in self._project.report_formats}
        self.fmt_html.setChecked("html" in fmts)
        self.fmt_csv.setChecked("csv" in fmts)
        self.fmt_json.setChecked("json" in fmts)
        for c in (self.fmt_html, self.fmt_csv, self.fmt_json):
            fmt_row.addWidget(c)
        fmt_row.addStretch(1)
        rlayout.addLayout(fmt_row)

        self.sound_alerts_chk = QCheckBox("Play audio alert on offload completion or verification failure")
        self.sound_alerts_chk.setChecked(self._project.sound_alerts)
        rlayout.addWidget(self.sound_alerts_chk)

        layout.addWidget(rep_box)
        layout.addStretch(1)
        return w

    # ----- Tab 5: Post-Offload Actions -----

    def _build_post_actions_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        info = QLabel(
            "Run Python scripts (e.g. DaVinci Resolve bin creation & media import, Slack/email notifications, "
            "proxy triggers) automatically after offload completes."
        )
        info.setObjectName("MutedLabel")
        info.setWordWrap(True)
        layout.addWidget(info)

        self.actions_list = QListWidget()
        self.actions_list.itemDoubleClicked.connect(self._edit_action)
        layout.addWidget(self.actions_list, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("+ Add Custom Script")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self._add_action)

        resolve_btn = QPushButton("+ Add DaVinci Resolve Template")
        resolve_btn.setObjectName("SuccessBtn")
        resolve_btn.clicked.connect(self._add_resolve_template)

        edit_btn = QPushButton("Edit")
        edit_btn.clicked.connect(self._edit_action)

        toggle_btn = QPushButton("Enable / Disable")
        toggle_btn.clicked.connect(self._toggle_action)

        rem_btn = QPushButton("Remove")
        rem_btn.setObjectName("DangerBtn")
        rem_btn.clicked.connect(self._remove_action)

        for b in (add_btn, resolve_btn, edit_btn, toggle_btn, rem_btn):
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self._refresh_actions_list()
        return w

    def _refresh_actions_list(self) -> None:
        self.actions_list.clear()
        for idx, act in enumerate(self._project.post_actions, start=1):
            state = "ON" if act.enabled else "OFF"
            item = QListWidgetItem(
                f"#{idx} [{state}]  {act.name}  ({act.trigger} / {act.scope})  —  {act.script_path}"
            )
            if not act.enabled:
                item.setForeground(Qt.gray)
            self.actions_list.addItem(item)

    def _add_action(self) -> None:
        dlg = PostActionEditorDialog(parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._project.post_actions.append(dlg.result_action())
            self._refresh_actions_list()

    def _add_resolve_template(self) -> None:
        starter = self._app_root / "scripts" / "davinci_resolve_import.py"
        act = PostActionConfig(
            name="DaVinci Resolve Auto-Import",
            enabled=True,
            script_path=str(starter),
            arguments="--dest-index 0",
            trigger=ActionTrigger.ON_SUCCESS.value,
            scope=ActionScope.AFTER_ALL.value,
            timeout_seconds=300,
        )
        dlg = PostActionEditorDialog(act, parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._project.post_actions.append(dlg.result_action())
            self._refresh_actions_list()

    def _edit_action(self) -> None:
        row = self.actions_list.currentRow()
        if row < 0 or row >= len(self._project.post_actions):
            return
        dlg = PostActionEditorDialog(self._project.post_actions[row], parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._project.post_actions[row] = dlg.result_action()
            self._refresh_actions_list()

    def _toggle_action(self) -> None:
        row = self.actions_list.currentRow()
        if row < 0 or row >= len(self._project.post_actions):
            return
        self._project.post_actions[row].enabled = not self._project.post_actions[row].enabled
        self._refresh_actions_list()

    def _remove_action(self) -> None:
        row = self.actions_list.currentRow()
        if row < 0 or row >= len(self._project.post_actions):
            return
        self._project.post_actions.pop(row)
        self._refresh_actions_list()

    # ----- Save -----

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Project Name Required", "Please enter a project name.")
            self.tabs.setCurrentIndex(0)
            return

        self._project.name = name
        self._project.code = self.code_edit.text().strip() or "PROD"
        self._project.dit_name = self.dit_edit.text().strip()
        self._project.location = self.loc_edit.text().strip()
        self._project.default_day = self.day_edit.text().strip() or "Day01"
        self._project.default_camera = self.cam_edit.text().strip() or "A"
        self._project.notes = self.notes_edit.toPlainText().strip()
        if self.rb_exact_folder.isChecked():
            self._project.folder_template = EXACT_SOURCE_TEMPLATE
        else:
            self._project.folder_template = (
                self.template_edit.text().strip() or EXACT_SOURCE_TEMPLATE
            )

        self._project.primary_hash = self.primary_hash_combo.currentData()
        sec = self.secondary_hash_combo.currentData() or ""
        self._project.secondary_hash = "" if sec == self._project.primary_hash else sec

        if self.rb_per_file.isChecked():
            self._project.verification_order = VerificationOrder.PER_FILE.value
        elif self.rb_source_only.isChecked():
            self._project.verification_order = VerificationOrder.SOURCE_ONLY.value
        else:
            self._project.verification_order = VerificationOrder.POST_DRIVE.value

        self._project.max_concurrent_destinations = int(self.concurrency_combo.currentData())
        self._project.chunk_size_mb = int(self.chunk_spin.value())
        self._project.resume_scan_destination = self.resume_scan_chk.isChecked()
        self._project.verify_existing_ascmhl = self.verify_ascmhl_chk.isChecked()

        self._project.generate_ascmhl_v2 = self.ascmhl_v2_chk.isChecked()
        self._project.generate_legacy_mhl_v1 = self.legacy_mhl_v1_chk.isChecked()
        self._project.mhl_ignore_patterns = [
            line.strip() for line in self.ignore_edit.toPlainText().splitlines() if line.strip()
        ]

        self._project.export_reports = self.export_reports_chk.isChecked()
        fmts: List[str] = []
        if self.fmt_html.isChecked():
            fmts.append("html")
        if self.fmt_csv.isChecked():
            fmts.append("csv")
        if self.fmt_json.isChecked():
            fmts.append("json")
        self._project.report_formats = fmts or ["html"]
        self._project.sound_alerts = self.sound_alerts_chk.isChecked()

        self.accept()

    def result_project(self) -> ProjectConfig:
        return self._project
