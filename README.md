# ReelVault — DIT Footage Offload & Verification Studio

A project-based, checksum-verified camera card offloading desktop application built with Python & PySide6 for on-set DIT and cinematography workflows.

## Key Features

- **Project-Based Configuration**: Each project stores its own destinations, destination folder naming template, hash algorithms, verification order, destination concurrency, MHL standards, reports, and post-offload scripts.
- **Fast Single- & Dual-Hash Verification**:
  - `xxHash64` (`xxh64`), `XXH3-64` (`xxh3`), `XXH3-128` (`xxh128`), `xxHash32`
  - `MD5`, `BLAKE3`, `BLAKE2b`, `SHA-1`, `SHA-256`
  - **Dual-Hash Mode**: Compute two algorithms (e.g., `xxHash64 + MD5`) in a single read pass and verify both on readback.
- **Pre-Flight Disk Space Guard**: Scans source size (accounting for already-verified files on resume), checks available space + reserve buffer on every enabled destination (including multiple destinations on the same physical volume), and blocks the transfer before copying if space is insufficient.
- **Flexible Destination Concurrency**:
  - **All Simultaneous**: Reads the camera card *once* and fans out parallel writes to all destination drives.
  - **Sequential (1 at a time)**: Completes Destination 1, then Destination 2, etc.
  - **Batched (2x / 3x / 4x)**: Offloads to N destinations concurrently per batch.
- **Configurable Verification Order**:
  - **Post-Drive**: Copy all files first, then read back and verify the entire drive.
  - **Per-File Inline**: Immediately read back and verify each individual file right after it copies.
  - **Source Hash Only**: Compute source checksums without destination readback.
- **Safe Variable Folder Naming (Camera Originals Never Renamed)**:
  - Template tokens: `{project}`, `{project_code}`, `{source_name}`, `{volume_label}`, `{drive_letter}`, `{shoot_date}`, `{shoot_date_compact}`, `{transfer_date}`, `{day}`, `{camera}`, `{roll}`, `{dit}`, `{custom}`.
  - Automatically extracts `{shoot_date}` from QuickTime/MP4 `mvhd` or EXIF headers (falling back to earliest media modification timestamp) and auto-guesses camera/roll from cinema card names (`A001R2EC`, etc.).
- **Drag-and-Drop + Live Attached Drives + Recent Drives**:
  - Drag folders or entire drives directly from Windows Explorer.
  - Auto-polling Attached Drives sidebar (highlights removable cards) & Recent Drives/Transfers history.
- **ASC MHL v2.0 & Optional Legacy MHL v1.1**:
  - Generates spec-compliant `ascmhl/` directories with sequential `.mhl` manifests, bottom-up directory `<content>` & `<structure>` hashes, and `ascmhl_chain.xml` with SMPTE ST 2114 C4 IDs.
  - Optional toggle to also emit Legacy MHL v1.1 manifests at the offload root.
- **Crash Recovery & Destination-Scan Resume**:
  - Atomic `.rvpart` temporary writes and per-file atomic JSON checkpoints.
  - On restart after a crash or disconnect, scans destinations, cleans partial files, hashes existing matching-size files to skip verified data, and resumes only missing or mismatched files.
- **Post-Offload Actions (DaVinci Resolve Ready)**:
  - Attach custom Python scripts or executables triggered on success, error, or any completion (after all destinations or per destination).
  - Includes a ready-to-use `scripts/davinci_resolve_import.py` starter script.
- **Reports & Audio Alerts**:
  - Generates clean HTML, CSV, and JSON transfer reports (kept outside the ASC MHL tree to preserve MHL directory integrity) and plays completion/error audio alerts.

## Installation on Any Computer

### Option 1 — One-Line `pip install` from GitHub (Fastest)

```powershell
pip install git+https://github.com/ambustion/reelvault.git
```

Then launch from anywhere:

```powershell
reelvault
```

*(When installed via `pip`, projects, job checkpoints, and reports are stored in `%LOCALAPPDATA%\ReelVault` on Windows or `~/.reelvault` on macOS/Linux.)*

### Option 2 — Clone + One-Click Launchers (Windows & macOS)

```bash
git clone https://github.com/ambustion/reelvault.git
cd reelvault
```

- **Windows:** Double-click **`install.bat`** (creates a local `.venv` and installs all dependencies), then launch anytime with **`run.bat`**.
- **macOS:** Double-click **`run.command`** in Finder (automatically creates `.venv` and installs dependencies on first launch, then launches ReelVault).

### Option 3 — Manual / Developer Run

```powershell
git clone https://github.com/ambustion/reelvault.git
cd reelvault
pip install -r requirements.txt
python main.py
```

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
