"""
Catalog Delta Sync & Fair LRU Priority Scheduler
Polls /products/{handle}.js politely to keep Single & Bulk prices and stock fresh.
Stops cleanly on circuit-breaker open without stamping failed items' timestamps.
Pure functions only, zero classes.
"""
import argparse
import datetime
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper.delta import apply_delta_result, fetch_product_js
from storage.db import (
    STORE_NAME,
    append_delta_event,
    append_delta_log,
    build_and_save_index,
    load_index,
    load_product,
    save_product,
)
from storage.logger import init_logger, log_info, log_success, log_warning
from storage.network import create_http_client
from storage.rate_limiter import configure_store_rate_limits, create_store_limiter

DEFAULT_CONFIG_PATH: str = "config/delta_config.json"


def load_delta_config(config_path: str = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """Load config/delta_config.json with resilient defaults and configure rate limiter."""
    cfg: Dict[str, Any] = {
        "store": STORE_NAME,
        "base_url": "https://www.justcraftit.in",
        "priority_interval_minutes": 180,
        "full_catalog_interval_minutes": 720,
        "max_workers": 1,
        "requests_per_second": 0.4,
        "delay_seconds": 2.0,
        "jitter_min_seconds": 0.5,
        "jitter_max_seconds": 1.5,
        "timeout_seconds": 15.0,
        "cooldown_schedule_seconds": [60, 120, 300, 900, 1800],
        "delist_strike_threshold": 3,
        "db_dir": "storage/db",
        "delta_queue_file": "storage/db/history/delta_events.jsonl",
        "logging": {
            "log_dir": "logs",
            "general_log": "freshner.log",
            "error_log": "errors.log",
            "rotation_general": "20 MB",
            "rotation_error": "10 MB",
            "retention_general": "14 days",
            "retention_error": "30 days",
            "console_level": "INFO",
        },
    }
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception as err:
            log_warning(f"Failed reading {config_path}: {err}. Using defaults.")

    log_cfg = cfg.get("logging", {})
    init_logger(
        log_dir=log_cfg.get("log_dir", "logs"),
        general_log_name=log_cfg.get("general_log", "freshner.log"),
        error_log_name=log_cfg.get("error_log", "errors.log"),
        rotation_general=log_cfg.get("rotation_general", "20 MB"),
        rotation_error=log_cfg.get("rotation_error", "10 MB"),
        retention_general=log_cfg.get("retention_general", "14 days"),
        retention_error=log_cfg.get("retention_error", "30 days"),
        console_level=log_cfg.get("console_level", "INFO"),
    )

    configure_store_rate_limits(
        STORE_NAME,
        requests_per_second=float(cfg.get("requests_per_second", 0.4)),
        delay_seconds=float(cfg.get("delay_seconds", 2.0)),
        jitter_min_seconds=float(cfg.get("jitter_min_seconds", 0.5)),
        jitter_max_seconds=float(cfg.get("jitter_max_seconds", 1.5)),
        cooldown_schedule_seconds=cfg.get("cooldown_schedule_seconds"),
    )
    return cfg


def _parse_iso_ts(iso_str: Optional[str]) -> Optional[float]:
    if not iso_str:
        return None
    try:
        dt = datetime.datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc
        )
        return dt.timestamp()
    except Exception:
        return None


def _is_priority_entry(entry: Dict[str, Any]) -> bool:
    """Priority items are bulk-in-stock items or never-hydrated items (bulk_in_stock is None)."""
    return entry.get("bulk_in_stock") is True or entry.get("bulk_in_stock") is None


def select_due_products(
    index_map: Dict[str, Any],
    priority_interval_minutes: float = 180.0,
    full_interval_minutes: float = 720.0,
    force: bool = False,
    priority_only: bool = False,
    handles: Optional[List[str]] = None,
    limit: Optional[int] = None,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Select due products using Fair LRU scheduling:
      - Priority items (bulk_in_stock is True or None) due after priority_interval_minutes.
      - Standard items due after full_interval_minutes.
      - Ordered by never-verified first, then priority items, then oldest last_verified_at.
    """
    current_ts = now_ts if now_ts is not None else time.time()
    handle_filter = set(handles) if handles else None

    candidates: List[Tuple[int, int, float, Dict[str, Any]]] = []
    for handle, entry in index_map.items():
        if handle_filter is not None and handle not in handle_filter:
            continue

        is_prio = _is_priority_entry(entry)
        if priority_only and not is_prio:
            continue

        last_ts = _parse_iso_ts(entry.get("last_verified_at"))
        if not force and last_ts is not None:
            interval_sec = (
                priority_interval_minutes if is_prio else full_interval_minutes
            ) * 60.0
            if (current_ts - last_ts) < interval_sec:
                continue

        # Sort key: (0 if never verified else 1, 0 if priority else 1, last_ts or 0.0)
        never_verified_rank = 0 if last_ts is None else 1
        prio_rank = 0 if is_prio else 1
        candidates.append((never_verified_rank, prio_rank, last_ts or 0.0, entry))

    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3].get("handle", "")))
    selected = [item[3] for item in candidates]
    if limit is not None and limit > 0:
        selected = selected[:limit]
    return selected


def run_catalog_sync(
    config_path: str = DEFAULT_CONFIG_PATH,
    db_dir: Optional[str] = None,
    force: bool = False,
    priority_only: bool = False,
    handles: Optional[List[str]] = None,
    limit: Optional[int] = None,
    interval_override: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute one polite delta sync cycle across due products."""
    cfg = load_delta_config(config_path)
    target_db = db_dir or cfg.get("db_dir", "storage/db")
    queue_file = cfg.get("delta_queue_file", os.path.join(target_db, "history", "delta_events.jsonl"))
    base_url = cfg.get("base_url", "https://www.justcraftit.in")
    prio_interval = float(interval_override or cfg.get("priority_interval_minutes", 180))
    full_interval = float(interval_override or cfg.get("full_catalog_interval_minutes", 720))
    delist_threshold = int(cfg.get("delist_strike_threshold", 3))

    index_map = load_index(base_dir=target_db)
    if not index_map:
        index_map = build_and_save_index(base_dir=target_db, store=STORE_NAME)

    due_entries = select_due_products(
        index_map=index_map,
        priority_interval_minutes=prio_interval,
        full_interval_minutes=full_interval,
        force=force,
        priority_only=priority_only,
        handles=handles,
        limit=limit,
    )

    total_indexed = len(index_map)
    skipped_count = max(0, total_indexed - len(due_entries)) if not handles else 0

    stats: Dict[str, Any] = {
        "action": "justcraftit_delta_sync",
        "total_indexed": total_indexed,
        "due_selected": len(due_entries),
        "products_checked": 0,
        "products_skipped": skipped_count,
        "bulk_in_stock": 0,
        "single_in_stock": 0,
        "price_changes": 0,
        "stock_changes": 0,
        "not_found": 0,
        "rate_limited_or_blocked": 0,
        "errors": 0,
        "circuit_breaker_stopped": False,
        "total_time_seconds": 0.0,
    }

    if not due_entries:
        log_info(f"No due products to sync (total_indexed={total_indexed}).")
        append_delta_log(stats, base_dir=target_db)
        return stats

    limiter = create_store_limiter(STORE_NAME)
    start_ts = time.time()

    with create_http_client(timeout_seconds=float(cfg.get("timeout_seconds", 15.0))) as client:
        for entry in due_entries:
            if limiter["is_circuit_open"]():
                rem = limiter["get_cooldown_remaining"]()
                log_warning(f"Circuit breaker open ({rem:.0f}s remaining). Stopping cycle cleanly.")
                stats["circuit_breaker_stopped"] = True
                break

            handle = entry.get("handle", "")
            product = load_product(handle, base_dir=target_db, file_path=entry.get("file_path"))
            if not product:
                continue

            fetch_res = fetch_product_js(handle, client=client, limiter=limiter, base_url=base_url)
            status = fetch_res.get("status")

            if status in ("rate_limited", "blocked"):
                stats["rate_limited_or_blocked"] += 1
                stats["circuit_breaker_stopped"] = True
                break
            elif status == "error":
                stats["errors"] += 1
                continue
            elif status == "not_found":
                stats["not_found"] += 1

            updated_product, delta_event = apply_delta_result(
                product,
                fetch_res,
                delist_strike_threshold=delist_threshold,
            )
            save_product(updated_product, base_dir=target_db)
            stats["products_checked"] += 1

            if updated_product.get("bulk_in_stock") is True:
                stats["bulk_in_stock"] += 1
            if updated_product.get("single_in_stock") is True:
                stats["single_in_stock"] += 1

            if delta_event:
                append_delta_event(delta_event, queue_file=queue_file)
                if delta_event.get("single_price_changed") or delta_event.get("bulk_price_changed"):
                    stats["price_changes"] += 1
                if delta_event.get("single_stock_changed") or delta_event.get("bulk_stock_changed"):
                    stats["stock_changes"] += 1

    stats["total_time_seconds"] = round(time.time() - start_ts, 2)
    build_and_save_index(base_dir=target_db, store=STORE_NAME)
    append_delta_log(stats, base_dir=target_db)
    log_success(f"Delta sync finished: {stats}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="justcraftit Fair LRU Delta Sync CLI")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--db-dir", default=None, help="Override storage db directory")
    parser.add_argument("--limit", type=int, default=None, help="Max products to verify this run")
    parser.add_argument("--force", action="store_true", help="Ignore interval checks")
    parser.add_argument("--priority-only", action="store_true", help="Only verify bulk/unhydrated priority items")
    parser.add_argument("--handles", default=None, help="Comma-separated product handles to check")
    args = parser.parse_args()

    handles_list = [h.strip() for h in args.handles.split(",") if h.strip()] if args.handles else None
    run_catalog_sync(
        config_path=args.config,
        db_dir=args.db_dir,
        force=args.force,
        priority_only=args.priority_only,
        handles=handles_list,
        limit=args.limit,
    )


if __name__ == "__main__":
    main()
