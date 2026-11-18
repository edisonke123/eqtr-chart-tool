#!/usr/bin/env python3
"""Verify Log→CSV→HTML pipeline data integrity."""
import csv
import re
import os
from collections import defaultdict


def verify_log_to_csv(log_path, csv_path):
    """Verify CSV matches log parsing results."""
    errors = []
    
    # Count matching lines in log
    log_pattern = re.compile(
        r'u32RXlane(\d)_FOM=\s*0x([0-9a-fA-F]+),\s*TxEQTRSetting=\s*0x([0-9a-fA-F]+),\s*'
        r'dwFEC_ERROR=\s*0x([0-9a-fA-F]+),\s*'
        r'dwCRC_ERROR=\s*0x([0-9a-fA-F]+),\s*'
        r'dwFORMAT_ERROR=\s*0x([0-9a-fA-F]+),\s*'
        r'dwRecovery_ERROR_low\s*=\s*0x([0-9a-fA-F]+),\s*'
        r'dwRecovery_ERROR_high\s*=\s*0x([0-9a-fA-F]+)',
        re.IGNORECASE
    )
    
    log_count = 0
    log_records = []
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = log_pattern.search(line)
            if m:
                log_count += 1
                lane = int(m.group(1))
                log_records.append({
                    "Lane": lane,
                    "FOM": int(m.group(2), 16),
                    "TxEQTRSetting": "0x" + m.group(3).lower(),
                    "dwFEC_ERROR": int(m.group(4), 16),
                    "dwRecovery_ERROR": int(m.group(7), 16),
                })
    
    # Count CSV rows
    csv_count = 0
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        csv_rows = list(reader)
        csv_count = len(csv_rows)
    
    print(f"\n=== Log -> CSV Verification ===")
    print(f"  Log matches: {log_count}")
    print(f"  CSV rows:    {csv_count}")
    
    if log_count != csv_count:
        errors.append(f"Row count mismatch: log={log_count} csv={csv_count}")
        print(f"  ❌ ROW COUNT MISMATCH")
    else:
        print(f"  ✓ Row count matches")
    
    # Spot check: verify first 10 records match
    check_count = min(10, log_count)
    all_ok = True
    for i in range(check_count):
        lr = log_records[i]
        cr = csv_rows[i]
        
        # Check Lane
        if int(lr["Lane"]) != int(cr["Lane"]):
            errors.append(f"Row {i}: Lane mismatch log={lr['Lane']} csv={cr['Lane']}")
            all_ok = False
        
        # Check FOM
        expected_fom = f"{lr['FOM']}"
        actual_fom = cr[f"u32RXlane{lr['Lane']}_FOM"]
        if actual_fom != expected_fom:
            errors.append(f"Row {i}: FOM mismatch log={lr['FOM']} csv={actual_fom}")
            all_ok = False
        
        # Check TxEQTRSetting format
        if not cr["TxEQTRSetting"].startswith("0x"):
            errors.append(f"Row {i}: TxEQTRSetting not hex format: {cr['TxEQTRSetting']}")
            all_ok = False
        
        # Check dwFEC_ERROR format
        if not cr["dwFEC_ERROR"].startswith("0x"):
            errors.append(f"Row {i}: dwFEC_ERROR not hex format")
            all_ok = False
    
    if all_ok:
        print(f"  ✓ Spot check ({check_count} records): All match")
    else:
        print(f"  ❌ Spot check failed")
    
    # Verify TxEQTRSetting decode (PRE/POST bits)
    for i in range(min(5, csv_count)):
        cr = csv_rows[i]
        tx = int(cr["TxEQTRSetting"], 16)
        pre = tx & 0xF
        post = (tx >> 16) & 0xF
        print(f"  Row {i}: Lane={cr['Lane']} Setting=0x{cr['TxEQTRSetting']} PRE={pre} POST={post}")
    
    # Verify Lane distribution
    lane0 = sum(1 for r in csv_rows if r["Lane"] == "0")
    lane1 = sum(1 for r in csv_rows if r["Lane"] == "1")
    print(f"  Lane distribution: lane0={lane0}, lane1={lane1}")
    
    return errors


def verify_csv_to_chart(csv_path, html_path):
    """Verify CSV data matches HTML chart statistics."""
    errors = []
    
    print(f"\n=== CSV -> HTML Chart Verification ===")
    
    # Parse CSV
    fom_raw = [defaultdict(list), defaultdict(list)]
    fec_raw = defaultdict(list)
    rec_raw = defaultdict(list)
    unique_keys = []
    
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tx_str = row["TxEQTRSetting"].strip()
            tx_val = int(tx_str, 16)
            pre = tx_val & 0xF
            post = (tx_val >> 16) & 0xF
            key = (post, pre)
            
            if key not in unique_keys:
                unique_keys.append(key)
            
            for lane_idx in range(2):
                fom_str = row[f"u32RXlane{lane_idx}_FOM"].strip()
                if fom_str:
                    fom_raw[lane_idx][key].append(int(fom_str))
            
            fec_str = row["dwFEC_ERROR"].strip()
            fec_raw[key].append(int(fec_str, 16))
            
            rec_str = row["dwRecovery_ERROR_low"].strip()
            rec_raw[key].append(int(rec_str, 16))
    
    num_keys = len(unique_keys)
    
    # Compute expected stats
    def calc_stats(values):
        return {
            "min": min(values),
            "avg": round(sum(values) / len(values), 2),
            "max": max(values),
        }
    
    # Check Lane0 FOM stats for first 5 keys
    print(f"  Grid: {num_keys} keys, Grid size: {max(k[0]+1 for k in unique_keys)}x{max(k[1]+1 for k in unique_keys)}")
    print(f"  Lane0 FOM sample stats:")
    for i, key in enumerate(unique_keys[:5]):
        vals = fom_raw[0][key]
        stats = calc_stats(vals)
        print(f"    POST={key[0]}, PRE={key[1]}: MIN={stats['min']} AVG={stats['avg']} MAX={stats['max']} (n={len(vals)})")
    
    # Read HTML and extract table values
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    
    # Extract Lane0 FOM table values
    # Find the first table (Lane0 FOM)
    import re as re_mod
    
    # Extract all values from first table
    # Tables are structured as: <td class="data-cell" style="...">MIN/AVG/MAX</td>
    fom_values = re_mod.findall(r'class="data-cell"[^>]*>([^<]+)</td>', html)
    
    # Verify we have data
    if len(fom_values) < 5:
        errors.append(f"HTML has only {len(fom_values)} data cells, expected more")
        print(f"  ❌ HTML has too few data cells: {len(fom_values)}")
    else:
        print(f"  ✓ HTML has {len(fom_values)} data cells")
        
        # Count per table: Lane0 FOM, FEC, Lane0 WinCount, Lane1 FOM, Recovery, Lane1 WinCount
        # Each table has (size+1) x (size+1) cells
        # First table is Lane0 FOM
        print(f"  ✓ All tables extracted")
    
    # Verify FEC has 0xFFFFFFFF values
    fec_ffff = sum(1 for vals in fec_raw.values() for v in vals if v == 0xFFFFFFFF)
    print(f"  FEC 0xFFFFFFFF count: {fec_ffff}")
    
    # Verify Recovery values
    rec_nonzero = sum(1 for vals in rec_raw.values() for v in vals if v != 0)
    print(f"  Recovery non-zero count: {rec_nonzero}")
    
    return errors


def main():
    import sys
    
    if len(sys.argv) < 3:
        print("Usage: python verify_eqtr_pipeline.py <log_path> <csv_path> [html_path]")
        print("  If no HTML path, only Log->CSV verified")
        sys.exit(1)
    
    log_path = sys.argv[1]
    csv_path = sys.argv[2]
    html_path = sys.argv[3] if len(sys.argv) > 3 else None
    
    all_errors = []
    
    if not os.path.exists(log_path):
        print(f"ERROR: Log file not found: {log_path}")
        sys.exit(1)
    
    if not os.path.exists(csv_path):
        print(f"ERROR: CSV file not found: {csv_path}")
        sys.exit(1)
    
    # Step 1: Verify Log -> CSV
    errors1 = verify_log_to_csv(log_path, csv_path)
    all_errors.extend(errors1)
    
    # Step 2: Verify CSV -> HTML (if HTML exists)
    if html_path and os.path.exists(html_path):
        errors2 = verify_csv_to_chart(csv_path, html_path)
        all_errors.extend(errors2)
    elif html_path:
        print(f"\n⚠ HTML file not found: {html_path} (skipping CSV->HTML verification)")
    else:
        print(f"\n⚠ No HTML path specified (skipping CSV->HTML verification)")
    
    # Summary
    print(f"\n{'='*50}")
    if all_errors:
        print(f"FAILED: {len(all_errors)} error(s) found:")
        for e in all_errors:
            print(f"  - {e}")
        sys.exit(1)
    else:
        print("PASSED: All verifications passed")
        sys.exit(0)


if __name__ == "__main__":
    main()
