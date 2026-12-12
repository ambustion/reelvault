"""Live Offload Queue and Job Card widgets with per-destination progress bars."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.drives import format_bytes
from core.engine import ProgressEvent
from core.models import DestinationJobState, DestStatus, JobStatus, OffloadJob


def _open_in_shell(path: str) -> None:
    p = Path(path)
    if not p.exists():
        return
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except Exception:
        pass


def _status_style(status: str) -> tuple[str, str]:
    palette = {
        JobStatus.QUEUED.value: ("#9a9284", "QUEUED"),
        JobStatus.SCANNING.value: ("#fbbf24", "SCANNING"),
        JobStatus.RUNNING.value: ("#f59e0b", "OFFLOADING"),
        JobStatus.VERIFYING.value: ("#2dd4bf", "VERIFYING"),
        JobStatus.POST_ACTIONS.value: ("#f4a261", "POST-SCRIPTS"),
        JobStatus.PAUSED.value: ("#f59e0b", "PAUSED"),
        JobStatus.INTERRUPTED.value: ("#f59e0b", "INTERRUPTED — RESUMABLE"),
        JobStatus.COMPLETED.value: ("#34d399", "VERIFIED ✓"),
        JobStatus.COMPLETED_WITH_ERRORS.value: ("#f59e0b", "COMPLETED W/ ERRORS"),
        JobStatus.PREFLIGHT_FAILED.value: ("#f87171", "DISK SPACE BLOCKED"),
        JobStatus.FAILED.value: ("#f87171", "FAILED"),
        JobStatus.CANCELLED.value: ("#9a9284", "CANCELLED"),
    }
    return palette.get(status, ("#9a9284", status.upper()))


class DestinationProgressRow(QWidget):
    def __init__(self, dest: DestinationJobState, total_bytes: int, total_files: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.dest_id = dest.dest_id

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(3)

        top = QHBoxLayout()
        self.label_lbl = QLabel(f"▸ {dest.label}")
        self.label_lbl.setStyleSheet("font-weight: 700; color: #faf6ee;")
        top.addWidget(self.label_lbl)

        self.path_lbl = QLabel(dest.resolved_root)
        self.path_lbl.setObjectName("CodeLabel")
        top.addWidget(self.path_lbl, 1)

        self.phase_lbl = QLabel("")
        self.phase_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #9a9284;")
        top.addWidget(self.phase_lbl)

        self.open_btn = QPushButton("Open")
        self.open_btn.setFixedHeight(22)
        self.open_btn.clicked.connect(lambda: _open_in_shell(self.path_lbl.text()))
        top.addWidget(self.open_btn)
        layout.addLayout(top)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(16)
        layout.addWidget(self.bar)

        self.detail_lbl = QLabel("")
        self.detail_lbl.setObjectName("MutedLabel")
        layout.addWidget(self.detail_lbl)

        self.update_from_state(dest, total_bytes, total_files)

    def update_from_state(
        self,
        dest: DestinationJobState,
        total_bytes: int,
        total_files: int,
        speed_bps: float = 0.0,
        current_file: str = "",
    ) -> None:
        self.path_lbl.setText(dest.resolved_root)
        self.open_btn.setEnabled(Path(dest.resolved_root).exists())

        st = dest.status
        state_prop = "copying"
        if st == DestStatus.VERIFYING.value:
            state_prop = "verifying"
        elif st == DestStatus.COMPLETED.value:
            state_prop = "completed"
        elif st in (DestStatus.FAILED.value, DestStatus.INSUFFICIENT_SPACE.value):
            state_prop = "failed"

        if self.bar.property("state") != state_prop:
            self.bar.setProperty("state", state_prop)
            self.bar.style().unpolish(self.bar)
            self.bar.style().polish(self.bar)

        # Compute progress percentage
        if st == DestStatus.COMPLETED.value:
            pct = 1000
        elif total_bytes > 0:
            if st == DestStatus.VERIFYING.value:
                pct = int(min(1000, (dest.bytes_verified / total_bytes) * 1000))
            else:
                pct = int(min(1000, (dest.bytes_copied / total_bytes) * 1000))
        else:
            pct = 1000 if st == DestStatus.COMPLETED.value else 0
        self.bar.setValue(pct)

        speed_txt = f" • {format_bytes(speed_bps)}/s" if speed_bps > 0 else ""
        self.phase_lbl.setText(f"{st.upper().replace('_', ' ')}{speed_txt}")

        parts = []
        if total_files > 0:
            parts.append(f"Copied {dest.files_copied}/{total_files}")
            parts.append(f"Verified {dest.files_verified}/{total_files}")
        if dest.files_skipped_existing > 0:
            if dest.files_skipped_via_mhl > 0:
                parts.append(
                    f"Resumed/Skipped {dest.files_skipped_existing} ({dest.files_skipped_via_mhl} via ASC MHL)"
                )
            else:
                parts.append(f"Resumed/Skipped {dest.files_skipped_existing}")
        if dest.mhl_v2_path:
            parts.append("ASC MHL v2 ✓")
        if dest.mhl_v1_path:
            parts.append("MHL v1.1 ✓")
        if current_file:
            parts.append(f"File: {current_file}")
        if dest.error_message:
            parts.append(f"ERROR: {dest.error_message}")
            self.detail_lbl.setStyleSheet("color: #f87171; font-size: 12px;")
        else:
            self.detail_lbl.setStyleSheet("color: #9a9284; font-size: 12px;")
        self.detail_lbl.setText("  |  ".join(parts))


class JobCardWidget(QFrame):
    resume_requested = Signal(str)
    pause_requested = Signal(str)
    cancel_requested = Signal(str)
    remove_requested = Signal(str)

    def __init__(self, job: OffloadJob, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.job_id = job.id
        self.setObjectName("JobCard")
        self._dest_rows: Dict[str, DestinationProgressRow] = {}
        self._report_html_path: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # Header row
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        self.title_lbl = QLabel("")
        self.title_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #faf6ee;")
        self.meta_lbl = QLabel("")
        self.meta_lbl.setObjectName("MutedLabel")
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.meta_lbl)
        header.addLayout(title_col, 1)

        self.status_pill = QLabel("")
        header.addWidget(self.status_pill)
        layout.addLayout(header)

        # Error callout (if preflight blocked or failed)
        self.error_lbl = QLabel("")
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setStyleSheet(
            "color: #fca5a5; background-color: #450a0a; border: 1px solid #991b1b; "
            "border-radius: 6px; padding: 6px 10px; font-size: 12px;"
        )
        self.error_lbl.setVisible(False)
        layout.addWidget(self.error_lbl)

        # Destination rows container
        self.dests_container = QVBoxLayout()
        self.dests_container.setSpacing(4)
        layout.addLayout(self.dests_container)

        # Footer buttons
        footer = QHBoxLayout()
        self.post_lbl = QLabel("")
        self.post_lbl.setObjectName("MutedLabel")
        footer.addWidget(self.post_lbl, 1)

        self.resume_btn = QPushButton("Start / Resume")
        self.resume_btn.setObjectName("PrimaryBtn")
        self.resume_btn.setFixedHeight(26)
        self.resume_btn.clicked.connect(lambda: self.resume_requested.emit(self.job_id))

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setFixedHeight(26)
        self.pause_btn.clicked.connect(lambda: self.pause_requested.emit(self.job_id))

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("DangerBtn")
        self.cancel_btn.setFixedHeight(26)
        self.cancel_btn.clicked.connect(lambda: self.cancel_requested.emit(self.job_id))

        self.report_btn = QPushButton("Open Report")
        self.report_btn.setFixedHeight(26)
        self.report_btn.clicked.connect(lambda: _open_in_shell(self._report_html_path))

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setFixedHeight(26)
        self.remove_btn.clicked.connect(lambda: self.remove_requested.emit(self.job_id))

        for b in (self.resume_btn, self.pause_btn, self.cancel_btn, self.report_btn, self.remove_btn):
            footer.addWidget(b)
        layout.addLayout(footer)

        self.update_job(job)

    def update_job(self, job: OffloadJob) -> None:
        self.title_lbl.setText(f"{job.source_label}   •   {job.project_name}")
        algos = " + ".join(a.upper() for a in job.hash_algorithms)
        conc = (
            "All Simultaneous"
            if job.max_concurrent_destinations == 0
            else (
                "Sequential (1x)"
                if job.max_concurrent_destinations == 1
                else f"Batch ({job.max_concurrent_destinations}x)"
            )
        )
        size_str = f"{format_bytes(job.total_bytes)} ({job.total_files} files)" if job.total_files else "Pending scan"
        self.meta_lbl.setText(
            f"Source: {job.source_path}  |  {size_str}  |  Hash: {algos}  |  "
            f"Verify: {job.verification_order}  |  Mode: {conc}"
        )

        color, text = _status_style(job.status)
        self.status_pill.setText(text)
        self.status_pill.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {color}; "
            f"background-color: {color}22; border: 1px solid {color}55; "
            f"border-radius: 999px; padding: 3px 10px;"
        )

        if job.error_message:
            self.error_lbl.setText(job.error_message)
            self.error_lbl.setVisible(True)
        else:
            self.error_lbl.setVisible(False)

        # Ensure destination rows match
        for d in job.destinations:
            if d.dest_id not in self._dest_rows:
                row = DestinationProgressRow(d, job.total_bytes, job.total_files)
                self._dest_rows[d.dest_id] = row
                self.dests_container.addWidget(row)
            else:
                self._dest_rows[d.dest_id].update_from_state(d, job.total_bytes, job.total_files)

        # Post-action summary
        if job.post_action_results:
            ok = sum(1 for r in job.post_action_results if r.exit_code == 0)
            self.post_lbl.setText(f"Post-Offload Actions: {ok}/{len(job.post_action_results)} succeeded")
        else:
            self.post_lbl.setText("")

        # Report path (prefer HTML)
        self._report_html_path = ""
        for d in job.destinations:
            for rp in d.report_paths:
                if rp.lower().endswith(".html") and Path(rp).exists():
                    self._report_html_path = rp
                    break
                if not self._report_html_path and Path(rp).exists():
                    self._report_html_path = rp

        is_active = job.status in (
            JobStatus.SCANNING.value,
            JobStatus.RUNNING.value,
            JobStatus.VERIFYING.value,
            JobStatus.POST_ACTIONS.value,
        )
        is_paused = job.status == JobStatus.PAUSED.value
        can_resume = job.status in (
            JobStatus.QUEUED.value,
            JobStatus.INTERRUPTED.value,
            JobStatus.CANCELLED.value,
            JobStatus.FAILED.value,
            JobStatus.PREFLIGHT_FAILED.value,
            JobStatus.COMPLETED_WITH_ERRORS.value,
            JobStatus.PAUSED.value,
        )

        self.resume_btn.setVisible(can_resume)
        self.resume_btn.setText(
            "Resume" if is_paused else (
                "Resume (Scan Dest)" if job.status in (
                    JobStatus.INTERRUPTED.value,
                    JobStatus.CANCELLED.value,
                    JobStatus.FAILED.value,
                    JobStatus.COMPLETED_WITH_ERRORS.value,
                ) else "Start Offload"
            )
        )
        self.pause_btn.setVisible(is_active)
        self.cancel_btn.setVisible(is_active or is_paused)
        self.report_btn.setVisible(bool(self._report_html_path))
        self.remove_btn.setEnabled(not is_active)

    def apply_progress(self, evt: ProgressEvent, job: OffloadJob) -> None:
        if evt.dest_id and evt.dest_id in self._dest_rows:
            for d in job.destinations:
                if d.dest_id == evt.dest_id:
                    self._dest_rows[evt.dest_id].update_from_state(
                        d,
                        job.total_bytes,
                        job.total_files,
                        speed_bps=evt.speed_bps,
                        current_file=evt.current_file,
                    )
                    break


class QueuePanel(QWidget):
    """Scrollable list of active, queued, interrupted, and completed offload jobs."""

    resume_job = Signal(str)
    pause_job = Signal(str)
    cancel_job = Signal(str)
    remove_job = Signal(str)
    clear_completed = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cards: Dict[str, JobCardWidget] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header = QHBoxLayout()
        lbl = QLabel("OFFLOAD QUEUE & HISTORY")
        lbl.setObjectName("SectionTitle")
        header.addWidget(lbl, 1)

        clear_btn = QPushButton("Clear Completed")
        clear_btn.setFixedHeight(26)
        clear_btn.clicked.connect(self.clear_completed.emit)
        header.addWidget(clear_btn)
        layout.addLayout(header)

        self._container = QWidget()
        self._cards_layout = QVBoxLayout(self._container)
        self._cards_layout.setContentsMargins(0, 0, 4, 0)
        self._cards_layout.setSpacing(10)

        self._empty_lbl = QLabel("Queue is empty — drop a camera card or folder above to begin verified offloading.")
        self._empty_lbl.setObjectName("MutedLabel")
        self._empty_lbl.setAlignment(Qt.AlignCenter)
        self._empty_lbl.setMinimumHeight(90)
        self._cards_layout.addWidget(self._empty_lbl)
        self._cards_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._container)
        layout.addWidget(scroll, 1)

    def set_jobs(self, jobs: List[OffloadJob]) -> None:
        # Remove cards no longer present
        keep_ids = {j.id for j in jobs}
        for jid in list(self._cards.keys()):
            if jid not in keep_ids:
                card = self._cards.pop(jid)
                self._cards_layout.removeWidget(card)
                card.deleteLater()

        # Add/update in order
        for idx, job in enumerate(jobs):
            if job.id in self._cards:
                self._cards[job.id].update_job(job)
            else:
                card = JobCardWidget(job)
                card.resume_requested.connect(self.resume_job.emit)
                card.pause_requested.connect(self.pause_job.emit)
                card.cancel_requested.connect(self.cancel_job.emit)
                card.remove_requested.connect(self.remove_job.emit)
                self._cards[job.id] = card
                self._cards_layout.insertWidget(idx, card)

        self._empty_lbl.setVisible(len(jobs) == 0)

    def upsert_job(self, job: OffloadJob) -> None:
        if job.id in self._cards:
            self._cards[job.id].update_job(job)
        else:
            card = JobCardWidget(job)
            card.resume_requested.connect(self.resume_job.emit)
            card.pause_requested.connect(self.pause_job.emit)
            card.cancel_requested.connect(self.cancel_job.emit)
            card.remove_requested.connect(self.remove_job.emit)
            self._cards[job.id] = card
            self._cards_layout.insertWidget(0, card)
        self._empty_lbl.setVisible(len(self._cards) == 0)

    def apply_progress(self, evt: ProgressEvent, job: OffloadJob) -> None:
        card = self._cards.get(evt.job_id)
        if card is not None:
            card.apply_progress(evt, job)
