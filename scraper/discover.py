"""
Tier 1 Catalog Discovery Pipeline for justcraftit.in
Fetches collections (/collections.json), products & hidden prices (/products.json),
optional sitemap reconciliation (sitemap_products_1..N.xml), and collection mapping.
Normalizes into Dual-Tier JSON documents and updates storage/db/index.json.
Pure functions only, zero classes.
"""
import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Set, Tuple
import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scraper.parser import normalize_product_from_json
from storage.db import (
    STORE_NAME,
    build_and_save_index,
    save_collections,
    save_product,
)
from storage.logger import init_logger, log_info, log_success, log_warning
from storage.network import create_http_client, fetch_json, fetch_text
from storage.rate_limiter import configure_store_rate_limits, create_store_limiter

DEFAULT_BASE_URL: str = "https://www.justcraftit.in"
DEFAULT_CONFIG_PATH: str = "config/delta_config.json"


def _load_config(config_path: str = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        "store": STORE_NAME,
        "base_url": DEFAULT_BASE_URL,
        "requests_per_second": 0.4,
        "delay_seconds": 2.0,
        "jitter_min_seconds": 0.5,
        "jitter_max_seconds": 1.5,
        "timeout_seconds": 15.0,
        "cooldown_schedule_seconds": [60, 120, 300, 900, 1800],
        "db_dir": "storage/db",
    }
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception as err:
            log_warning(f"Failed to load {config_path}: {err}. Using defaults.")
    return cfg


def fetch_collections(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str = DEFAULT_BASE_URL,
    max_pages: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Paginate /collections.json?limit=250 to harvest all store collections."""
    collections: List[Dict[str, Any]] = []
    page = 1
    while True:
        if max_pages is not None and page > max_pages:
            break
        url = f"{base_url.rstrip('/')}/collections.json?limit=250&page={page}"
        res = fetch_json(url, client=client, limiter=limiter, store_name=STORE_NAME)
        if res["status"] != "success":
            log_warning(f"Collections page {page} stopped with status={res['status']}: {res.get('error')}")
            break
        batch = res["data"].get("collections") or []
        if not batch:
            break
        for c in batch:
            collections.append({
                "id": c.get("id"),
                "handle": c.get("handle"),
                "title": c.get("title"),
                "products_count": c.get("products_count"),
                "updated_at": c.get("updated_at"),
            })
        log_info(f"Fetched collections page {page}: {len(batch)} collections (total={len(collections)})")
        if len(batch) < 250:
            break
        page += 1
    return collections


def fetch_products_catalog(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str = DEFAULT_BASE_URL,
    max_pages: Optional[int] = None,
    limit_products: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Paginate /products.json?limit=250 to harvest raw product records and hidden prices."""
    raw_products: List[Dict[str, Any]] = []
    page = 1
    while True:
        if max_pages is not None and page > max_pages:
            break
        per_page = 250
        if limit_products is not None:
            remaining = limit_products - len(raw_products)
            if remaining <= 0:
                break
            per_page = min(250, remaining)

        url = f"{base_url.rstrip('/')}/products.json?limit={per_page}&page={page}"
        res = fetch_json(url, client=client, limiter=limiter, store_name=STORE_NAME)
        if res["status"] != "success":
            log_warning(f"Products page {page} stopped with status={res['status']}: {res.get('error')}")
            break
        batch = res["data"].get("products") or []
        if not batch:
            break
        raw_products.extend(batch)
        log_info(f"Fetched products page {page}: {len(batch)} items (total={len(raw_products)})")
        if limit_products is not None and len(raw_products) >= limit_products:
            raw_products = raw_products[:limit_products]
            break
        if len(batch) < per_page:
            break
        page += 1
    return raw_products


def fetch_sitemap_handles(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str = DEFAULT_BASE_URL,
) -> Set[str]:
    """Fetch sitemap.xml and child product sitemaps to reconcile product handles."""
    handles: Set[str] = set()
    root_url = f"{base_url.rstrip('/')}/sitemap.xml"
    res = fetch_text(root_url, client=client, limiter=limiter, store_name=STORE_NAME)
    if res["status"] != "success":
        log_warning(f"Sitemap index fetch stopped: {res.get('error')}")
        return handles

    try:
        root = ET.fromstring(res["text"])
    except ET.ParseError as err:
        log_warning(f"Failed parsing sitemap.xml: {err}")
        return handles

    child_urls: List[str] = []
    for elem in root.iter():
        if elem.tag.endswith("loc") and elem.text and "sitemap_products" in elem.text:
            child_urls.append(elem.text.strip())

    for sm_url in child_urls:
        sm_res = fetch_text(sm_url, client=client, limiter=limiter, store_name=STORE_NAME)
        if sm_res["status"] != "success":
            log_warning(f"Product sitemap {sm_url} stopped: {sm_res.get('error')}")
            break
        try:
            sm_root = ET.fromstring(sm_res["text"])
            for elem in sm_root.iter():
                if elem.tag.endswith("loc") and elem.text and "/products/" in elem.text:
                    handle = elem.text.strip().rstrip("/").split("/products/")[-1].split("?")[0]
                    if handle:
                        handles.add(handle)
        except ET.ParseError:
            continue

    log_info(f"Reconciled {len(handles)} product handles across {len(child_urls)} product sitemaps.")
    return handles


_SKIP_COLLECTION_PREFIXES = ("under-", "tax-", "invontery-")


def _should_skip_collection(col: Dict[str, Any]) -> bool:
    handle = (col.get("handle") or "").strip().lower()
    count = col.get("products_count") or 0
    if handle == "all-products" or any(handle.startswith(p) for p in _SKIP_COLLECTION_PREFIXES):
        return True
    return count > 5000


def map_collection_memberships(
    client: httpx.Client,
    limiter: Dict[str, Any],
    base_url: str,
    collections: List[Dict[str, Any]],
    max_collections: Optional[int] = None,
) -> Dict[str, List[str]]:
    """Map product handle -> list of collection handles via /collections/{handle}/products.json."""
    handle_to_cols: Dict[str, List[str]] = {}
    filtered = [c for c in collections if not _should_skip_collection(c)]
    targets = filtered[:max_collections] if max_collections else filtered
    log_info(f"Mapping memberships for {len(targets)} curated collections (skipped {len(collections) - len(filtered)} mega/internal).")

    for idx, col in enumerate(targets, start=1):
        col_handle = col.get("handle")
        if not col_handle:
            continue
        if idx % 10 == 0 or idx == len(targets):
            log_info(f"Collection mapping progress: {idx}/{len(targets)} ({col_handle})")
        page = 1
        while True:
            url = f"{base_url.rstrip('/')}/collections/{col_handle}/products.json?limit=250&page={page}"
            res = fetch_json(url, client=client, limiter=limiter, store_name=STORE_NAME)
            if res["status"] != "success":
                if res["status"] in ("rate_limited", "blocked"):
                    log_warning(f"Stopping collection mapping at #{idx} ({col_handle}) due to {res['status']}")
                    return handle_to_cols
                break
            batch = res["data"].get("products") or []
            if not batch:
                break
            for p in batch:
                p_handle = p.get("handle")
                if p_handle:
                    handle_to_cols.setdefault(p_handle, [])
                    if col_handle not in handle_to_cols[p_handle]:
                        handle_to_cols[p_handle].append(col_handle)
            if len(batch) < 250:
                break
            page += 1

    return handle_to_cols


def _save_raw_products(
    raw_products: List[Dict[str, Any]],
    target_db: str,
    base_url: str,
    handle_to_cols: Optional[Dict[str, List[str]]] = None,
) -> Tuple[int, Set[str]]:
    saved_count = 0
    seen_handles: Set[str] = set()
    col_map = handle_to_cols or {}
    for raw in raw_products:
        handle = (raw.get("handle") or "").strip()
        if not handle:
            continue
        seen_handles.add(handle)
        cols = list(col_map.get(handle, []))
        if not cols and raw.get("product_type"):
            cols = [raw["product_type"].strip()]
        canonical = normalize_product_from_json(raw, collections=cols, base_url=base_url)
        save_product(canonical, base_dir=target_db)
        saved_count += 1
    return saved_count, seen_handles


def run_discovery(
    config_path: str = DEFAULT_CONFIG_PATH,
    db_dir: Optional[str] = None,
    smoke: Optional[int] = None,
    max_pages: Optional[int] = None,
    skip_sitemaps: bool = True,
    map_collections: bool = False,
    max_collections_to_map: Optional[int] = None,
) -> Dict[str, Any]:
    """Run Tier 1 catalog discovery and persist normalized dual-tier product records."""
    init_logger()
    cfg = _load_config(config_path)
    target_db = db_dir or cfg.get("db_dir", "storage/db")
    base_url = cfg.get("base_url", DEFAULT_BASE_URL)

    configure_store_rate_limits(
        STORE_NAME,
        requests_per_second=float(cfg.get("requests_per_second", 0.4)),
        delay_seconds=float(cfg.get("delay_seconds", 2.0)),
        jitter_min_seconds=float(cfg.get("jitter_min_seconds", 0.5)),
        jitter_max_seconds=float(cfg.get("jitter_max_seconds", 1.5)),
        cooldown_schedule_seconds=cfg.get("cooldown_schedule_seconds"),
    )
    limiter = create_store_limiter(STORE_NAME)

    col_max_pages = 1 if smoke is not None else None
    prod_max_pages = 1 if smoke is not None else max_pages

    with create_http_client(timeout_seconds=float(cfg.get("timeout_seconds", 15.0))) as client:
        collections = fetch_collections(client, limiter, base_url=base_url, max_pages=col_max_pages)
        if collections:
            save_collections(collections, base_dir=target_db)

        raw_products = fetch_products_catalog(
            client,
            limiter,
            base_url=base_url,
            max_pages=prod_max_pages,
            limit_products=smoke,
        )

        # Persist fetched products immediately before slower sitemap/collection phases
        saved_count, seen_handles = _save_raw_products(raw_products, target_db=target_db, base_url=base_url)
        index_map = build_and_save_index(base_dir=target_db, store=STORE_NAME)
        log_info(f"Persisted {saved_count} products to {target_db} before optional mapping/sitemaps.")

        handle_to_cols: Dict[str, List[str]] = {}
        if map_collections and collections:
            handle_to_cols = map_collection_memberships(
                client,
                limiter,
                base_url=base_url,
                collections=collections,
                max_collections=max_collections_to_map,
            )
            if handle_to_cols:
                _save_raw_products(
                    raw_products,
                    target_db=target_db,
                    base_url=base_url,
                    handle_to_cols=handle_to_cols,
                )
                index_map = build_and_save_index(base_dir=target_db, store=STORE_NAME)

        sitemap_handles: Set[str] = set()
        if not skip_sitemaps and smoke is None:
            sitemap_handles = fetch_sitemap_handles(client, limiter, base_url=base_url)

    missing_from_products_json = len(sitemap_handles - seen_handles) if sitemap_handles else 0

    summary = {
        "collections_discovered": len(collections),
        "products_saved": saved_count,
        "total_indexed": len(index_map),
        "sitemap_handles": len(sitemap_handles),
        "missing_from_products_json": missing_from_products_json,
    }
    log_success(f"Discovery complete: {summary}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Tier 1 Catalog Discovery for justcraftit.in")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to delta_config.json")
    parser.add_argument("--db-dir", default=None, help="Override storage db directory")
    parser.add_argument("--smoke", type=int, default=None, help="Smoke test: ingest first N products only")
    parser.add_argument("--max-pages", type=int, default=None, help="Max /products.json pages to fetch")
    parser.add_argument("--with-sitemaps", action="store_true", help="Reconcile handles against product sitemaps")
    parser.add_argument("--map-collections", action="store_true", help="Map collection memberships via collection JSON")
    parser.add_argument("--max-collections", type=int, default=None, help="Max collections to map when --map-collections is set")
    args = parser.parse_args()

    run_discovery(
        config_path=args.config,
        db_dir=args.db_dir,
        smoke=args.smoke,
        max_pages=args.max_pages,
        skip_sitemaps=not args.with_sitemaps,
        map_collections=args.map_collections,
        max_collections_to_map=args.max_collections,
    )


if __name__ == "__main__":
    main()
