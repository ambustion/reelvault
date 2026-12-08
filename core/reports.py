"""Transfer report generation in HTML, CSV, and JSON formats."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import List

from core.drives import format_bytes
from core.models import OffloadJob, utc_now_iso


def generate_reports(
    job: OffloadJob,
    output_dir: str | Path,
    formats: List[str],
) -> List[str]:
    """Generate requested transfer reports (html, csv, json) into output_dir."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    slug = f"{job.project_name}_{job.source_label}_{job.id}"
    safe_slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in slug).strip("_")
    created: List[str] = []

    norm_formats = [f.lower().strip() for f in formats]

    if "json" in norm_formats:
        json_path = out / f"{safe_slug}_report.json"
        payload = job.to_dict()
        payload["report_generated_at"] = utc_now_iso()
        json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        created.append(str(json_path))

    if "csv" in norm_formats:
        csv_path = out / f"{safe_slug}_checksums.csv"
        algos = job.hash_algorithms
        header = [
            "Relative Path",
            "Size (Bytes)",
            "Size",
            *[f"Source {a.upper()}" for a in algos],
            *[f"Dest: {d.label} Status" for d in job.destinations],
        ]
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            for fe in job.files:
                row = [
                    fe.rel_path,
                    fe.size,
                    format_bytes(fe.size),
                    *[fe.source_hashes.get(a, "") for a in algos],
                ]
                for d in job.destinations:
                    if fe.rel_path in d.failed_files:
                        row.append(f"FAILED: {d.failed_files[fe.rel_path]}")
                    elif fe.rel_path in d.verified_hashes:
                        row.append("VERIFIED")
                    else:
                        row.append(d.status.upper())
                writer.writerow(row)
        created.append(str(csv_path))

    if "html" in norm_formats:
        html_path = out / f"{safe_slug}_report.html"
        html_path.write_text(_render_html_report(job), encoding="utf-8")
        created.append(str(html_path))

    return created


def _render_html_report(job: OffloadJob) -> str:
    esc = html.escape
    algos = job.hash_algorithms
    status_color = {
        "completed": "#22c55e",
        "completed_with_errors": "#f59e0b",
        "failed": "#ef4444",
        "cancelled": "#94a3b8",
    }.get(job.status, "#38bdf8")

    dest_rows = []
    for d in job.destinations:
        d_color = "#22c55e" if d.status == "completed" else ("#ef4444" if d.status in ("failed", "insufficient_space") else "#f59e0b")
        mhl_links = []
        if d.mhl_v2_path:
            mhl_links.append(f"ASC MHL v2: <code>{esc(d.mhl_v2_path)}</code>")
        if d.mhl_v1_path:
            mhl_links.append(f"MHL v1.1: <code>{esc(d.mhl_v1_path)}</code>")
        dest_rows.append(
            f"""
            <tr>
              <td><strong>{esc(d.label)}</strong></td>
              <td><code>{esc(d.resolved_root)}</code></td>
              <td><span class="badge" style="background:{d_color}22;color:{d_color};border:1px solid {d_color}55">{esc(d.status.upper())}</span></td>
              <td>{d.files_verified} / {job.total_files} (Skipped existing: {d.files_skipped_existing})</td>
              <td>{esc(format_bytes(d.bytes_verified))}</td>
              <td>{'<br>'.join(mhl_links) or '—'}</td>
            </tr>
            """
        )

    file_rows = []
    for fe in job.files:
        hashes_html = "<br>".join(
            f"<span class='algo'>{esc(a.upper())}</span>: <code>{esc(fe.source_hashes.get(a, '—'))}</code>"
            for a in algos
        )
        per_dest = []
        for d in job.destinations:
            if fe.rel_path in d.failed_files:
                per_dest.append(f"<span style='color:#ef4444'>✗ {esc(d.label)}: {esc(d.failed_files[fe.rel_path])}</span>")
            elif fe.rel_path in d.verified_hashes:
                per_dest.append(f"<span style='color:#22c55e'>✓ {esc(d.label)}</span>")
            else:
                per_dest.append(f"<span style='color:#94a3b8'>• {esc(d.label)}</span>")
        file_rows.append(
            f"""
            <tr>
              <td><code>{esc(fe.rel_path)}</code></td>
              <td>{esc(format_bytes(fe.size))}</td>
              <td>{hashes_html}</td>
              <td>{' &nbsp; '.join(per_dest)}</td>
            </tr>
            """
        )

    post_rows = []
    for r in job.post_action_results:
        c = "#22c55e" if r.exit_code == 0 else "#ef4444"
        post_rows.append(
            f"""
            <tr>
              <td>{esc(r.action_name)}</td>
              <td><code>{esc(r.script_path)}</code></td>
              <td style="color:{c}">Exit {r.exit_code}</td>
              <td>{r.duration_seconds:.2f}s</td>
              <td><pre>{esc((r.stdout or r.stderr or '').strip()[:600])}</pre></td>
            </tr>
            """
        )

    post_section = ""
    if post_rows:
        post_section = f"""
        <h2>Post-Offload Actions</h2>
        <table>
          <thead><tr><th>Action</th><th>Script</th><th>Result</th><th>Duration</th><th>Output</th></tr></thead>
          <tbody>{''.join(post_rows)}</tbody>
        </table>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>ReelVault Offload Report — {esc(job.project_name)} / {esc(job.source_label)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0b0f17; color: #e2e8f0; margin: 0; padding: 32px; }}
  .container {{ max-width: 1280px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #1e293b; padding-bottom: 18px; margin-bottom: 24px; }}
  h1 {{ margin: 0; font-size: 24px; color: #f8fafc; }}
  h2 {{ margin-top: 32px; font-size: 16px; text-transform: uppercase; letter-spacing: 0.08em; color: #94a3b8; }}
  .badge {{ padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 24px; }}
  .card {{ background: #111827; border: 1px solid #1e293b; border-radius: 10px; padding: 14px 16px; }}
  .card .k {{ font-size: 11px; text-transform: uppercase; color: #64748b; letter-spacing: 0.06em; }}
  .card .v {{ font-size: 15px; font-weight: 600; color: #f1f5f9; margin-top: 6px; word-break: break-word; }}
  table {{ width: 100%; border-collapse: collapse; background: #111827; border: 1px solid #1e293b; border-radius: 10px; overflow: hidden; font-size: 13px; }}
  th {{ text-align: left; background: #0f172a; color: #94a3b8; font-weight: 600; padding: 10px 12px; border-bottom: 1px solid #1e293b; }}
  td {{ padding: 9px 12px; border-bottom: 1px solid #1e293b66; vertical-align: top; }}
  code {{ font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px; color: #93c5fd; }}
  .algo {{ color: #38bdf8; font-weight: 600; font-size: 11px; }}
  pre {{ margin: 0; white-space: pre-wrap; font-size: 11px; color: #cbd5e1; max-height: 160px; overflow: auto; }}
  footer {{ margin-top: 36px; font-size: 12px; color: #64748b; text-align: center; }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>ReelVault Offload Verification Report</h1>
      <div style="color:#94a3b8;margin-top:4px;">Project: <strong>{esc(job.project_name)}</strong> &bull; Card/Source: <strong>{esc(job.source_label)}</strong> &bull; Job ID: <code>{esc(job.id)}</code></div>
    </div>
    <span class="badge" style="background:{status_color}22;color:{status_color};border:1px solid {status_color}55">{esc(job.status.upper())}</span>
  </header>

  <div class="grid">
    <div class="card"><div class="k">Source Path</div><div class="v"><code>{esc(job.source_path)}</code></div></div>
    <div class="card"><div class="k">Total Data</div><div class="v">{esc(format_bytes(job.total_bytes))} ({job.total_files} files)</div></div>
    <div class="card"><div class="k">Hash Algorithms</div><div class="v">{esc(', '.join(a.upper() for a in algos))}</div></div>
    <div class="card"><div class="k">Verification Mode</div><div class="v">{esc(job.verification_order)}</div></div>
    <div class="card"><div class="k">DIT / Operator</div><div class="v">{esc(job.dit_name or '—')}</div></div>
    <div class="card"><div class="k">Started / Completed</div><div class="v">{esc(job.started_at or '—')}<br>{esc(job.completed_at or '—')}</div></div>
  </div>

  <h2>Destinations</h2>
  <table>
    <thead><tr><th>Label</th><th>Destination Path</th><th>Status</th><th>Files Verified</th><th>Bytes Verified</th><th>MHL Manifests</th></tr></thead>
    <tbody>{''.join(dest_rows)}</tbody>
  </table>

  {post_section}

  <h2>File Verification Manifest ({len(job.files)} files)</h2>
  <table>
    <thead><tr><th>File</th><th>Size</th><th>Checksums</th><th>Destination Status</th></tr></thead>
    <tbody>{''.join(file_rows)}</tbody>
  </table>

  <footer>Generated by ReelVault DIT Offload Studio at {esc(utc_now_iso())}</footer>
</div>
</body>
</html>
"""
