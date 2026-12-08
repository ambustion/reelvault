"""ReelVault Post-Offload Starter Script: DaVinci Resolve Auto-Import.

How ReelVault invokes this script:
    python davinci_resolve_import.py --manifest <path_to_manifest.json>

It also sets environment variables:
    REELVAULT_MANIFEST, REELVAULT_PROJECT, REELVAULT_SOURCE,
    REELVAULT_DEST, REELVAULT_DESTINATIONS, REELVAULT_STATUS,
    REELVAULT_ROLL, REELVAULT_CAMERA, REELVAULT_DAY

Customize this script to match your Resolve bin hierarchy, timeline creation,
color management, or proxy generation workflow!
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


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
    meta = manifest.get("metadata", {})

    day_label = meta.get("day") or meta.get("shoot_date") or "Shoot"
    cam_label = f"CAM_{meta.get('camera', 'A')}"
    roll_label = meta.get("roll") or manifest.get("source", {}).get("label", "Card")

    print(f"[Resolve Import] Project: {manifest.get('project', {}).get('name')}")
    print(f"[Resolve Import] Offload Root: {dest_root}")
    print(f"[Resolve Import] Target Bin Path: Master / {day_label} / {cam_label} / {roll_label}")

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
    root_bin = media_pool.GetRootFolder()

    day_bin = get_or_create_bin(media_pool, root_bin, day_label)
    cam_bin = get_or_create_bin(media_pool, day_bin, cam_label)
    roll_bin = get_or_create_bin(media_pool, cam_bin, roll_label)
    media_pool.SetCurrentFolder(roll_bin)

    # Import all verified files from destination root (excluding MHL folder)
    media_storage = resolve.GetMediaStorage()
    added_items = media_storage.AddItemListToMediaPool([str(dest_root)]) or []
    print(f"[Resolve Import] Imported {len(added_items)} clip(s) into bin '{day_label}/{cam_label}/{roll_label}'.")

    if args.create_timeline and added_items:
        tl_name = f"{day_label}_{cam_label}_{roll_label}_Dailies"
        tl = media_pool.CreateTimelineFromClips(tl_name, added_items)
        if tl:
            print(f"[Resolve Import] Created timeline: {tl_name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
