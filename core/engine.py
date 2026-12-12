"""Multi-destination DIT offload & verification engine with crash-resume scanning."""

from __future__ import annotations

import fnmatch
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from core.drives import find_existing_anchor, format_bytes, get_disk_usage_for_destination
from core.hashing import MultiHasher, hash_file
from core.mhl import AscmhlManifestData, read_ascmhl_v2, write_ascmhl_v2, write_legacy_mhl_v1
from core.models import (
    ActionScope,
    DestinationJobState,
    DestStatus,
    FileEntry,
    JobStatus,
    OffloadJob,
    PostActionConfig,
    ProjectConfig,
    VerificationOrder,
    utc_now_iso,
)
from core.post_actions import run_post_actions
from core.reports import generate_reports
from core.storage import AppStorage
from core.templates import build_source_metadata, resolve_destination_folder

TEMP_SUFFIX = ".rvpart"
SKIP_SYSTEM_DIRS = {"system volume information", "$recycle.bin", ".spotlight-v100", ".trashes", ".fseventsd"}


@dataclass
class ProgressEvent:
    job_id: str
    phase: str                  # "scanning", "preflight", "copying", "verifying", "mhl", "post_actions", "done"
    dest_id: str = ""
    current_file: str = ""
    dest_bytes_done: int = 0
    dest_bytes_total: int = 0
    speed_bps: float = 0.0
    message: str = ""


class OffloadCancelled(Exception):
    pass


class OffloadEngine:
    """Executes verified multi-destination offloads with crash-recovery scanning."""

    def __init__(
        self,
        storage: AppStorage,
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
        on_job_updated: Optional[Callable[[OffloadJob], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
    ):
        self.storage = storage
        self.on_progress = on_progress
        self.on_job_updated = on_job_updated
        self.on_log = on_log

    # ----- Helpers -----

    def _log(self, level: str, message: str) -> None:
        if self.on_log:
            self.on_log(level, message)

    def _emit_progress(self, evt: ProgressEvent) -> None:
        if self.on_progress:
            self.on_progress(evt)

    def _save_and_notify(self, job: OffloadJob) -> None:
        self.storage.save_job(job)
        if self.on_job_updated:
            self.on_job_updated(job)

    @staticmethod
    def _is_ignored(rel_posix: str, name: str, patterns: List[str]) -> bool:
        if name.endswith(TEMP_SUFFIX):
            return True
        for pat in patterns:
            if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
                return True
        return False

    @staticmethod
    def _wait_if_paused(pause_event: threading.Event, cancel_event: threading.Event) -> None:
        while pause_event.is_set():
            if cancel_event.is_set():
                raise OffloadCancelled()
            time.sleep(0.1)
        if cancel_event.is_set():
            raise OffloadCancelled()

    # ----- Job Factory -----

    def create_job(
        self,
        project: ProjectConfig,
        source_path: str | Path,
        metadata_overrides: Optional[Dict[str, str]] = None,
    ) -> OffloadJob:
        """Create and persist a queued OffloadJob from a ProjectConfig and source folder/drive."""
        src = Path(source_path)
        meta = build_source_metadata(src, project, overrides=metadata_overrides)
        enabled_dests = [d for d in project.destinations if d.enabled and d.path.strip()]

        dest_states: List[DestinationJobState] = []
        for dst in enabled_dests:
            template = dst.folder_template_override.strip() or project.folder_template
            resolved = resolve_destination_folder(dst.path, template, meta)
            dest_states.append(
                DestinationJobState(
                    dest_id=dst.id,
                    label=dst.label,
                    base_path=dst.path,
                    resolved_root=str(resolved),
                    min_free_gb=dst.min_free_gb,
                )
            )

        job = OffloadJob(
            project_id=project.id,
            project_name=project.name,
            source_path=str(src),
            source_label=meta.get("source_name") or src.name or str(src),
            metadata=meta,
            hash_algorithms=project.hash_algorithms(),
            verification_order=project.verification_order,
            max_concurrent_destinations=project.max_concurrent_destinations,
            chunk_size_mb=max(1, project.chunk_size_mb),
            generate_ascmhl_v2=project.generate_ascmhl_v2,
            generate_legacy_mhl_v1=project.generate_legacy_mhl_v1,
            mhl_ignore_patterns=list(project.mhl_ignore_patterns),
            export_reports=project.export_reports,
            report_formats=list(project.report_formats),
            dit_name=project.dit_name,
            location=project.location,
            notes=project.notes,
            destinations=dest_states,
        )
        self._save_and_notify(job)
        return job

    # ----- Source Scanning -----

    def scan_source(self, job: OffloadJob, cancel_event: threading.Event) -> List[FileEntry]:
        """Recursively scan the source folder or drive, preserving prior cached source hashes."""
        src = Path(job.source_path)
        if not src.exists():
            raise FileNotFoundError(f"Source path not found: {src}")

        existing_hashes = {f.rel_path: f.source_hashes for f in job.files if f.source_hashes}
        entries: List[FileEntry] = []

        if src.is_file():
            st = src.stat()
            entries.append(
                FileEntry(
                    rel_path=src.name,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    source_hashes=dict(existing_hashes.get(src.name, {})),
                )
            )
        else:
            for root, dirs, files in os.walk(src):
                if cancel_event.is_set():
                    raise OffloadCancelled()
                dirs[:] = sorted(
                    d for d in dirs
                    if d.lower() not in SKIP_SYSTEM_DIRS and d.lower() != "ascmhl"
                )
                files.sort()
                for fname in files:
                    full = Path(root) / fname
                    rel_posix = full.relative_to(src).as_posix()
                    if self._is_ignored(rel_posix, fname, job.mhl_ignore_patterns):
                        continue
                    try:
                        st = full.stat()
                    except OSError as exc:
                        self._log("warning", f"Skipping unreadable source file {rel_posix}: {exc}")
                        continue
                    entries.append(
                        FileEntry(
                            rel_path=rel_posix,
                            size=st.st_size,
                            mtime=st.st_mtime,
                            source_hashes=dict(existing_hashes.get(rel_posix, {})),
                        )
                    )

        job.files = entries
        job.total_files = len(entries)
        job.total_bytes = sum(e.size for e in entries)
        return entries

    # ----- Destination Scan for Crash Recovery / Resume -----

    def _source_file_path(self, job: OffloadJob, rel_posix: str) -> Path:
        src = Path(job.source_path)
        if src.is_file():
            return src
        return src.joinpath(*rel_posix.split("/"))

    @staticmethod
    def _dest_file_path(dest_root: str | Path, rel_posix: str) -> Path:
        return Path(dest_root).joinpath(*rel_posix.split("/"))

    def scan_destination_for_resume(
        self,
        job: OffloadJob,
        dest: DestinationJobState,
        chunk_size: int,
        pause_event: threading.Event,
        cancel_event: threading.Event,
        verify_existing_ascmhl: bool = True,
    ) -> Tuple[List[FileEntry], int]:
        """Scan destination root to recover after a crash or interrupted transfer.

        - Removes stale `.rvpart` temp files.
        - When `verify_existing_ascmhl` is enabled and a valid ASC MHL v2.0 chain exists,
          validates the chain's C4 IDs and skips re-hashing files whose size, timestamp,
          and required algorithms match the verified manifest.
        - Otherwise verifies existing files whose size matches the source by hashing
          destination (and source if not yet cached) with all required algorithms.
        - Returns (files_still_needed, bytes_still_needed).
        """
        dest.status = DestStatus.SCANNING.value
        self._emit_progress(
            ProgressEvent(
                job_id=job.id,
                phase="scanning",
                dest_id=dest.dest_id,
                message=f"Scanning {dest.label} for existing verified files...",
            )
        )

        root = Path(dest.resolved_root)
        # Clean up any leftover .rvpart temp files from prior crash
        if root.exists():
            cleaned = 0
            for r, _dirs, fnames in os.walk(root):
                for fn in fnames:
                    if fn.endswith(TEMP_SUFFIX):
                        try:
                            (Path(r) / fn).unlink()
                            cleaned += 1
                        except OSError:
                            pass
            if cleaned:
                self._log("info", f"[{dest.label}] Cleaned {cleaned} incomplete partial file(s) from prior session.")

        # Load & validate any existing ASC MHL v2.0 manifest on the destination
        mhl_data: Optional[AscmhlManifestData] = None
        if verify_existing_ascmhl and root.exists():
            mhl_data = read_ascmhl_v2(root)
            if mhl_data.exists:
                if mhl_data.chain_valid and mhl_data.files:
                    self._log(
                        "info",
                        f"[{dest.label}] Validated existing ASC MHL v2.0 manifest "
                        f"({mhl_data.generations_loaded} generation(s), {len(mhl_data.files)} file record(s)).",
                    )
                else:
                    for warn in mhl_data.warnings:
                        self._log(
                            "warning",
                            f"[{dest.label}] {warn} Falling back to live checksum verification.",
                        )

        algos = job.hash_algorithms
        needed_files: List[FileEntry] = []
        bytes_needed = 0
        skipped_count = 0
        mhl_skipped_count = 0
        already_verified_bytes = 0
        verified_map: Dict[str, Dict[str, str]] = {}

        for fe in job.files:
            self._wait_if_paused(pause_event, cancel_event)
            target = self._dest_file_path(root, fe.rel_path)

            if not target.exists():
                needed_files.append(fe)
                bytes_needed += fe.size
                continue

            try:
                dst_stat = target.stat()
                dst_size = dst_stat.st_size
                dst_mtime = dst_stat.st_mtime
            except OSError:
                needed_files.append(fe)
                bytes_needed += fe.size
                continue

            if dst_size != fe.size:
                # Partial or outdated file — overwrite safely
                self._log(
                    "warning",
                    f"[{dest.label}] Size mismatch on existing {fe.rel_path} "
                    f"({dst_size} vs {fe.size} B) — will re-copy.",
                )
                needed_files.append(fe)
                bytes_needed += max(0, fe.size - dst_size)
                continue

            # Fast-path: check verified ASC MHL v2.0 manifest before re-hashing
            if mhl_data is not None and mhl_data.chain_valid:
                mhl_rec = mhl_data.files.get(fe.rel_path)
                if (
                    mhl_rec is not None
                    and mhl_rec.size == dst_size
                    and mhl_rec.mtime is not None
                    and abs(dst_mtime - mhl_rec.mtime) <= 2.5
                    and fe.mtime <= (mhl_rec.mtime + 2.5)
                    and all(mhl_rec.hashes.get(a) for a in algos)
                    and all(
                        fe.source_hashes[a].lower() == mhl_rec.hashes[a].lower()
                        for a in algos
                        if a in fe.source_hashes
                    )
                ):
                    skipped_count += 1
                    mhl_skipped_count += 1
                    already_verified_bytes += fe.size
                    verified_map[fe.rel_path] = {a: mhl_rec.hashes[a] for a in algos}
                    continue

            # Size matches! Verify cryptographic/xxhash checksums to safely skip copying
            self._emit_progress(
                ProgressEvent(
                    job_id=job.id,
                    phase="scanning",
                    dest_id=dest.dest_id,
                    current_file=fe.rel_path,
                    message=f"Verifying existing file on {dest.label}: {fe.rel_path}",
                )
            )
            try:
                # Ensure source hashes exist for all requested algorithms
                missing_src_algos = [a for a in algos if a not in fe.source_hashes]
                if missing_src_algos:
                    src_file = self._source_file_path(job, fe.rel_path)
                    computed_src = hash_file(
                        src_file,
                        missing_src_algos,
                        chunk_size=chunk_size,
                        cancel_check=cancel_event.is_set,
                    )
                    fe.source_hashes.update(computed_src)

                dst_hashes = hash_file(
                    target,
                    algos,
                    chunk_size=chunk_size,
                    cancel_check=cancel_event.is_set,
                )
            except InterruptedError:
                raise OffloadCancelled()
            except OSError as exc:
                self._log("warning", f"[{dest.label}] Could not hash existing {fe.rel_path}: {exc} — will re-copy.")
                needed_files.append(fe)
                bytes_needed += fe.size
                continue

            if all(dst_hashes.get(a) == fe.source_hashes.get(a) for a in algos):
                skipped_count += 1
                already_verified_bytes += fe.size
                verified_map[fe.rel_path] = dst_hashes
            else:
                self._log(
                    "warning",
                    f"[{dest.label}] Existing file checksum mismatch on {fe.rel_path} — will re-copy.",
                )
                needed_files.append(fe)
                bytes_needed += fe.size

        dest.verified_hashes = verified_map
        dest.files_skipped_existing = skipped_count
        dest.files_skipped_via_mhl = mhl_skipped_count
        dest.files_copied = skipped_count
        dest.files_verified = skipped_count
        dest.bytes_copied = already_verified_bytes
        dest.bytes_verified = already_verified_bytes
        dest.bytes_needed = bytes_needed
        dest.failed_files = {}

        if skipped_count > 0:
            if mhl_skipped_count == skipped_count:
                via_txt = " via ASC MHL v2.0 manifest"
            elif mhl_skipped_count > 0:
                via_txt = f" ({mhl_skipped_count} via ASC MHL v2.0, {skipped_count - mhl_skipped_count} via live hash)"
            else:
                via_txt = ""
            self._log(
                "success",
                f"[{dest.label}] Resume scan verified {skipped_count}/{job.total_files} existing file(s) "
                f"({format_bytes(already_verified_bytes)}){via_txt} — {len(needed_files)} file(s) remaining.",
            )

        return (needed_files, bytes_needed)

    # ----- Pre-Flight Disk Space Check -----

    def check_preflight_disk_space(
        self,
        job: OffloadJob,
        bytes_needed_by_dest: Dict[str, int],
    ) -> Tuple[bool, List[str]]:
        """Check free space on all destinations before copying any bytes.

        Handles multiple destinations residing on the same physical volume by summing
        their required bytes together.
        """
        errors: List[str] = []
        # Group by physical mount/drive anchor (normalized drive or mount path)
        volume_groups: Dict[str, List[DestinationJobState]] = {}
        volume_free: Dict[str, int] = {}

        for dest in job.destinations:
            usage = get_disk_usage_for_destination(dest.resolved_root)
            if usage is None:
                dest.status = DestStatus.INSUFFICIENT_SPACE.value
                msg = f"[{dest.label}] Destination drive/path is not reachable: {dest.base_path}"
                dest.error_message = msg
                errors.append(msg)
                continue

            _total, _used, free_bytes = usage
            dest.bytes_free_at_preflight = free_bytes
            anchor = find_existing_anchor(dest.resolved_root)
            vol_key = (anchor.drive.upper() if anchor and anchor.drive else str(anchor or dest.base_path))
            volume_groups.setdefault(vol_key, []).append(dest)
            volume_free[vol_key] = free_bytes

        for vol_key, dests_on_vol in volume_groups.items():
            free_bytes = volume_free[vol_key]
            total_needed = sum(bytes_needed_by_dest.get(d.dest_id, 0) for d in dests_on_vol)
            max_reserve = max(int(d.min_free_gb * (1024 ** 3)) for d in dests_on_vol)
            required_total = total_needed + max_reserve

            if free_bytes < required_total:
                for d in dests_on_vol:
                    d.status = DestStatus.INSUFFICIENT_SPACE.value
                    msg = (
                        f"[{d.label}] Insufficient disk space on {vol_key}: "
                        f"needs {format_bytes(total_needed)} (+ {format_bytes(max_reserve)} reserve = "
                        f"{format_bytes(required_total)}), only {format_bytes(free_bytes)} available."
                    )
                    d.error_message = msg
                    errors.append(msg)
            else:
                for d in dests_on_vol:
                    self._log(
                        "info",
                        f"[{d.label}] Pre-flight space OK: needs {format_bytes(bytes_needed_by_dest.get(d.dest_id, 0))}, "
                        f"{format_bytes(free_bytes)} free on {vol_key}.",
                    )

        return (len(errors) == 0, errors)

    # ----- Single-Read Multi-Write File Copy -----

    def _copy_file_to_batch(
        self,
        job: OffloadJob,
        fe: FileEntry,
        target_dests: List[DestinationJobState],
        chunk_size: int,
        pause_event: threading.Event,
        cancel_event: threading.Event,
    ) -> Dict[str, Optional[str]]:
        """Read source file ONCE, compute hashes, and write to all target_dests in parallel.

        Returns:
            dest_id -> None on success, or error string on write failure.
        """
        src_path = self._source_file_path(job, fe.rel_path)
        algos = job.hash_algorithms
        hasher = MultiHasher(algos)

        part_paths: Dict[str, Path] = {}
        final_paths: Dict[str, Path] = {}
        handles: Dict[str, object] = {}
        write_errors: Dict[str, Optional[str]] = {d.dest_id: None for d in target_dests}

        # Open temp .rvpart files on every destination in this batch
        for d in target_dests:
            final_p = self._dest_file_path(d.resolved_root, fe.rel_path)
            part_p = Path(str(final_p) + TEMP_SUFFIX)
            final_paths[d.dest_id] = final_p
            part_paths[d.dest_id] = part_p
            try:
                final_p.parent.mkdir(parents=True, exist_ok=True)
                handles[d.dest_id] = part_p.open("wb")
            except OSError as exc:
                write_errors[d.dest_id] = f"Cannot open destination file: {exc}"

        active_ids = [d.dest_id for d in target_dests if write_errors[d.dest_id] is None]
        if not active_ids:
            return write_errors

        t_last = time.monotonic()
        bytes_since_tick = 0
        executor = ThreadPoolExecutor(max_workers=len(active_ids)) if len(active_ids) > 1 else None

        try:
            with src_path.open("rb") as src_fh:
                while True:
                    self._wait_if_paused(pause_event, cancel_event)
                    chunk = src_fh.read(chunk_size)
                    if not chunk:
                        break
                    hasher.update(chunk)

                    if executor and len(active_ids) > 1:
                        def _write_one(did: str, data: bytes):
                            handles[did].write(data)  # type: ignore[attr-defined]

                        futures = {did: executor.submit(_write_one, did, chunk) for did in list(active_ids)}
                        for did, fut in futures.items():
                            try:
                                fut.result()
                            except OSError as exc:
                                write_errors[did] = f"Write error: {exc}"
                                active_ids.remove(did)
                                try:
                                    handles[did].close()  # type: ignore[attr-defined]
                                except Exception:
                                    pass
                    else:
                        for did in list(active_ids):
                            try:
                                handles[did].write(chunk)  # type: ignore[attr-defined]
                            except OSError as exc:
                                write_errors[did] = f"Write error: {exc}"
                                active_ids.remove(did)
                                try:
                                    handles[did].close()  # type: ignore[attr-defined]
                                except Exception:
                                    pass

                    if not active_ids:
                        break

                    n = len(chunk)
                    bytes_since_tick += n
                    for d in target_dests:
                        if d.dest_id in active_ids:
                            d.bytes_copied += n

                    now = time.monotonic()
                    dt = now - t_last
                    if dt >= 0.15:
                        speed = bytes_since_tick / max(dt, 0.001)
                        for d in target_dests:
                            if d.dest_id in active_ids:
                                self._emit_progress(
                                    ProgressEvent(
                                        job_id=job.id,
                                        phase="copying",
                                        dest_id=d.dest_id,
                                        current_file=fe.rel_path,
                                        dest_bytes_done=d.bytes_copied,
                                        dest_bytes_total=job.total_bytes,
                                        speed_bps=speed,
                                    )
                                )
                        t_last = now
                        bytes_since_tick = 0

            # Flush, fsync, close, and atomically rename .rvpart -> final file
            fe.source_hashes.update(hasher.hexdigests())
            for d in target_dests:
                did = d.dest_id
                fh = handles.get(did)
                if did in active_ids and fh is not None:
                    try:
                        fh.flush()  # type: ignore[attr-defined]
                        os.fsync(fh.fileno())  # type: ignore[attr-defined]
                        fh.close()  # type: ignore[attr-defined]
                        os.replace(part_paths[did], final_paths[did])
                        try:
                            os.utime(final_paths[did], (fe.mtime, fe.mtime))
                        except OSError:
                            pass
                        d.files_copied += 1
                    except OSError as exc:
                        write_errors[did] = f"Finalize error: {exc}"
                        try:
                            if part_paths[did].exists():
                                part_paths[did].unlink()
                        except OSError:
                            pass
                else:
                    if fh is not None:
                        try:
                            fh.close()  # type: ignore[attr-defined]
                        except Exception:
                            pass
                    try:
                        if part_paths[did].exists():
                            part_paths[did].unlink()
                    except OSError:
                        pass

        except OffloadCancelled:
            for did, fh in handles.items():
                try:
                    fh.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
                try:
                    if part_paths[did].exists():
                        part_paths[did].unlink()
                except OSError:
                    pass
            raise
        finally:
            if executor:
                executor.shutdown(wait=True)

        return write_errors

    # ----- Readback File Verification -----

    def _verify_file_on_dest(
        self,
        job: OffloadJob,
        fe: FileEntry,
        dest: DestinationJobState,
        chunk_size: int,
        pause_event: threading.Event,
        cancel_event: threading.Event,
    ) -> Optional[str]:
        """Read back destination file and verify all hashes against source_hashes."""
        target = self._dest_file_path(dest.resolved_root, fe.rel_path)
        if not target.exists():
            return "Destination file missing during verification"

        algos = job.hash_algorithms
        t_last = time.monotonic()
        bytes_tick = 0

        def _on_chunk(n: int) -> None:
            nonlocal t_last, bytes_tick
            self._wait_if_paused(pause_event, cancel_event)
            dest.bytes_verified += n
            bytes_tick += n
            now = time.monotonic()
            dt = now - t_last
            if dt >= 0.15:
                speed = bytes_tick / max(dt, 0.001)
                self._emit_progress(
                    ProgressEvent(
                        job_id=job.id,
                        phase="verifying",
                        dest_id=dest.dest_id,
                        current_file=fe.rel_path,
                        dest_bytes_done=dest.bytes_verified,
                        dest_bytes_total=job.total_bytes,
                        speed_bps=speed,
                    )
                )
                t_last = now
                bytes_tick = 0

        try:
            dst_hashes = hash_file(
                target,
                algos,
                chunk_size=chunk_size,
                progress_callback=_on_chunk,
                cancel_check=cancel_event.is_set,
            )
        except InterruptedError:
            raise OffloadCancelled()
        except OSError as exc:
            return f"Readback error: {exc}"

        mismatches = []
        for algo in algos:
            src_h = fe.source_hashes.get(algo)
            dst_h = dst_hashes.get(algo)
            if not src_h or src_h != dst_h:
                mismatches.append(f"{algo.upper()} mismatch (src={src_h} vs dst={dst_h})")

        if mismatches:
            return "; ".join(mismatches)

        dest.verified_hashes[fe.rel_path] = dst_hashes
        dest.files_verified += 1
        return None

    # ----- Finalize Destination (MHL + Per-Dest Post Actions) -----

    def _finalize_destination(
        self,
        job: OffloadJob,
        dest: DestinationJobState,
        post_actions: List[PostActionConfig],
    ) -> None:
        if dest.failed_files:
            dest.status = DestStatus.FAILED.value
            dest.error_message = f"{len(dest.failed_files)} file(s) failed copy or verification."
            dest.completed_at = utc_now_iso()
            return

        # Build MHL file records
        records: List[Tuple[str, int, float, Dict[str, str]]] = []
        for fe in job.files:
            hashes = dest.verified_hashes.get(fe.rel_path) or fe.source_hashes
            records.append((fe.rel_path, fe.size, fe.mtime, hashes))

        action_label = (
            "original"
            if job.verification_order == VerificationOrder.SOURCE_ONLY.value
            else "verified"
        )

        if job.generate_ascmhl_v2 or job.generate_legacy_mhl_v1:
            dest.status = DestStatus.WRITING_MHL.value
            self._emit_progress(
                ProgressEvent(
                    job_id=job.id,
                    phase="mhl",
                    dest_id=dest.dest_id,
                    message=f"Writing MHL manifest(s) on {dest.label}...",
                )
            )
            try:
                if job.generate_ascmhl_v2:
                    mhl2 = write_ascmhl_v2(
                        offload_root=dest.resolved_root,
                        file_records=records,
                        algorithms=job.hash_algorithms,
                        action=action_label,
                        dit_name=job.dit_name,
                        location=job.location,
                        comment=f"Project: {job.project_name} | Source: {job.source_label}",
                        ignore_patterns=job.mhl_ignore_patterns,
                    )
                    dest.mhl_v2_path = str(mhl2)
                    self._log("success", f"[{dest.label}] Wrote ASC MHL v2.0: {mhl2}")

                if job.generate_legacy_mhl_v1:
                    mhl1 = write_legacy_mhl_v1(
                        offload_root=dest.resolved_root,
                        file_records=records,
                        algorithms=job.hash_algorithms,
                        dit_name=job.dit_name,
                    )
                    dest.mhl_v1_path = str(mhl1)
                    self._log("success", f"[{dest.label}] Wrote Legacy MHL v1.1: {mhl1}")
            except Exception as exc:
                dest.status = DestStatus.FAILED.value
                dest.error_message = f"Failed to write MHL: {exc}"
                dest.completed_at = utc_now_iso()
                self._log("error", f"[{dest.label}] {dest.error_message}")
                return

        dest.status = DestStatus.COMPLETED.value
        dest.completed_at = utc_now_iso()
        self._log(
            "success",
            f"[{dest.label}] Offload & verification complete! "
            f"({dest.files_verified}/{job.total_files} files, {format_bytes(job.total_bytes)})",
        )

        # Per-destination post-offload actions
        if post_actions:
            res = run_post_actions(
                job=job,
                actions=post_actions,
                manifests_dir=self.storage.manifests_dir,
                scope=ActionScope.PER_DESTINATION.value,
                target_dest=dest,
                log_callback=self._log,
            )
            job.post_action_results.extend(res)

    # ----- Main Execution Pipeline -----

    def run_job(
        self,
        job: OffloadJob,
        post_actions: Optional[List[PostActionConfig]] = None,
        pause_event: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
        resume_scan: bool = True,
        verify_existing_ascmhl: bool = True,
    ) -> OffloadJob:
        """Run or resume an OffloadJob synchronously (call inside a worker thread)."""
        pause_ev = pause_event or threading.Event()
        cancel_ev = cancel_event or threading.Event()
        actions = list(post_actions or [])
        chunk_size = max(1, job.chunk_size_mb) * 1024 * 1024

        if not job.destinations:
            job.status = JobStatus.FAILED.value
            job.error_message = "No enabled destinations configured for this project."
            self._save_and_notify(job)
            return job

        if job.started_at:
            job.resumed_count += 1
        else:
            job.started_at = utc_now_iso()
        job.error_message = ""
        job.status = JobStatus.SCANNING.value
        self._save_and_notify(job)

        try:
            # 1. Scan source
            self._log("info", f"Scanning source: {job.source_path}")
            self._emit_progress(
                ProgressEvent(job_id=job.id, phase="scanning", message=f"Scanning source {job.source_label}...")
            )
            self.scan_source(job, cancel_ev)
            self._log(
                "info",
                f"Source '{job.source_label}': {job.total_files} file(s), {format_bytes(job.total_bytes)} total.",
            )
            self._save_and_notify(job)

            # 2. Scan destinations for crash-recovery / existing verified files
            needed_by_dest: Dict[str, Set[str]] = {}
            bytes_needed_by_dest: Dict[str, int] = {}

            for dest in job.destinations:
                if resume_scan:
                    needed_list, bytes_needed = self.scan_destination_for_resume(
                        job,
                        dest,
                        chunk_size,
                        pause_ev,
                        cancel_ev,
                        verify_existing_ascmhl=verify_existing_ascmhl,
                    )
                    needed_by_dest[dest.dest_id] = {f.rel_path for f in needed_list}
                    bytes_needed_by_dest[dest.dest_id] = bytes_needed
                else:
                    needed_by_dest[dest.dest_id] = {f.rel_path for f in job.files}
                    bytes_needed_by_dest[dest.dest_id] = job.total_bytes
                    dest.bytes_needed = job.total_bytes
                    dest.bytes_copied = 0
                    dest.bytes_verified = 0
                    dest.files_copied = 0
                    dest.files_verified = 0
                    dest.files_skipped_existing = 0
                    dest.files_skipped_via_mhl = 0
                    dest.verified_hashes = {}
                    dest.failed_files = {}

            self._save_and_notify(job)

            # 3. Pre-flight destination disk space check (BLOCKS transfer if insufficient!)
            self._emit_progress(
                ProgressEvent(job_id=job.id, phase="preflight", message="Checking destination free disk space...")
            )
            space_ok, space_errors = self.check_preflight_disk_space(job, bytes_needed_by_dest)
            if not space_ok:
                job.status = JobStatus.PREFLIGHT_FAILED.value
                job.error_message = "\n".join(space_errors)
                for err in space_errors:
                    self._log("error", err)
                self._save_and_notify(job)
                return job

            # 4. Partition destinations into concurrency batches
            concurrency = job.max_concurrent_destinations
            if concurrency <= 0 or concurrency >= len(job.destinations):
                batches = [list(job.destinations)]
            else:
                batches = [
                    job.destinations[i : i + concurrency]
                    for i in range(0, len(job.destinations), concurrency)
                ]

            mode_desc = (
                f"ALL {len(job.destinations)} simultaneous"
                if len(batches) == 1 and len(job.destinations) > 1
                else (
                    "sequential (1 drive at a time)"
                    if concurrency == 1
                    else f"batches of {concurrency} simultaneous"
                )
            )
            self._log(
                "info",
                f"Starting offload ({mode_desc}) | Hash: {' + '.join(a.upper() for a in job.hash_algorithms)} "
                f"| Verification: {job.verification_order}",
            )

            job.status = JobStatus.RUNNING.value
            self._save_and_notify(job)

            # 5. Execute each destination batch
            for batch_idx, batch in enumerate(batches, start=1):
                self._wait_if_paused(pause_ev, cancel_ev)
                if len(batches) > 1:
                    names = ", ".join(d.label for d in batch)
                    self._log("info", f"--- Batch {batch_idx}/{len(batches)}: {names} ---")

                for d in batch:
                    d.started_at = d.started_at or utc_now_iso()
                    d.status = DestStatus.COPYING.value
                self._save_and_notify(job)

                # Track which files were freshly copied to each dest in this batch
                copied_in_batch: Dict[str, List[FileEntry]] = {d.dest_id: [] for d in batch}

                for fe in job.files:
                    self._wait_if_paused(pause_ev, cancel_ev)
                    dests_needing_file = [
                        d for d in batch
                        if fe.rel_path in needed_by_dest.get(d.dest_id, set())
                        and d.status not in (DestStatus.FAILED.value, DestStatus.CANCELLED.value)
                    ]
                    if not dests_needing_file:
                        continue

                    write_errs = self._copy_file_to_batch(
                        job, fe, dests_needing_file, chunk_size, pause_ev, cancel_ev
                    )

                    succeeded_dests: List[DestinationJobState] = []
                    for d in dests_needing_file:
                        err = write_errs.get(d.dest_id)
                        if err:
                            d.failed_files[fe.rel_path] = err
                            self._log("error", f"[{d.label}] Copy failed for {fe.rel_path}: {err}")
                        else:
                            copied_in_batch[d.dest_id].append(fe)
                            succeeded_dests.append(d)

                    # Verification Order: PER_FILE (verify immediately after each file copy!)
                    if job.verification_order == VerificationOrder.PER_FILE.value and succeeded_dests:
                        if len(succeeded_dests) == 1:
                            d0 = succeeded_dests[0]
                            d0.status = DestStatus.VERIFYING.value
                            verr = self._verify_file_on_dest(job, fe, d0, chunk_size, pause_ev, cancel_ev)
                            if verr:
                                d0.failed_files[fe.rel_path] = verr
                                self._log("error", f"[{d0.label}] Verification FAILED for {fe.rel_path}: {verr}")
                            d0.status = DestStatus.COPYING.value
                        else:
                            with ThreadPoolExecutor(max_workers=len(succeeded_dests)) as vpool:
                                for d in succeeded_dests:
                                    d.status = DestStatus.VERIFYING.value
                                futs = {
                                    d: vpool.submit(
                                        self._verify_file_on_dest, job, fe, d, chunk_size, pause_ev, cancel_ev
                                    )
                                    for d in succeeded_dests
                                }
                                for d, fut in futs.items():
                                    verr = fut.result()
                                    if verr:
                                        d.failed_files[fe.rel_path] = verr
                                        self._log("error", f"[{d.label}] Verification FAILED for {fe.rel_path}: {verr}")
                                    d.status = DestStatus.COPYING.value

                    elif job.verification_order == VerificationOrder.SOURCE_ONLY.value:
                        for d in succeeded_dests:
                            d.verified_hashes[fe.rel_path] = dict(fe.source_hashes)
                            d.files_verified += 1
                            d.bytes_verified += fe.size

                    # Checkpoint after every file for rock-solid crash recovery!
                    self._save_and_notify(job)

                # Verification Order: POST_DRIVE (copy entire drive first, then verify all!)
                if job.verification_order == VerificationOrder.POST_DRIVE.value:
                    job.status = JobStatus.VERIFYING.value
                    for d in batch:
                        d.status = DestStatus.VERIFYING.value
                    self._save_and_notify(job)

                    def _verify_entire_dest(d: DestinationJobState) -> None:
                        files_to_verify = copied_in_batch.get(d.dest_id, [])
                        self._log(
                            "info",
                            f"[{d.label}] Starting post-drive verification of {len(files_to_verify)} copied file(s)...",
                        )
                        for fe_v in files_to_verify:
                            self._wait_if_paused(pause_ev, cancel_ev)
                            verr = self._verify_file_on_dest(job, fe_v, d, chunk_size, pause_ev, cancel_ev)
                            if verr:
                                d.failed_files[fe_v.rel_path] = verr
                                self._log("error", f"[{d.label}] Verification FAILED for {fe_v.rel_path}: {verr}")
                            self._save_and_notify(job)

                    if len(batch) == 1:
                        _verify_entire_dest(batch[0])
                    else:
                        with ThreadPoolExecutor(max_workers=len(batch)) as vpool:
                            futs = [vpool.submit(_verify_entire_dest, d) for d in batch]
                            for fut in futs:
                                fut.result()

                # Finalize MHL & per-destination post actions for this batch
                for d in batch:
                    self._finalize_destination(job, d, actions)
                self._save_and_notify(job)

            # 6. Determine overall job status
            all_ok = all(d.status == DestStatus.COMPLETED.value for d in job.destinations)
            any_ok = any(d.status == DestStatus.COMPLETED.value for d in job.destinations)
            if all_ok:
                job.status = JobStatus.COMPLETED.value
            elif any_ok:
                job.status = JobStatus.COMPLETED_WITH_ERRORS.value
                job.error_message = "One or more destinations had errors."
            else:
                job.status = JobStatus.FAILED.value
                job.error_message = "All destinations failed."

            job.completed_at = utc_now_iso()

            # 7. Run AFTER_ALL post-offload actions
            if actions:
                prev_status = job.status
                job.status = JobStatus.POST_ACTIONS.value
                self._save_and_notify(job)
                # Restore logical outcome status for trigger evaluation inside run_post_actions
                job.status = prev_status
                after_results = run_post_actions(
                    job=job,
                    actions=actions,
                    manifests_dir=self.storage.manifests_dir,
                    scope=ActionScope.AFTER_ALL.value,
                    target_dest=None,
                    log_callback=self._log,
                )
                job.post_action_results.extend(after_results)

            # 8. Export transfer reports (stored outside ASC MHL roots to keep MHL trees 100% pure)
            if job.export_reports and job.report_formats:
                report_dir = self.storage.data_dir / "reports" / job.id
                report_paths = generate_reports(job, report_dir, job.report_formats)
                for d in job.destinations:
                    d.report_paths = list(report_paths)
                self._log("info", f"Exported transfer report(s) to: {report_dir}")

            self._save_and_notify(job)
            self._emit_progress(
                ProgressEvent(job_id=job.id, phase="done", message=f"Job finished: {job.status}")
            )
            return job

        except OffloadCancelled:
            job.status = JobStatus.CANCELLED.value
            job.error_message = "Offload cancelled by user. Click Resume to scan destinations and continue."
            for d in job.destinations:
                if d.status not in (DestStatus.COMPLETED.value, DestStatus.FAILED.value):
                    d.status = DestStatus.CANCELLED.value
            self._log("warning", f"Job '{job.source_label}' cancelled. Progress has been saved for resume.")
            self._save_and_notify(job)
            return job

        except Exception as exc:
            job.status = JobStatus.FAILED.value
            job.error_message = str(exc)
            self._log("error", f"Offload job crashed/failed: {exc}")
            self._save_and_notify(job)
            return job
