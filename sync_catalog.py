"""
Catalog Delta Sync & ADR 0014 Two-Tier Fast Sweep Engine
Default Mode ('two_tier_fast_sweep'):
  - Tier 1: Fast 39-page /products.json sweep (~45s) updating Single & Bulk stock,
            prices, and descriptions with an in-memory fast path for unchanged items.
  - Tier 2: Targeted /products/{handle}.js verification ONLY for changed/restored items
            and vanished handles (when Tier 1 completed >= 80% of active catalog).
  - Phase C: Incremental index.json save (0.1s), viewer export, and optional GitHub push.
Legacy Mode (--full-js / --handles):
  - Fair LRU /products/{handle}.js polling with incremental index checkpointing.
Pure functions only, zero classes.
"""
import argparse
import datetime
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper.delta import apply_delta_result, fetch_product_js
from scraper.parser import classify_dual_tiers, normalize_product_from_json
from scripts.export_viewer_data import export_catalog_for_viewer
from scripts.publish_viewer import push_viewer_data_to_github
from storage.db import (
    STORE_NAME,
    append_delta_event,
    append_delta_log,
    build_and_save_index,
    build_index_entry,
    load_index,
    load_product,
    save_index,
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
        "sync_mode": "two_tier_fast_sweep",
        "check_interval_minutes": 30,
        "priority_interval_minutes": 30,
        "full_catalog_interval_minutes": 30,
        "verify_deltas_with_js": True,
        "verify_vanished_with_js": True,
        "max_vanished_js_per_cycle": 250,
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
    check_interval_minutes: float = 30.0,
    priority_interval_minutes: Optional[float] = None,
    full_interval_minutes: Optional[float] = None,
    force: bool = False,
    priority_only: bool = False,
    handles: Optional[List[str]] = None,
    limit: Optional[int] = None,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Select due products using timestamp check (ADR 0008) and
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

    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3].get("handle", "")))
    selected = [item[3] for item in candidates]
    if limit is not None and limit > 0:
        selected = selected[:limit]
    return selected


def _compute_tier_diff(existing: Dict[str, Any], updated: Dict[str, Any]) -> Dict[str, Any]:
    """Compute Single/Bulk price, stock, and per-variant diffs between two canonical product dicts."""
    old_single_price = (existing.get("single_tier") or {}).get("price")
    new_single_price = (updated.get("single_tier") or {}).get("price")
    old_bulk_price = (existing.get("bulk_tier") or {}).get("price")
    new_bulk_price = (updated.get("bulk_tier") or {}).get("price")

    old_single_stock = existing.get("single_in_stock")
    new_single_stock = updated.get("single_in_stock")
    old_bulk_stock = existing.get("bulk_in_stock")
    new_bulk_stock = updated.get("bulk_in_stock")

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
    single_stock_changed = (
        old_single_stock is not None
        and new_single_stock is not None
        and old_single_stock != new_single_stock
    )
    bulk_stock_changed = (
        old_bulk_stock is not None
        and new_bulk_stock is not None
        and old_bulk_stock != new_bulk_stock
    )

    old_by_id = {
        v.get("variant_id"): v for v in (existing.get("variants") or []) if v.get("variant_id") is not None
    }
    changed_variants: List[Dict[str, Any]] = []
    changed_variant_prices: List[Dict[str, Any]] = []
    for v in updated.get("variants") or []:
        prev = old_by_id.get(v.get("variant_id"))
        if not prev:
            continue
        old_in = prev.get("in_stock")
        new_in = v.get("in_stock")
        if old_in is not None and new_in is not None and old_in != new_in:
            changed_variants.append({
                "variant_id": v.get("variant_id"),
                "sku": v.get("sku", ""),
                "title": v.get("title", ""),
                "old_in_stock": old_in,
                "new_in_stock": new_in,
            })
        old_vp = prev.get("price")
        new_vp = v.get("price")
        if old_vp is not None and new_vp is not None and round(float(old_vp), 2) != round(float(new_vp), 2):
            changed_variant_prices.append({
                "variant_id": v.get("variant_id"),
                "sku": v.get("sku", ""),
                "title": v.get("title", ""),
                "old_price": old_vp,
                "new_price": new_vp,
            })

    return {
        "single_price_changed": single_price_changed,
        "old_single_price": old_single_price,
        "new_single_price": new_single_price,
        "bulk_price_changed": bulk_price_changed,
        "old_bulk_price": old_bulk_price,
        "new_bulk_price": new_bulk_price,
        "single_stock_changed": single_stock_changed,
        "old_single_stock": old_single_stock,
        "new_single_stock": new_single_stock,
        "bulk_stock_changed": bulk_stock_changed,
        "old_bulk_stock": old_bulk_stock,
        "new_bulk_stock": new_bulk_stock,
        "changed_variants": changed_variants,
        "changed_variant_prices": changed_variant_prices,
        "has_price_or_stock_change": any([
            single_price_changed,
            bulk_price_changed,
            single_stock_changed,
            bulk_stock_changed,
            bool(changed_variants),
            bool(changed_variant_prices),
        ]),
    }


def _build_sweep_event(
    product: Dict[str, Any],
    diff: Dict[str, Any],
    reason: str,
) -> Dict[str, Any]:
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {
        "event_id": f"evt_{int(time.time())}_{product.get('id', '')[:8]}",
        "timestamp": now_iso,
        "store": STORE_NAME,
        "product_id": product.get("id", ""),
        "handle": product.get("handle", ""),
        "title": product.get("title", ""),
        "reason": reason,
        "single_price_changed": diff["single_price_changed"],
        "old_single_price": diff["old_single_price"],
        "new_single_price": diff["new_single_price"],
        "bulk_price_changed": diff["bulk_price_changed"],
        "old_bulk_price": diff["old_bulk_price"],
        "new_bulk_price": diff["new_bulk_price"],
        "single_stock_changed": diff["single_stock_changed"],
        "old_single_stock": diff["old_single_stock"],
        "new_single_stock": diff["new_single_stock"],
        "bulk_stock_changed": diff["bulk_stock_changed"],
        "old_bulk_stock": diff["old_bulk_stock"],
        "new_bulk_stock": diff["new_bulk_stock"],
        "changed_variants": diff.get("changed_variants", []),
        "changed_variant_prices": diff.get("changed_variant_prices", []),
    }


def apply_tier1_product_diff(
    raw_product: Dict[str, Any],
    existing: Optional[Dict[str, Any]],
    base_url: str,
    now_iso: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool, bool]:
    """
    Normalize a /products.json product with live Single/Bulk stock & prices and diff against existing.
    Stamps last_verified_at, resets delist_strikes=0, and preserves existing collections.
    Returns (product_to_save, delta_event_or_None, is_new, needs_disk_write).
    """
    ts = now_iso or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cols = existing.get("collections", []) if existing else []
    updated = normalize_product_from_json(raw_product, collections=cols, base_url=base_url)
    updated["last_verified_at"] = ts
    updated["delist_strikes"] = 0
    updated["delisted"] = False

    if existing is None:
        return updated, None, True, True

    was_delisted = bool(existing.get("delisted", False))
    diff = _compute_tier_diff(existing, updated)

    if not updated.get("body_html") and existing.get("body_html"):
        updated["body_html"] = existing["body_html"]
        updated["description_text"] = existing.get("description_text", "")

    desc_changed = (
        ("body_html" not in existing and bool(updated.get("body_html")))
        or (
            bool(updated.get("description_text"))
            and updated.get("description_text") != existing.get("description_text")
        )
    )
    meta_changed = (
        updated.get("source_updated_at") != existing.get("source_updated_at")
        or updated.get("title") != existing.get("title")
        or updated.get("availability") != existing.get("availability")
        or int(existing.get("delist_strikes") or 0) > 0
        or was_delisted
    )

    if diff["has_price_or_stock_change"] or was_delisted:
        reason = "tier1_restored" if was_delisted else "tier1_sweep"
        evt = _build_sweep_event(updated, diff, reason=reason)
        parts = []
        if diff["single_price_changed"]:
            parts.append(f"Single Rs.{diff['old_single_price']} -> Rs.{diff['new_single_price']}")
        if diff["bulk_price_changed"]:
            parts.append(f"Bulk Rs.{diff['old_bulk_price']} -> Rs.{diff['new_bulk_price']}")
        if diff["single_stock_changed"]:
            parts.append(f"SingleStock {diff['old_single_stock']} -> {diff['new_single_stock']}")
        if diff["bulk_stock_changed"]:
            parts.append(f"BulkStock {diff['old_bulk_stock']} -> {diff['new_bulk_stock']}")
        if was_delisted and not parts:
            parts.append("Restored in Tier 1")
        log_delta("TIER1", updated.get("handle", ""), " | ".join(parts) or "Variant shift")
        return updated, evt, False, True

    if desc_changed or meta_changed:
        return updated, None, False, True

    return existing, None, False, False


def apply_price_sweep_product(
    raw_product: Dict[str, Any],
    existing: Optional[Dict[str, Any]],
    base_url: str,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
    """
    Legacy price-only comparison helper preserving existing stock flags and last_verified_at.
    Kept for compatibility; returns (product_to_save, delta_event_or_None, is_new).
    """
    if existing is None:
        fresh = normalize_product_from_json(raw_product, collections=[], base_url=base_url)
        return fresh, None, True

    updated = normalize_product_from_json(
        raw_product,
        collections=existing.get("collections", []),
        base_url=base_url,
    )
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

    diff = _compute_tier_diff(existing, updated)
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

    if not (diff["single_price_changed"] or diff["bulk_price_changed"]):
        return (updated, None, False) if desc_changed else (existing, None, False)

    event = _build_sweep_event(updated, diff, reason="price_sweep")
    parts = []
    if diff["single_price_changed"]:
        parts.append(f"Single Rs.{diff['old_single_price']} -> Rs.{diff['new_single_price']}")
    if diff["bulk_price_changed"]:
        parts.append(f"Bulk Rs.{diff['old_bulk_price']} -> Rs.{diff['new_bulk_price']}")
    log_delta("PRICE_SWEEP", updated.get("handle", ""), " | ".join(parts))
    return updated, event, False


def run_tier1_catalog_sweep(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str,
    target_db: str,
    queue_file: str,
    index_map: Dict[str, Any],
    throttle_threshold: int = 5,
    max_pages: Optional[int] = None,
) -> Tuple[Dict[str, Any], Set[str], List[str]]:
    """
    ADR 0014 Tier 1: Paginate /products.json?limit=250 (~39 requests) to refresh Single & Bulk
    stock, prices, and descriptions across the entire catalog with an in-memory fast path.
    Returns (stats, seen_handles, changed_handles).
    """
    stats: Dict[str, Any] = {
        "pages": 0,
        "scanned": 0,
        "fast_path_hits": 0,
        "disk_writes": 0,
        "price_changes": 0,
        "stock_changes": 0,
        "new_products": 0,
        "desc_updates": 0,
        "stopped_early": False,
    }
    seen_handles: Set[str] = set()
    changed_handles: List[str] = []
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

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
            log_warning(f"Tier 1 sweep stopped at page {page}: {res.get('status')} ({res.get('error')})")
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
            seen_handles.add(handle)
            stats["scanned"] += 1

            idx_entry = index_map.get(handle)
            if (
                idx_entry is not None
                and not idx_entry.get("delisted")
                and int(idx_entry.get("delist_strikes") or 0) == 0
                and idx_entry.get("source_updated_at") is not None
                and idx_entry.get("source_updated_at") == raw.get("updated_at")
            ):
                tiers = classify_dual_tiers(raw.get("variants") or [], is_js_payload=False)
                if (
                    idx_entry.get("single_price") == (tiers["single_tier"] or {}).get("price")
                    and idx_entry.get("bulk_price") == (tiers["bulk_tier"] or {}).get("price")
                    and idx_entry.get("single_in_stock") == tiers["single_in_stock"]
                    and idx_entry.get("bulk_in_stock") == tiers["bulk_in_stock"]
                    and idx_entry.get("availability") == tiers["availability"]
                ):
                    idx_entry["last_verified_at"] = now_iso
                    stats["fast_path_hits"] += 1
                    continue

            existing = load_product(
                handle,
                base_dir=target_db,
                file_path=(idx_entry.get("file_path") if idx_entry else None),
            )
            to_save, evt, is_new, needs_write = apply_tier1_product_diff(
                raw, existing, base_url=base_url, now_iso=now_iso
            )
            if is_new or needs_write:
                to_save = save_product(to_save, base_dir=target_db)
                stats["disk_writes"] += 1

            index_map[handle] = build_index_entry(to_save, store=STORE_NAME)
            index_map[handle]["last_verified_at"] = now_iso

            if is_new:
                stats["new_products"] += 1
            elif evt is not None:
                append_delta_event(evt, queue_file=queue_file)
                if evt.get("single_price_changed") or evt.get("bulk_price_changed") or evt.get("changed_variant_prices"):
                    stats["price_changes"] += 1
                if evt.get("single_stock_changed") or evt.get("bulk_stock_changed") or evt.get("changed_variants"):
                    stats["stock_changes"] += 1
                changed_handles.append(handle)
            elif needs_write:
                stats["desc_updates"] += 1

        if len(batch) < 250:
            break
        page += 1

    save_index(index_map, base_dir=target_db)
    log_info(f"Tier 1 catalog sweep complete: {stats}")
    return stats, seen_handles, changed_handles


def run_fast_price_sweep(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str,
    target_db: str,
    queue_file: str,
    max_pages: Optional[int] = None,
    throttle_threshold: int = 5,
) -> Dict[str, Any]:
    """Legacy Phase A /products.json price sweep (used when --full-js is passed)."""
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


def _poll_js_targets(
    handles_to_poll: List[str],
    index_map: Dict[str, Any],
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str,
    target_db: str,
    queue_file: str,
    delist_threshold: int,
    throttle_threshold: int,
    checkpoint_every: int,
    stats: Dict[str, Any],
) -> None:
    """Poll /products/{handle}.js for a list of target handles, updating index_map incrementally."""
    for idx, handle in enumerate(handles_to_poll, start=1):
        if limiter["is_circuit_open"]():
            rem = limiter["get_cooldown_remaining"]()
            log_warning(f"Circuit breaker open ({rem:.0f}s remaining). Stopping .js verification cleanly.")
            stats["circuit_breaker_stopped"] = True
            break

        entry = index_map.get(handle) or {}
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
        updated_product = save_product(updated_product, base_dir=target_db)
        index_map[handle] = build_index_entry(updated_product, store=STORE_NAME)
        stats["products_checked"] += 1

        if delta_event:
            append_delta_event(delta_event, queue_file=queue_file)
            if delta_event.get("single_price_changed") or delta_event.get("bulk_price_changed"):
                stats["price_changes"] += 1
            if delta_event.get("single_stock_changed") or delta_event.get("bulk_stock_changed") or delta_event.get("changed_variants"):
                stats["stock_changes"] += 1

        if idx % checkpoint_every == 0:
            save_index(index_map, base_dir=target_db)
            log_info(
                f"Checkpoint {idx}/{len(handles_to_poll)}: checked={stats['products_checked']}, "
                f"price_changes={stats['price_changes']}, stock_changes={stats['stock_changes']}"
            )


def select_vanished_handles(
    index_map: Dict[str, Any],
    seen_handles: Set[str],
    stopped_early: bool,
    max_vanished: int = 250,
) -> List[str]:
    """
    Safety guard: only return vanished handles when Tier 1 finished without stopping early
    and covered >= 80% of currently active (non-delisted) indexed products.
    """
    if stopped_early:
        return []
    active_indexed = [h for h, e in index_map.items() if not e.get("delisted")]
    if not active_indexed:
        return []
    if len(seen_handles) < int(0.8 * len(active_indexed)):
        return []
    vanished = [h for h in active_indexed if h not in seen_handles]
    return vanished[:max(0, max_vanished)]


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
    full_js: bool = False,
) -> Dict[str, Any]:
    """Execute one delta sync cycle using ADR 0014 Two-Tier Fast Sweep (default) or legacy --full-js."""
    cfg = load_delta_config(config_path)
    target_db = db_dir or cfg.get("db_dir", "storage/db")
    queue_file = cfg.get("delta_queue_file", os.path.join(target_db, "history", "delta_events.jsonl"))
    base_url = cfg.get("base_url", "https://www.justcraftit.in")
    check_interval = float(interval_override or cfg.get("check_interval_minutes", 30))
    prio_interval = float(interval_override or cfg.get("priority_interval_minutes", check_interval))
    full_interval = float(interval_override or cfg.get("full_catalog_interval_minutes", check_interval))
    delist_threshold = int(cfg.get("delist_strike_threshold", 3))
    throttle_threshold = int(cfg.get("throttle_threshold", 5))
    checkpoint_every = max(1, int(cfg.get("checkpoint_every", 250)))
    sync_mode = cfg.get("sync_mode", "two_tier_fast_sweep")
    verify_deltas_js = bool(cfg.get("verify_deltas_with_js", True))
    verify_vanished_js = bool(cfg.get("verify_vanished_with_js", True))
    max_vanished_js = int(cfg.get("max_vanished_js_per_cycle", 250))
    do_export = bool(cfg.get("auto_export_viewer", True))
    do_push = bool(cfg.get("auto_push_pages", False)) if auto_push is None else bool(auto_push)

    reset_store_throttles(STORE_NAME)
    limiter = create_store_limiter(STORE_NAME)
    start_ts = time.time()

    index_map = load_index(base_dir=target_db)
    if not index_map:
        index_map = build_and_save_index(base_dir=target_db, store=STORE_NAME)

    use_two_tier = (sync_mode == "two_tier_fast_sweep") and (not full_js) and (not handles)

    stats: Dict[str, Any] = {
        "action": "justcraftit_two_tier_sync" if use_two_tier else "justcraftit_delta_sync",
        "sync_mode": "two_tier_fast_sweep" if use_two_tier else "full_js",
        "interval_minutes": check_interval,
        "total_indexed": len(index_map),
        "due_selected": 0,
        "products_checked": 0,
        "products_skipped": 0,
        "fast_path_hits": 0,
        "tier1_scanned": 0,
        "tier1_pages": 0,
        "bulk_in_stock": 0,
        "single_in_stock": 0,
        "price_changes": 0,
        "new_products": 0,
        "desc_updates": 0,
        "stock_changes": 0,
        "not_found": 0,
        "rate_limited_or_blocked": 0,
        "errors": 0,
        "circuit_breaker_stopped": False,
        "total_time_seconds": 0.0,
    }

    with create_http_client(timeout_seconds=float(cfg.get("timeout_seconds", 15.0))) as client:
        if use_two_tier:
            tier1_stats, seen_handles, changed_handles = run_tier1_catalog_sweep(
                client=client,
                limiter=limiter,
                base_url=base_url,
                target_db=target_db,
                queue_file=queue_file,
                index_map=index_map,
                throttle_threshold=throttle_threshold,
            )
            stats["tier1_pages"] = tier1_stats["pages"]
            stats["tier1_scanned"] = tier1_stats["scanned"]
            stats["fast_path_hits"] = tier1_stats["fast_path_hits"]
            stats["price_changes"] += tier1_stats["price_changes"]
            stats["stock_changes"] += tier1_stats["stock_changes"]
            stats["new_products"] += tier1_stats["new_products"]
            stats["desc_updates"] += tier1_stats["desc_updates"]
            stats["products_skipped"] = tier1_stats["fast_path_hits"]
            stats["total_indexed"] = len(index_map)
            if tier1_stats["stopped_early"] and limiter["is_circuit_open"]():
                stats["circuit_breaker_stopped"] = True

            js_targets: List[str] = []
            seen_targets: Set[str] = set()
            if verify_deltas_js:
                for h in changed_handles:
                    if h not in seen_targets:
                        seen_targets.add(h)
                        js_targets.append(h)

            if verify_vanished_js:
                vanished = select_vanished_handles(
                    index_map=index_map,
                    seen_handles=seen_handles,
                    stopped_early=tier1_stats["stopped_early"],
                    max_vanished=max_vanished_js,
                )
                for h in vanished:
                    if h not in seen_targets:
                        seen_targets.add(h)
                        js_targets.append(h)

            if limit is not None and limit > 0:
                js_targets = js_targets[:limit]

            stats["due_selected"] = len(js_targets)
            if js_targets and not stats["circuit_breaker_stopped"]:
                log_info(f"Tier 2 targeted .js verification for {len(js_targets)} handle(s)...")
                _poll_js_targets(
                    handles_to_poll=js_targets,
                    index_map=index_map,
                    client=client,
                    limiter=limiter,
                    base_url=base_url,
                    target_db=target_db,
                    queue_file=queue_file,
                    delist_threshold=delist_threshold,
                    throttle_threshold=throttle_threshold,
                    checkpoint_every=checkpoint_every,
                    stats=stats,
                )
            # Count Tier 1 scanned items as refreshed alongside Tier 2 .js checks
            stats["products_checked"] = max(stats["products_checked"], tier1_stats["scanned"])
        else:
            do_price_sweep = bool(cfg.get("fast_price_sweep_enabled", True)) and not skip_price_sweep and not handles
            if do_price_sweep:
                ps_stats = run_fast_price_sweep(
                    client=client,
                    limiter=limiter,
                    base_url=base_url,
                    target_db=target_db,
                    queue_file=queue_file,
                    throttle_threshold=throttle_threshold,
                )
                stats["tier1_pages"] = ps_stats["pages"]
                stats["price_changes"] += ps_stats["price_updates"]
                stats["new_products"] += ps_stats["new_products"]
                if ps_stats["price_updates"] or ps_stats["new_products"]:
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
            stats["due_selected"] = len(due_entries)
            stats["products_skipped"] = max(0, len(index_map) - len(due_entries)) if not handles else 0
            if due_entries:
                _poll_js_targets(
                    handles_to_poll=[e.get("handle", "") for e in due_entries if e.get("handle")],
                    index_map=index_map,
                    client=client,
                    limiter=limiter,
                    base_url=base_url,
                    target_db=target_db,
                    queue_file=queue_file,
                    delist_threshold=delist_threshold,
                    throttle_threshold=throttle_threshold,
                    checkpoint_every=checkpoint_every,
                    stats=stats,
                )

    stats["bulk_in_stock"] = sum(1 for e in index_map.values() if e.get("bulk_in_stock") is True)
    stats["single_in_stock"] = sum(1 for e in index_map.values() if e.get("single_in_stock") is True)
    stats["total_indexed"] = len(index_map)
    stats["total_time_seconds"] = round(time.time() - start_ts, 2)

    save_index(index_map, base_dir=target_db)
    append_delta_log(stats, base_dir=target_db)

    has_meaningful_changes = (
        stats["price_changes"] > 0
        or stats["stock_changes"] > 0
        or stats["new_products"] > 0
        or stats["desc_updates"] > 0
        or stats["not_found"] > 0
        or (not use_two_tier and stats["products_checked"] > 0)
    )
    if do_export and (has_meaningful_changes or not os.path.exists("frontend/public/data/catalog.json")):
        export_catalog_for_viewer(db_dir=target_db, output_dir="frontend/public/data")
        if do_push:
            push_viewer_data_to_github()

    log_success(f"Delta sync finished: {stats}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="justcraftit ADR 0014 Two-Tier Delta Sync CLI")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--db-dir", default=None, help="Override storage db directory")
    parser.add_argument("--interval", type=float, default=None, help="Override check interval in minutes")
    parser.add_argument("--limit", type=int, default=None, help="Max Tier 2 / LRU handles to verify")
    parser.add_argument("--force", action="store_true", help="Ignore interval checks (for --full-js mode)")
    parser.add_argument("--priority-only", action="store_true", help="Only verify bulk/unhydrated priority items")
    parser.add_argument("--skip-price-sweep", action="store_true", help="Skip Phase A sweep in legacy --full-js mode")
    parser.add_argument("--full-js", action="store_true", help="Force legacy full Fair LRU /products/{handle}.js mode")
    parser.add_argument("--auto-push", action="store_true", help="Push updated viewer JSON to GitHub Pages")
    parser.add_argument("--handles", default=None, help="Comma-separated product handles to check via .js")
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
        full_js=args.full_js,
    )


if __name__ == "__main__":
    main()
