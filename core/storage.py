"""Crash-safe JSON persistence for projects, recent drives, settings, and offload jobs."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.models import (
    JobStatus,
    OffloadJob,
    ProjectConfig,
    RecentSourceEntry,
    utc_now_iso,
)


def atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON atomically via a temporary file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def safe_read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


class AppStorage:
    """Manages persistent application state under a data directory."""

    ACTIVE_CRASH_STATES = {
        JobStatus.SCANNING.value,
        JobStatus.RUNNING.value,
        JobStatus.VERIFYING.value,
        JobStatus.POST_ACTIONS.value,
    }

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.jobs_dir = self.data_dir / "jobs"
        self.manifests_dir = self.data_dir / "manifests"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.manifests_dir.mkdir(parents=True, exist_ok=True)

        self.projects_file = self.data_dir / "projects.json"
        self.recent_file = self.data_dir / "recent_sources.json"
        self.settings_file = self.data_dir / "settings.json"
        self._lock = threading.RLock()

    # ----- Settings -----

    def load_settings(self) -> Dict[str, Any]:
        with self._lock:
            return safe_read_json(self.settings_file, {"active_project_id": ""})

    def save_settings(self, settings: Dict[str, Any]) -> None:
        with self._lock:
            atomic_write_json(self.settings_file, settings)

    # ----- Projects -----

    def load_projects(self) -> List[ProjectConfig]:
        with self._lock:
            raw = safe_read_json(self.projects_file, [])
            projects = [ProjectConfig.from_dict(item) for item in raw]
            if not projects:
                default_project = ProjectConfig(
                    name="Default Production",
                    code="PROD",
                    dit_name=os.environ.get("USERNAME", "DIT"),
                )
                projects = [default_project]
                self.save_projects(projects)
            return projects

    def save_projects(self, projects: List[ProjectConfig]) -> None:
        with self._lock:
            payload = [p.to_dict() for p in projects]
            atomic_write_json(self.projects_file, payload)

    def upsert_project(self, project: ProjectConfig) -> List[ProjectConfig]:
        with self._lock:
            project.updated_at = utc_now_iso()
            projects = self.load_projects()
            replaced = False
            for idx, existing in enumerate(projects):
                if existing.id == project.id:
                    projects[idx] = project
                    replaced = True
                    break
            if not replaced:
                projects.append(project)
            self.save_projects(projects)
            return projects

    def delete_project(self, project_id: str) -> List[ProjectConfig]:
        with self._lock:
            projects = [p for p in self.load_projects() if p.id != project_id]
            if not projects:
                projects = [ProjectConfig(name="Default Production", code="PROD")]
            self.save_projects(projects)
            return projects

    # ----- Recent Sources / Drives -----

    def load_recent_sources(self) -> List[RecentSourceEntry]:
        with self._lock:
            raw = safe_read_json(self.recent_file, [])
            entries = [RecentSourceEntry.from_dict(x) for x in raw]
            entries.sort(key=lambda e: e.last_transferred or e.last_seen, reverse=True)
            return entries

    def record_recent_source(self, entry: RecentSourceEntry, max_entries: int = 30) -> List[RecentSourceEntry]:
        with self._lock:
            entries = self.load_recent_sources()
            norm_path = os.path.normcase(os.path.normpath(entry.path))
            filtered = [
                e for e in entries
                if os.path.normcase(os.path.normpath(e.path)) != norm_path
            ]
            filtered.insert(0, entry)
            filtered = filtered[:max_entries]
            atomic_write_json(self.recent_file, [e.to_dict() for e in filtered])
            return filtered

    # ----- Crash-Safe Offload Jobs -----

    def job_path(self, job_id: str) -> Path:
        return self.jobs_dir / f"{job_id}.json"

    def save_job(self, job: OffloadJob) -> None:
        with self._lock:
            atomic_write_json(self.job_path(job.id), job.to_dict())

    def load_job(self, job_id: str) -> Optional[OffloadJob]:
        with self._lock:
            data = safe_read_json(self.job_path(job_id), None)
            if not data:
                return None
            return OffloadJob.from_dict(data)

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            path = self.job_path(job_id)
            if path.exists():
                path.unlink()

    def load_all_jobs(self, mark_crashed_as_interrupted: bool = False) -> List[OffloadJob]:
        with self._lock:
            jobs: List[OffloadJob] = []
            for path in sorted(self.jobs_dir.glob("*.json"), reverse=True):
                data = safe_read_json(path, None)
                if not data:
                    continue
                job = OffloadJob.from_dict(data)
                if mark_crashed_as_interrupted and job.status in self.ACTIVE_CRASH_STATES:
                    job.status = JobStatus.INTERRUPTED.value
                    job.error_message = (
                        "Session was interrupted before completion. "
                        "Click Resume to scan destination(s) and continue safely."
                    )
                    self.save_job(job)
                jobs.append(job)
            jobs.sort(key=lambda j: j.created_at, reverse=True)
            return jobs
