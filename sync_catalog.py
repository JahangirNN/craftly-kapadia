"""
Catalog Delta Sync & Two-Tier 2-Hour Fair LRU Scheduler
Phase A: Fast /products.json price sweep (~39 requests) preserving live stock flags.
Phase B: True Fair LRU /products/{handle}.js stock & price sweep (ADR 0008, ADR 0027).
Phase C: Auto-export viewer bundle and optional GitHub Pages push.
Pure functions only, zero classes.
"""
import argparse
import datetime
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper.delta import apply_delta_result, fetch_product_js
from scraper.parser import normalize_product_from_json
from scripts.export_viewer_data import export_catalog_for_viewer
from scripts.publish_viewer import push_viewer_data_to_github
from storage.db import (
    STORE_NAME,
    append_delta_event,
    append_delta_log,
    build_and_save_index,
    load_index,
    load_product,
    save_product,
)
from storage.logger import init_logger, log_delta, log_info, log_success, log_warning
from storage.network import create_http_client, fetch_json
from storage.rate_limiter import (
    configure_store_rate_limits,
    create_store_limiter,
    reset_store_throttles,
)

DEFAULT_CONFIG_PATH: str = "config/delta_config.json"


def load_delta_config(config_path: str = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """Load config/delta_config.json with resilient defaults and configure rate limiter."""
    cfg: Dict[str, Any] = {
        "store": STORE_NAME,
        "base_url": "https://www.justcraftit.in",
        "check_interval_minutes": 120,
        "priority_interval_minutes": 120,
        "full_catalog_interval_minutes": 120,
        "max_workers": 1,
        "requests_per_second": 1.5,
        "delay_seconds": 0.5,
        "jitter_min_seconds": 0.1,
        "jitter_max_seconds": 0.4,
        "timeout_seconds": 15.0,
        "throttle_threshold": 5,
        "cooldown_schedule_seconds": [60, 120, 300, 900, 1200, 1800],
        "delist_strike_threshold": 3,
        "fast_price_sweep_enabled": True,
        "checkpoint_every": 250,
        "auto_export_viewer": True,
        "auto_push_pages": False,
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
        requests_per_second=float(cfg.get("requests_per_second", 1.5)),
        delay_seconds=float(cfg.get("delay_seconds", 0.5)),
        jitter_min_seconds=float(cfg.get("jitter_min_seconds", 0.1)),
        jitter_max_seconds=float(cfg.get("jitter_max_seconds", 0.4)),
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
    """Priority items are bulk-in-stock items or never-hydrated items."""
    return entry.get("bulk_in_stock") is True or entry.get("bulk_in_stock") is None


def select_due_products(
    index_map: Dict[str, Any],
    check_interval_minutes: float = 120.0,
    priority_interval_minutes: Optional[float] = None,
    full_interval_minutes: Optional[float] = None,
    force: bool = False,
    priority_only: bool = False,
    handles: Optional[List[str]] = None,
    limit: Optional[int] = None,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Select due products using the 2-hour timestamp check (ADR 0008) and
    True Fair LRU ordering (ADR 0027): never-verified first, then oldest last_verified_at.
    """
    current_ts = now_ts if now_ts is not None else time.time()
    prio_mins = float(priority_interval_minutes if priority_interval_minutes is not None else check_interval_minutes)
    full_mins = float(full_interval_minutes if full_interval_minutes is not None else check_interval_minutes)
    handle_filter = set(handles) if handles else None

    candidates: List[Tuple[int, float, int, Dict[str, Any]]] = []
    for handle, entry in index_map.items():
        if handle_filter is not None and handle not in handle_filter:
            continue

        is_prio = _is_priority_entry(entry)
        if priority_only and not is_prio:
            continue

        last_ts = _parse_iso_ts(entry.get("last_verified_at"))
        if not force and last_ts is not None:
            interval_sec = (prio_mins if is_prio else full_mins) * 60.0
            if (current_ts - last_ts) < interval_sec:
                continue

        never_verified_rank = 0 if last_ts is None else 1
        prio_rank = 0 if is_prio else 1
        candidates.append((never_verified_rank, last_ts or 0.0, prio_rank, entry))

    # True Fair LRU: unverified items first, then oldest last_verified_at ascending
    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3].get("handle", "")))
    selected = [item[3] for item in candidates]
    if limit is not None and limit > 0:
        selected = selected[:limit]
    return selected


def apply_price_sweep_product(
    raw_product: Dict[str, Any],
    existing: Optional[Dict[str, Any]],
    base_url: str,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
    """
    Compare a /products.json record against existing DB record.
    Preserves existing stock flags and last_verified_at, updating prices if shifted.
    Returns (product_to_save, delta_event_or_None, is_new).
    """
    if existing is None:
        fresh = normalize_product_from_json(raw_product, collections=[], base_url=base_url)
        return fresh, None, True

    updated = normalize_product_from_json(
        raw_product,
        collections=existing.get("collections", []),
        base_url=base_url,
    )
    # Preserve existing stock hydration state and verification timestamp
    old_variants_by_id = {
        v.get("variant_id"): v for v in (existing.get("variants") or []) if v.get("variant_id") is not None
    }
    for v in updated.get("variants") or []:
        prev = old_variants_by_id.get(v.get("variant_id"))
        if prev and "in_stock" in prev:
            v["in_stock"] = prev["in_stock"]
    if isinstance(updated.get("single_tier"), dict) and isinstance(existing.get("single_tier"), dict):
        updated["single_tier"]["in_stock"] = existing["single_tier"].get("in_stock")
    if isinstance(updated.get("bulk_tier"), dict) and isinstance(existing.get("bulk_tier"), dict):
        updated["bulk_tier"]["in_stock"] = existing["bulk_tier"].get("in_stock")
    for bt in updated.get("bulk_tiers") or []:
        prev = old_variants_by_id.get(bt.get("variant_id"))
        if prev and "in_stock" in prev:
            bt["in_stock"] = prev["in_stock"]

    updated["single_in_stock"] = existing.get("single_in_stock")
    updated["bulk_in_stock"] = existing.get("bulk_in_stock")
    updated["availability"] = existing.get("availability", "unknown")
    updated["last_verified_at"] = existing.get("last_verified_at")
    updated["delist_strikes"] = existing.get("delist_strikes", 0)
    updated["delisted"] = existing.get("delisted", False)

    old_single_price = (existing.get("single_tier") or {}).get("price")
    new_single_price = (updated.get("single_tier") or {}).get("price")
    old_bulk_price = (existing.get("bulk_tier") or {}).get("price")
    new_bulk_price = (updated.get("bulk_tier") or {}).get("price")

    single_price_changed = (
        old_single_price is not None
        and new_single_price is not None
        and round(float(old_single_price), 2) != round(float(new_single_price), 2)
    )
    bulk_price_changed = (
        old_bulk_price is not None
        and new_bulk_price is not None
        and round(float(old_bulk_price), 2) != round(float(new_bulk_price), 2)
    )

    desc_changed = (
        ("body_html" not in existing and bool(updated.get("body_html")))
        or (
            bool(updated.get("description_text"))
            and updated.get("description_text") != existing.get("description_text")
        )
    )
    if not updated.get("body_html") and existing.get("body_html"):
        updated["body_html"] = existing["body_html"]
        updated["description_text"] = existing.get("description_text", "")

    if not (single_price_changed or bulk_price_changed):
        if desc_changed:
            return updated, None, False
        return existing, None, False

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    handle = updated.get("handle", "")
    event = {
        "event_id": f"evt_{int(time.time())}_{updated.get('id', '')[:8]}",
        "timestamp": now_iso,
        "store": STORE_NAME,
        "product_id": updated.get("id", ""),
        "handle": handle,
        "title": updated.get("title", ""),
        "reason": "price_sweep",
        "single_price_changed": single_price_changed,
        "old_single_price": old_single_price,
        "new_single_price": new_single_price,
        "bulk_price_changed": bulk_price_changed,
        "old_bulk_price": old_bulk_price,
        "new_bulk_price": new_bulk_price,
        "single_stock_changed": False,
        "old_single_stock": updated["single_in_stock"],
        "new_single_stock": updated["single_in_stock"],
        "bulk_stock_changed": False,
        "old_bulk_stock": updated["bulk_in_stock"],
        "new_bulk_stock": updated["bulk_in_stock"],
    }
    parts = []
    if single_price_changed:
        parts.append(f"Single Rs.{old_single_price} -> Rs.{new_single_price}")
    if bulk_price_changed:
        parts.append(f"Bulk Rs.{old_bulk_price} -> Rs.{new_bulk_price}")
    log_delta("PRICE_SWEEP", handle, " | ".join(parts))
    return updated, event, False


def run_fast_price_sweep(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str,
    target_db: str,
    queue_file: str,
    max_pages: Optional[int] = None,
    throttle_threshold: int = 5,
) -> Dict[str, Any]:
    """
    Phase A: Fast /products.json sweep (~39 requests) to catch all price shifts
    and newly added products across the entire catalog without disturbing stock flags.
    """
    stats = {"pages": 0, "scanned": 0, "price_updates": 0, "new_products": 0, "stopped_early": False}
    page = 1
    while True:
        if max_pages is not None and page > max_pages:
            break
        if limiter["is_circuit_open"]():
            stats["stopped_early"] = True
            break

        url = f"{base_url.rstrip('/')}/products.json?limit=250&page={page}"
        res = fetch_json(
            url,
            client=client,
            limiter=limiter,
            store_name=STORE_NAME,
            throttle_threshold=throttle_threshold,
        )
        if res.get("status") != "success":
            log_warning(f"Fast price sweep stopped at page {page}: {res.get('status')} ({res.get('error')})")
            stats["stopped_early"] = True
            break

        batch = res["data"].get("products") or []
        if not batch:
            break
        stats["pages"] += 1

        for raw in batch:
            handle = (raw.get("handle") or "").strip()
            if not handle:
                continue
            stats["scanned"] += 1
            existing = load_product(handle, base_dir=target_db)
            to_save, evt, is_new = apply_price_sweep_product(raw, existing, base_url=base_url)
            if is_new:
                save_product(to_save, base_dir=target_db)
                stats["new_products"] += 1
            elif evt is not None:
                save_product(to_save, base_dir=target_db)
                append_delta_event(evt, queue_file=queue_file)
                stats["price_updates"] += 1
            elif to_save is not existing:
                save_product(to_save, base_dir=target_db)

        if len(batch) < 250:
            break
        page += 1

    log_info(f"Fast price sweep complete: {stats}")
    return stats


def run_catalog_sync(
    config_path: str = DEFAULT_CONFIG_PATH,
    db_dir: Optional[str] = None,
    force: bool = False,
    priority_only: bool = False,
    handles: Optional[List[str]] = None,
    limit: Optional[int] = None,
    interval_override: Optional[float] = None,
    skip_price_sweep: bool = False,
    auto_push: Optional[bool] = None,
) -> Dict[str, Any]:
    """Execute one 2-hour delta sync cycle (Phase A price sweep + Phase B Fair LRU .js + Phase C export)."""
    cfg = load_delta_config(config_path)
    target_db = db_dir or cfg.get("db_dir", "storage/db")
    queue_file = cfg.get("delta_queue_file", os.path.join(target_db, "history", "delta_events.jsonl"))
    base_url = cfg.get("base_url", "https://www.justcraftit.in")
    check_interval = float(interval_override or cfg.get("check_interval_minutes", 120))
    prio_interval = float(interval_override or cfg.get("priority_interval_minutes", check_interval))
    full_interval = float(interval_override or cfg.get("full_catalog_interval_minutes", check_interval))
    delist_threshold = int(cfg.get("delist_strike_threshold", 3))
    throttle_threshold = int(cfg.get("throttle_threshold", 5))
    checkpoint_every = max(1, int(cfg.get("checkpoint_every", 250)))
    do_price_sweep = bool(cfg.get("fast_price_sweep_enabled", True)) and not skip_price_sweep and not handles
    do_export = bool(cfg.get("auto_export_viewer", True))
    do_push = bool(cfg.get("auto_push_pages", False)) if auto_push is None else bool(auto_push)

    # Reset consecutive throttle count at cycle start (ADR 0027)
    reset_store_throttles(STORE_NAME)
    limiter = create_store_limiter(STORE_NAME)
    start_ts = time.time()

    price_sweep_stats = {"pages": 0, "scanned": 0, "price_updates": 0, "new_products": 0, "stopped_early": False}
    with create_http_client(timeout_seconds=float(cfg.get("timeout_seconds", 15.0))) as client:
        if do_price_sweep:
            price_sweep_stats = run_fast_price_sweep(
                client=client,
                limiter=limiter,
                base_url=base_url,
                target_db=target_db,
                queue_file=queue_file,
                throttle_threshold=throttle_threshold,
            )
            if price_sweep_stats["price_updates"] or price_sweep_stats["new_products"]:
                build_and_save_index(base_dir=target_db, store=STORE_NAME)

        index_map = load_index(base_dir=target_db)
        if not index_map:
            index_map = build_and_save_index(base_dir=target_db, store=STORE_NAME)

        due_entries = select_due_products(
            index_map=index_map,
            check_interval_minutes=check_interval,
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
            "interval_minutes": check_interval,
            "total_indexed": total_indexed,
            "due_selected": len(due_entries),
            "products_checked": 0,
            "products_skipped": skipped_count,
            "bulk_in_stock": 0,
            "single_in_stock": 0,
            "price_changes": price_sweep_stats["price_updates"],
            "new_products": price_sweep_stats["new_products"],
            "stock_changes": 0,
            "not_found": 0,
            "rate_limited_or_blocked": 0,
            "errors": 0,
            "circuit_breaker_stopped": False,
            "price_sweep_pages": price_sweep_stats["pages"],
            "total_time_seconds": 0.0,
        }

        if not due_entries:
            log_info(f"No due products for .js verification (total_indexed={total_indexed}).")
        else:
            for idx, entry in enumerate(due_entries, start=1):
                if limiter["is_circuit_open"]():
                    rem = limiter["get_cooldown_remaining"]()
                    log_warning(f"Circuit breaker open ({rem:.0f}s remaining). Stopping cycle cleanly.")
                    stats["circuit_breaker_stopped"] = True
                    break

                handle = entry.get("handle", "")
                product = load_product(handle, base_dir=target_db, file_path=entry.get("file_path"))
                if not product:
                    continue

                fetch_res = fetch_product_js(
                    handle,
                    client=client,
                    limiter=limiter,
                    base_url=base_url,
                    throttle_threshold=throttle_threshold,
                )
                status = fetch_res.get("status")

                if status == "blocked":
                    stats["rate_limited_or_blocked"] += 1
                    stats["circuit_breaker_stopped"] = True
                    break
                if status == "rate_limited":
                    stats["rate_limited_or_blocked"] += 1
                    if limiter["is_circuit_open"]():
                        stats["circuit_breaker_stopped"] = True
                        break
                    continue
                if status == "error":
                    stats["errors"] += 1
                    continue
                if status == "not_found":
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
                    if delta_event.get("single_stock_changed") or delta_event.get("bulk_stock_changed") or delta_event.get("changed_variants"):
                        stats["stock_changes"] += 1

                if idx % checkpoint_every == 0:
                    build_and_save_index(base_dir=target_db, store=STORE_NAME)
                    log_info(
                        f"Checkpoint {idx}/{len(due_entries)}: checked={stats['products_checked']}, "
                        f"price_changes={stats['price_changes']}, stock_changes={stats['stock_changes']}"
                    )

    stats["total_time_seconds"] = round(time.time() - start_ts, 2)
    build_and_save_index(base_dir=target_db, store=STORE_NAME)
    append_delta_log(stats, base_dir=target_db)

    has_updates = (
        stats["products_checked"] > 0
        or stats["price_changes"] > 0
        or stats["new_products"] > 0
    )
    if do_export and has_updates:
        export_catalog_for_viewer(db_dir=target_db, output_dir="frontend/public/data")
        if do_push:
            push_viewer_data_to_github()

    log_success(f"Delta sync finished: {stats}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="justcraftit 2-Hour Fair LRU Delta Sync CLI")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--db-dir", default=None, help="Override storage db directory")
    parser.add_argument("--interval", type=float, default=None, help="Override check interval in minutes")
    parser.add_argument("--limit", type=int, default=None, help="Max products to verify this run")
    parser.add_argument("--force", action="store_true", help="Ignore 2-hour timestamp interval checks")
    parser.add_argument("--priority-only", action="store_true", help="Only verify bulk/unhydrated priority items")
    parser.add_argument("--skip-price-sweep", action="store_true", help="Skip Phase A /products.json price sweep")
    parser.add_argument("--auto-push", action="store_true", help="Push updated viewer JSON to GitHub Pages")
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
        interval_override=args.interval,
        skip_price_sweep=args.skip_price_sweep,
        auto_push=True if args.auto_push else None,
    )


if __name__ == "__main__":
    main()
