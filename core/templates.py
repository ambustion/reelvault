"""Variable destination folder naming & camera metadata extraction.

IMPORTANT: ReelVault ONLY templates the destination folder path.
Camera original filenames and internal card directory trees are NEVER renamed.
"""

from __future__ import annotations

import os
import re
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.drives import get_volume_label_for_path
from core.models import ProjectConfig

# Common cinema & stills extensions prioritized when detecting shoot date
MEDIA_EXTENSIONS = {
    ".mov", ".mp4", ".mxf", ".r3d", ".braw", ".ari", ".arx", ".crm",
    ".mts", ".m2ts", ".avi", ".mkv", ".dng", ".dpx", ".exr", ".raw",
    ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".jpg", ".jpeg",
    ".tif", ".tiff", ".wav", ".bwf",
}

TEMPLATE_TOKENS: List[Tuple[str, str]] = [
    ("{source_name}", "Exact source folder or drive name (default)"),
    ("{project}", "Project name"),
    ("{project_code}", "Project short code"),
    ("{volume_label}", "Source drive volume label"),
    ("{drive_letter}", "Source drive letter"),
    ("{shoot_date}", "Extracted shooting date (YYYY-MM-DD)"),
    ("{shoot_date_compact}", "Extracted shooting date (YYYYMMDD)"),
    ("{transfer_date}", "Today's date (YYYY-MM-DD)"),
    ("{transfer_date_compact}", "Today's date (YYYYMMDD)"),
    ("{transfer_time}", "Transfer time (HHMMSS)"),
    ("{day}", "Shoot day (e.g. Day01)"),
    ("{camera}", "Camera ID (e.g. A, B, CAM_A)"),
    ("{roll}", "Card / Roll name"),
    ("{dit}", "DIT / Operator name"),
    ("{custom}", "Custom offload tag"),
]

_INVALID_SEGMENT_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_EXIF_DATE_RE = re.compile(rb"(20\d{2}):(0[1-9]|1[0-2]):(0[1-9]|[12]\d|3[01]) [0-2]\d:[0-5]\d:[0-5]\d")
_MP4_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)


def sanitize_segment(value: str, fallback: str = "Unnamed") -> str:
    cleaned = _INVALID_SEGMENT_CHARS.sub("_", (value or "").strip())
    cleaned = cleaned.strip(". ")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


def _extract_mp4_mvhd_date(path: Path) -> Optional[datetime]:
    """Fast scan for QuickTime/MP4 mvhd creation_time atom (no external deps)."""
    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            # Check start of file and tail (moov is often at start or end of camera files)
            chunks = [fh.read(min(file_size, 512 * 1024))]
            if file_size > 512 * 1024:
                fh.seek(max(0, file_size - 512 * 1024))
                chunks.append(fh.read(512 * 1024))
        for buf in chunks:
            idx = buf.find(b"mvhd")
            if idx == -1 or idx + 20 > len(buf):
                continue
            version = buf[idx + 4]
            if version == 0 and idx + 12 <= len(buf):
                sec = struct.unpack(">I", buf[idx + 8 : idx + 12])[0]
            elif version == 1 and idx + 16 <= len(buf):
                sec = struct.unpack(">Q", buf[idx + 8 : idx + 16])[0]
            else:
                continue
            if sec > 0:
                dt = _MP4_EPOCH + timedelta(seconds=sec)
                if 2000 <= dt.year <= 2100:
                    return dt
    except Exception:
        pass
    return None


def _extract_exif_date(path: Path) -> Optional[datetime]:
    """Fast header scan for EXIF YYYY:MM:DD HH:MM:SS timestamp."""
    try:
        with path.open("rb") as fh:
            header = fh.read(128 * 1024)
        match = _EXIF_DATE_RE.search(header)
        if match:
            year = int(match.group(1))
            month = int(match.group(2))
            day = int(match.group(3))
            return datetime(year, month, day, tzinfo=timezone.utc)
    except Exception:
        pass
    return None


def extract_shoot_date(source_path: str | Path, max_files_to_probe: int = 40) -> datetime:
    """Extract the most likely shooting date from media inside source_path."""
    src = Path(source_path)
    candidates: List[datetime] = []
    mtimes: List[float] = []
    probed = 0

    try:
        if src.is_file():
            files = [src]
        else:
            files = []
            for root, dirs, filenames in os.walk(src):
                # Skip system / MHL metadata folders
                dirs[:] = [
                    d for d in dirs
                    if d.lower() not in {"system volume information", "$recycle.bin", "ascmhl"}
                ]
                for fn in filenames:
                    files.append(Path(root) / fn)
                    if len(files) >= 500:
                        break
                if len(files) >= 500:
                    break

        media_files = [f for f in files if f.suffix.lower() in MEDIA_EXTENSIONS]
        target_files = media_files if media_files else files

        for f in target_files:
            try:
                st = f.stat()
                mtimes.append(st.st_mtime)
            except OSError:
                continue

            if probed < max_files_to_probe:
                ext = f.suffix.lower()
                dt: Optional[datetime] = None
                if ext in {".mov", ".mp4", ".m4v", ".braw", ".crm"}:
                    dt = _extract_mp4_mvhd_date(f)
                elif ext in {".jpg", ".jpeg", ".dng", ".tif", ".tiff", ".cr2", ".cr3", ".arw", ".nef"}:
                    dt = _extract_exif_date(f)
                if dt is not None:
                    candidates.append(dt)
                probed += 1
    except Exception:
        pass

    if candidates:
        return min(candidates)
    if mtimes:
        return datetime.fromtimestamp(min(mtimes))
    return datetime.now()


def guess_camera_and_roll(source_name: str, default_camera: str = "A") -> Tuple[str, str]:
    """Infer camera letter and roll name from common cinema card naming conventions."""
    clean = (source_name or "").strip()
    if not clean:
        return (default_camera or "A", "CARD01")

    # Match ARRI / RED / Sony / Blackmagic reel naming like A001R2EC, B004_0612, C012
    m = re.match(r"^([A-Za-z])(\d{3})(?:[_\-A-Za-z0-9]*)?$", clean)
    if m:
        return (m.group(1).upper(), clean)

    # Match CAM_A_001 or CamB_Card02
    m2 = re.match(r"^(?:CAM[_\- ]?)([A-Za-z0-9]+)[_\- ]+(.+)$", clean, re.IGNORECASE)
    if m2:
        return (m2.group(1).upper(), clean)

    return (default_camera or "A", clean)


def build_source_metadata(
    source_path: str | Path,
    project: ProjectConfig,
    overrides: Optional[Dict[str, str]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, str]:
    """Build complete token dictionary for folder template resolution."""
    now_dt = now or datetime.now()
    src = Path(source_path)
    vol_label, drive_letter = get_volume_label_for_path(src)

    # If dropping a drive root like E:\, src.name is empty -> use volume label or Drive_E
    if src.name:
        source_name = src.name
    elif vol_label:
        source_name = vol_label
    elif drive_letter:
        source_name = f"Drive_{drive_letter}"
    else:
        source_name = "Card"

    shoot_dt = extract_shoot_date(src) if src.exists() else now_dt
    guessed_cam, guessed_roll = guess_camera_and_roll(source_name, project.default_camera)

    meta: Dict[str, str] = {
        "project": project.name or "Project",
        "project_code": project.code or "PROJ",
        "source_name": source_name,
        "volume_label": vol_label or source_name,
        "drive_letter": drive_letter or "DIR",
        "shoot_date": shoot_dt.strftime("%Y-%m-%d"),
        "shoot_date_compact": shoot_dt.strftime("%Y%m%d"),
        "transfer_date": now_dt.strftime("%Y-%m-%d"),
        "transfer_date_compact": now_dt.strftime("%Y%m%d"),
        "transfer_time": now_dt.strftime("%H%M%S"),
        "day": project.default_day or "Day01",
        "camera": guessed_cam,
        "roll": guessed_roll,
        "dit": project.dit_name or "DIT",
        "custom": "",
    }

    if overrides:
        for k, v in overrides.items():
            if v is not None and str(v).strip() != "":
                meta[k] = str(v).strip()
            elif k == "custom" and v is not None:
                meta[k] = str(v).strip()

    return meta


def resolve_destination_folder(
    dest_base: str | Path,
    folder_template: str,
    metadata: Dict[str, str],
) -> Path:
    """Resolve destination folder path safely from a template and metadata dict.

    Never renames files inside the source; only computes the destination root folder.
    """
    template = (folder_template or "{source_name}").strip()
    if not template:
        template = "{source_name}"

    # Split on both / and \ so users can type either separator
    raw_segments = re.split(r"[/\\]+", template)
    resolved_segments: List[str] = []

    def _replace_token(match: re.Match) -> str:
        key = match.group(1)
        return str(metadata.get(key, ""))

    for seg in raw_segments:
        stripped_seg = seg.strip()
        if not stripped_seg:
            continue
        # When a segment is strictly "{source_name}", preserve the exact folder name
        # (including leading/trailing or repeated underscores/hyphens) without mangling it.
        if stripped_seg == "{source_name}":
            exact_name = str(metadata.get("source_name", ""))
            if exact_name.strip():
                resolved_segments.append(sanitize_segment(exact_name))
            continue

        expanded = re.sub(r"\{([a-zA-Z0-9_]+)\}", _replace_token, seg)
        # Collapse double underscores/hyphens when optional tokens like {custom} are empty
        expanded = re.sub(r"[_]{2,}", "_", expanded)
        expanded = re.sub(r"[-]{2,}", "-", expanded)
        expanded = expanded.strip(" _-.")
        if not expanded:
            continue
        resolved_segments.append(sanitize_segment(expanded))

    if not resolved_segments:
        resolved_segments = [sanitize_segment(metadata.get("source_name", "Offload"))]

    return Path(dest_base).joinpath(*resolved_segments)
