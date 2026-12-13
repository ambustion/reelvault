"""Drive detection, volume metadata, and free-space utilities (Windows-aware)."""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import psutil


@dataclass
class DriveInfo:
    mountpoint: str          # e.g. "E:\\"
    drive_letter: str        # e.g. "E"
    volume_label: str        # e.g. "A001R2EC" or "EOS_DIGITAL"
    filesystem: str          # e.g. "exFAT", "NTFS", "FAT32"
    drive_type: str          # "Removable", "Fixed", "Network", "Optical", "Unknown"
    is_removable: bool
    total_bytes: int
    used_bytes: int
    free_bytes: int
    serial_number: str = ""

    @property
    def display_name(self) -> str:
        label = self.volume_label.strip() or "Local Volume"
        if self.drive_letter:
            return f"{label} ({self.drive_letter}:)"
        return f"{label} ({self.mountpoint})"

    @property
    def used_percent(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return (self.used_bytes / self.total_bytes) * 100.0


def format_bytes(num_bytes: int | float) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if val < 1024.0 or unit == "PB":
            if unit == "B":
                return f"{int(val)} B"
            return f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{val:.2f} PB"


def _win_volume_info(root_path: str) -> Tuple[str, str, str]:
    """Return (volume_label, filesystem, serial_hex) on Windows."""
    if sys.platform != "win32":
        return ("", "", "")
    try:
        kernel32 = ctypes.windll.kernel32
        vol_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32(0)
        max_comp = ctypes.c_uint32(0)
        fs_flags = ctypes.c_uint32(0)
        ok = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root_path),
            vol_buf,
            len(vol_buf),
            ctypes.byref(serial),
            ctypes.byref(max_comp),
            ctypes.byref(fs_flags),
            fs_buf,
            len(fs_buf),
        )
        if ok:
            return (vol_buf.value, fs_buf.value, f"{serial.value:08X}")
    except Exception:
        pass
    return ("", "", "")


def _win_drive_type(root_path: str) -> Tuple[str, bool]:
    """Return (drive_type_label, is_removable) using GetDriveTypeW on Windows."""
    if sys.platform != "win32":
        return ("Fixed", False)
    try:
        dtype = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root_path))
        mapping = {
            2: ("Removable", True),
            3: ("Fixed", False),
            4: ("Network", False),
            5: ("Optical", True),
            6: ("RAM Disk", True),
        }
        return mapping.get(dtype, ("Unknown", False))
    except Exception:
        return ("Unknown", False)


def get_volume_label_for_path(path: str | Path) -> Tuple[str, str]:
    """Return (volume_label, drive_letter) for any folder or drive path."""
    p = Path(path).resolve()
    drive = p.drive  # e.g. "E:" on Windows, "" on POSIX
    if sys.platform == "win32" and drive:
        root = drive + "\\"
        label, _, _ = _win_volume_info(root)
        return (label, drive.rstrip(":"))
    return ("", "")


def _macos_root_volume_name() -> str:
    """Resolve the macOS boot volume's Finder display name (e.g. 'Macintosh HD')."""
    try:
        vols = Path("/Volumes")
        if vols.is_dir():
            for child in vols.iterdir():
                if child.is_symlink():
                    try:
                        if os.readlink(child) == "/":
                            return child.name
                    except OSError:
                        pass
    except OSError:
        pass
    return "Macintosh HD"


_MACOS_SKIP_FSTYPES = {"devfs", "autofs", "nullfs", "fdesc", "procfs", "tmpfs", "volfs", "synthfs"}
_NETWORK_FSTYPES = {"smbfs", "nfs", "afpfs", "cifs", "webdav"}


def _is_hidden_macos_mount(mountpoint: str, fstype: str, opts: str) -> bool:
    """Return True for internal/hidden macOS volumes that Finder hides from the user."""
    opt_tokens = {o.strip().lower() for o in (opts or "").split(",") if o.strip()}
    if "dontbrowse" in opt_tokens or "nobrowse" in opt_tokens:
        return True
    if (fstype or "").lower() in _MACOS_SKIP_FSTYPES:
        return True
    if mountpoint == "/":
        return False
    # Only show top-level user-visible volumes under /Volumes/<Name> (exclude dot-hidden & nested mounts)
    if mountpoint.startswith("/Volumes/"):
        rel = mountpoint[len("/Volumes/"):].strip("/")
        if not rel or "/" in rel or rel.startswith("."):
            return True
        return False
    # Hide internal system mountpoints like /System/Volumes/*, /private/var/*, /dev, etc.
    return True


def list_attached_drives(include_system_drive: bool = True) -> List[DriveInfo]:
    """List currently mounted drives, sorted with removable/external drives first."""
    drives: List[DriveInfo] = []
    system_drive = os.environ.get("SystemDrive", "C:").upper()

    # On macOS, query all=True so mounted SMB/NFS volumes under /Volumes are visible too,
    # then filter out internal/dontbrowse system volumes to match Finder.
    partitions = psutil.disk_partitions(all=(sys.platform == "darwin"))

    for part in partitions:
        mp = part.mountpoint
        if not mp:
            continue
        if sys.platform == "win32":
            drive_letter = mp[0].upper() if len(mp) >= 2 and mp[1] == ":" else ""
            if not include_system_drive and drive_letter and f"{drive_letter}:" == system_drive:
                continue
            dtype_label, is_rem = _win_drive_type(mp)
            vol_label, fs_name, serial = _win_volume_info(mp)
            fs_name = fs_name or part.fstype or ""
            # Also treat non-system USB SSDs (which Windows often reports as Fixed) nicely:
            if "removable" in (part.opts or "").lower():
                is_rem = True
                dtype_label = "Removable"
        elif sys.platform == "darwin":
            if _is_hidden_macos_mount(mp, part.fstype or "", part.opts or ""):
                continue
            if not include_system_drive and mp == "/":
                continue
            drive_letter = ""
            fs_name = part.fstype or ""
            serial = ""
            if mp == "/":
                dtype_label = "Fixed"
                is_rem = False
                vol_label = _macos_root_volume_name()
            elif fs_name.lower() in _NETWORK_FSTYPES:
                dtype_label = "Network"
                is_rem = False
                vol_label = Path(mp).name or mp
            else:
                dtype_label = "Removable"
                is_rem = True
                vol_label = Path(mp).name or mp
        else:
            opt_tokens = {o.strip().lower() for o in (part.opts or "").split(",") if o.strip()}
            if "dontbrowse" in opt_tokens or "nobrowse" in opt_tokens:
                continue
            if mp.startswith(("/boot", "/snap/", "/run/snapd", "/sys/", "/proc/")):
                continue
            if not include_system_drive and mp == "/":
                continue
            drive_letter = ""
            is_rem = mp.startswith(("/media/", "/run/media/", "/mnt/"))
            dtype_label = "Removable" if is_rem else "Fixed"
            vol_label = Path(mp).name or mp
            fs_name = part.fstype or ""
            serial = ""

        try:
            usage = shutil.disk_usage(mp)
        except OSError:
            continue

        drives.append(
            DriveInfo(
                mountpoint=mp,
                drive_letter=drive_letter,
                volume_label=vol_label,
                filesystem=fs_name,
                drive_type=dtype_label,
                is_removable=is_rem,
                total_bytes=usage.total,
                used_bytes=usage.used,
                free_bytes=usage.free,
                serial_number=serial,
            )
        )

    # Sort: Removable first, then non-system Fixed/Network (external SSDs/RAIDs/NAS), then system drive
    def sort_key(d: DriveInfo):
        is_sys = (
            (f"{d.drive_letter}:" == system_drive)
            if sys.platform == "win32" and d.drive_letter
            else (d.mountpoint == "/")
        )
        return (0 if d.is_removable else (2 if is_sys else 1), d.mountpoint.upper())

    drives.sort(key=sort_key)
    return drives


def find_existing_anchor(path: str | Path) -> Optional[Path]:
    """Walk upward from path until an existing directory (or mount point) is found."""
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=False)
    except Exception:
        pass

    current = p
    while True:
        if current.exists():
            return current if current.is_dir() else current.parent
        parent = current.parent
        if parent == current:
            # Drive root doesn't exist (e.g. unmounted drive letter Z:\)
            return None
        current = parent


def get_disk_usage_for_destination(dest_path: str | Path) -> Optional[Tuple[int, int, int]]:
    """Return (total, used, free) bytes for a destination path, or None if unreachable."""
    anchor = find_existing_anchor(dest_path)
    if anchor is None:
        return None
    try:
        usage = shutil.disk_usage(anchor)
        return (usage.total, usage.used, usage.free)
    except OSError:
        return None
