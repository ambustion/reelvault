"""ASC MHL v2.0 and Legacy MHL v1.1 manifest generation.

Implements:
- ASC MHL v2.0 (urn:ASC:MHL:v2.0):
  * `ascmhl/` directory inside the offload root
  * Sequential generation manifest `0001_<root>_<YYYY-MM-DD>_<HHMMSS>Z.mhl`
  * `<creatorinfo>`, `<processinfo>`, `<hashes>` with `<hash>` entries
  * Bottom-up `<directoryhash>` with `<content>` and `<structure>` hashes
  * `ascmhl_chain.xml` (urn:ASC:MHL:DIRECTORY:v2.0) with SMPTE ST 2114 C4 IDs
- Legacy MHL v1.1 (optional toggle):
  * `<root>_<YYYY-MM-DD>_<HHMMSS>.mhl` at the offload root
"""

from __future__ import annotations

import os
import re
import socket
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from xml.dom import minidom

from core.hashing import HASH_ALGORITHMS, compute_c4_file, create_hasher

TOOL_NAME = "ReelVault"
TOOL_VERSION = "1.0.0"
ASCMHL_NS = "urn:ASC:MHL:v2.0"
ASCMHL_DIR_NS = "urn:ASC:MHL:DIRECTORY:v2.0"


def _iso_utc(ts: Optional[float] = None) -> str:
    if ts is None:
        dt = datetime.now(timezone.utc)
    else:
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _pretty_xml(elem: ET.Element) -> bytes:
    raw = ET.tostring(elem, encoding="utf-8", xml_declaration=True)
    parsed = minidom.parseString(raw)
    return parsed.toprettyxml(indent="  ", encoding="UTF-8")


def _ascmhl_tag_for(algo: str) -> str:
    info = HASH_ALGORITHMS.get(algo)
    if info and info.ascmhl_tag:
        return info.ascmhl_tag
    return algo


def _legacy_mhl_tag_for(algo: str) -> Optional[str]:
    info = HASH_ALGORITHMS.get(algo)
    if info and info.legacy_mhl_tag:
        return info.legacy_mhl_tag
    return None


def _build_tag_to_algo_map() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for key, info in HASH_ALGORITHMS.items():
        mapping[key.lower()] = key
        if info.ascmhl_tag:
            mapping[info.ascmhl_tag.lower()] = key
        if info.legacy_mhl_tag:
            mapping[info.legacy_mhl_tag.lower()] = key
    # Common aliases used by third-party MHL tools
    mapping.setdefault("xxhash64", "xxh64")
    mapping.setdefault("xxhash64be", "xxh64")
    mapping.setdefault("xxhash", "xxh32")
    return mapping


_TAG_TO_ALGO: Dict[str, str] = _build_tag_to_algo_map()


@dataclass
class AscmhlFileRecord:
    rel_path: str
    size: Optional[int] = None
    mtime: Optional[float] = None
    hashes: Dict[str, str] = field(default_factory=dict)
    actions: Dict[str, str] = field(default_factory=dict)


@dataclass
class AscmhlManifestData:
    exists: bool = False
    chain_valid: bool = False
    chain_present: bool = False
    generations_loaded: int = 0
    files: Dict[str, AscmhlFileRecord] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


def _parse_iso_timestamp(value: str) -> Optional[float]:
    text = (value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def read_ascmhl_v2(offload_root: str | Path) -> AscmhlManifestData:
    """Read and validate an existing ASC MHL v2.0 folder (`ascmhl/`) inside offload_root.

    - Verifies `ascmhl_chain.xml` SMPTE ST 2114 C4 integrity IDs when present.
    - Merges `<hash>` records in chronological generation order.
    - Ignores/invalidates any hash entries whose action is `failed`.
    """
    result = AscmhlManifestData()
    ascmhl_dir = Path(offload_root) / "ascmhl"
    if not ascmhl_dir.is_dir():
        return result

    chain_path = ascmhl_dir / "ascmhl_chain.xml"
    manifest_paths: List[Path] = []

    if chain_path.exists():
        result.exists = True
        result.chain_present = True
        chain_entries = _parse_existing_chain(chain_path)
        if not chain_entries:
            result.warnings.append("ascmhl_chain.xml is empty or could not be parsed.")
            return result

        chain_ok = True
        for seq, rel_fname, expected_c4 in chain_entries:
            mpath = ascmhl_dir / rel_fname
            if not mpath.exists():
                chain_ok = False
                result.warnings.append(f"ASC MHL generation #{seq:04d} missing: {rel_fname}")
                continue
            if expected_c4:
                try:
                    actual_c4 = compute_c4_file(mpath)
                except OSError as exc:
                    chain_ok = False
                    result.warnings.append(f"Could not read {rel_fname} for C4 verification: {exc}")
                    continue
                if actual_c4 != expected_c4:
                    chain_ok = False
                    result.warnings.append(
                        f"ASC MHL C4 integrity mismatch on {rel_fname} — manifest may be corrupted or modified."
                    )
                    continue
            manifest_paths.append(mpath)

        result.chain_valid = chain_ok
        if not chain_ok:
            return result
    else:
        mhl_files = sorted(ascmhl_dir.glob("*.mhl"))
        if not mhl_files:
            return result
        result.exists = True
        result.chain_valid = True
        manifest_paths = mhl_files

    for mpath in manifest_paths:
        try:
            tree = ET.parse(mpath)
            root = tree.getroot()
        except Exception as exc:
            result.chain_valid = False
            result.warnings.append(f"Failed to parse ASC MHL manifest {mpath.name}: {exc}")
            return result

        result.generations_loaded += 1
        hashes_container = None
        for child in root:
            if child.tag.split("}")[-1] == "hashes":
                hashes_container = child
                break
        if hashes_container is None:
            continue

        for entry in hashes_container:
            if entry.tag.split("}")[-1] != "hash":
                continue

            rel_path = ""
            size_val: Optional[int] = None
            mtime_val: Optional[float] = None
            entry_hashes: Dict[str, Tuple[str, str]] = {}

            for child in entry:
                ctag = child.tag.split("}")[-1].lower()
                if ctag == "path":
                    raw_path = (child.text or "").strip().replace("\\", "/")
                    while raw_path.startswith("./"):
                        raw_path = raw_path[2:]
                    rel_path = raw_path
                    if "size" in child.attrib:
                        try:
                            size_val = int(child.attrib["size"])
                        except ValueError:
                            size_val = None
                    if "lastmodificationdate" in child.attrib:
                        mtime_val = _parse_iso_timestamp(child.attrib["lastmodificationdate"])
                else:
                    algo_key = _TAG_TO_ALGO.get(ctag)
                    if algo_key and child.text:
                        digest = child.text.strip().lower()
                        action = (child.attrib.get("action") or "").strip().lower()
                        entry_hashes[algo_key] = (digest, action)

            if not rel_path:
                continue

            rec = result.files.get(rel_path)
            if rec is None:
                rec = AscmhlFileRecord(rel_path=rel_path)
                result.files[rel_path] = rec

            if size_val is not None:
                rec.size = size_val
            if mtime_val is not None:
                rec.mtime = mtime_val

            for algo_key, (digest, action) in entry_hashes.items():
                if action == "failed":
                    rec.hashes.pop(algo_key, None)
                    rec.actions[algo_key] = "failed"
                elif digest:
                    rec.hashes[algo_key] = digest
                    rec.actions[algo_key] = action or "verified"

    return result


def _compute_directory_hashes(
    file_records: List[Tuple[str, int, float, Dict[str, str]]],
    algorithms: List[str],
) -> Dict[str, Dict[str, Tuple[str, str]]]:
    """Compute bottom-up ASC MHL v2.0 directory content & structure hashes.

    Returns:
        dir_rel_path ("" for root, "A/B" for subdirs) ->
            { algo: (content_hex, structure_hex) }
    """
    # Collect all directories present in file_records
    all_dirs = {""}
    files_in_dir: Dict[str, List[Tuple[str, Dict[str, str]]]] = defaultdict(list)
    subdirs_in_dir: Dict[str, set] = defaultdict(set)

    for rel_path, _size, _mtime, hashes in file_records:
        parts = rel_path.split("/")
        filename = parts[-1]
        parent = "/".join(parts[:-1])
        files_in_dir[parent].append((filename, hashes))

        cur = ""
        for p in parts[:-1]:
            nxt = f"{cur}/{p}" if cur else p
            all_dirs.add(nxt)
            subdirs_in_dir[cur].add(nxt)
            cur = nxt

    # Sort directories deepest-first for bottom-up aggregation
    sorted_dirs = sorted(all_dirs, key=lambda d: (d.count("/") + (1 if d else 0)), reverse=True)
    result: Dict[str, Dict[str, Tuple[str, str]]] = {}

    for d in sorted_dirs:
        result[d] = {}
        direct_files = sorted(files_in_dir.get(d, []), key=lambda x: x[0])
        direct_subdirs = sorted(subdirs_in_dir.get(d, set()))

        for algo in algorithms:
            # Content hash: sorted file hashes + sorted child directory content hashes
            content_items: List[str] = []
            for _fname, fhashes in direct_files:
                digest = fhashes.get(algo)
                if digest:
                    content_items.append(digest)
            for sub in direct_subdirs:
                sub_content, _ = result[sub].get(algo, ("", ""))
                if sub_content:
                    content_items.append(sub_content)
            content_items.sort()

            ch = create_hasher(algo)
            for item in content_items:
                ch.update(item.encode("utf-8"))
            content_digest = ch.hexdigest()

            # Structure hash: sorted (name + hash) of files and subdirs
            sh = create_hasher(algo)
            entries: List[str] = []
            for fname, fhashes in direct_files:
                digest = fhashes.get(algo, "")
                entries.append(f"f:{fname}:{digest}")
            for sub in direct_subdirs:
                sub_name = sub.split("/")[-1]
                sub_content, sub_struct = result[sub].get(algo, ("", ""))
                entries.append(f"d:{sub_name}:{sub_content}:{sub_struct}")
            entries.sort()
            for entry in entries:
                sh.update(entry.encode("utf-8"))
            structure_digest = sh.hexdigest()

            result[d][algo] = (content_digest, structure_digest)

    return result


def _parse_existing_chain(chain_path: Path) -> List[Tuple[int, str, str]]:
    """Read existing (seqnr, filename, c4) entries from ascmhl_chain.xml."""
    if not chain_path.exists():
        return []
    entries: List[Tuple[int, str, str]] = []
    try:
        tree = ET.parse(chain_path)
        root = tree.getroot()
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "hashlistreference":
                seq = int(elem.attrib.get("seqnr", len(entries) + 1))
                path_text = ""
                c4_text = ""
                for child in elem:
                    ctag = child.tag.split("}")[-1]
                    if ctag == "path" and child.text:
                        path_text = child.text.strip()
                    elif ctag == "c4" and child.text:
                        c4_text = child.text.strip()
                if path_text:
                    entries.append((seq, path_text, c4_text))
    except Exception:
        pass
    entries.sort(key=lambda x: x[0])
    return entries


def write_ascmhl_v2(
    offload_root: str | Path,
    file_records: List[Tuple[str, int, float, Dict[str, str]]],
    algorithms: List[str],
    action: str = "verified",
    dit_name: str = "",
    location: str = "",
    comment: str = "",
    ignore_patterns: Optional[List[str]] = None,
    process_type: str = "in-place",
) -> Path:
    """Create/append an ASC MHL v2.0 manifest and update ascmhl_chain.xml.

    Args:
        offload_root: Root directory of the offloaded card on a destination drive.
        file_records: List of (posix_rel_path, size_bytes, mtime_epoch, {algo: hex}).
        algorithms: List of algorithm keys recorded (e.g. ["xxh64", "md5"]).
        action: ASC MHL hash action ("original", "verified", or "failed").
    Returns:
        Path to the newly created `.mhl` manifest file inside `ascmhl/`.
    """
    root_path = Path(offload_root)
    ascmhl_dir = root_path / "ascmhl"
    ascmhl_dir.mkdir(parents=True, exist_ok=True)

    chain_path = ascmhl_dir / "ascmhl_chain.xml"
    existing_chain = _parse_existing_chain(chain_path)
    next_seq = (existing_chain[-1][0] + 1) if existing_chain else 1

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    ts_slug = now_dt.strftime("%Y-%m-%d_%H%M%SZ")
    root_name = re.sub(r"[^A-Za-z0-9._-]+", "_", root_path.name or "offload").strip("_") or "offload"
    manifest_name = f"{next_seq:04d}_{root_name}_{ts_slug}.mhl"
    manifest_path = ascmhl_dir / manifest_name

    # Build <hashlist version="2.0" xmlns="urn:ASC:MHL:v2.0">
    ET.register_namespace("", ASCMHL_NS)
    hashlist = ET.Element("hashlist", {"version": "2.0", "xmlns": ASCMHL_NS})

    # <creatorinfo>
    creatorinfo = ET.SubElement(hashlist, "creatorinfo")
    ET.SubElement(creatorinfo, "creationdate").text = now_iso
    ET.SubElement(creatorinfo, "hostname").text = socket.gethostname()
    tool_el = ET.SubElement(creatorinfo, "tool", {"version": TOOL_VERSION})
    tool_el.text = TOOL_NAME
    if location:
        ET.SubElement(creatorinfo, "location").text = location
    if comment:
        ET.SubElement(creatorinfo, "comment").text = comment
    if dit_name:
        authors = ET.SubElement(creatorinfo, "authors")
        author = ET.SubElement(authors, "author")
        ET.SubElement(author, "name").text = dit_name
        ET.SubElement(author, "role").text = "DIT"

    # <processinfo>
    processinfo = ET.SubElement(hashlist, "processinfo")
    ET.SubElement(processinfo, "process").text = process_type
    rootgroup = ET.SubElement(processinfo, "rootgroup")
    ET.SubElement(rootgroup, "path").text = root_path.name or "."

    patterns = list(ignore_patterns or [])
    if patterns:
        ignore_el = ET.SubElement(processinfo, "ignore")
        for pat in patterns:
            ET.SubElement(ignore_el, "pattern").text = pat

    # <hashes>
    hashes_el = ET.SubElement(hashlist, "hashes")
    sorted_records = sorted(file_records, key=lambda r: r[0])

    for rel_path, size, mtime, digest_map in sorted_records:
        h_el = ET.SubElement(hashes_el, "hash")
        path_el = ET.SubElement(
            h_el,
            "path",
            {
                "size": str(size),
                "lastmodificationdate": _iso_utc(mtime),
            },
        )
        path_el.text = rel_path
        for algo in algorithms:
            digest = digest_map.get(algo)
            if not digest:
                continue
            tag = _ascmhl_tag_for(algo)
            d_el = ET.SubElement(
                h_el,
                tag,
                {
                    "action": action,
                    "hashdate": now_iso,
                },
            )
            d_el.text = digest

    # Directory hashes (subdirectories + root)
    dir_hashes = _compute_directory_hashes(sorted_records, algorithms)
    for d_rel in sorted(dir_hashes.keys()):
        dh_el = ET.SubElement(hashes_el, "directoryhash")
        dir_full = root_path / d_rel if d_rel else root_path
        try:
            dmtime = dir_full.stat().st_mtime
        except OSError:
            dmtime = now_dt.timestamp()
        p_el = ET.SubElement(dh_el, "path", {"lastmodificationdate": _iso_utc(dmtime)})
        p_el.text = d_rel if d_rel else "."

        content_el = ET.SubElement(dh_el, "content")
        structure_el = ET.SubElement(dh_el, "structure")
        for algo in algorithms:
            c_hex, s_hex = dir_hashes[d_rel].get(algo, ("", ""))
            tag = _ascmhl_tag_for(algo)
            if c_hex:
                ET.SubElement(content_el, tag).text = c_hex
            if s_hex:
                ET.SubElement(structure_el, tag).text = s_hex

    # Write manifest atomically
    xml_bytes = _pretty_xml(hashlist)
    tmp_manifest = manifest_path.with_suffix(".mhl.tmp")
    with tmp_manifest.open("wb") as fh:
        fh.write(xml_bytes)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_manifest, manifest_path)

    # Compute C4 ID of the manifest and update ascmhl_chain.xml
    c4_id = compute_c4_file(manifest_path)
    existing_chain.append((next_seq, manifest_name, c4_id))

    chain_root = ET.Element("ascmhldirectory", {"version": "2.0", "xmlns": ASCMHL_DIR_NS})
    for seq, fname, ref_c4 in existing_chain:
        ref = ET.SubElement(chain_root, "hashlistreference", {"seqnr": str(seq)})
        ET.SubElement(ref, "path").text = fname
        ET.SubElement(ref, "c4").text = ref_c4

    chain_bytes = _pretty_xml(chain_root)
    tmp_chain = chain_path.with_suffix(".xml.tmp")
    with tmp_chain.open("wb") as fh:
        fh.write(chain_bytes)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_chain, chain_path)

    return manifest_path


def write_legacy_mhl_v1(
    offload_root: str | Path,
    file_records: List[Tuple[str, int, float, Dict[str, str]]],
    algorithms: List[str],
    dit_name: str = "",
) -> Path:
    """Create a Legacy MHL v1.1 manifest file at the offload root."""
    root_path = Path(offload_root)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    ts_slug = now_dt.strftime("%Y-%m-%d_%H%M%S")
    root_name = re.sub(r"[^A-Za-z0-9._-]+", "_", root_path.name or "offload").strip("_") or "offload"
    manifest_path = root_path / f"{root_name}_{ts_slug}.mhl"

    hashlist = ET.Element("hashlist", {"version": "1.1"})
    creator = ET.SubElement(hashlist, "creatorinfo")
    ET.SubElement(creator, "name").text = dit_name or os.environ.get("USERNAME", "DIT")
    ET.SubElement(creator, "username").text = os.environ.get("USERNAME", "DIT")
    ET.SubElement(creator, "hostname").text = socket.gethostname()
    ET.SubElement(creator, "tool").text = f"{TOOL_NAME} {TOOL_VERSION}"
    ET.SubElement(creator, "startdate").text = now_iso
    ET.SubElement(creator, "finishdate").text = now_iso

    for rel_path, size, mtime, digest_map in sorted(file_records, key=lambda r: r[0]):
        h_el = ET.SubElement(hashlist, "hash")
        ET.SubElement(h_el, "file").text = rel_path
        ET.SubElement(h_el, "size").text = str(size)
        ET.SubElement(h_el, "lastmodificationdate").text = _iso_utc(mtime)
        for algo in algorithms:
            digest = digest_map.get(algo)
            if not digest:
                continue
            tag = _legacy_mhl_tag_for(algo) or _ascmhl_tag_for(algo)
            ET.SubElement(h_el, tag).text = digest
        ET.SubElement(h_el, "hashdate").text = now_iso

    xml_bytes = _pretty_xml(hashlist)
    tmp_path = manifest_path.with_suffix(".mhl.tmp")
    with tmp_path.open("wb") as fh:
        fh.write(xml_bytes)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, manifest_path)
    return manifest_path
