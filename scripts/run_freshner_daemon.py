"""
Continuous Background Freshner Daemon (2-Hour Systematic Rescrape)
Enforces singleton execution via OS file locking (storage/daemon.pid),
drift-compensated 2-hour scheduling (ADR 0008, ADR 0009), and clean shutdown.
Pure functions only, zero classes.
"""
import argparse
import datetime
import gc
import os
import signal
import sys
import time
from typing import Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from storage.daemon_lock import (
    DEFAULT_PID_PATH,
    acquire_daemon_lock,
    release_daemon_lock,
    terminate_orphan_daemons,
)
from storage.db import STORE_NAME
from storage.logger import init_logger, log_error, log_info, log_success, log_warning
from storage.rate_limiter import get_cooldown_remaining, is_circuit_open
from sync_catalog import DEFAULT_CONFIG_PATH, load_delta_config, run_catalog_sync

_SHUTDOWN_REQUESTED: bool = False


def register_signal_handlers() -> None:
    """Register graceful SIGINT and SIGTERM handlers."""
    def _handle_sig(sig, frame) -> None:
        global _SHUTDOWN_REQUESTED
        sig_name = signal.Signals(sig).name if hasattr(signal, "Signals") else str(sig)
        log_info(f"Received signal {sig_name}. Finishing current step and shutting down...")
        _SHUTDOWN_REQUESTED = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)


def sleep_with_heartbeat(seconds: float) -> None:
    """Sleep in 1-second slices so shutdown signals exit promptly."""
    end_ts = time.time() + max(0.0, seconds)
    while time.time() < end_ts and not _SHUTDOWN_REQUESTED:
        time.sleep(min(1.0, max(0.0, end_ts - time.time())))


def run_daemon_loop(
    interval_minutes: Optional[float] = None,
    limit_per_cycle: Optional[int] = None,
    force_first: bool = False,
    priority_only: bool = False,
    skip_price_sweep: bool = False,
    full_js: bool = False,
    auto_push: Optional[bool] = None,
    once: bool = False,
    config_path: str = DEFAULT_CONFIG_PATH,
    pid_path: str = DEFAULT_PID_PATH,
) -> None:
    """
    Main recurring daemon loop executing run_catalog_sync() on the configured cadence (default 30m).
    Enforces singleton execution via OS file lock mutex and drift-compensated sleep.
    """
    init_logger()

    acquired, lock_handle, active_pid = acquire_daemon_lock(pid_path=pid_path)
    if not acquired:
        log_warning(
            f"Another justcraftit daemon instance is already active (PID: {active_pid}). "
            f"Refusing duplicate startup."
        )
        sys.exit(1)

    terminated_orphans = terminate_orphan_daemons(current_pid=active_pid, pid_path=pid_path)
    if terminated_orphans > 0:
        log_info(f"Cleaned up {terminated_orphans} orphaned craftly-kapadia daemon process(es).")

    try:
        register_signal_handlers()
        cfg = load_delta_config(config_path)
        effective_interval = float(
            interval_minutes if interval_minutes is not None else cfg.get("check_interval_minutes", 30)
        )

        log_info("=" * 72)
        log_info("JUSTCRAFTIT ADR 0014 TWO-TIER BACKGROUND FRESHNER DAEMON STARTED")
        log_info(
            f"PID={os.getpid()} | Mode={'full_js' if full_js else cfg.get('sync_mode', 'two_tier_fast_sweep')} | "
            f"Interval={effective_interval:.1f}m | Once={once} | AutoPush={auto_push}"
        )
        log_info(f"Lock File: {pid_path} | Operational Log: logs/freshner.log")
        log_info("=" * 72)

        cycle = 1
        while not _SHUTDOWN_REQUESTED:
            if is_circuit_open(STORE_NAME):
                rem = get_cooldown_remaining(STORE_NAME)
                log_warning(f"Circuit breaker open; waiting {rem:.0f}s before Cycle #{cycle}...")
                sleep_with_heartbeat(rem + 1.0)
                if _SHUTDOWN_REQUESTED:
                    break

            cycle_start = time.time()
            log_info(
                f"Starting Sync Cycle #{cycle} at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
            try:
                stats = run_catalog_sync(
                    config_path=config_path,
                    force=(force_first if cycle == 1 else False),
                    priority_only=priority_only,
                    limit=limit_per_cycle,
                    interval_override=effective_interval,
                    skip_price_sweep=skip_price_sweep,
                    auto_push=auto_push,
                    full_js=full_js,
                )
                log_success(
                    f"Cycle #{cycle} Completed | Checked: {stats['products_checked']}, "
                    f"Skipped: {stats['products_skipped']}, Price Shifts: {stats['price_changes']}, "
                    f"Stock Shifts: {stats['stock_changes']}, Errors: {stats['errors']}"
                )
            except Exception as err:
                log_error(f"Unhandled exception during Sync Cycle #{cycle}: {err}", exc=err)

            if once or _SHUTDOWN_REQUESTED:
                log_info("Exiting daemon loop cleanly.")
                break

            cycle_duration = time.time() - cycle_start
            target_sleep = max(10.0, (effective_interval * 60.0) - cycle_duration)
            next_wake = datetime.datetime.now() + datetime.timedelta(seconds=target_sleep)
            log_info(
                f"Cycle #{cycle} took {cycle_duration:.1f}s. Sleeping {target_sleep:.0f}s. "
                f"Next Cycle #{cycle + 1} scheduled at {next_wake.strftime('%Y-%m-%d %H:%M:%S')}."
            )

            gc.collect()
            sleep_with_heartbeat(target_sleep)
            cycle += 1

        log_info("Background Freshner Daemon stopped cleanly.")
    finally:
        release_daemon_lock(lock_handle, pid_path=pid_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="justcraftit 2-Hour Background Freshner Daemon")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--pid-file", default=DEFAULT_PID_PATH, help="Path to daemon PID lock file")
    parser.add_argument("--interval", type=float, default=None, help="Cycle interval in minutes (default 30 from config)")
    parser.add_argument("--limit", type=int, default=None, help="Max products per cycle")
    parser.add_argument("--force-first", action="store_true", help="Force verify on first cycle")
    parser.add_argument("--priority-only", action="store_true", help="Only sync priority/unhydrated items")
    parser.add_argument("--skip-price-sweep", action="store_true", help="Skip Phase A /products.json sweep in --full-js mode")
    parser.add_argument("--full-js", action="store_true", help="Use legacy full /products/{handle}.js sweep instead of two-tier fast sweep")
    parser.add_argument("--auto-push", action="store_true", help="Auto-push updated viewer data to GitHub")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    args = parser.parse_args()

    run_daemon_loop(
        interval_minutes=args.interval,
        limit_per_cycle=args.limit,
        force_first=args.force_first,
        priority_only=args.priority_only,
        skip_price_sweep=args.skip_price_sweep,
        full_js=args.full_js,
        auto_push=True if args.auto_push else None,
        once=args.once,
        config_path=args.config,
        pid_path=args.pid_file,
    )


if __name__ == "__main__":
    main()
