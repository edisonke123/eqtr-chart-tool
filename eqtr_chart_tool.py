#!/usr/bin/env python3
"""EQTR Log Parser & Chart Generator - Single script for Log->CSV->HTML pipeline."""
import re
import csv
import os
import sys
import tkinter as tk
from tkinter import filedialog
from collections import defaultdict


# ============================================================
# Log parsing
# ============================================================

LINE_PATTERN = re.compile(
    r'u32RXlane(\d)_FOM=\s*0x([0-9a-fA-F]+),\s*TxEQTRSetting=\s*0x([0-9a-fA-F]+),\s*'
    r'dwFEC_ERROR=\s*0x([0-9a-fA-F]+),\s*'
    r'dwCRC_ERROR=\s*0x([0-9a-fA-F]+),\s*'
    r'dwFORMAT_ERROR=\s*0x([0-9a-fA-F]+),\s*'
    r'dwRecovery_ERROR_low\s*=\s*0x([0-9a-fA-F]+),\s*'
    r'dwRecovery_ERROR_high\s*=\s*0x([0-9a-fA-F]+)',
    re.IGNORECASE
)


# --- New format (SPEC_EQTR, e.g. PF015_2229): Hst/Dev FOM summary lines ---
# Two-line form:
#   Hst - lane0_FOM= 0x35, lane1_FOM= 0x35, TxEQTRSetting= 0x00000000
#   Dev - lane0_FOM= 0x35, lane1_FOM= 0x35, TxEQTRSetting= 0x00000000
# Also handles the single-line combined form (Hst ... , Dev ... on one line).
HST_FOM_PATTERN = re.compile(
    r'Hst\s*-\s*lane0_FOM=\s*0x([0-9a-fA-F]+),\s*lane1_FOM=\s*0x([0-9a-fA-F]+),\s*TxEQTRSetting=\s*0x([0-9a-fA-F]+)',
    re.IGNORECASE
)
DEV_FOM_PATTERN = re.compile(
    r'Dev\s*-\s*lane0_FOM=\s*0x([0-9a-fA-F]+),\s*lane1_FOM=\s*0x([0-9a-fA-F]+),\s*TxEQTRSetting=\s*0x([0-9a-fA-F]+)',
    re.IGNORECASE
)
# Per-cycle error reads that follow each Hst/Dev FOM pair in the same block.
TESTER_FEC_PATTERN = re.compile(r'Tester\s+0x15C3\s*\(FEC_ERROR\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
DEVICE_FEC_PATTERN = re.compile(r'device\s+0x15C3\s*\(FEC_ERROR\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
DEVICE_CRC_PATTERN = re.compile(r'device\s+0x15C4\s*\(CRC_ERROR\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
DEVICE_FORMAT_PATTERN = re.compile(r'device\s+0x15C5\s*\(FORMAT_ERROR\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
DEVICE_RECOVERY_PATTERN = re.compile(r'device\s+0x15C6\s*\(Recovery_ERROR\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
HOST_REC_LOW_PATTERN = re.compile(r'recovery_error_count\(low\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)
HOST_REC_HIGH_PATTERN = re.compile(r'recovery_error_count\(high\)\s*=\s*0x([0-9a-fA-F]+)', re.IGNORECASE)

HSTDEV_FIELDS = [
    "TxEQTRSetting",
    "Hst_lane0_FOM", "Hst_lane1_FOM", "Dev_lane0_FOM", "Dev_lane1_FOM",
    "Hst_FEC_ERROR", "Dev_FEC_ERROR", "Dev_CRC_ERROR", "Dev_FORMAT_ERROR",
    "Hst_Recovery_ERROR_low", "Hst_Recovery_ERROR_high", "Dev_Recovery_ERROR",
]

FOM_INVALID = 0xFFFFFFFF  # invalid/overflow FOM marker -> treated as 0


def fom_to_int(value_str, base=16):
    """Convert a FOM value to int; 0xFFFFFFFF is invalid and treated as 0.
    Chart-stage only: CSV keeps the raw value."""
    val = int(value_str, base)
    return 0 if val == FOM_INVALID else val


def detect_log_format(log_path):
    """Return 'hstdev' if the log uses the Hst/Dev FOM format, else 'legacy'."""
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if HST_FOM_PATTERN.search(line):
                return "hstdev"
    return "legacy"


def parse_log_hstdev(log_path):
    """Parse the Hst/Dev format log; one record per TxEQTRSetting.

    Each cycle block starts with the Hst/Dev FOM pair; the error reads that
    follow inside the same block (before the next Hst line) are attached to
    that block's setting. Error reads before the first FOM pair (pre-test)
    are skipped.
    """
    records = []

    def new_record(tx_hex):
        rec = {"TxEQTRSetting": "0x" + tx_hex.lower()}
        for fld in HSTDEV_FIELDS[1:]:
            rec[fld] = None
        return rec

    current = None
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = HST_FOM_PATTERN.search(line)
            if m:
                current = new_record(m.group(3))
                current["Hst_lane0_FOM"] = int(m.group(1), 16)
                current["Hst_lane1_FOM"] = int(m.group(2), 16)
                records.append(current)
                # Combined single-line form: Dev part may follow on the same line.
                md = DEV_FOM_PATTERN.search(line, m.end())
                if md:
                    current["Dev_lane0_FOM"] = int(md.group(1), 16)
                    current["Dev_lane1_FOM"] = int(md.group(2), 16)
                continue
            m = DEV_FOM_PATTERN.search(line)
            if m:
                if current is not None and current["Dev_lane0_FOM"] is None:
                    current["Dev_lane0_FOM"] = int(m.group(1), 16)
                    current["Dev_lane1_FOM"] = int(m.group(2), 16)
                continue
            if current is None:
                continue  # pre-test error reads before the first FOM pair
            m = TESTER_FEC_PATTERN.search(line)
            if m:
                if current["Hst_FEC_ERROR"] is None:
                    current["Hst_FEC_ERROR"] = "0x" + m.group(1).lower()
                continue
            m = DEVICE_FEC_PATTERN.search(line)
            if m:
                if current["Dev_FEC_ERROR"] is None:
                    current["Dev_FEC_ERROR"] = "0x" + m.group(1).lower()
                continue
            m = DEVICE_CRC_PATTERN.search(line)
            if m:
                if current["Dev_CRC_ERROR"] is None:
                    current["Dev_CRC_ERROR"] = "0x" + m.group(1).lower()
                continue
            m = DEVICE_FORMAT_PATTERN.search(line)
            if m:
                if current["Dev_FORMAT_ERROR"] is None:
                    current["Dev_FORMAT_ERROR"] = "0x" + m.group(1).lower()
                continue
            m = DEVICE_RECOVERY_PATTERN.search(line)
            if m:
                if current["Dev_Recovery_ERROR"] is None:
                    current["Dev_Recovery_ERROR"] = "0x" + m.group(1).lower()
                continue
            m = HOST_REC_LOW_PATTERN.search(line)
            if m:
                if current["Hst_Recovery_ERROR_low"] is None:
                    current["Hst_Recovery_ERROR_low"] = "0x" + m.group(1).lower()
                continue
            m = HOST_REC_HIGH_PATTERN.search(line)
            if m:
                if current["Hst_Recovery_ERROR_high"] is None:
                    current["Hst_Recovery_ERROR_high"] = "0x" + m.group(1).lower()
                continue
    return records


def parse_log(log_path, fmt=None):
    """Parse a log file; auto-detects legacy vs Hst/Dev format."""
    if fmt is None:
        fmt = detect_log_format(log_path)
    if fmt == "hstdev":
        return parse_log_hstdev(log_path)
    return parse_log_legacy(log_path)


def parse_log_legacy(log_path):
    """Parse a single log file (legacy u32RXlane*_FOM format), return list of row dicts."""
    rows = []
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = LINE_PATTERN.search(line)
            if m:
                lane = int(m.group(1))
                rows.append({
                    "Lane": lane,
                    "u32RXlane{}_FOM".format(lane): int(m.group(2), 16),
                    "TxEQTRSetting": "0x" + m.group(3).lower(),
                    "dwFEC_ERROR": "0x" + m.group(4).lower(),
                    "dwRecovery_ERROR_low": "0x" + m.group(7).lower(),
                    "dwRecovery_ERROR_high": "0x" + m.group(8).lower(),
                })
    return rows


def write_csv(rows, csv_path, fmt="legacy"):
    """Write rows to CSV file."""
    if fmt == "hstdev":
        fieldnames = HSTDEV_FIELDS
    else:
        fieldnames = ["Lane"] + ["u32RXlane{}_FOM".format(lane) for lane in [0, 1]] + \
                     ["TxEQTRSetting", "dwFEC_ERROR", "dwRecovery_ERROR_low", "dwRecovery_ERROR_high"]

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


# ============================================================
# CSV -> HTML chart
# ============================================================

def is_hstdev_csv(csv_path):
    """Check CSV header to detect the Hst/Dev schema."""
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        header = next(csv.reader(f), [])
    return "Hst_lane0_FOM" in header


def parse_all_hstdev(csv_path):
    """Parse Hst/Dev-format CSV; compute per-side FOM/FEC/Recovery stats + Win Count.

    Returns {"size", "num_keys", "keys", "sides": {side: {fom_stats, fec_stats,
    rec_stats, win, cycles}}}.
    """
    fom_raw = {"Hst": [defaultdict(list), defaultdict(list)],
               "Dev": [defaultdict(list), defaultdict(list)]}
    fec_raw = {"Hst": defaultdict(list), "Dev": defaultdict(list)}
    rec_raw = {"Hst": defaultdict(list), "Dev": defaultdict(list)}
    row_foms = {"Hst": [[], []], "Dev": [[], []]}
    unique_keys_ordered = []
    max_pre = 0
    max_post = 0

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tx_str = (row.get("TxEQTRSetting") or "").strip()
            if not tx_str:
                continue
            tx_val = int(tx_str, 16)
            pre = tx_val & 0xF
            post = (tx_val >> 16) & 0xF
            key = (post, pre)
            if key not in unique_keys_ordered:
                unique_keys_ordered.append(key)
            if pre > max_pre:
                max_pre = pre
            if post > max_post:
                max_post = post

            for side in ("Hst", "Dev"):
                for lane_idx in range(2):
                    fom_str = (row.get("{}_lane{}_FOM".format(side, lane_idx)) or "").strip()
                    if fom_str:
                        fom_val = fom_to_int(fom_str, 10)
                        fom_raw[side][lane_idx][key].append(fom_val)
                        row_foms[side][lane_idx].append(fom_val)

                fec_str = (row.get(side + "_FEC_ERROR") or "").strip()
                if fec_str:
                    fec_raw[side][key].append(int(fec_str, 16))

                if side == "Hst":
                    rec_str = (row.get("Hst_Recovery_ERROR_low") or "").strip()
                else:
                    rec_str = (row.get("Dev_Recovery_ERROR") or "").strip()
                if rec_str:
                    rec_raw[side][key].append(int(rec_str, 16))

    num_keys = len(unique_keys_ordered)
    if num_keys == 0:
        raise ValueError("No valid TxEQTRSetting rows found in CSV")
    size = max(max_pre + 1, max_post + 1)

    def stats(data):
        result = {}
        for key, vals in data.items():
            if vals:
                result[key] = {
                    "min": min(vals),
                    "avg": round(sum(vals) / len(vals), 2),
                    "max": max(vals),
                }
        return result

    sides = {}
    for side in ("Hst", "Dev"):
        win_count = [defaultdict(int), defaultdict(int)]
        total_cycles = [0, 0]
        for lane_idx in range(2):
            all_foms = row_foms[side][lane_idx]
            total_cycles[lane_idx] = len(all_foms) // num_keys
            for cycle_idx in range(total_cycles[lane_idx]):
                start = cycle_idx * num_keys
                cycle_foms = all_foms[start:start + num_keys]
                max_fom = max(cycle_foms)
                for i, fom in enumerate(cycle_foms):
                    if fom == max_fom:
                        win_count[lane_idx][unique_keys_ordered[i]] += 1
                        break
        sides[side] = {
            "fom_stats": [stats(fom_raw[side][0]), stats(fom_raw[side][1])],
            "fec_stats": stats(fec_raw[side]),
            "rec_stats": stats(rec_raw[side]),
            "win": win_count,
            "cycles": total_cycles,
        }

    return {"size": size, "num_keys": num_keys, "keys": unique_keys_ordered, "sides": sides}


def parse_all_legacy(csv_path):
    """Parse CSV and compute FOM/FEC/Recovery stats + Win Count (legacy schema)."""
    fom_raw_lane = [defaultdict(list), defaultdict(list)]
    fec_raw = defaultdict(list)
    rec_raw = defaultdict(list)
    max_pre = 0
    max_post = 0

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tx_str = row["TxEQTRSetting"].strip()
            if not tx_str:
                continue
            tx_val = int(tx_str, 16)
            pre = tx_val & 0xF
            post = (tx_val >> 16) & 0xF
            key = (post, pre)

            if pre > max_pre:
                max_pre = pre
            if post > max_post:
                max_post = post

            for lane_idx in range(2):
                fom_str = row[f"u32RXlane{lane_idx}_FOM"].strip()
                if fom_str:
                    fom_raw_lane[lane_idx][key].append(fom_to_int(fom_str, 10))

            fec_str = row["dwFEC_ERROR"].strip()
            fec_val = int(fec_str, 16)
            fec_raw[key].append(fec_val)

            rec_str = row["dwRecovery_ERROR_low"].strip()
            rec_val = int(rec_str, 16)
            rec_raw[key].append(rec_val)

    size = max(max_pre + 1, max_post + 1)

    # Get ordered list of unique keys
    unique_keys_ordered = []
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tx_str = row["TxEQTRSetting"].strip()
            if not tx_str:
                continue
            tx_val = int(tx_str, 16)
            pre = tx_val & 0xF
            post = (tx_val >> 16) & 0xF
            key = (post, pre)
            if key not in unique_keys_ordered:
                unique_keys_ordered.append(key)

    num_keys = len(unique_keys_ordered)
    if num_keys == 0:
        raise ValueError("No valid TxEQTRSetting rows found in CSV")

    # Extract FOM per lane for Win Count
    lane_foms = [[], []]
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tx_str = row["TxEQTRSetting"].strip()
            if not tx_str:
                continue
            for lane_idx in range(2):
                fom_str = row[f"u32RXlane{lane_idx}_FOM"].strip()
                if fom_str:
                    lane_foms[lane_idx].append(fom_to_int(fom_str, 10))

    # Compute Win Count per lane
    total_cycles = [0, 0]
    for lane_idx in range(2):
        total_foms = len(lane_foms[lane_idx])
        total_cycles[lane_idx] = total_foms // num_keys

    win_count = [defaultdict(int), defaultdict(int)]
    for lane_idx in range(2):
        all_foms = lane_foms[lane_idx]
        for cycle_idx in range(total_cycles[lane_idx]):
            start = cycle_idx * num_keys
            end = start + num_keys
            cycle_foms = all_foms[start:end]
            max_fom = max(cycle_foms)
            for i, fom in enumerate(cycle_foms):
                if fom == max_fom:
                    key = unique_keys_ordered[i]
                    win_count[lane_idx][key] += 1
                    break

    # Stats computation
    def stats(data):
        result = {}
        for key, vals in data.items():
            if vals:
                result[key] = {
                    "min": min(vals),
                    "avg": round(sum(vals) / len(vals), 2),
                    "max": max(vals),
                }
        return result

    fom_stats = [stats(fom_raw_lane[0]), stats(fom_raw_lane[1])]
    fec_stats = stats(fec_raw)
    rec_stats = stats(rec_raw)

    return fom_stats, fec_stats, rec_stats, win_count[0], win_count[1], total_cycles[0], total_cycles[1], size


def _intensity_color(val, global_max, global_min=0, color_type='green'):
    """Return a background color. White (low) -> green/blue (high)."""
    if val is None or global_max == 0:
        return None
    ratio = (val - global_min) / global_max if global_max > 0 else 0
    ratio = max(0, min(1, ratio))
    if color_type == 'blue':
        r = int(255 * (1 - ratio) + 30 * ratio)
        g = int(255 * (1 - ratio) + 80 * ratio)
        b = int(255 * (1 - ratio) + 220 * ratio)
    else:
        r = int(255 * (1 - ratio))
        g = int(255 * (1 - ratio) + 160 * ratio)
        b = int(255 * (1 - ratio) + 80 * ratio)
    return f'background: #{r:02x}{g:02x}{b:02x}; color: #0a0a0a;'


def build_table(data, size, show_stats=True, global_max=None, global_min=0, color_type='green'):
    rows_html = []
    header_cells = [f'<th class="corner"></th>']
    for x in range(size):
        header_cells.append(f'<th>PRE={x}</th>')
    rows_html.append("<tr>" + "".join(header_cells) + "</tr>")

    for y in range(size):
        row_str = f'<td class="row-header">POST={y}</td>'
        for x in range(size):
            val = data.get((y, x), None)
            if val is not None:
                if show_stats:
                    display = f'{val["min"]}/{val["avg"]}/{val["max"]}'
                    cell_val = val["max"]
                else:
                    display = str(val)
                    cell_val = val
                style = _intensity_color(cell_val, global_max, global_min)
                if style:
                    row_str += f'<td class="data-cell" style="{style}">{display}</td>'
                else:
                    row_str += f'<td class="data-cell">{display}</td>'
            else:
                row_str += '<td class="empty-cell">\xe2\x80\x94</td>'
        rows_html.append("<tr>" + row_str + "</tr>")
    return rows_html


def build_table_win(data, size, global_max=None, global_min=0, color_type='blue'):
    """Build table for WIN COUNT (no stats, single value per cell)."""
    rows_html = []
    header_cells = [f'<th class="corner"></th>']
    for x in range(size):
        header_cells.append(f'<th>PRE={x}</th>')
    rows_html.append("<tr>" + "".join(header_cells) + "</tr>")

    for y in range(size):
        row_str = f'<td class="row-header">POST={y}</td>'
        for x in range(size):
            val = data.get((y, x), None)
            if val is not None:
                display = str(val)
                style = _intensity_color(val, global_max, global_min)
                if style:
                    row_str += f'<td class="data-cell" style="{style}">{display}</td>'
                else:
                    row_str += f'<td class="data-cell">{display}</td>'
            else:
                row_str += '<td class="empty-cell">\xe2\x80\x94</td>'
        rows_html.append("<tr>" + row_str + "</tr>")
    return rows_html


def generate_html(fom0, fom1, fec_data, rec_data, win0, win1, tc0, tc1, size, html_path):
    def get_global_max(data, show_stats):
        mx = 0
        for v in data.values():
            if show_stats:
                if v["avg"] > mx:
                    mx = v["avg"]
                if v["max"] > mx:
                    mx = v["max"]
            else:
                if v > mx:
                    mx = v
        return mx

    max_fom = 0
    for v in fom0.values():
        if v["max"] > max_fom:
            max_fom = v["max"]
    for v in fom1.values():
        if v["max"] > max_fom:
            max_fom = v["max"]

    max_fec = get_global_max(fec_data, True)
    max_rec = get_global_max(rec_data, True)
    max_win0 = get_global_max(win0, False)
    max_win1 = get_global_max(win1, False)

    t0 = "".join(f"          {r}\n" for r in build_table(fom0, size, global_max=max_fom, color_type='green'))
    t1 = "".join(f"          {r}\n" for r in build_table(fom1, size, global_max=max_fom, color_type='green'))
    t2 = "".join(f"          {r}\n" for r in build_table(fec_data, size, global_max=max_fec, color_type='green'))
    t3 = "".join(f"          {r}\n" for r in build_table(rec_data, size, global_max=max_rec, color_type='green'))
    t4 = "".join(f"          {r}\n" for r in build_table_win(win0, size, global_max=max_win0, color_type='blue'))
    t5 = "".join(f"          {r}\n" for r in build_table_win(win1, size, global_max=max_win1, color_type='blue'))

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>EQTR Chart</title>
<style>
  body {{
    font-family: 'Segoe UI', Arial, sans-serif;
    background: #ffffff;
    color: #1a1a2e;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    min-height: 100vh;
    margin: 0;
    padding: 20px;
  }}
  .chart-container {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 40px;
  }}
  .table-group {{
    text-align: center;
  }}
  .table-group h2 {{
    margin: 0 0 10px 0;
    font-size: 16px;
    color: #2d6a4f;
  }}
  .table-group fec-row h2 {{
    color: #e76f51;
  }}
  .table-group win-row h2 {{
    color: #3a86ff;
  }}
  table {{
    border-collapse: collapse;
    margin: 0 auto;
    table-layout: fixed;
  }}
  .table-group table {{
    width: 420px;
  }}
  th, td {{
    width: 72px;
    min-width: 72px;
    height: 36px;
    text-align: center;
    vertical-align: middle;
    border: 1px solid #d0d0d0;
    font-size: 11px;
    padding: 2px;
    box-sizing: border-box;
    white-space: nowrap;
  }}
  th.corner {{
    width: 50px;
    min-width: 50px;
  }}
  th {{
    background: #f0f0f0;
    color: #1a1a2e;
    font-weight: 600;
  }}
  .corner {{
    background: #f0f0f0;
  }}
  .row-header {{
    background: #f0f0f0;
    color: #1a1a2e;
    font-weight: 600;
  }}
  .data-cell {{
    background: #385440;
    color: #ffffff;
  }}
  .win-cell {{
    background: #38587c;
    color: #ffffff;
  }}
  .empty-cell {{
    background: #ffffff;
    color: #999;
  }}
  .legend {{
    margin-top: 6px;
    font-size: 11px;
    color: #555;
  }}
</style>
</head>
<body>
  <div class="chart-container">
    <div>
      <div class="table-group">
        <h2>Lane0 FOM</h2>
        <table><tbody>
{t0}
        </tbody></table>
        <div class="legend">Format: MIN/AVG/MAX (0xFFFFFFFF treated as 0)</div>
      </div>
      <br>
      <div class="table-group fec-row">
        <h2>FEC_ERROR</h2>
        <table><tbody>
{t2}
        </tbody></table>
        <div class="legend">Format: MIN/AVG/MAX (hex: 0xFFFFFFFF={4294967295})</div>
      </div>
      <br>
      <div class="table-group win-row">
        <h2>Lane0 FOM WIN COUNT</h2>
        <table><tbody>
{t4}
        </tbody></table>
        <div class="legend">Total cycles: {tc0}, once per cycle the cell with max FOM gets +1</div>
      </div>
    </div>
    <div>
      <div class="table-group">
        <h2>Lane1 FOM</h2>
        <table><tbody>
{t1}
        </tbody></table>
        <div class="legend">Format: MIN/AVG/MAX (0xFFFFFFFF treated as 0)</div>
      </div>
      <br>
      <div class="table-group fec-row">
        <h2>Recovery_ERROR</h2>
        <table><tbody>
{t3}
        </tbody></table>
        <div class="legend">Format: MIN/AVG/MAX</div>
      </div>
      <br>
      <div class="table-group win-row">
        <h2>Lane1 FOM WIN COUNT</h2>
        <table><tbody>
{t5}
        </tbody></table>
        <div class="legend">Total cycles: {tc1}, once per cycle the cell with max FOM gets +1</div>
      </div>
    </div>
  </div>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML chart written to {html_path}")


def generate_html_hstdev(result, html_path):
    """Generate HTML chart for Hst/Dev format: Hst column + Dev column."""
    size = result["size"]
    sides = result["sides"]

    def get_global_max(data, show_stats=True):
        mx = 0
        for v in data.values():
            if show_stats:
                if v["avg"] > mx:
                    mx = v["avg"]
                if v["max"] > mx:
                    mx = v["max"]
            else:
                if v > mx:
                    mx = v
        return mx

    # Shared color scale across both sides so Hst/Dev tables are comparable.
    max_fom = 0
    max_fec = 0
    max_rec = 0
    for side in ("Hst", "Dev"):
        s = sides[side]
        for lane in range(2):
            for v in s["fom_stats"][lane].values():
                if v["max"] > max_fom:
                    max_fom = v["max"]
        max_fec = max(max_fec, get_global_max(s["fec_stats"], True))
        max_rec = max(max_rec, get_global_max(s["rec_stats"], True))

    def table_block(title, rows_html, legend, cls=""):
        rows = "".join(f"          {r}\n" for r in rows_html)
        return (f'      <div class="table-group {cls}">\n'
                f'        <h2>{title}</h2>\n'
                f'        <table><tbody>\n{rows}        </tbody></table>\n'
                f'        <div class="legend">{legend}</div>\n'
                f'      </div>')

    column_html = {}
    for side in ("Hst", "Dev"):
        s = sides[side]
        blocks = []
        for lane in range(2):
            blocks.append(table_block(
                "{} Lane{} FOM".format(side, lane),
                build_table(s["fom_stats"][lane], size, global_max=max_fom, color_type='green'),
                "Format: MIN/AVG/MAX (0xFFFFFFFF treated as 0)"))
        blocks.append(table_block(
            side + " FEC_ERROR",
            build_table(s["fec_stats"], size, global_max=max_fec, color_type='green'),
            "Format: MIN/AVG/MAX (0xFFFFFFFF={})".format(4294967295),
            cls="fec-row"))
        blocks.append(table_block(
            side + " Recovery_ERROR",
            build_table(s["rec_stats"], size, global_max=max_rec, color_type='green'),
            "Format: MIN/AVG/MAX",
            cls="fec-row"))
        for lane in range(2):
            wmax = get_global_max(s["win"][lane], False)
            blocks.append(table_block(
                "{} Lane{} FOM WIN COUNT".format(side, lane),
                build_table_win(s["win"][lane], size, global_max=wmax, color_type='blue'),
                "Total cycles: {}, max-FOM cell gets +1 per cycle".format(s["cycles"][lane]),
                cls="win-row"))
        column_html[side] = "\n      <br>\n".join(blocks)

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>EQTR Chart (Hst/Dev)</title>
<style>
  body {{
    font-family: 'Segoe UI', Arial, sans-serif;
    background: #ffffff;
    color: #1a1a2e;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    min-height: 100vh;
    margin: 0;
    padding: 20px;
  }}
  .chart-container {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 40px;
  }}
  .table-group {{
    text-align: center;
  }}
  .table-group h2 {{
    margin: 0 0 10px 0;
    font-size: 16px;
    color: #2d6a4f;
  }}
  .table-group.fec-row h2 {{
    color: #e76f51;
  }}
  .table-group.win-row h2 {{
    color: #3a86ff;
  }}
  table {{
    border-collapse: collapse;
    margin: 0 auto;
    table-layout: fixed;
  }}
  .table-group table {{
    width: 420px;
  }}
  th, td {{
    width: 72px;
    min-width: 72px;
    height: 36px;
    text-align: center;
    vertical-align: middle;
    border: 1px solid #d0d0d0;
    font-size: 11px;
    padding: 2px;
    box-sizing: border-box;
    white-space: nowrap;
  }}
  th.corner {{
    width: 50px;
    min-width: 50px;
  }}
  th {{
    background: #f0f0f0;
    color: #1a1a2e;
    font-weight: 600;
  }}
  .corner {{
    background: #f0f0f0;
  }}
  .row-header {{
    background: #f0f0f0;
    color: #1a1a2e;
    font-weight: 600;
  }}
  .data-cell {{
    background: #385440;
    color: #ffffff;
  }}
  .win-cell {{
    background: #38587c;
    color: #ffffff;
  }}
  .empty-cell {{
    background: #ffffff;
    color: #999;
  }}
  .legend {{
    margin-top: 6px;
    font-size: 11px;
    color: #555;
  }}
</style>
</head>
<body>
  <div class="chart-container">
    <div>
{column_html['Hst']}
    </div>
    <div>
{column_html['Dev']}
    </div>
  </div>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML chart written to {html_path}")


# ============================================================
# GUI + Main
# ============================================================

def _log_prefix(log_name):
    """Extract PF-code prefix from log filename, e.g. PF015_2122 from P1_D2_...PF015_2122_20261116...log"""
    base = os.path.splitext(os.path.basename(log_name))[0]
    parts = base.split('_')
    for p in parts:
        if p.startswith('PF') and len(p) > 2:
            # Find the PF+code part, may need next part too
            idx = parts.index(p)
            # Check if next part is like 2122 (all digits, 3-4 chars)
            if idx + 1 < len(parts) and parts[idx + 1].isdigit() and len(parts[idx + 1]) <= 4:
                return f"{p}_{parts[idx + 1]}"
            return p
    # Fallback: first part that looks like log stem
    return base


def main():
    root = tk.Tk()
    root.withdraw()

    print("=" * 50)
    print("EQTR Log -> CSV -> HTML Pipeline")
    print("=" * 50)

    # Step 1: Select log files
    files = filedialog.askopenfilenames(
        title="Step 1: Select EQTR Log Files",
        filetypes=[("Log files", "*.log"), ("All files", "*.*")]
    )

    if not files:
        print("No log files selected. Exiting.")
        return

    # Step 2: Select output directory
    output_dir = filedialog.askdirectory(title="Step 2: Select Output Directory")
    if not output_dir:
        print("No output directory selected. Exiting.")
        return

    log_files = list(files)
    print(f"\nFound {len(log_files)} log file(s).")

    # Step 3: Parse logs to CSVs
    print("\n--- Step 3: Log -> CSV ---")
    csv_files = []
    for log_file in log_files:
        prefix = _log_prefix(log_file)
        csv_path = os.path.join(output_dir, f"{prefix}_eqtr_result.csv")
        fmt = detect_log_format(log_file)
        rows = parse_log(log_file, fmt=fmt)
        write_csv(rows, csv_path, fmt=fmt)
        csv_files.append((log_file, csv_path, len(rows)))
        fmt_note = "Hst/Dev format" if fmt == "hstdev" else "legacy format"
        print(f"  {os.path.basename(log_file)} -> {os.path.basename(csv_path)} ({len(rows)} rows) [{fmt_note}]")
        if not rows:
            print(f"  WARNING: no EQTR records matched in {os.path.basename(log_file)}")

    # Step 4: Parse CSVs to HTML charts
    print("\n--- Step 4: CSV -> HTML ---")
    results = []
    for log_file, csv_path, row_count in csv_files:
        try:
            basename = os.path.splitext(os.path.basename(csv_path))[0]
            html_path = os.path.join(output_dir, f"{basename}_chart.html")
            print(f"\nProcessing: {csv_path}")
            if row_count == 0:
                print("  SKIP: no EQTR data parsed from this log")
                continue
            if is_hstdev_csv(csv_path):
                result = parse_all_hstdev(csv_path)
                tc = result["sides"]["Hst"]["cycles"][0]
                print(f"Grid size: {result['size']}x{result['size']}, Cycles: {tc} (Hst/Dev format)")
                generate_html_hstdev(result, html_path)
            else:
                fom_stats, fec_stats, rec_stats, win0, win1, tc0, tc1, size = parse_all_legacy(csv_path)
                print(f"Grid size: {size}x{size}, Cycles: lane0={tc0}, lane1={tc1}")
                generate_html(fom_stats[0], fom_stats[1], fec_stats, rec_stats, win0, win1, tc0, tc1, size, html_path)
            results.append((os.path.basename(log_file), os.path.basename(csv_path), os.path.basename(html_path)))
        except Exception as e:
            print(f"ERROR processing {csv_path}: {e}")

    # Summary
    print("\n" + "=" * 50)
    print("DONE!")
    print("=" * 50)
    print(f"Output directory: {output_dir}")
    print(f"CSV files generated: {len(csv_files)}")
    print(f"HTML charts generated: {len(results)}")
    print()
    for log_name, csv_name, html_name in results:
        print(f"  {log_name}")
        print(f"    -> {csv_name}")
        print(f"    -> {html_name}")
    print()


if __name__ == "__main__":
    main()
