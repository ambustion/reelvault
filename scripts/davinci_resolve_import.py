"""ReelVault Post-Offload Script: DaVinci Resolve Auto-Import.

How ReelVault invokes this script:
    python davinci_resolve_import.py --manifest <path_to_manifest.json>

Default behavior:
- Prompts with a confirmation popup containing an editable bin name field before
  importing into DaVinci Resolve (pass `--no-prompt` to skip the popup).
- Uses the selected offload folder's exact name as the default Resolve bin name
  (supports `/`-separated nested paths like `Day02/Interviews`).

Environment variables provided by ReelVault:
    REELVAULT_MANIFEST, REELVAULT_PROJECT, REELVAULT_SOURCE,
    REELVAULT_DEST, REELVAULT_DESTINATIONS, REELVAULT_STATUS,
    REELVAULT_ROLL, REELVAULT_CAMERA, REELVAULT_DAY
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def load_davinci_resolve_module():
    """Locate and import DaVinciResolveScript on Windows/macOS/Linux."""
    resolve_paths: List[str] = []
    if sys.platform == "win32":
        prog_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        resolve_paths.append(
            os.path.join(
                prog_data,
                "Blackmagic Design",
                "DaVinci Resolve",
                "Support",
                "Developer",
                "Scripting",
                "Modules",
            )
        )
        os.environ.setdefault(
            "RESOLVE_SCRIPT_LIB",
            r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll",
        )
    elif sys.platform == "darwin":
        resolve_paths.append(
            "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
        )
    else:
        resolve_paths.append("/opt/resolve/Developer/Scripting/Modules")

    env_api = os.environ.get("RESOLVE_SCRIPT_API")
    if env_api:
        resolve_paths.insert(0, os.path.join(env_api, "Modules"))

    for p in resolve_paths:
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)

    try:
        import DaVinciResolveScript as dvr_script  # type: ignore

        return dvr_script
    except ImportError:
        return None


def get_or_create_bin(media_pool, parent_folder, name: str):
    """Find an existing subfolder by name inside parent_folder, or create it."""
    for sub in parent_folder.GetSubFolderList() or []:
        if sub.GetName() == name:
            return sub
    return media_pool.AddSubFolder(parent_folder, name)


def resolve_default_bin_name(manifest: Dict[str, Any], dest_root: Path) -> str:
    """Return the default Resolve bin name: the selected offload folder's name."""
    source_info = manifest.get("source", {}) or {}
    meta = manifest.get("metadata", {}) or {}

    raw_source_path = str(source_info.get("path", "") or "").strip()
    if raw_source_path:
        src_name = Path(raw_source_path).name.strip()
        if src_name:
            return src_name

    for candidate in (
        source_info.get("label"),
        meta.get("source_name"),
        dest_root.name,
    ):
        text = str(candidate or "").strip()
        if text:
            return text

    return "Offload"


def parse_bin_segments(bin_path: str, fallback: str = "Offload") -> List[str]:
    """Split an optional nested bin path (e.g. 'Day02/Interviews') into clean segments."""
    segments = [seg.strip() for seg in bin_path.replace("\\", "/").split("/") if seg.strip()]
    return segments or [fallback]


def _prompt_with_pyside6(
    default_bin: str,
    dest_root: Path,
    project_name: str,
    file_count: int,
) -> Optional[Tuple[bool, str]]:
    """Show a Cinema Amber themed confirmation popup with an editable bin name field."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QApplication,
            QDialog,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QPushButton,
            QVBoxLayout,
        )
    except Exception:
        return None

    app = QApplication.instance() or QApplication(sys.argv)
    dlg = QDialog()
    dlg.setWindowTitle("ReelVault — Import to DaVinci Resolve")
    dlg.setMinimumWidth(480)
    dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)

    ui_font = (
        '".AppleSystemUIFont", "Helvetica Neue", sans-serif'
        if sys.platform == "darwin"
        else '"Segoe UI", sans-serif'
    )
    mono_font = '"Menlo", "Monaco", monospace' if sys.platform == "darwin" else '"Consolas", monospace'
    dlg.setStyleSheet(
        f"""
        QDialog {{
            background-color: #11110f;
            color: #ebe6dc;
            font-family: {ui_font};
            font-size: 13px;
        }}
        QLabel#Headline {{
            font-size: 15px;
            font-weight: 700;
            color: #faf6ee;
        }}
        QLabel#Muted {{
            color: #9a9284;
            font-size: 12px;
        }}
        QLabel#PathLbl {{
            font-family: {mono_font};
            font-size: 12px;
            color: #fbbf24;
            background-color: #1a1916;
            border: 1px solid #2f2c26;
            border-radius: 6px;
            padding: 6px 8px;
        }}
        QLineEdit {{
            background-color: #141310;
            color: #faf6ee;
            border: 1px solid #454037;
            border-radius: 6px;
            padding: 7px 10px;
            font-size: 13px;
            selection-background-color: #d97706;
            selection-color: #14120e;
        }}
        QLineEdit:focus {{
            border-color: #f59e0b;
        }}
        QPushButton {{
            background-color: #26241f;
            color: #f5f0e6;
            border: 1px solid #3e3a32;
            border-radius: 6px;
            padding: 7px 14px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: #322f28;
            border-color: #565045;
        }}
        QPushButton#PrimaryBtn {{
            background-color: #f59e0b;
            border: 1px solid #fbbf24;
            color: #14120e;
            font-weight: 700;
        }}
        QPushButton#PrimaryBtn:hover {{
            background-color: #fbbf24;
        }}
        """
    )

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)

    headline = QLabel("Import offloaded footage into DaVinci Resolve?")
    headline.setObjectName("Headline")
    layout.addWidget(headline)

    meta_parts = []
    if project_name:
        meta_parts.append(f"Project: {project_name}")
    if file_count > 0:
        meta_parts.append(f"{file_count} verified file(s)")
    if meta_parts:
        meta_lbl = QLabel("  •  ".join(meta_parts))
        meta_lbl.setObjectName("Muted")
        layout.addWidget(meta_lbl)

    path_lbl = QLabel(str(dest_root))
    path_lbl.setObjectName("PathLbl")
    path_lbl.setWordWrap(True)
    layout.addWidget(path_lbl)

    bin_lbl = QLabel("Target Resolve Bin Name (inside Master):")
    bin_lbl.setStyleSheet("font-weight: 600; color: #d6cfc2; margin-top: 4px;")
    layout.addWidget(bin_lbl)

    bin_edit = QLineEdit(default_bin)
    bin_edit.setPlaceholderText("Enter bin name (use / for nested bins)")
    bin_edit.selectAll()
    layout.addWidget(bin_edit)

    hint = QLabel("Tip: Use '/' to nest bins (for example: Day02/Interviews).")
    hint.setObjectName("Muted")
    layout.addWidget(hint)

    btn_row = QHBoxLayout()
    btn_row.addStretch(1)

    cancel_btn = QPushButton("Skip Import")
    cancel_btn.clicked.connect(dlg.reject)
    btn_row.addWidget(cancel_btn)

    import_btn = QPushButton("Import to Resolve")
    import_btn.setObjectName("PrimaryBtn")
    import_btn.setDefault(True)
    import_btn.clicked.connect(dlg.accept)
    btn_row.addWidget(import_btn)
    layout.addLayout(btn_row)

    bin_edit.setFocus()
    dlg.raise_()
    dlg.activateWindow()

    accepted = dlg.exec() == QDialog.Accepted
    chosen = bin_edit.text().strip() or default_bin
    app.processEvents()
    return (accepted, chosen)


def _prompt_with_osascript(default_bin: str, dest_root: Path) -> Optional[Tuple[bool, str]]:
    """macOS fallback popup using AppleScript if PySide6 is unavailable."""
    if sys.platform != "darwin":
        return None
    escaped_default = default_bin.replace("\\", "\\\\").replace('"', '\\"')
    escaped_dest = str(dest_root).replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'display dialog "Import offloaded footage into DaVinci Resolve?\\n\\n'
        f'Folder: {escaped_dest}\\n\\nTarget Bin Name:" '
        f'default answer "{escaped_default}" '
        f'with title "ReelVault — Import to DaVinci Resolve" '
        f'buttons {{"Skip Import", "Import to Resolve"}} '
        f'default button "Import to Resolve"'
    )
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            return (False, default_bin)
        out = proc.stdout.strip()
        marker = "text returned:"
        if marker in out:
            entered = out.split(marker, 1)[1].strip()
            return (True, entered or default_bin)
        return (True, default_bin)
    except Exception:
        return None


def _prompt_with_tkinter(default_bin: str, dest_root: Path) -> Optional[Tuple[bool, str]]:
    """Cross-platform tkinter fallback popup if PySide6 is unavailable."""
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        ans = simpledialog.askstring(
            "ReelVault — Import to DaVinci Resolve",
            f"Import offloaded footage from:\n{dest_root}\n\nTarget Bin Name:",
            initialvalue=default_bin,
            parent=root,
        )
        root.destroy()
        if ans is None:
            return (False, default_bin)
        return (True, ans.strip() or default_bin)
    except Exception:
        return None


def prompt_for_import(
    default_bin: str,
    dest_root: Path,
    project_name: str = "",
    file_count: int = 0,
) -> Tuple[bool, str]:
    """Ask the user before importing and let them edit the target Resolve bin name."""
    for backend in (
        lambda: _prompt_with_pyside6(default_bin, dest_root, project_name, file_count),
        lambda: _prompt_with_osascript(default_bin, dest_root),
        lambda: _prompt_with_tkinter(default_bin, dest_root),
    ):
        res = backend()
        if res is not None:
            return res

    # Non-GUI fallback (e.g. headless environment)
    print(
        "[Resolve Import] Warning: No GUI dialog backend available; proceeding with default bin name.",
        file=sys.stderr,
    )
    return (True, default_bin)


def main() -> int:
    parser = argparse.ArgumentParser(description="Import ReelVault offloaded footage into DaVinci Resolve.")
    parser.add_argument(
        "--manifest",
        default=os.environ.get("REELVAULT_MANIFEST", ""),
        help="Path to ReelVault JSON offload manifest.",
    )
    parser.add_argument(
        "--dest-index",
        type=int,
        default=0,
        help="Which destination index from the manifest to import (default: 0 = primary).",
    )
    parser.add_argument(
        "--bin-name",
        default="",
        help="Override the default target bin name (defaults to the selected offload folder name).",
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Skip the confirmation/bin-name popup and import automatically.",
    )
    parser.add_argument(
        "--create-timeline",
        action="store_true",
        help="Optionally create a dailies timeline from imported clips.",
    )
    args = parser.parse_args()

    if not args.manifest or not Path(args.manifest).exists():
        print(f"[Resolve Import] Manifest not found: {args.manifest}", file=sys.stderr)
        return 1

    manifest: Dict[str, Any] = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    destinations = manifest.get("destinations", [])
    if not destinations:
        print("[Resolve Import] No destinations listed in manifest.", file=sys.stderr)
        return 1

    dest_idx = min(max(0, args.dest_index), len(destinations) - 1)
    dest = destinations[dest_idx]
    dest_root = Path(dest["resolved_root"])
    project_name = str(manifest.get("project", {}).get("name", "") or "")
    file_count = int(dest.get("files_verified") or manifest.get("source", {}).get("total_files") or 0)

    default_bin = args.bin_name.strip() or resolve_default_bin_name(manifest, dest_root)

    if not args.no_prompt:
        confirmed, chosen_bin = prompt_for_import(
            default_bin=default_bin,
            dest_root=dest_root,
            project_name=project_name,
            file_count=file_count,
        )
        if not confirmed:
            print("[Resolve Import] Skipped by user.")
            return 0
    else:
        chosen_bin = default_bin

    bin_segments = parse_bin_segments(chosen_bin, fallback=default_bin)
    bin_display = " / ".join(bin_segments)

    print(f"[Resolve Import] Project: {project_name}")
    print(f"[Resolve Import] Offload Root: {dest_root}")
    print(f"[Resolve Import] Target Bin Path: Master / {bin_display}")

    dvr = load_davinci_resolve_module()
    if dvr is None:
        print(
            "[Resolve Import] DaVinciResolveScript module not found. "
            "Ensure DaVinci Resolve Studio is installed and External Scripting is enabled in Preferences.",
            file=sys.stderr,
        )
        return 2

    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        print(
            "[Resolve Import] Could not connect to a running DaVinci Resolve instance. "
            "Launch DaVinci Resolve with a project open and enable 'External scripting using: Local'.",
            file=sys.stderr,
        )
        return 3

    project_manager = resolve.GetProjectManager()
    current_project = project_manager.GetCurrentProject()
    if current_project is None:
        print("[Resolve Import] No DaVinci Resolve project is currently open.", file=sys.stderr)
        return 4

    media_pool = current_project.GetMediaPool()
    target_bin = media_pool.GetRootFolder()
    for seg in bin_segments:
        target_bin = get_or_create_bin(media_pool, target_bin, seg)
    media_pool.SetCurrentFolder(target_bin)

    # Import all verified files from destination root
    media_storage = resolve.GetMediaStorage()
    added_items = media_storage.AddItemListToMediaPool([str(dest_root)]) or []
    print(f"[Resolve Import] Imported {len(added_items)} clip(s) into bin '{bin_display}'.")

    if args.create_timeline and added_items:
        tl_name = f"{bin_segments[-1]}_Dailies"
        tl = media_pool.CreateTimelineFromClips(tl_name, added_items)
        if tl:
            print(f"[Resolve Import] Created timeline: {tl_name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
