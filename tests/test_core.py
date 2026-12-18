"""Comprehensive automated tests for ReelVault core engine, MHL, crash recovery, and UI."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

# Ensure footage-offload root is on sys.path
APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.engine import OffloadEngine
from core.hashing import HASH_ALGORITHMS, MultiHasher, compute_c4_id, hash_file
from core.mhl import read_ascmhl_v2
from core.models import (
    ActionScope,
    ActionTrigger,
    DestinationConfig,
    DestStatus,
    JobStatus,
    PostActionConfig,
    ProjectConfig,
    VerificationOrder,
)
from core.storage import AppStorage
from core.templates import (
    build_source_metadata,
    extract_shoot_date,
    guess_camera_and_roll,
    resolve_destination_folder,
)


def _create_sample_card(card_dir: Path) -> dict[str, bytes]:
    """Create a realistic nested camera card structure with binary media files."""
    files = {
        "CLIP/A001C001_260606_R1P8.mov": os.urandom(256 * 1024),
        "CLIP/A001C002_260606_R1P8.mov": os.urandom(180 * 1024),
        "CLIP/A001C001_260606_R1P8.xml": b"<clip><camera>A</camera><reel>A001</reel></clip>",
        "LUT/ShowLUT.cube": b"TITLE \"Show\"\nLUT_3D_SIZE 2\n0 0 0\n1 1 1\n",
        "AUDIO/T001_MIX.wav": os.urandom(96 * 1024),
    }
    for rel, content in files.items():
        p = card_dir.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    return files


class TestHashing(unittest.TestCase):
    def test_all_required_algorithms_available_and_consistent(self):
        for required in ("xxh64", "xxh3_64", "xxh3_128", "md5", "sha1", "sha256", "blake2b", "blake3"):
            self.assertIn(required, HASH_ALGORITHMS)
            self.assertTrue(HASH_ALGORITHMS[required].available, f"{required} should be available")

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "sample.bin"
            data = b"ReelVault DIT Checksum Test Payload " * 4096
            f.write_bytes(data)

            algos = ["xxh64", "xxh3_64", "md5", "blake3"]
            mh = MultiHasher(algos)
            mh.update(data[:1000])
            mh.update(data[1000:])
            expected = mh.hexdigests()

            actual = hash_file(f, algos, chunk_size=4096)
            self.assertEqual(expected, actual)

    def test_c4_id_format(self):
        c4 = compute_c4_id(b"hello world")
        self.assertEqual(len(c4), 90)
        self.assertTrue(c4.startswith("c4"))


class TestTemplatesAndMetadata(unittest.TestCase):
    def test_guess_camera_and_roll(self):
        self.assertEqual(guess_camera_and_roll("A001R2EC"), ("A", "A001R2EC"))
        self.assertEqual(guess_camera_and_roll("B014_0612"), ("B", "B014_0612"))
        self.assertEqual(guess_camera_and_roll("CAM_C_CARD02"), ("C", "CAM_C_CARD02"))

    def test_mp4_mvhd_and_exif_shoot_date_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            # Synthetic MP4 with mvhd creation time = 2025-07-15 12:00:00 UTC
            # Seconds between 1904-01-01 and 2025-07-15T12:00:00Z:
            from datetime import datetime, timezone
            sec = int((datetime(2025, 7, 15, 12, 0, 0, tzinfo=timezone.utc) - datetime(1904, 1, 1, tzinfo=timezone.utc)).total_seconds())
            mp4_dir = Path(td) / "mp4_card"
            mp4_dir.mkdir()
            mvhd_payload = b"\x00\x00\x00\x20mvhd\x00\x00\x00\x00" + struct.pack(">I", sec) + b"\x00" * 16
            (mp4_dir / "A001C001.mp4").write_bytes(b"\x00" * 32 + mvhd_payload)
            dt = extract_shoot_date(mp4_dir)
            self.assertEqual(dt.strftime("%Y-%m-%d"), "2025-07-15")

            # Synthetic JPEG with EXIF date
            jpg_dir = Path(td) / "jpg_card"
            jpg_dir.mkdir()
            (jpg_dir / "IMG_0001.jpg").write_bytes(b"\xff\xd8\xff\xe1Exif\x00\x002024:11:03 08:22:11\x00")
            dt2 = extract_shoot_date(jpg_dir)
            self.assertEqual(dt2.strftime("%Y-%m-%d"), "2024-11-03")

    def test_destination_folder_template_preserves_safety(self):
        proj = ProjectConfig(
            name="Feature: Film?",
            code="FEAT",
            dit_name="Brendon",
            default_day="Day03",
            default_camera="A",
            folder_template="{project}/{shoot_date}/{day}/{camera}_{roll}/{custom}",
        )
        with tempfile.TemporaryDirectory() as td:
            card = Path(td) / "A001R2EC"
            card.mkdir()
            meta = build_source_metadata(card, proj, overrides={"custom": ""})
            resolved = resolve_destination_folder(Path(td) / "Dest", proj.folder_template, meta)
            # Ensure invalid Windows chars ':' and '?' were sanitized and empty {custom} omitted
            self.assertNotIn(":", resolved.name)
            self.assertNotIn("?", str(resolved))
            self.assertEqual(resolved.name, "A_A001R2EC")
            self.assertEqual(resolved.parent.name, "Day03")

    def test_default_exact_source_folder_name_preserved(self):
        proj = ProjectConfig(name="Commercial Shoot", code="COMM")
        self.assertEqual(proj.folder_template, "{source_name}")
        with tempfile.TemporaryDirectory() as td:
            src_name = "_01_Day2__B-Cam RAW"
            src_dir = Path(td) / src_name
            src_dir.mkdir()
            dest_base = Path(td) / "Dest"
            meta = build_source_metadata(src_dir, proj)
            resolved = resolve_destination_folder(dest_base, proj.folder_template, meta)
            self.assertEqual(resolved, dest_base / src_name)

    def test_macos_hidden_volumes_filtered(self):
        from core.drives import _is_hidden_macos_mount

        # Hidden system/internal volumes should be excluded
        self.assertTrue(_is_hidden_macos_mount("/System/Volumes/Data", "apfs", "rw,local,dontbrowse"))
        self.assertTrue(_is_hidden_macos_mount("/System/Volumes/VM", "apfs", "rw,local,dontbrowse"))
        self.assertTrue(_is_hidden_macos_mount("/System/Volumes/Preboot", "apfs", "rw,local,dontbrowse"))
        self.assertTrue(_is_hidden_macos_mount("/Volumes/Recovery", "apfs", "rw,local,dontbrowse"))
        self.assertTrue(_is_hidden_macos_mount("/Volumes/.timemachine", "apfs", "rw,local"))
        self.assertTrue(_is_hidden_macos_mount("/dev", "devfs", "rw,local"))

        # Real user-visible volumes should remain visible
        self.assertFalse(_is_hidden_macos_mount("/Volumes/DUMP", "hfs", "rw,nosuid,local"))
        self.assertFalse(_is_hidden_macos_mount("/Volumes/Foxtrot", "apfs", "rw,nosuid,local"))
        self.assertFalse(_is_hidden_macos_mount("/Volumes/Amarcord", "smbfs", "rw,nosuid"))
        self.assertFalse(_is_hidden_macos_mount("/", "apfs", "ro,local,rootfs"))

    def test_davinci_resolve_import_prompt_and_default_folder_bin(self):
        from scripts import davinci_resolve_import as dri

        manifest_data = {
            "project": {"name": "Feature Doc"},
            "source": {
                "path": "/Volumes/Foxtrot/Day02_Interviews",
                "label": "Day02_Interviews",
                "total_files": 4,
            },
            "metadata": {"day": "Day01", "camera": "A", "roll": "A001R2EC"},
            "destinations": [
                {
                    "resolved_root": "/Volumes/DUMP/Day02_Interviews",
                    "files_verified": 4,
                }
            ],
        }
        self.assertEqual(
            dri.resolve_default_bin_name(manifest_data, Path("/Volumes/DUMP/Day02_Interviews")),
            "Day02_Interviews",
        )
        self.assertEqual(dri.parse_bin_segments("Day02 / B-Cam\\Selects"), ["Day02", "B-Cam", "Selects"])

        class _FakeFolder:
            def __init__(self, name: str):
                self._name = name
                self._subs: list[_FakeFolder] = []

            def GetName(self):
                return self._name

            def GetSubFolderList(self):
                return list(self._subs)

        class _FakeMediaPool:
            def __init__(self):
                self.root = _FakeFolder("Master")
                self.current = self.root

            def GetRootFolder(self):
                return self.root

            def AddSubFolder(self, parent, name):
                child = _FakeFolder(name)
                parent._subs.append(child)
                return child

            def SetCurrentFolder(self, folder):
                self.current = folder

        class _FakeMediaStorage:
            def __init__(self):
                self.imported_paths: list[str] = []

            def AddItemListToMediaPool(self, paths):
                self.imported_paths.extend(paths)
                return ["clip1", "clip2"]

        with tempfile.TemporaryDirectory() as td:
            mpath = Path(td) / "manifest.json"
            mpath.write_text(json.dumps(manifest_data), encoding="utf-8")

            # 1. User clicks Skip Import -> exits 0 and does not connect to Resolve
            with (
                mock.patch.object(sys, "argv", ["davinci_resolve_import.py", "--manifest", str(mpath)]),
                mock.patch.object(dri, "prompt_for_import", return_value=(False, "Day02_Interviews")) as p_mock,
                mock.patch.object(dri, "load_davinci_resolve_module") as load_mock,
            ):
                rc = dri.main()
            self.assertEqual(rc, 0)
            p_mock.assert_called_once()
            self.assertEqual(p_mock.call_args.kwargs["default_bin"], "Day02_Interviews")
            load_mock.assert_not_called()

            # 2. User confirms with edited nested bin name -> creates nested bins & imports
            fake_pool = _FakeMediaPool()
            fake_storage = _FakeMediaStorage()
            fake_project = mock.MagicMock()
            fake_project.GetMediaPool.return_value = fake_pool
            fake_pm = mock.MagicMock()
            fake_pm.GetCurrentProject.return_value = fake_project
            fake_resolve = mock.MagicMock()
            fake_resolve.GetProjectManager.return_value = fake_pm
            fake_resolve.GetMediaStorage.return_value = fake_storage
            fake_dvr = mock.MagicMock()
            fake_dvr.scriptapp.return_value = fake_resolve

            with (
                mock.patch.object(sys, "argv", ["davinci_resolve_import.py", "--manifest", str(mpath)]),
                mock.patch.object(dri, "prompt_for_import", return_value=(True, "Interviews/Edited_Bin")),
                mock.patch.object(dri, "load_davinci_resolve_module", return_value=fake_dvr),
            ):
                rc2 = dri.main()
            self.assertEqual(rc2, 0)
            self.assertEqual(fake_pool.current.GetName(), "Edited_Bin")
            self.assertEqual([s.GetName() for s in fake_pool.root.GetSubFolderList()], ["Interviews"])
            self.assertEqual(fake_storage.imported_paths, ["/Volumes/DUMP/Day02_Interviews"])

            # 3. --no-prompt uses the selected offload folder name directly
            fake_pool3 = _FakeMediaPool()
            fake_project.GetMediaPool.return_value = fake_pool3
            with (
                mock.patch.object(
                    sys, "argv", ["davinci_resolve_import.py", "--manifest", str(mpath), "--no-prompt"]
                ),
                mock.patch.object(dri, "load_davinci_resolve_module", return_value=fake_dvr),
            ):
                rc3 = dri.main()
            self.assertEqual(rc3, 0)
            self.assertEqual(fake_pool3.current.GetName(), "Day02_Interviews")


class TestOffloadEngine(unittest.TestCase):
    def test_preflight_blocks_insufficient_disk_space(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            card = root / "A001R2EC"
            _create_sample_card(card)
            dest1 = root / "Dest1"
            dest1.mkdir()

            storage = AppStorage(root / "data")
            engine = OffloadEngine(storage)
            proj = ProjectConfig(
                name="SpaceTest",
                destinations=[DestinationConfig(label="TinyDrive", path=str(dest1), min_free_gb=0.0)],
            )
            job = engine.create_job(proj, card)

            # Mock disk usage to only 1024 bytes free
            with mock.patch("core.engine.get_disk_usage_for_destination", return_value=(10_000, 8_976, 1024)):
                result = engine.run_job(job)

            self.assertEqual(result.status, JobStatus.PREFLIGHT_FAILED.value)
            self.assertEqual(result.destinations[0].status, DestStatus.INSUFFICIENT_SPACE.value)
            # Zero files copied!
            self.assertFalse(Path(result.destinations[0].resolved_root).exists())

    def test_simultaneous_dual_hash_post_drive_mhl_reports_and_post_action(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            card = root / "A001R2EC"
            expected_files = _create_sample_card(card)
            dest1 = root / "RAID_A"
            dest2 = root / "SHUTTLE_B"
            dest1.mkdir()
            dest2.mkdir()

            # Write a real post-offload Python script to verify hook execution
            marker_out = root / "post_action_output.json"
            hook_script = root / "resolve_mock_hook.py"
            hook_script.write_text(
                "import argparse, json, os\n"
                "from pathlib import Path\n"
                "p = argparse.ArgumentParser()\n"
                "p.add_argument('--manifest', required=True)\n"
                "args = p.parse_args()\n"
                "m = json.loads(Path(args.manifest).read_text(encoding='utf-8'))\n"
                f"Path({str(marker_out)!r}).write_text(json.dumps({{'project': m['project']['name'], 'dest_count': len(m['destinations']), 'env_roll': os.environ.get('REELVAULT_ROLL')}}), encoding='utf-8')\n"
                "print('Mock Resolve hook succeeded!')\n",
                encoding="utf-8",
            )

            storage = AppStorage(root / "data")
            engine = OffloadEngine(storage)
            proj = ProjectConfig(
                name="CommercialShoot",
                code="COMM",
                dit_name="Brendon",
                primary_hash="xxh64",
                secondary_hash="md5",
                verification_order=VerificationOrder.POST_DRIVE.value,
                max_concurrent_destinations=0,  # All simultaneous single-read fan-out
                generate_ascmhl_v2=True,
                generate_legacy_mhl_v1=True,
                export_reports=True,
                report_formats=["html", "csv", "json"],
                destinations=[
                    DestinationConfig(label="RAID A", path=str(dest1), min_free_gb=0.0),
                    DestinationConfig(label="Shuttle B", path=str(dest2), min_free_gb=0.0),
                ],
                post_actions=[
                    PostActionConfig(
                        name="Mock Resolve Import",
                        enabled=True,
                        script_path=str(hook_script),
                        trigger=ActionTrigger.ON_SUCCESS.value,
                        scope=ActionScope.AFTER_ALL.value,
                    )
                ],
            )

            job = engine.create_job(proj, card)
            result = engine.run_job(job, post_actions=proj.post_actions)

            self.assertEqual(result.status, JobStatus.COMPLETED.value)
            self.assertEqual(result.total_files, len(expected_files))

            for d in result.destinations:
                self.assertEqual(d.status, DestStatus.COMPLETED.value)
                self.assertEqual(d.files_verified, len(expected_files))
                out_root = Path(d.resolved_root)

                # Verify original camera filenames & relative hierarchy untouched
                for rel, raw_bytes in expected_files.items():
                    copied = out_root.joinpath(*rel.split("/"))
                    self.assertTrue(copied.exists(), f"Missing {rel}")
                    self.assertEqual(copied.read_bytes(), raw_bytes)

                # Verify ASC MHL v2.0 structure & chain XML
                mhl2 = Path(d.mhl_v2_path)
                self.assertTrue(mhl2.exists())
                self.assertEqual(mhl2.parent.name, "ascmhl")
                chain_xml = mhl2.parent / "ascmhl_chain.xml"
                self.assertTrue(chain_xml.exists())

                tree = ET.parse(mhl2)
                xml_root = tree.getroot()
                self.assertEqual(xml_root.attrib.get("version"), "2.0")
                tags = [el.tag.split("}")[-1] for el in xml_root.iter()]
                self.assertIn("creatorinfo", tags)
                self.assertIn("processinfo", tags)
                self.assertIn("hash", tags)
                self.assertIn("xxh64", tags)
                self.assertIn("md5", tags)
                self.assertIn("directoryhash", tags)
                self.assertIn("content", tags)
                self.assertIn("structure", tags)

                chain_tree = ET.parse(chain_xml)
                chain_tags = [el.tag.split("}")[-1] for el in chain_tree.iter()]
                self.assertIn("hashlistreference", chain_tags)
                self.assertIn("c4", chain_tags)

                # Verify Legacy MHL v1.1
                mhl1 = Path(d.mhl_v1_path)
                self.assertTrue(mhl1.exists())
                v1_root = ET.parse(mhl1).getroot()
                self.assertEqual(v1_root.attrib.get("version"), "1.1")

                # Verify Reports (HTML, CSV, JSON) exist outside MHL tree
                self.assertEqual(len(d.report_paths), 3)
                for rp in d.report_paths:
                    self.assertTrue(Path(rp).exists())
                    self.assertNotIn(str(out_root), rp)

            # Verify Post-Offload Python script ran and received manifest + env vars
            self.assertEqual(len(result.post_action_results), 1)
            self.assertEqual(result.post_action_results[0].exit_code, 0)
            self.assertTrue(marker_out.exists())
            hook_data = json.loads(marker_out.read_text(encoding="utf-8"))
            self.assertEqual(hook_data["project"], "CommercialShoot")
            self.assertEqual(hook_data["dest_count"], 2)
            self.assertEqual(hook_data["env_roll"], "A001R2EC")

    def test_sequential_per_file_verify_and_batched_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            card = root / "B002_0612"
            expected_files = _create_sample_card(card)
            d1, d2, d3 = root / "D1", root / "D2", root / "D3"
            for d in (d1, d2, d3):
                d.mkdir()

            storage = AppStorage(root / "data")
            engine = OffloadEngine(storage)

            # Sequential (1 at a time) + Per-File Inline Verify + XXH3-64
            proj_seq = ProjectConfig(
                name="SeqProject",
                primary_hash="xxh3_64",
                verification_order=VerificationOrder.PER_FILE.value,
                max_concurrent_destinations=1,
                export_reports=False,
                destinations=[
                    DestinationConfig(label="Drive 1", path=str(d1), min_free_gb=0.0),
                    DestinationConfig(label="Drive 2", path=str(d2), min_free_gb=0.0),
                ],
            )
            job_seq = engine.create_job(proj_seq, card)
            res_seq = engine.run_job(job_seq)
            self.assertEqual(res_seq.status, JobStatus.COMPLETED.value)
            # In sequential mode, Drive 1 completed_at <= Drive 2 started_at
            self.assertLessEqual(res_seq.destinations[0].completed_at, res_seq.destinations[1].started_at)

            # Batched (2 at a time across 3 destinations) + BLAKE3
            proj_batch = ProjectConfig(
                name="BatchProject",
                primary_hash="blake3",
                verification_order=VerificationOrder.POST_DRIVE.value,
                max_concurrent_destinations=2,
                export_reports=False,
                destinations=[
                    DestinationConfig(label="Drive 1", path=str(d1 / "batch"), min_free_gb=0.0),
                    DestinationConfig(label="Drive 2", path=str(d2 / "batch"), min_free_gb=0.0),
                    DestinationConfig(label="Drive 3", path=str(d3 / "batch"), min_free_gb=0.0),
                ],
            )
            job_batch = engine.create_job(proj_batch, card)
            res_batch = engine.run_job(job_batch)
            self.assertEqual(res_batch.status, JobStatus.COMPLETED.value)
            for dst in res_batch.destinations:
                self.assertEqual(dst.files_verified, len(expected_files))

    def test_crash_recovery_and_destination_scan_resume(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            card = root / "A009_CRASH"
            expected_files = _create_sample_card(card)
            dest1 = root / "CrashDest"
            dest1.mkdir()

            storage = AppStorage(root / "data")
            engine = OffloadEngine(storage)
            proj = ProjectConfig(
                name="CrashTest",
                primary_hash="xxh64",
                secondary_hash="md5",
                verification_order=VerificationOrder.POST_DRIVE.value,
                export_reports=False,
                destinations=[DestinationConfig(label="Main", path=str(dest1), min_free_gb=0.0)],
            )
            job = engine.create_job(proj, card)
            dest_root = Path(job.destinations[0].resolved_root)

            # Simulate mid-offload crash state on destination:
            # 1. One intact file (should be verified & SKIPPED on resume!)
            intact_rel = "CLIP/A001C001_260606_R1P8.mov"
            p_intact = dest_root.joinpath(*intact_rel.split("/"))
            p_intact.parent.mkdir(parents=True, exist_ok=True)
            p_intact.write_bytes(expected_files[intact_rel])

            # 2. One same-size CORRUPTED file (must be detected via hash mismatch & re-copied!)
            corrupt_rel = "CLIP/A001C002_260606_R1P8.mov"
            p_corrupt = dest_root.joinpath(*corrupt_rel.split("/"))
            bad_bytes = bytearray(expected_files[corrupt_rel])
            bad_bytes[100] ^= 0xFF
            p_corrupt.write_bytes(bytes(bad_bytes))

            # 3. One size-mismatched truncated file (must be re-copied!)
            trunc_rel = "AUDIO/T001_MIX.wav"
            p_trunc = dest_root.joinpath(*trunc_rel.split("/"))
            p_trunc.parent.mkdir(parents=True, exist_ok=True)
            p_trunc.write_bytes(expected_files[trunc_rel][:1024])

            # 4. Leftover .rvpart partial temp file (must be deleted!)
            stale_part = dest_root / "LUT" / "ShowLUT.cube.rvpart"
            stale_part.parent.mkdir(parents=True, exist_ok=True)
            stale_part.write_bytes(b"partial garbage")

            # Simulate app crashing while job was RUNNING
            job.status = JobStatus.RUNNING.value
            storage.save_job(job)

            # Restart app storage: should detect crashed job as INTERRUPTED
            reloaded = storage.load_all_jobs(mark_crashed_as_interrupted=True)
            self.assertEqual(len(reloaded), 1)
            self.assertEqual(reloaded[0].status, JobStatus.INTERRUPTED.value)

            # Now resume job with destination scan!
            resumed = engine.run_job(reloaded[0], resume_scan=True)
            self.assertEqual(resumed.status, JobStatus.COMPLETED.value)
            d0 = resumed.destinations[0]
            self.assertEqual(d0.files_skipped_existing, 1)  # Only the 1 intact file skipped!
            self.assertEqual(d0.files_verified, len(expected_files))
            self.assertFalse(stale_part.exists())  # .rvpart cleaned up!

            # Every single file on destination must now match source byte-for-byte
            for rel, raw_bytes in expected_files.items():
                actual = dest_root.joinpath(*rel.split("/")).read_bytes()
                self.assertEqual(actual, raw_bytes, f"Mismatch on {rel} after crash-resume!")

    def test_existing_ascmhl_manifest_skips_rehashing_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            card = root / "Card_A010"
            initial_files = _create_sample_card(card)
            dest1 = root / "RAID_MHL"
            dest1.mkdir()

            storage = AppStorage(root / "data")
            engine = OffloadEngine(storage)
            proj = ProjectConfig(
                name="MHLResumeTest",
                primary_hash="xxh64",
                verification_order=VerificationOrder.POST_DRIVE.value,
                generate_ascmhl_v2=True,
                export_reports=False,
                verify_existing_ascmhl=True,
                destinations=[DestinationConfig(label="RAID", path=str(dest1), min_free_gb=0.0)],
            )

            # 1. First offload copies & verifies initial 5 files and writes generation 0001 ASC MHL
            job1 = engine.create_job(proj, card)
            res1 = engine.run_job(job1)
            self.assertEqual(res1.status, JobStatus.COMPLETED.value)
            out_root = Path(res1.destinations[0].resolved_root)

            mhl_info = read_ascmhl_v2(out_root)
            self.assertTrue(mhl_info.exists)
            self.assertTrue(mhl_info.chain_valid)
            self.assertEqual(mhl_info.generations_loaded, 1)
            self.assertEqual(len(mhl_info.files), len(initial_files))

            # 2. Add 2 new files to the source card, then start a brand-new offload to the same destination
            new_files = {
                "CLIP/A001C003_260606_R1P8.mov": os.urandom(140 * 1024),
                "AUDIO/T002_MIX.wav": os.urandom(64 * 1024),
            }
            for rel, content in new_files.items():
                p = card.joinpath(*rel.split("/"))
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)

            hashed_paths: list[str] = []
            real_hash_file = hash_file

            def _tracking_hash(fp, *args, **kwargs):
                hashed_paths.append(Path(fp).name)
                return real_hash_file(fp, *args, **kwargs)

            job2 = engine.create_job(proj, card)
            with mock.patch("core.engine.hash_file", side_effect=_tracking_hash):
                res2 = engine.run_job(job2, resume_scan=True, verify_existing_ascmhl=True)

            self.assertEqual(res2.status, JobStatus.COMPLETED.value)
            d2 = res2.destinations[0]
            self.assertEqual(d2.files_skipped_existing, len(initial_files))
            self.assertEqual(d2.files_skipped_via_mhl, len(initial_files))
            self.assertEqual(d2.files_verified, len(initial_files) + len(new_files))
            # None of the 5 previously-verified files should have been re-hashed!
            for rel in initial_files:
                self.assertNotIn(Path(rel).name, hashed_paths)
            # The 2 new files WERE readback-verified
            for rel in new_files:
                self.assertIn(Path(rel).name, hashed_paths)

            # Generation 0002 should now be appended in ascmhl_chain.xml with all 7 files
            mhl_info2 = read_ascmhl_v2(out_root)
            self.assertTrue(mhl_info2.chain_valid)
            self.assertEqual(mhl_info2.generations_loaded, 2)
            self.assertEqual(len(mhl_info2.files), len(initial_files) + len(new_files))

            # 3. Tamper with the latest .mhl manifest -> C4 check must fail & fall back to live hashing
            latest_mhl = Path(d2.mhl_v2_path)
            latest_mhl.write_text(latest_mhl.read_text(encoding="utf-8") + "\n<!-- tampered -->\n", encoding="utf-8")
            tampered_info = read_ascmhl_v2(out_root)
            self.assertFalse(tampered_info.chain_valid)

            job3 = engine.create_job(proj, card)
            res3 = engine.run_job(job3, resume_scan=True, verify_existing_ascmhl=True)
            self.assertEqual(res3.status, JobStatus.COMPLETED.value)
            d3 = res3.destinations[0]
            # Tampered MHL was rejected (0 via MHL), fell back to live hash and still skipped intact files
            self.assertEqual(d3.files_skipped_via_mhl, 0)
            self.assertEqual(d3.files_skipped_existing, len(initial_files) + len(new_files))


class TestQtUISmoke(unittest.TestCase):
    def test_main_window_and_dialogs_instantiate_cleanly(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow
        from ui.project_dialog import ProjectSettingsDialog

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            win = MainWindow(app_root=Path(td))
            self.assertTrue(win.drop_zone.rb_exact_name.isChecked())
            self.assertFalse(win.drop_zone.meta_row_widget.isVisible())
            dlg = ProjectSettingsDialog(win.active_project, app_root=APP_ROOT, parent=win)
            self.assertTrue(dlg.rb_exact_folder.isChecked())
            self.assertTrue(dlg.verify_ascmhl_chk.isChecked())
            self.assertEqual(dlg.tabs.count(), 5)
            dlg.close()
            win.close()
        app.processEvents()

    def test_drive_row_browse_folder_starts_at_drive_root(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from core.drives import DriveInfo
        from ui.drives_panel import DriveRowWidget

        app = QApplication.instance() or QApplication([])
        drive = DriveInfo(
            mountpoint="/Volumes/Foxtrot",
            drive_letter="",
            volume_label="Foxtrot",
            filesystem="apfs",
            drive_type="Removable",
            is_removable=True,
            total_bytes=4_000_000_000_000,
            used_bytes=1_000_000_000_000,
            free_bytes=3_000_000_000_000,
        )
        row = DriveRowWidget(drive)
        emitted: list[str] = []
        row.offload_clicked.connect(emitted.append)

        with mock.patch(
            "ui.drives_panel.QFileDialog.getExistingDirectory",
            return_value="/Volumes/Foxtrot/Day02_Interviews",
        ) as dlg_mock:
            row.browse_btn.click()

        dlg_mock.assert_called_once()
        self.assertEqual(dlg_mock.call_args.args[2], "/Volumes/Foxtrot")
        self.assertEqual(emitted, ["/Volumes/Foxtrot/Day02_Interviews"])

        # Cancelling the dialog emits nothing
        with mock.patch("ui.drives_panel.QFileDialog.getExistingDirectory", return_value=""):
            row.browse_btn.click()
        self.assertEqual(emitted, ["/Volumes/Foxtrot/Day02_Interviews"])

        row.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
