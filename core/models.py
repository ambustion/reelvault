"""Data models for ReelVault DIT offloading application."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


EXACT_SOURCE_TEMPLATE = "{source_name}"
DEFAULT_CUSTOM_TEMPLATE = "{project}/{shoot_date}/{day}/{camera}_{roll}"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(prefix: str = "") -> str:
    uid = uuid.uuid4().hex[:12]
    return f"{prefix}_{uid}" if prefix else uid


class VerificationOrder(str, Enum):
    PER_FILE = "per_file"        # Verify each file immediately after copying it
    POST_DRIVE = "post_drive"    # Copy all files to destination(s), then verify all files
    SOURCE_ONLY = "source_only"  # Compute source hash during copy, skip destination readback


class JobStatus(str, Enum):
    QUEUED = "queued"
    SCANNING = "scanning"
    PREFLIGHT_FAILED = "preflight_failed"
    RUNNING = "running"
    VERIFYING = "verifying"
    POST_ACTIONS = "post_actions"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DestStatus(str, Enum):
    PENDING = "pending"
    SCANNING = "scanning"
    COPYING = "copying"
    VERIFYING = "verifying"
    WRITING_MHL = "writing_mhl"
    COMPLETED = "completed"
    FAILED = "failed"
    INSUFFICIENT_SPACE = "insufficient_space"
    CANCELLED = "cancelled"


class ActionTrigger(str, Enum):
    ON_SUCCESS = "on_success"
    ON_COMPLETE = "on_complete"
    ON_ERROR = "on_error"


class ActionScope(str, Enum):
    AFTER_ALL = "after_all"
    PER_DESTINATION = "per_destination"


@dataclass
class DestinationConfig:
    id: str = field(default_factory=lambda: new_id("dst"))
    label: str = "Primary Drive"
    path: str = ""
    enabled: bool = True
    folder_template_override: str = ""  # Empty = inherit project folder template
    min_free_gb: float = 1.0            # Minimum free space buffer to leave on disk

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DestinationConfig":
        return cls(
            id=data.get("id") or new_id("dst"),
            label=data.get("label", "Drive"),
            path=data.get("path", ""),
            enabled=bool(data.get("enabled", True)),
            folder_template_override=data.get("folder_template_override", ""),
            min_free_gb=float(data.get("min_free_gb", 1.0)),
        )


@dataclass
class PostActionConfig:
    id: str = field(default_factory=lambda: new_id("act"))
    name: str = "Post-Offload Script"
    enabled: bool = True
    script_path: str = ""
    interpreter: str = ""  # Empty = current Python executable for .py, or shell for others
    arguments: str = ""    # Extra CLI args (supports {manifest}, {project}, {source}, {dest})
    trigger: str = ActionTrigger.ON_SUCCESS.value
    scope: str = ActionScope.AFTER_ALL.value
    timeout_seconds: int = 300

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PostActionConfig":
        return cls(
            id=data.get("id") or new_id("act"),
            name=data.get("name", "Post-Offload Script"),
            enabled=bool(data.get("enabled", True)),
            script_path=data.get("script_path", ""),
            interpreter=data.get("interpreter", ""),
            arguments=data.get("arguments", ""),
            trigger=data.get("trigger", ActionTrigger.ON_SUCCESS.value),
            scope=data.get("scope", ActionScope.AFTER_ALL.value),
            timeout_seconds=int(data.get("timeout_seconds", 300)),
        )


@dataclass
class ProjectConfig:
    id: str = field(default_factory=lambda: new_id("prj"))
    name: str = "Untitled Shoot"
    code: str = "SHOOT"
    dit_name: str = ""
    location: str = ""
    default_day: str = "Day01"
    default_camera: str = "A"
    notes: str = ""

    # Folder naming template ONLY (never renames camera original files)
    # Default "{source_name}" copies the selected folder with its exact name.
    folder_template: str = EXACT_SOURCE_TEMPLATE

    # Hashing & verification
    primary_hash: str = "xxh64"
    secondary_hash: str = ""  # Empty = single hash; e.g. "md5" for dual-hash single pass
    verification_order: str = VerificationOrder.POST_DRIVE.value
    chunk_size_mb: int = 4

    # Destination concurrency: 0 = All simultaneous (single source read), 1 = Sequential, N = Batch of N
    max_concurrent_destinations: int = 0

    # Destinations
    destinations: List[DestinationConfig] = field(default_factory=list)

    # MHL options
    generate_ascmhl_v2: bool = True
    generate_legacy_mhl_v1: bool = False
    mhl_ignore_patterns: List[str] = field(
        default_factory=lambda: [".DS_Store", "Thumbs.db", "desktop.ini", "*.rvpart"]
    )

    # Reports & notifications
    export_reports: bool = True
    report_formats: List[str] = field(default_factory=lambda: ["html", "csv", "json"])
    sound_alerts: bool = True

    # Resume / crash recovery
    resume_scan_destination: bool = True
    verify_existing_ascmhl: bool = True

    # Post-offload actions
    post_actions: List[PostActionConfig] = field(default_factory=list)

    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def hash_algorithms(self) -> List[str]:
        algos = [self.primary_hash]
        if self.secondary_hash and self.secondary_hash != self.primary_hash:
            algos.append(self.secondary_hash)
        return algos

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["destinations"] = [dst.to_dict() for dst in self.destinations]
        d["post_actions"] = [act.to_dict() for act in self.post_actions]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProjectConfig":
        return cls(
            id=data.get("id") or new_id("prj"),
            name=data.get("name", "Untitled Shoot"),
            code=data.get("code", "SHOOT"),
            dit_name=data.get("dit_name", ""),
            location=data.get("location", ""),
            default_day=data.get("default_day", "Day01"),
            default_camera=data.get("default_camera", "A"),
            notes=data.get("notes", ""),
            folder_template=data.get("folder_template", EXACT_SOURCE_TEMPLATE),
            primary_hash=data.get("primary_hash", "xxh64"),
            secondary_hash=data.get("secondary_hash", ""),
            verification_order=data.get(
                "verification_order", VerificationOrder.POST_DRIVE.value
            ),
            chunk_size_mb=int(data.get("chunk_size_mb", 4)),
            max_concurrent_destinations=int(data.get("max_concurrent_destinations", 0)),
            destinations=[
                DestinationConfig.from_dict(x) for x in data.get("destinations", [])
            ],
            generate_ascmhl_v2=bool(data.get("generate_ascmhl_v2", True)),
            generate_legacy_mhl_v1=bool(data.get("generate_legacy_mhl_v1", False)),
            mhl_ignore_patterns=list(
                data.get(
                    "mhl_ignore_patterns",
                    [".DS_Store", "Thumbs.db", "desktop.ini", "*.rvpart"],
                )
            ),
            export_reports=bool(data.get("export_reports", True)),
            report_formats=list(data.get("report_formats", ["html", "csv", "json"])),
            sound_alerts=bool(data.get("sound_alerts", True)),
            resume_scan_destination=bool(data.get("resume_scan_destination", True)),
            verify_existing_ascmhl=bool(data.get("verify_existing_ascmhl", True)),
            post_actions=[
                PostActionConfig.from_dict(x) for x in data.get("post_actions", [])
            ],
            created_at=data.get("created_at") or utc_now_iso(),
            updated_at=data.get("updated_at") or utc_now_iso(),
        )


@dataclass
class FileEntry:
    rel_path: str  # POSIX-style relative path (forward slashes)
    size: int
    mtime: float
    source_hashes: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FileEntry":
        return cls(
            rel_path=data["rel_path"],
            size=int(data["size"]),
            mtime=float(data.get("mtime", 0.0)),
            source_hashes=dict(data.get("source_hashes", {})),
        )


@dataclass
class DestinationJobState:
    dest_id: str
    label: str
    base_path: str
    resolved_root: str
    min_free_gb: float = 1.0
    status: str = DestStatus.PENDING.value
    bytes_needed: int = 0
    bytes_free_at_preflight: int = 0
    bytes_copied: int = 0
    bytes_verified: int = 0
    files_copied: int = 0
    files_verified: int = 0
    files_skipped_existing: int = 0
    files_skipped_via_mhl: int = 0
    # rel_path -> {algo: hex_digest}
    verified_hashes: Dict[str, Dict[str, str]] = field(default_factory=dict)
    # rel_path -> error message
    failed_files: Dict[str, str] = field(default_factory=dict)
    mhl_v2_path: str = ""
    mhl_v1_path: str = ""
    report_paths: List[str] = field(default_factory=list)
    started_at: str = ""
    completed_at: str = ""
    error_message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DestinationJobState":
        return cls(
            dest_id=data["dest_id"],
            label=data.get("label", "Destination"),
            base_path=data.get("base_path", ""),
            resolved_root=data.get("resolved_root", ""),
            min_free_gb=float(data.get("min_free_gb", 1.0)),
            status=data.get("status", DestStatus.PENDING.value),
            bytes_needed=int(data.get("bytes_needed", 0)),
            bytes_free_at_preflight=int(data.get("bytes_free_at_preflight", 0)),
            bytes_copied=int(data.get("bytes_copied", 0)),
            bytes_verified=int(data.get("bytes_verified", 0)),
            files_copied=int(data.get("files_copied", 0)),
            files_verified=int(data.get("files_verified", 0)),
            files_skipped_existing=int(data.get("files_skipped_existing", 0)),
            files_skipped_via_mhl=int(data.get("files_skipped_via_mhl", 0)),
            verified_hashes=dict(data.get("verified_hashes", {})),
            failed_files=dict(data.get("failed_files", {})),
            mhl_v2_path=data.get("mhl_v2_path", ""),
            mhl_v1_path=data.get("mhl_v1_path", ""),
            report_paths=list(data.get("report_paths", [])),
            started_at=data.get("started_at", ""),
            completed_at=data.get("completed_at", ""),
            error_message=data.get("error_message", ""),
        )


@dataclass
class PostActionResult:
    action_id: str
    action_name: str
    script_path: str
    scope: str
    target_destination: str = ""
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    ran_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PostActionResult":
        return cls(**data)


@dataclass
class OffloadJob:
    id: str = field(default_factory=lambda: new_id("job"))
    project_id: str = ""
    project_name: str = ""
    source_path: str = ""
    source_label: str = ""
    metadata: Dict[str, str] = field(default_factory=dict)

    # Snapshot of settings active for this job so crash-resume stays consistent
    hash_algorithms: List[str] = field(default_factory=lambda: ["xxh64"])
    verification_order: str = VerificationOrder.POST_DRIVE.value
    max_concurrent_destinations: int = 0
    chunk_size_mb: int = 4
    generate_ascmhl_v2: bool = True
    generate_legacy_mhl_v1: bool = False
    mhl_ignore_patterns: List[str] = field(default_factory=list)
    export_reports: bool = True
    report_formats: List[str] = field(default_factory=lambda: ["html", "csv", "json"])
    dit_name: str = ""
    location: str = ""
    notes: str = ""

    status: str = JobStatus.QUEUED.value
    total_files: int = 0
    total_bytes: int = 0
    files: List[FileEntry] = field(default_factory=list)
    destinations: List[DestinationJobState] = field(default_factory=list)
    post_action_results: List[PostActionResult] = field(default_factory=list)

    created_at: str = field(default_factory=utc_now_iso)
    started_at: str = ""
    completed_at: str = ""
    error_message: str = ""
    resumed_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["files"] = [f.to_dict() for f in self.files]
        d["destinations"] = [dst.to_dict() for dst in self.destinations]
        d["post_action_results"] = [r.to_dict() for r in self.post_action_results]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OffloadJob":
        return cls(
            id=data.get("id") or new_id("job"),
            project_id=data.get("project_id", ""),
            project_name=data.get("project_name", ""),
            source_path=data.get("source_path", ""),
            source_label=data.get("source_label", ""),
            metadata=dict(data.get("metadata", {})),
            hash_algorithms=list(data.get("hash_algorithms", ["xxh64"])),
            verification_order=data.get(
                "verification_order", VerificationOrder.POST_DRIVE.value
            ),
            max_concurrent_destinations=int(data.get("max_concurrent_destinations", 0)),
            chunk_size_mb=int(data.get("chunk_size_mb", 4)),
            generate_ascmhl_v2=bool(data.get("generate_ascmhl_v2", True)),
            generate_legacy_mhl_v1=bool(data.get("generate_legacy_mhl_v1", False)),
            mhl_ignore_patterns=list(data.get("mhl_ignore_patterns", [])),
            export_reports=bool(data.get("export_reports", True)),
            report_formats=list(data.get("report_formats", ["html", "csv", "json"])),
            dit_name=data.get("dit_name", ""),
            location=data.get("location", ""),
            notes=data.get("notes", ""),
            status=data.get("status", JobStatus.QUEUED.value),
            total_files=int(data.get("total_files", 0)),
            total_bytes=int(data.get("total_bytes", 0)),
            files=[FileEntry.from_dict(x) for x in data.get("files", [])],
            destinations=[
                DestinationJobState.from_dict(x) for x in data.get("destinations", [])
            ],
            post_action_results=[
                PostActionResult.from_dict(x)
                for x in data.get("post_action_results", [])
            ],
            created_at=data.get("created_at") or utc_now_iso(),
            started_at=data.get("started_at", ""),
            completed_at=data.get("completed_at", ""),
            error_message=data.get("error_message", ""),
            resumed_count=int(data.get("resumed_count", 0)),
        )


@dataclass
class RecentSourceEntry:
    path: str
    label: str
    drive_letter: str = ""
    volume_label: str = ""
    last_seen: str = field(default_factory=utc_now_iso)
    last_transferred: str = ""
    last_project_id: str = ""
    last_project_name: str = ""
    last_status: str = ""
    total_bytes: int = 0
    total_files: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RecentSourceEntry":
        return cls(
            path=data.get("path", ""),
            label=data.get("label", ""),
            drive_letter=data.get("drive_letter", ""),
            volume_label=data.get("volume_label", ""),
            last_seen=data.get("last_seen") or utc_now_iso(),
            last_transferred=data.get("last_transferred", ""),
            last_project_id=data.get("last_project_id", ""),
            last_project_name=data.get("last_project_name", ""),
            last_status=data.get("last_status", ""),
            total_bytes=int(data.get("total_bytes", 0)),
            total_files=int(data.get("total_files", 0)),
        )
