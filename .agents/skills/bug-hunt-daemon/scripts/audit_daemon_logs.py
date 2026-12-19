#!/usr/bin/env python3
"""
Bug Hunt Daemon — Automated Log Auditor & Health Diagnostic Tool for justcraftit
Analyzes daemon PID lock status, freshner.log cycles/checkpoints/warnings/deltas,
errors.log exceptions, and storage/db catalog freshness & delist strikes.
Pure functions only, zero classes.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(_CURRENT_DIR))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from storage.daemon_lock import is_daemon_locked, is_pid_alive, read_active_daemon_pid

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_CYCLE_DONE_RE = re.compile(
    r"Cycle #(\d+) Completed\s*\|\s*Checked:\s*(\d+),\s*Skipped:\s*(\d+),\s*Price Shifts:\s*(\d+),\s*Stock Shifts:\s*(\d+),\s*Errors:\s*(\d+)"
)
_NEXT_CYCLE_RE = re.compile(r"Next Cycle #(\d+) scheduled at ([\d\-]+ [\d:]+)")
_CHECKPOINT_RE = re.compile(
    r"Checkpoint (\d+)/(\d+):\s*checked=(\d+),\s*price_changes=(\d+),\s*stock_changes=(\d+)"
)
_PRICE_SWEEP_RE = re.compile(r"Fast price sweep complete:\s*(\{.*\})")
_TIMESTAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")


def parse_log_datetime(line: str) -> Optional[datetime]:
    """Parse leading YYYY-MM-DD HH:MM:SS timestamp from a log line."""
    m = _TIMESTAMP_RE.match(line)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1).replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def read_tail_lines(file_path: str, max_bytes: int = 20_000_000) -> List[str]:
    """Read lines from the tail of a log file safely."""
    if not os.path.exists(file_path):
        return []
    try:
        size = os.path.getsize(file_path)
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()
            return f.readlines()
    except Exception:
        return []


def check_daemon_status(pid_path: str) -> Dict[str, Any]:
    """Check singleton daemon lock and OS process liveliness."""
    pid = read_active_daemon_pid(pid_path)
    locked = is_daemon_locked(pid_path)
    if pid is not None and is_pid_alive(pid) and locked:
        return {
            "active": True,
            "pid": pid,
            "locked": True,
            "message": f"Daemon running actively under PID {pid} (OS lock held).",
        }
    if pid is not None and is_pid_alive(pid):
        return {
            "active": True,
            "pid": pid,
            "locked": locked,
            "message": f"Process PID {pid} is alive (lock probe={locked}).",
        }
    if os.path.exists(pid_path):
        return {
            "active": False,
            "pid": pid,
            "locked": locked,
            "message": f"Stale lockfile detected at {pid_path} (PID={pid} is not running).",
        }
    return {
        "active": False,
        "pid": None,
        "locked": False,
        "message": "No active daemon PID file found.",
    }


def _classify_warning(message: str) -> str:
    lower = message.lower()
    if "429" in lower or "too many requests" in lower:
        return "http_429_rate_limit"
    if "403" in lower or "challenge" in lower or "human-signals" in lower:
        return "http_403_challenge"
    if "circuit breaker open" in lower:
        return "circuit_breaker_open"
    if "404" in lower or "delist" in lower:
        return "delist_strike_or_404"
    if "github_token" in lower or "git " in lower:
        return "github_publish_warning"
    return "other_warning"


def audit_freshner_log(
    freshner_log_path: str,
    cutoff_dt: datetime,
) -> Dict[str, Any]:
    """Scan freshner.log for completed cycles, live checkpoints, warnings, and delta shifts."""
    result: Dict[str, Any] = {
        "exists": os.path.exists(freshner_log_path),
        "completed_cycles": [],
        "next_schedule": None,
        "latest_price_sweep": None,
        "latest_checkpoint": None,
        "warnings_total": 0,
        "warning_categories": {},
        "warning_samples": [],
        "delta_updates": 0,
        "delta_price_sweeps": 0,
        "delta_samples": [],
    }
    if not result["exists"]:
        return result

    lines = read_tail_lines(freshner_log_path)
    warning_counts: Counter = Counter()
    cur_dt: Optional[datetime] = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        dt = parse_log_datetime(line)
        if dt is not None:
            cur_dt = dt
        if cur_dt is None or cur_dt < cutoff_dt:
            continue

        cm = _CYCLE_DONE_RE.search(line)
        if cm:
            result["completed_cycles"].append({
                "timestamp": cur_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "cycle_num": int(cm.group(1)),
                "checked": int(cm.group(2)),
                "skipped": int(cm.group(3)),
                "price_shifts": int(cm.group(4)),
                "stock_shifts": int(cm.group(5)),
                "errors": int(cm.group(6)),
            })

        nm = _NEXT_CYCLE_RE.search(line)
        if nm:
            result["next_schedule"] = {
                "next_cycle_num": int(nm.group(1)),
                "scheduled_at": nm.group(2),
            }

        ck = _CHECKPOINT_RE.search(line)
        if ck:
            result["latest_checkpoint"] = {
                "timestamp": cur_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "current": int(ck.group(1)),
                "total": int(ck.group(2)),
                "checked": int(ck.group(3)),
                "price_changes": int(ck.group(4)),
                "stock_changes": int(ck.group(5)),
            }

        ps = _PRICE_SWEEP_RE.search(line)
        if ps:
            result["latest_price_sweep"] = {
                "timestamp": cur_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "summary": ps.group(1),
            }

        if "| WARNING" in line:
            result["warnings_total"] += 1
            cat = _classify_warning(line)
            warning_counts[cat] += 1
            if len(result["warning_samples"]) < 10:
                result["warning_samples"].append(line)

        if "[DELTA:UPDATE]" in line or "[DELTA:TIER1]" in line:
            result["delta_updates"] += 1
            if len(result["delta_samples"]) < 10:
                result["delta_samples"].append(line)
        elif "[DELTA:PRICE_SWEEP]" in line:
            result["delta_price_sweeps"] += 1
            if len(result["delta_samples"]) < 10:
                result["delta_samples"].append(line)

    result["warning_categories"] = dict(warning_counts)
    return result


def audit_errors_log(
    errors_log_path: str,
    cutoff_dt: datetime,
) -> Dict[str, Any]:
    """Scan errors.log for ERROR and CRITICAL records within the time window."""
    result: Dict[str, Any] = {
        "exists": os.path.exists(errors_log_path),
        "total_errors": 0,
        "error_types": {},
        "samples": [],
    }
    if not result["exists"]:
        return result

    lines = read_tail_lines(errors_log_path)
    type_counts: Counter = Counter()
    cur_dt: Optional[datetime] = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        dt = parse_log_datetime(line)
        if dt is not None:
            cur_dt = dt
        if cur_dt is None or cur_dt < cutoff_dt:
            continue

        if "| ERROR" not in line and "| CRITICAL" not in line:
            continue

        result["total_errors"] += 1
        msg_part = line.split(" - ", 1)[-1].strip() if " - " in line else line
        type_counts[msg_part[:80]] += 1
        if len(result["samples"]) < 10:
            result["samples"].append(line)

    result["error_types"] = dict(type_counts)
    return result


def _parse_utc_iso(iso_str: Optional[str]) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        return datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def audit_catalog_freshness(
    index_path: str,
    delta_events_path: str,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Inspect storage/db/index.json and delta_events.jsonl for freshness and delist strikes."""
    ref_now = now_utc or datetime.now(timezone.utc)
    summary: Dict[str, Any] = {
        "index_exists": os.path.exists(index_path),
        "total_indexed": 0,
        "verified_within_2h": 0,
        "verified_within_24h": 0,
        "never_verified": 0,
        "bulk_in_stock": 0,
        "single_in_stock": 0,
        "delisted": 0,
        "active_delist_strikes": 0,
        "strike_handles": [],
        "delta_events_total": 0,
    }

    if summary["index_exists"]:
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                idx = json.load(f)
            summary["total_indexed"] = len(idx)
            for handle, entry in idx.items():
                if entry.get("bulk_in_stock") is True:
                    summary["bulk_in_stock"] += 1
                if entry.get("single_in_stock") is True:
                    summary["single_in_stock"] += 1
                if entry.get("delisted") is True:
                    summary["delisted"] += 1
                strikes = int(entry.get("delist_strikes") or 0)
                if strikes > 0 and not entry.get("delisted"):
                    summary["active_delist_strikes"] += 1
                    if len(summary["strike_handles"]) < 10:
                        summary["strike_handles"].append(f"{handle} ({strikes})")

                dt = _parse_utc_iso(entry.get("last_verified_at"))
                if dt is None:
                    summary["never_verified"] += 1
                else:
                    age_sec = (ref_now - dt).total_seconds()
                    if age_sec <= 7200:
                        summary["verified_within_2h"] += 1
                    if age_sec <= 86400:
                        summary["verified_within_24h"] += 1
        except Exception as err:
            summary["index_error"] = str(err)

    if os.path.exists(delta_events_path):
        try:
            with open(delta_events_path, "r", encoding="utf-8") as f:
                summary["delta_events_total"] = sum(1 for ln in f if ln.strip())
        except Exception:
            pass

    return summary


def run_audit(
    project_root: str = _PROJECT_ROOT,
    hours: int = 24,
) -> Dict[str, Any]:
    """Run full diagnostic audit across daemon PID, freshner.log, errors.log, and index.json."""
    cutoff_dt = datetime.now() - timedelta(hours=hours)
    pid_path = os.path.join(project_root, "storage", "daemon.pid")
    freshner_log_path = os.path.join(project_root, "logs", "freshner.log")
    errors_log_path = os.path.join(project_root, "logs", "errors.log")
    index_path = os.path.join(project_root, "storage", "db", "index.json")
    delta_events_path = os.path.join(project_root, "storage", "db", "history", "delta_events.jsonl")

    return {
        "window_hours": hours,
        "cutoff_timestamp": cutoff_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "daemon": check_daemon_status(pid_path),
        "freshner": audit_freshner_log(freshner_log_path, cutoff_dt),
        "errors": audit_errors_log(errors_log_path, cutoff_dt),
        "catalog": audit_catalog_freshness(index_path, delta_events_path),
    }


def _print_report(report: Dict[str, Any], show_samples: bool = False) -> None:
    daemon = report["daemon"]
    fresh = report["freshner"]
    errs = report["errors"]
    cat = report["catalog"]

    print("=" * 80)
    print(f"BUG HUNT DAEMON — JUSTCRAFTIT LOG & HEALTH REPORT (Last {report['window_hours']}h)")
    print("=" * 80)

    badge = "[OK: ACTIVE]" if daemon["active"] else "[ALERT: INACTIVE]"
    print(f"Daemon Status:  {badge} | PID: {daemon.get('pid') or 'N/A'}")
    print(f"Details:        {daemon['message']}")
    if fresh.get("next_schedule"):
        ns = fresh["next_schedule"]
        print(f"Next Sweep:     Cycle #{ns['next_cycle_num']} scheduled at {ns['scheduled_at']}")
    if fresh.get("latest_price_sweep"):
        ps = fresh["latest_price_sweep"]
        print(f"Price Sweep:    [{ps['timestamp']}] {ps['summary']}")
    if fresh.get("latest_checkpoint"):
        ck = fresh["latest_checkpoint"]
        print(
            f"Live Progress:  [{ck['timestamp']}] Checkpoint {ck['current']}/{ck['total']} "
            f"(checked={ck['checked']}, price_changes={ck['price_changes']}, stock_changes={ck['stock_changes']})"
        )
    print("-" * 80)

    cycles = fresh["completed_cycles"]
    print(f"COMPLETED CYCLES IN WINDOW: {len(cycles)}")
    if cycles:
        print(f"{'Time':<20} | {'Cycle':<7} | {'Checked':<8} | {'Skipped':<8} | {'Stock':<7} | {'Price':<7} | {'Errors'}")
        print("-" * 80)
        for c in cycles[-8:]:
            err_str = "[0 ERR]" if c["errors"] == 0 else f"[{c['errors']} ERR]"
            print(
                f"{c['timestamp']:<20} | #{c['cycle_num']:<6} | {c['checked']:<8} | "
                f"{c['skipped']:<8} | {c['stock_shifts']:<7} | {c['price_shifts']:<7} | {err_str}"
            )
    else:
        print("  (No completed cycles recorded in window yet — check Live Progress above)")
    print("-" * 80)

    print(f"ERRORS LOG (errors.log): {errs['total_errors']} error(s)")
    if errs["error_types"]:
        for sig, cnt in errs["error_types"].items():
            print(f"  - [{cnt}x] {sig}")
    else:
        print("  [CLEAN] 0 errors in errors.log")

    print(
        f"WARNINGS IN freshner.log: {fresh['warnings_total']} | "
        f"Delta Updates: {fresh['delta_updates']} | Price Sweep Shifts: {fresh['delta_price_sweeps']}"
    )
    if fresh["warning_categories"]:
        for k, v in fresh["warning_categories"].items():
            print(f"  - {k}: {v}")
    print("-" * 80)

    print(
        f"CATALOG FRESHNESS (index.json): Total={cat['total_indexed']} | "
        f"Verified<=2h={cat['verified_within_2h']} | Verified<=24h={cat['verified_within_24h']} | "
        f"NeverVerified={cat['never_verified']}"
    )
    print(
        f"STOCK & DELIST HEALTH: BulkInStock={cat['bulk_in_stock']} | "
        f"SingleInStock={cat['single_in_stock']} | Delisted={cat['delisted']} | "
        f"ActiveStrikes={cat['active_delist_strikes']} | DeltaEventsTotal={cat['delta_events_total']}"
    )
    if cat["strike_handles"]:
        print(f"  Strike Handles: {', '.join(cat['strike_handles'])}")

    if show_samples:
        if errs["samples"]:
            print("-" * 80)
            print("ERROR SAMPLES:")
            for s in errs["samples"]:
                print(f"  {s}")
        if fresh["warning_samples"]:
            print("-" * 80)
            print("WARNING SAMPLES:")
            for s in fresh["warning_samples"]:
                print(f"  {s}")
        if fresh["delta_samples"]:
            print("-" * 80)
            print("RECENT DELTA SHIFT SAMPLES:")
            for s in fresh["delta_samples"]:
                print(f"  {s}")
    print("=" * 80)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bug Hunt Daemon — justcraftit Log Auditor")
    parser.add_argument("--hours", type=int, default=24, help="Time window in hours (default: 24)")
    parser.add_argument("--samples", action="store_true", help="Print sample errors, warnings, and delta shifts")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--root", default=_PROJECT_ROOT, help="Override project root directory")
    args = parser.parse_args()

    report = run_audit(project_root=args.root, hours=args.hours)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    _print_report(report, show_samples=args.samples)


if __name__ == "__main__":
    main()
