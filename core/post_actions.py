"""Post-offload script execution (Python / DaVinci Resolve / custom shell hooks)."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, List, Optional

from core.models import (
    ActionScope,
    ActionTrigger,
    DestinationJobState,
    DestStatus,
    JobStatus,
    OffloadJob,
    PostActionConfig,
    PostActionResult,
)


def write_action_manifest(job: OffloadJob, manifests_dir: Path, target_dest: Optional[DestinationJobState] = None) -> Path:
    """Write a rich JSON manifest file consumed by post-offload Python scripts."""
    manifests_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"_{target_dest.dest_id}" if target_dest else ""
    manifest_path = manifests_dir / f"{job.id}{suffix}_manifest.json"

    destinations_payload = []
    for d in job.destinations:
        if target_dest is not None and d.dest_id != target_dest.dest_id:
            continue
        destinations_payload.append(
            {
                "dest_id": d.dest_id,
                "label": d.label,
                "base_path": d.base_path,
                "resolved_root": d.resolved_root,
                "status": d.status,
                "files_verified": d.files_verified,
                "bytes_verified": d.bytes_verified,
                "mhl_v2_path": d.mhl_v2_path,
                "mhl_v1_path": d.mhl_v1_path,
                "report_paths": d.report_paths,
                "failed_files": d.failed_files,
            }
        )

    payload = {
        "reelvault_manifest_version": "1.0",
        "job_id": job.id,
        "status": job.status,
        "project": {
            "id": job.project_id,
            "name": job.project_name,
            "dit_name": job.dit_name,
            "location": job.location,
            "notes": job.notes,
        },
        "source": {
            "path": job.source_path,
            "label": job.source_label,
            "total_files": job.total_files,
            "total_bytes": job.total_bytes,
        },
        "metadata": job.metadata,
        "hash_algorithms": job.hash_algorithms,
        "verification_order": job.verification_order,
        "destinations": destinations_payload,
        "files": [
            {
                "rel_path": fe.rel_path,
                "size": fe.size,
                "source_hashes": fe.source_hashes,
            }
            for fe in job.files
        ],
    }

    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest_path


def _should_trigger(trigger: str, succeeded: bool) -> bool:
    if trigger == ActionTrigger.ON_COMPLETE.value:
        return True
    if trigger == ActionTrigger.ON_SUCCESS.value:
        return succeeded
    if trigger == ActionTrigger.ON_ERROR.value:
        return not succeeded
    return False


def _build_command(
    action: PostActionConfig,
    manifest_path: Path,
    job: OffloadJob,
    dest_root: str,
) -> List[str]:
    script = action.script_path.strip()
    interp = action.interpreter.strip()
    is_python = script.lower().endswith(".py")

    cmd: List[str] = []
    if interp:
        cmd.append(interp)
    elif is_python:
        cmd.append(sys.executable)

    cmd.append(script)

    # Always supply --manifest <path> for Python scripts unless user already put {manifest}
    raw_args = action.arguments.strip()
    replacements = {
        "{manifest}": str(manifest_path),
        "{project}": job.project_name,
        "{source}": job.source_path,
        "{dest}": dest_root,
        "{roll}": job.metadata.get("roll", ""),
        "{camera}": job.metadata.get("camera", ""),
        "{day}": job.metadata.get("day", ""),
        "{shoot_date}": job.metadata.get("shoot_date", ""),
    }

    if raw_args:
        expanded = raw_args
        for token, val in replacements.items():
            expanded = expanded.replace(token, val)
        cmd.extend(shlex.split(expanded, posix=(os.name != "nt")))
        if is_python and "{manifest}" not in raw_args:
            cmd.extend(["--manifest", str(manifest_path)])
    elif is_python:
        cmd.extend(["--manifest", str(manifest_path)])

    return cmd


def run_post_actions(
    job: OffloadJob,
    actions: List[PostActionConfig],
    manifests_dir: Path,
    scope: str = ActionScope.AFTER_ALL.value,
    target_dest: Optional[DestinationJobState] = None,
    log_callback: Optional[Callable[[str, str], None]] = None,
) -> List[PostActionResult]:
    """Execute matching post-offload actions for a job or single destination."""
    results: List[PostActionResult] = []
    enabled_actions = [a for a in actions if a.enabled and a.scope == scope and a.script_path.strip()]
    if not enabled_actions:
        return results

    if target_dest is not None:
        succeeded = target_dest.status == DestStatus.COMPLETED.value
        dest_root = target_dest.resolved_root
    else:
        succeeded = job.status == JobStatus.COMPLETED.value
        completed_dests = [d.resolved_root for d in job.destinations if d.status == DestStatus.COMPLETED.value]
        dest_root = completed_dests[0] if completed_dests else (job.destinations[0].resolved_root if job.destinations else "")

    manifest_path = write_action_manifest(job, manifests_dir, target_dest=target_dest)

    for action in enabled_actions:
        if not _should_trigger(action.trigger, succeeded):
            continue

        script_path = Path(action.script_path)
        if not script_path.exists():
            msg = f"Post-offload script not found: {script_path}"
            if log_callback:
                log_callback("error", msg)
            results.append(
                PostActionResult(
                    action_id=action.id,
                    action_name=action.name,
                    script_path=action.script_path,
                    scope=scope,
                    target_destination=dest_root,
                    exit_code=-1,
                    stderr=msg,
                )
            )
            continue

        cmd = _build_command(action, manifest_path, job, dest_root)
        env = os.environ.copy()
        env["REELVAULT_MANIFEST"] = str(manifest_path)
        env["REELVAULT_JOB_ID"] = job.id
        env["REELVAULT_PROJECT"] = job.project_name
        env["REELVAULT_SOURCE"] = job.source_path
        env["REELVAULT_DEST"] = dest_root
        env["REELVAULT_DESTINATIONS"] = os.pathsep.join(d.resolved_root for d in job.destinations)
        env["REELVAULT_STATUS"] = job.status
        env["REELVAULT_ROLL"] = job.metadata.get("roll", "")
        env["REELVAULT_CAMERA"] = job.metadata.get("camera", "")
        env["REELVAULT_DAY"] = job.metadata.get("day", "")

        if log_callback:
            log_callback("info", f"Running post-offload action '{action.name}': {' '.join(cmd)}")

        t0 = time.monotonic()
        try:
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                env=env,
                timeout=max(5, action.timeout_seconds),
                creationflags=creationflags,
            )
            dur = time.monotonic() - t0
            res = PostActionResult(
                action_id=action.id,
                action_name=action.name,
                script_path=action.script_path,
                scope=scope,
                target_destination=dest_root,
                exit_code=proc.returncode,
                stdout=proc.stdout or "",
                stderr=proc.stderr or "",
                duration_seconds=dur,
            )
            if log_callback:
                if proc.stdout.strip():
                    for line in proc.stdout.strip().splitlines():
                        log_callback("info", f"  [{action.name}] {line}")
                if proc.stderr.strip():
                    for line in proc.stderr.strip().splitlines():
                        log_callback("warning" if proc.returncode == 0 else "error", f"  [{action.name}] {line}")
                level = "success" if proc.returncode == 0 else "error"
                log_callback(level, f"Post-action '{action.name}' finished with exit code {proc.returncode} ({dur:.1f}s)")
            results.append(res)
        except subprocess.TimeoutExpired:
            dur = time.monotonic() - t0
            msg = f"Post-action '{action.name}' timed out after {action.timeout_seconds}s"
            if log_callback:
                log_callback("error", msg)
            results.append(
                PostActionResult(
                    action_id=action.id,
                    action_name=action.name,
                    script_path=action.script_path,
                    scope=scope,
                    target_destination=dest_root,
                    exit_code=-2,
                    stderr=msg,
                    duration_seconds=dur,
                )
            )
        except Exception as exc:
            dur = time.monotonic() - t0
            msg = f"Post-action '{action.name}' failed to launch: {exc}"
            if log_callback:
                log_callback("error", msg)
            results.append(
                PostActionResult(
                    action_id=action.id,
                    action_name=action.name,
                    script_path=action.script_path,
                    scope=scope,
                    target_destination=dest_root,
                    exit_code=-3,
                    stderr=msg,
                    duration_seconds=dur,
                )
            )

    return results
