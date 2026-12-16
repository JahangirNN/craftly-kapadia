"""
Continuous Background Freshner Daemon
Runs Fair LRU delta sync on a configurable recurring schedule with graceful signal handling.
Pure functions only, zero classes.
"""
import argparse
import datetime
import os
import signal
import sys
import time
from typing import Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from storage.logger import init_logger, log_error, log_info, log_success, log_warning
from storage.rate_limiter import get_cooldown_remaining, is_circuit_open
from storage.db import STORE_NAME
from sync_catalog import DEFAULT_CONFIG_PATH, load_delta_config, run_catalog_sync

_SHUTDOWN_REQUESTED: bool = False


def register_signal_handlers() -> None:
    """Register graceful SIGINT and SIGTERM handlers."""
    def _handle_sig(sig, frame) -> None:
        global _SHUTDOWN_REQUESTED
        log_info(f"Received signal {sig}. Finishing current step and shutting down...")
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
    once: bool = False,
    config_path: str = DEFAULT_CONFIG_PATH,
) -> None:
    """Main recurring loop executing run_catalog_sync()."""
    init_logger()
    register_signal_handlers()
    cfg = load_delta_config(config_path)
    effective_interval = float(
        interval_minutes if interval_minutes is not None else cfg.get("priority_interval_minutes", 180)
    )

    log_info("=" * 64)
    log_info("JUSTCRAFTIT BACKGROUND FRESHNER DAEMON STARTED")
    log_info(f"PID={os.getpid()} | Interval={effective_interval:.1f}m | Once={once}")
    log_info("=" * 64)

    cycle = 1
    while not _SHUTDOWN_REQUESTED:
        if is_circuit_open(STORE_NAME):
            rem = get_cooldown_remaining(STORE_NAME)
            log_warning(f"Circuit breaker open; waiting {rem:.0f}s before Cycle #{cycle}...")
            sleep_with_heartbeat(rem + 1.0)
            if _SHUTDOWN_REQUESTED:
                break

        log_info(f"Starting Sync Cycle #{cycle} at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        try:
            stats = run_catalog_sync(
                config_path=config_path,
                force=(force_first if cycle == 1 else False),
                priority_only=priority_only,
                limit=limit_per_cycle,
                interval_override=effective_interval,
            )
            log_success(f"Cycle #{cycle} completed: checked={stats['products_checked']}, changes={stats['price_changes'] + stats['stock_changes']}")
        except Exception as err:
            log_error(f"Cycle #{cycle} failed unexpectedly: {err}", exc=err)

        if once or _SHUTDOWN_REQUESTED:
            break

        cycle += 1
        sleep_with_heartbeat(effective_interval * 60.0)

    log_info("Daemon stopped cleanly.")


def main() -> None:
    parser = argparse.ArgumentParser(description="justcraftit Background Freshner Daemon")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--interval", type=float, default=None, help="Cycle interval in minutes")
    parser.add_argument("--limit", type=int, default=None, help="Max products per cycle")
    parser.add_argument("--force-first", action="store_true", help="Force verify on first cycle")
    parser.add_argument("--priority-only", action="store_true", help="Only sync priority/unhydrated items")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    args = parser.parse_args()

    run_daemon_loop(
        interval_minutes=args.interval,
        limit_per_cycle=args.limit,
        force_first=args.force_first,
        priority_only=args.priority_only,
        once=args.once,
        config_path=args.config,
    )


if __name__ == "__main__":
    main()
