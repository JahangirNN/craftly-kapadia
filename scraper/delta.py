"""
Tier 2 Stock Hydration & Delta Mutation Engine
Polls /products/{handle}.js (without cache-busting query params per ADR 0027)
to hydrate Single & Bulk boolean availability, per-variant changes, and prices.
Detects redirect-to-homepage and empty-payload delists, enforces selective timestamp stamping,
and enforces 3-strike 404 delist protection with price preservation.
Pure functions only, zero classes.
"""
import time
from typing import Any, Dict, Optional, Tuple
import httpx

from scraper.parser import merge_js_stock_payload
from storage.db import STORE_NAME
from storage.logger import log_delta, log_warning
from storage.network import fetch_json

DEFAULT_BASE_URL: str = "https://www.justcraftit.in"


def fetch_product_js(
    handle: str,
    client: httpx.Client,
    limiter: Optional[Dict[str, Any]] = None,
    base_url: str = DEFAULT_BASE_URL,
    throttle_threshold: int = 5,
    max_429_retries: int = 2,
) -> Dict[str, Any]:
    """
    Poll clean /products/{handle}.js URL (no ?_cb= cache busters, ADR 0027).
    Detects homepage redirects and empty product payloads as delisted ('not_found').
    """
    clean_handle = (handle or "").strip()
    if not clean_handle:
        return {"status": "error", "error": "Empty product handle"}

    url = f"{base_url.rstrip('/')}/products/{clean_handle}.js"
    res = fetch_json(
        url,
        client=client,
        limiter=limiter,
        store_name=STORE_NAME,
        throttle_threshold=throttle_threshold,
        max_429_retries=max_429_retries,
    )
    if res.get("status") != "success":
        return res

    final_url = str(res.get("final_url") or "").lower().rstrip("/")
    if final_url and ("/products/" not in final_url and not final_url.endswith(".js")):
        return {"status": "not_found", "http_status": res.get("http_status", 200), "reason": "redirect_to_homepage"}

    data = res.get("data")
    if not isinstance(data, dict) or (not data.get("variants") and (not data.get("title") or not data.get("id"))):
        return {"status": "not_found", "http_status": res.get("http_status", 200), "reason": "empty_payload"}

    return res


def _build_delta_event(
    product: Dict[str, Any],
    diff: Dict[str, Any],
    reason: str = "delta",
) -> Dict[str, Any]:
    handle = product.get("handle", "")
    product_id = product.get("id", "")
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {
        "event_id": f"evt_{int(time.time())}_{product_id[:8]}",
        "timestamp": now_iso,
        "store": STORE_NAME,
        "product_id": product_id,
        "handle": handle,
        "title": product.get("title", ""),
        "reason": reason,
        "single_price_changed": diff.get("single_price_changed", False),
        "old_single_price": diff.get("old_single_price"),
        "new_single_price": diff.get("new_single_price"),
        "bulk_price_changed": diff.get("bulk_price_changed", False),
        "old_bulk_price": diff.get("old_bulk_price"),
        "new_bulk_price": diff.get("new_bulk_price"),
        "single_stock_changed": diff.get("single_stock_changed", False),
        "old_single_stock": diff.get("old_single_stock"),
        "new_single_stock": diff.get("new_single_stock"),
        "bulk_stock_changed": diff.get("bulk_stock_changed", False),
        "old_bulk_stock": diff.get("old_bulk_stock"),
        "new_bulk_stock": diff.get("new_bulk_stock"),
        "changed_variants": diff.get("changed_variants", []),
        "changed_variant_prices": diff.get("changed_variant_prices", []),
    }


def apply_delta_result(
    product: Dict[str, Any],
    fetch_result: Dict[str, Any],
    delist_strike_threshold: int = 3,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    Apply a fetch_product_js result to a canonical product dict.
    Invariants:
      - Only 'success' and 'not_found' stamp last_verified_at.
      - 'rate_limited', 'blocked', and 'error' leave product & last_verified_at untouched.
      - 404/redirect preserves old single_tier/bulk_tier prices and marks delisted after N strikes.
    """
    status = fetch_result.get("status")
    handle = product.get("handle", "")

    if status == "success":
        was_delisted = bool(product.get("delisted", False))
        updated, diff = merge_js_stock_payload(product, fetch_result.get("data") or {})

        event: Optional[Dict[str, Any]] = None
        if diff["has_any_change"] or was_delisted:
            reason = "restored" if was_delisted else "delta"
            event = _build_delta_event(updated, diff, reason=reason)
            details_parts = []
            if diff["single_price_changed"]:
                details_parts.append(
                    f"Single Rs.{diff['old_single_price']} -> Rs.{diff['new_single_price']}"
                )
            if diff["bulk_price_changed"]:
                details_parts.append(
                    f"Bulk Rs.{diff['old_bulk_price']} -> Rs.{diff['new_bulk_price']}"
                )
            if diff["single_stock_changed"]:
                details_parts.append(
                    f"SingleStock {diff['old_single_stock']} -> {diff['new_single_stock']}"
                )
            if diff["bulk_stock_changed"]:
                details_parts.append(
                    f"BulkStock {diff['old_bulk_stock']} -> {diff['new_bulk_stock']}"
                )
            if diff.get("changed_variants") and not (diff["single_stock_changed"] or diff["bulk_stock_changed"]):
                details_parts.append(f"VariantsStockChanged={len(diff['changed_variants'])}")
            if diff.get("changed_variant_prices") and not (diff["single_price_changed"] or diff["bulk_price_changed"]):
                details_parts.append(f"VariantsPriceChanged={len(diff['changed_variant_prices'])}")
            if was_delisted and not details_parts:
                details_parts.append("Restored from delisted")
            log_delta("UPDATE", handle, " | ".join(details_parts))

        return updated, event

    if status == "not_found":
        updated = dict(product)
        strikes = int(updated.get("delist_strikes", 0)) + 1
        updated["delist_strikes"] = strikes
        updated["last_verified_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        old_single_stock = updated.get("single_in_stock")
        old_bulk_stock = updated.get("bulk_in_stock")
        was_delisted = bool(updated.get("delisted", False))

        if strikes >= max(1, delist_strike_threshold):
            updated["delisted"] = True
            updated["single_in_stock"] = False if updated.get("single_tier") else None
            updated["bulk_in_stock"] = False if updated.get("bulk_tier") else None
            updated["availability"] = "out_of_stock"

            changed_variants = []
            new_variants = []
            for v in updated.get("variants") or []:
                nv = dict(v)
                if nv.get("in_stock") is True:
                    changed_variants.append({
                        "variant_id": nv.get("variant_id"),
                        "sku": nv.get("sku", ""),
                        "title": nv.get("title", ""),
                        "old_in_stock": True,
                        "new_in_stock": False,
                    })
                nv["in_stock"] = False
                new_variants.append(nv)
            updated["variants"] = new_variants
            if isinstance(updated.get("single_tier"), dict):
                updated["single_tier"] = {**updated["single_tier"], "in_stock": False}
            if isinstance(updated.get("bulk_tier"), dict):
                updated["bulk_tier"] = {**updated["bulk_tier"], "in_stock": False}

            if not was_delisted:
                diff = {
                    "single_price_changed": False,
                    "old_single_price": (updated.get("single_tier") or {}).get("price"),
                    "new_single_price": (updated.get("single_tier") or {}).get("price"),
                    "bulk_price_changed": False,
                    "old_bulk_price": (updated.get("bulk_tier") or {}).get("price"),
                    "new_bulk_price": (updated.get("bulk_tier") or {}).get("price"),
                    "single_stock_changed": old_single_stock is True,
                    "old_single_stock": old_single_stock,
                    "new_single_stock": updated["single_in_stock"],
                    "bulk_stock_changed": old_bulk_stock is True,
                    "old_bulk_stock": old_bulk_stock,
                    "new_bulk_stock": updated["bulk_in_stock"],
                    "changed_variants": changed_variants,
                    "changed_variant_prices": [],
                }
                log_warning(f"Product '{handle}' reached {strikes} 404/redirect strikes -> marked delisted.")
                return updated, _build_delta_event(updated, diff, reason="delisted_404")

        return updated, None

    # rate_limited, blocked, or error: NEVER stamp last_verified_at
    return product, None
