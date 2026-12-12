"""Main Studio Window for ReelVault DIT Footage Offload & Verification."""

from __future__ import annotations

import copy
import threading
from collections import deque
from pathlib import Path
from typing import Deque, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.drives import DriveInfo, get_volume_label_for_path
from core.engine import OffloadEngine, ProgressEvent
from core.models import (
    EXACT_SOURCE_TEMPLATE,
    JobStatus,
    OffloadJob,
    PostActionConfig,
    ProjectConfig,
    RecentSourceEntry,
    new_id,
    utc_now_iso,
)
from core.storage import AppStorage
from ui.drives_panel import DrivesPanel
from ui.drop_zone import DropZoneWidget
from ui.log_panel import LogPanel
from ui.project_dialog import ProjectSettingsDialog
from ui.queue_panel import QueuePanel
from ui.theme import play_alert_sound


class JobWorkerThread(QThread):
    """Runs a single OffloadJob in the background with thread-safe Qt signals."""

    progress_signal = Signal(object)      # ProgressEvent
    job_updated_signal = Signal(object)   # OffloadJob
    log_signal = Signal(str, str)         # (level, message)
    finished_job_signal = Signal(object)  # OffloadJob

    def __init__(
        self,
        storage: AppStorage,
        job: OffloadJob,
        post_actions: List[PostActionConfig],
        resume_scan: bool = True,
        verify_existing_ascmhl: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.storage = storage
        self.job = job
        self.post_actions = post_actions
        self.resume_scan = resume_scan
        self.verify_existing_ascmhl = verify_existing_ascmhl
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()

    def pause(self) -> None:
        self.pause_event.set()
        self.job.status = JobStatus.PAUSED.value
        self.storage.save_job(self.job)
        self.job_updated_signal.emit(self.job)
        self.log_signal.emit("warning", f"Paused job '{self.job.source_label}'.")

    def resume(self) -> None:
        self.pause_event.clear()
        self.job.status = JobStatus.RUNNING.value
        self.storage.save_job(self.job)
        self.job_updated_signal.emit(self.job)
        self.log_signal.emit("info", f"Resumed job '{self.job.source_label}'.")

    def cancel(self) -> None:
        self.cancel_event.set()
        self.pause_event.clear()

    def run(self) -> None:
        engine = OffloadEngine(
            storage=self.storage,
            on_progress=lambda evt: self.progress_signal.emit(evt),
            on_job_updated=lambda j: self.job_updated_signal.emit(j),
            on_log=lambda lvl, msg: self.log_signal.emit(lvl, msg),
        )
        final_job = engine.run_job(
            self.job,
            post_actions=self.post_actions,
            pause_event=self.pause_event,
            cancel_event=self.cancel_event,
            resume_scan=self.resume_scan,
            verify_existing_ascmhl=self.verify_existing_ascmhl,
        )
        self.finished_job_signal.emit(final_job)


class MainWindow(QMainWindow):
    def __init__(self, app_root: Path, data_dir: Optional[Path] = None):
        super().__init__()
        self.app_root = app_root
        self.storage = AppStorage(data_dir if data_dir is not None else (app_root / "data"))
        self.engine = OffloadEngine(storage=self.storage)

        self.setWindowTitle("ReelVault — DIT Footage Offload & Verification Studio")
        self.resize(1340, 840)

        self.projects: List[ProjectConfig] = self.storage.load_projects()
        self.settings = self.storage.load_settings()
        self.active_project: ProjectConfig = self._resolve_initial_project()

        self.jobs: Dict[str, OffloadJob] = {}
        self.pending_job_ids: Deque[str] = deque()
        self.active_worker: Optional[JobWorkerThread] = None

        self._build_ui()
        self._load_initial_state()

    def _resolve_initial_project(self) -> ProjectConfig:
        saved_id = self.settings.get("active_project_id", "")
        for p in self.projects:
            if p.id == saved_id:
                return p
        return self.projects[0]

    # ----- UI Layout -----

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Top Studio Bar
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(16, 10, 16, 10)
        top_layout.setSpacing(10)

        brand = QLabel("REELVAULT")
        brand.setStyleSheet(
            "font-size: 17px; font-weight: 800; letter-spacing: 2px; color: #f59e0b;"
        )
        top_layout.addWidget(brand)

        sep = QLabel("|")
        sep.setStyleSheet("color: #454037;")
        top_layout.addWidget(sep)

        top_layout.addWidget(QLabel("Project:"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(220)
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        top_layout.addWidget(self.project_combo)

        self.settings_btn = QPushButton("Project Settings")
        self.settings_btn.setObjectName("PrimaryBtn")
        self.settings_btn.clicked.connect(self._open_project_settings)
        top_layout.addWidget(self.settings_btn)

        self.new_proj_btn = QPushButton("+ New Project")
        self.new_proj_btn.clicked.connect(self._create_new_project)
        top_layout.addWidget(self.new_proj_btn)

        self.dup_proj_btn = QPushButton("Duplicate")
        self.dup_proj_btn.clicked.connect(self._duplicate_project)
        top_layout.addWidget(self.dup_proj_btn)

        self.del_proj_btn = QPushButton("Delete")
        self.del_proj_btn.clicked.connect(self._delete_project)
        top_layout.addWidget(self.del_proj_btn)

        top_layout.addStretch(1)

        self.project_summary_lbl = QLabel("")
        self.project_summary_lbl.setStyleSheet(
            "font-size: 12px; color: #9a9284; background-color: #141310; "
            "border: 1px solid #2f2c26; border-radius: 6px; padding: 5px 10px;"
        )
        top_layout.addWidget(self.project_summary_lbl)
        main_layout.addWidget(top_bar)

        # 2. Content Body
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(14, 12, 14, 12)
        body_layout.setSpacing(10)

        # Crash-recovery banner (hidden unless interrupted jobs exist)
        self.crash_banner = QFrame()
        self.crash_banner.setObjectName("CrashBanner")
        cb_layout = QHBoxLayout(self.crash_banner)
        cb_layout.setContentsMargins(12, 8, 12, 8)
        self.crash_lbl = QLabel("")
        self.crash_lbl.setStyleSheet("color: #fde68a; font-weight: 600;")
        cb_layout.addWidget(self.crash_lbl, 1)

        resume_all_btn = QPushButton("Resume Interrupted (Scan Destinations)")
        resume_all_btn.setObjectName("WarningBtn")
        resume_all_btn.clicked.connect(self._resume_all_interrupted)
        cb_layout.addWidget(resume_all_btn)

        dismiss_btn = QPushButton("Dismiss")
        dismiss_btn.clicked.connect(lambda: self.crash_banner.setVisible(False))
        cb_layout.addWidget(dismiss_btn)
        self.crash_banner.setVisible(False)
        body_layout.addWidget(self.crash_banner)

        # Main Horizontal Splitter (Left: Drives | Right: DropZone + Queue + Console)
        h_splitter = QSplitter(Qt.Horizontal)

        self.drives_panel = DrivesPanel()
        self.drives_panel.setMinimumWidth(290)
        self.drives_panel.setMaximumWidth(420)
        self.drives_panel.source_selected.connect(self._on_drive_selected)
        self.drives_panel.removable_drives_seen.connect(self._on_removable_drives_seen)
        h_splitter.addWidget(self.drives_panel)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(10)

        self.drop_zone = DropZoneWidget()
        self.drop_zone.sources_submitted.connect(self._enqueue_sources)
        self.drop_zone.folder_template_changed.connect(self._on_folder_template_changed)
        right_layout.addWidget(self.drop_zone)

        v_splitter = QSplitter(Qt.Vertical)
        self.queue_panel = QueuePanel()
        self.queue_panel.resume_job.connect(self._on_resume_job)
        self.queue_panel.pause_job.connect(self._on_pause_job)
        self.queue_panel.cancel_job.connect(self._on_cancel_job)
        self.queue_panel.remove_job.connect(self._on_remove_job)
        self.queue_panel.clear_completed.connect(self._on_clear_completed)
        v_splitter.addWidget(self.queue_panel)

        self.log_panel = LogPanel()
        v_splitter.addWidget(self.log_panel)
        v_splitter.setStretchFactor(0, 3)
        v_splitter.setStretchFactor(1, 1)
        v_splitter.setSizes([430, 170])

        right_layout.addWidget(v_splitter, 1)
        h_splitter.addWidget(right_widget)
        h_splitter.setStretchFactor(0, 1)
        h_splitter.setStretchFactor(1, 3)
        h_splitter.setSizes([320, 990])

        body_layout.addWidget(h_splitter, 1)
        main_layout.addWidget(body, 1)

    def _load_initial_state(self) -> None:
        self._populate_project_combo()
        self._apply_active_project()

        # Load recent sources
        self.drives_panel.set_recent_entries(self.storage.load_recent_sources())

        # Load persisted jobs & detect any crashed sessions
        loaded_jobs = self.storage.load_all_jobs(mark_crashed_as_interrupted=True)
        for j in loaded_jobs:
            self.jobs[j.id] = j
        self.queue_panel.set_jobs(loaded_jobs)

        interrupted = [j for j in loaded_jobs if j.status == JobStatus.INTERRUPTED.value]
        if interrupted:
            self.crash_lbl.setText(
                f"Crash Recovery: {len(interrupted)} interrupted offload job(s) detected from a previous session. "
                "ReelVault can scan your destination drive(s), verify intact files, and resume cleanly."
            )
            self.crash_banner.setVisible(True)
            self.log_panel.append_log(
                "warning",
                f"Detected {len(interrupted)} interrupted job(s) from prior session — ready to resume by scanning destinations.",
            )
        else:
            self.log_panel.append_log("info", "ReelVault ready. Select a project and drop a camera card or folder to start.")

    # ----- Project Management -----

    def _populate_project_combo(self) -> None:
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        active_idx = 0
        for idx, p in enumerate(self.projects):
            self.project_combo.addItem(f"{p.name} ({p.code})", p.id)
            if p.id == self.active_project.id:
                active_idx = idx
        self.project_combo.setCurrentIndex(active_idx)
        self.project_combo.blockSignals(False)

    def _apply_active_project(self) -> None:
        p = self.active_project
        self.settings["active_project_id"] = p.id
        self.storage.save_settings(self.settings)

        self.drop_zone.set_project(p)

        enabled_dests = [d for d in p.destinations if d.enabled and d.path.strip()]
        algos = " + ".join(a.upper() for a in p.hash_algorithms())
        conc = (
            "All Simultaneous"
            if p.max_concurrent_destinations == 0
            else (
                "Sequential (1x)"
                if p.max_concurrent_destinations == 1
                else f"Batch ({p.max_concurrent_destinations}x)"
            )
        )
        ver = {
            "per_file": "Per-File Verify",
            "post_drive": "Post-Drive Verify",
            "source_only": "Source Hash Only",
        }.get(p.verification_order, p.verification_order)
        mhl = "ASC MHL v2" + (" + v1.1" if p.generate_legacy_mhl_v1 else "") if p.generate_ascmhl_v2 else (
            "MHL v1.1" if p.generate_legacy_mhl_v1 else "No MHL"
        )
        enabled_actions = sum(1 for a in p.post_actions if a.enabled)
        naming = (
            "Exact Folder Name"
            if (p.folder_template or "").strip() in ("", EXACT_SOURCE_TEMPLATE)
            else "Custom Template"
        )
        self.project_summary_lbl.setText(
            f"{len(enabled_dests)} Dest(s)  •  {naming}  •  {algos}  •  {ver}  •  {conc}  •  {mhl}  •  {enabled_actions} Script(s)"
        )

    def _on_folder_template_changed(self, new_template: str) -> None:
        self.active_project.folder_template = new_template
        self.projects = self.storage.upsert_project(self.active_project)
        self._apply_active_project()
        mode_desc = (
            "Keep exact source folder name"
            if new_template.strip() in ("", EXACT_SOURCE_TEMPLATE)
            else f"Custom template ({new_template})"
        )
        self.log_panel.append_log("info", f"Destination folder naming set to: {mode_desc}")

    def _on_project_changed(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.projects):
            return
        self.active_project = self.projects[idx]
        self._apply_active_project()
        self.log_panel.append_log("info", f"Switched to project: {self.active_project.name}")

    def _open_project_settings(self) -> None:
        dlg = ProjectSettingsDialog(self.active_project, self.app_root, is_new=False, parent=self)
        if dlg.exec() == QDialog.Accepted:
            updated = dlg.result_project()
            self.projects = self.storage.upsert_project(updated)
            self.active_project = updated
            self._populate_project_combo()
            self._apply_active_project()
            self.log_panel.append_log("success", f"Saved settings for project '{updated.name}'.")

    def _create_new_project(self) -> None:
        fresh = ProjectConfig(name="New Production", code="PROD")
        dlg = ProjectSettingsDialog(fresh, self.app_root, is_new=True, parent=self)
        if dlg.exec() == QDialog.Accepted:
            created = dlg.result_project()
            self.projects = self.storage.upsert_project(created)
            self.active_project = created
            self._populate_project_combo()
            self._apply_active_project()
            self.log_panel.append_log("success", f"Created new project '{created.name}'.")

    def _duplicate_project(self) -> None:
        dup = copy.deepcopy(self.active_project)
        dup.id = new_id("prj")
        dup.name = f"{self.active_project.name} (Copy)"
        dup.created_at = utc_now_iso()
        dlg = ProjectSettingsDialog(dup, self.app_root, is_new=True, parent=self)
        if dlg.exec() == QDialog.Accepted:
            created = dlg.result_project()
            self.projects = self.storage.upsert_project(created)
            self.active_project = created
            self._populate_project_combo()
            self._apply_active_project()
            self.log_panel.append_log("success", f"Duplicated project as '{created.name}'.")

    def _delete_project(self) -> None:
        if len(self.projects) <= 1:
            QMessageBox.information(self, "Cannot Delete", "At least one project must exist.")
            return
        ans = QMessageBox.question(
            self,
            "Delete Project",
            f"Delete project '{self.active_project.name}'?\n(Existing transfer logs and files on disk are not touched.)",
        )
        if ans == QMessageBox.Yes:
            old_name = self.active_project.name
            self.projects = self.storage.delete_project(self.active_project.id)
            self.active_project = self.projects[0]
            self._populate_project_combo()
            self._apply_active_project()
            self.log_panel.append_log("warning", f"Deleted project '{old_name}'.")

    # ----- Drive Events & Staging -----

    def _on_removable_drives_seen(self, drives: List[DriveInfo]) -> None:
        for d in drives:
            self.log_panel.append_log(
                "info", f"Removable drive attached: {d.display_name} ({d.filesystem})"
            )
            entry = RecentSourceEntry(
                path=d.mountpoint,
                label=d.volume_label or d.display_name,
                drive_letter=d.drive_letter,
                volume_label=d.volume_label,
                last_seen=utc_now_iso(),
            )
            recent = self.storage.record_recent_source(entry)
            self.drives_panel.set_recent_entries(recent)

    def _on_drive_selected(self, path: str) -> None:
        self._enqueue_sources([path], self.drop_zone.current_overrides())

    def _enqueue_sources(self, paths: List[str], overrides: Dict[str, str]) -> None:
        enabled_dests = [d for d in self.active_project.destinations if d.enabled and d.path.strip()]
        if not enabled_dests:
            ans = QMessageBox.question(
                self,
                "No Backup Destinations Configured",
                f"Project '{self.active_project.name}' does not have any enabled destination drives yet.\n\n"
                "Open Project Settings to add destination drive(s) now?",
            )
            if ans == QMessageBox.Yes:
                self._open_project_settings()
            return

        for src_path in paths:
            p = Path(src_path)
            if not p.exists():
                self.log_panel.append_log("error", f"Source does not exist: {src_path}")
                continue
            job = self.engine.create_job(self.active_project, p, metadata_overrides=overrides)
            self.jobs[job.id] = job
            self.queue_panel.upsert_job(job)
            self.pending_job_ids.append(job.id)
            self.log_panel.append_log(
                "info",
                f"Queued offload '{job.source_label}' -> {len(job.destinations)} destination(s) "
                f"under project '{self.active_project.name}'.",
            )

        self._pump_queue()

    # ----- Queue Execution -----

    def _project_for_job(self, job: OffloadJob) -> ProjectConfig:
        for p in self.projects:
            if p.id == job.project_id:
                return p
        return self.active_project

    def _pump_queue(self) -> None:
        if self.active_worker is not None and self.active_worker.isRunning():
            return
        while self.pending_job_ids:
            next_id = self.pending_job_ids.popleft()
            job = self.jobs.get(next_id)
            if job is None:
                continue
            proj = self._project_for_job(job)
            worker = JobWorkerThread(
                storage=self.storage,
                job=job,
                post_actions=list(proj.post_actions),
                resume_scan=proj.resume_scan_destination,
                verify_existing_ascmhl=proj.verify_existing_ascmhl,
                parent=self,
            )
            worker.progress_signal.connect(self._on_worker_progress)
            worker.job_updated_signal.connect(self._on_worker_job_updated)
            worker.log_signal.connect(self.log_panel.append_log)
            worker.finished_job_signal.connect(self._on_worker_finished)
            self.active_worker = worker
            worker.start()
            return

    def _on_worker_progress(self, evt: ProgressEvent) -> None:
        job = self.jobs.get(evt.job_id)
        if job is not None:
            self.queue_panel.apply_progress(evt, job)

    def _on_worker_job_updated(self, job: OffloadJob) -> None:
        self.jobs[job.id] = job
        self.queue_panel.upsert_job(job)

    def _on_worker_finished(self, job: OffloadJob) -> None:
        self.jobs[job.id] = job
        self.queue_panel.upsert_job(job)

        # Record in Recent Sources
        vol_label, drive_letter = get_volume_label_for_path(job.source_path)
        entry = RecentSourceEntry(
            path=job.source_path,
            label=job.source_label,
            drive_letter=drive_letter,
            volume_label=vol_label,
            last_seen=utc_now_iso(),
            last_transferred=utc_now_iso(),
            last_project_id=job.project_id,
            last_project_name=job.project_name,
            last_status=job.status,
            total_bytes=job.total_bytes,
            total_files=job.total_files,
        )
        recent = self.storage.record_recent_source(entry)
        self.drives_panel.set_recent_entries(recent)
        self.drives_panel.refresh_drives(force=True)

        # Play audio alert if enabled for project
        proj = self._project_for_job(job)
        if proj.sound_alerts:
            if job.status == JobStatus.COMPLETED.value:
                play_alert_sound("success")
            elif job.status in (
                JobStatus.FAILED.value,
                JobStatus.PREFLIGHT_FAILED.value,
                JobStatus.COMPLETED_WITH_ERRORS.value,
            ):
                play_alert_sound("error")

        self.active_worker = None
        self._refresh_crash_banner()
        self._pump_queue()

    # ----- Job Controls -----

    def _on_resume_job(self, job_id: str) -> None:
        if self.active_worker and self.active_worker.job.id == job_id and self.active_worker.isRunning():
            self.active_worker.resume()
            return
        job = self.jobs.get(job_id)
        if job is None:
            return
        if job_id not in self.pending_job_ids:
            self.pending_job_ids.append(job_id)
        self.log_panel.append_log("info", f"Queued '{job.source_label}' to start/resume (with destination scan).")
        self._pump_queue()

    def _on_pause_job(self, job_id: str) -> None:
        if self.active_worker and self.active_worker.job.id == job_id and self.active_worker.isRunning():
            self.active_worker.pause()

    def _on_cancel_job(self, job_id: str) -> None:
        if self.active_worker and self.active_worker.job.id == job_id and self.active_worker.isRunning():
            self.active_worker.cancel()

    def _on_remove_job(self, job_id: str) -> None:
        if self.active_worker and self.active_worker.job.id == job_id and self.active_worker.isRunning():
            return
        self.jobs.pop(job_id, None)
        self.storage.delete_job(job_id)
        ordered = sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)
        self.queue_panel.set_jobs(ordered)
        self._refresh_crash_banner()

    def _on_clear_completed(self) -> None:
        to_remove = [
            jid for jid, j in self.jobs.items()
            if j.status in (JobStatus.COMPLETED.value, JobStatus.CANCELLED.value)
        ]
        for jid in to_remove:
            self.jobs.pop(jid, None)
            self.storage.delete_job(jid)
        ordered = sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)
        self.queue_panel.set_jobs(ordered)

    def _resume_all_interrupted(self) -> None:
        count = 0
        for job in sorted(self.jobs.values(), key=lambda j: j.created_at):
            if job.status == JobStatus.INTERRUPTED.value:
                if job.id not in self.pending_job_ids:
                    self.pending_job_ids.append(job.id)
                    count += 1
        self.crash_banner.setVisible(False)
        if count:
            self.log_panel.append_log("info", f"Queued {count} interrupted job(s) for crash-recovery resume.")
            self._pump_queue()

    def _refresh_crash_banner(self) -> None:
        interrupted = [j for j in self.jobs.values() if j.status == JobStatus.INTERRUPTED.value]
        self.crash_banner.setVisible(len(interrupted) > 0)

    def closeEvent(self, event) -> None:
        if self.active_worker and self.active_worker.isRunning():
            ans = QMessageBox.question(
                self,
                "Offload In Progress",
                "An offload is currently running.\n\n"
                "Stop safely and save checkpoint so you can resume later by scanning destinations?",
            )
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            self.active_worker.cancel()
            self.active_worker.wait(5000)
        event.accept()
