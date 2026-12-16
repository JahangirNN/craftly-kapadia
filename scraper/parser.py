"""
Dual-Tier (Single vs. Bulk) Variant Parser & Canonical Product Normalizer
Handles both Shopify /products.json (decimal string prices, no 'available' field)
and /products/{handle}.js (integer paise/cents prices, boolean 'available' field).
Pure functions only, zero classes.
"""
import html
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from storage.db import STORE_NAME, generate_product_id

_PACK_OF_RE = re.compile(
    r"\b(?:pack|set|box|combo|bundle|bag|jar|roll|sheet|pkt|packet)\s*(?:of)?\s*[:\-]?\s*(\d+)\b",
    re.IGNORECASE,
)
_COUNT_UNIT_RE = re.compile(
    r"\b(\d+)\s*(?:pcs?|pieces?|packs?|units?|nos?|pairs?|sheets?|rolls?|sets?|pk)\b",
    re.IGNORECASE,
)
_DOZEN_RE = re.compile(r"\b(?:(\d+)\s*)?dozens?\b", re.IGNORECASE)
_PURE_INT_RE = re.compile(r"^\s*(\d+)\s*$")


def extract_pack_quantity(label: str) -> int:
    """
    Extract integer pack quantity from a Shopify variant title or option label.
    Examples:
      '1 Pc' -> 1, 'Pack Of 10' -> 10, '25 Pcs' -> 25,
      'Set of 6' -> 6, 'Box of 12' -> 12, 'Dozen' -> 12, 'Default Title' -> 1.
    """
    text = (label or "").strip()
    if not text or text.lower() in ("default title", "single", "1 pc", "1pc", "1 piece"):
        return 1

    dozen_match = _DOZEN_RE.search(text)
    if dozen_match:
        mult = int(dozen_match.group(1)) if dozen_match.group(1) else 1
        return max(1, mult * 12)

    pack_match = _PACK_OF_RE.search(text)
    if pack_match:
        qty = int(pack_match.group(1))
        return max(1, qty)

    unit_match = _COUNT_UNIT_RE.search(text)
    if unit_match:
        qty = int(unit_match.group(1))
        return max(1, qty)

    int_match = _PURE_INT_RE.match(text)
    if int_match:
        return max(1, int(int_match.group(1)))

    return 1


def parse_price(raw_price: Any, is_cents: bool = False) -> Optional[float]:
    """
    Parse price from Shopify JSON (decimal string INR) or .js endpoint (integer paise/cents).
    Returns rounded float or None if absent/invalid.
    """
    if raw_price is None or raw_price == "":
        return None
    try:
        val = float(raw_price)
        if val < 0:
            return None
        if is_cents:
            val = val / 100.0
        return round(val, 2)
    except (TypeError, ValueError):
        return None


def _resolve_variant_pack_qty(raw_variant: Dict[str, Any]) -> int:
    """Inspect option1..3 and title to determine pack quantity for a variant."""
    candidates: List[str] = []
    for key in ("option1", "option2", "option3", "title"):
        val = raw_variant.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
    opts = raw_variant.get("options")
    if isinstance(opts, list):
        for item in opts:
            if isinstance(item, str) and item.strip():
                candidates.append(item.strip())

    # Prefer explicit bulk match > 1 if any option carries pack count
    for text in candidates:
        qty = extract_pack_quantity(text)
        if qty > 1:
            return qty
    return 1


def _strip_html(html_text: Optional[str]) -> str:
    if not html_text:
        return ""
    text = re.sub(r"<br\s*/?>|</p>|</li>|</div>|</h[1-6]>", "\n", html_text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.splitlines()]
    joined = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def classify_dual_tiers(
    variants: List[Dict[str, Any]],
    is_js_payload: bool = False,
) -> Dict[str, Any]:
    """
    Normalize variant list into Single Tier, Bulk Tiers, and aggregate stock flags.
    """
    normalized_variants: List[Dict[str, Any]] = []

    for raw_v in variants or []:
        pack_qty = _resolve_variant_pack_qty(raw_v)
        price = parse_price(raw_v.get("price"), is_cents=is_js_payload)
        compare_at = parse_price(raw_v.get("compare_at_price"), is_cents=is_js_payload)
        unit_price = round(price / pack_qty, 2) if (price is not None and pack_qty > 0) else None

        raw_avail = raw_v.get("available")
        in_stock: Optional[bool] = bool(raw_avail) if isinstance(raw_avail, bool) else None

        normalized_variants.append({
            "variant_id": raw_v.get("id"),
            "title": raw_v.get("title") or "Default Title",
            "sku": (raw_v.get("sku") or "").strip(),
            "barcode": (raw_v.get("barcode") or "").strip() if raw_v.get("barcode") else "",
            "price": price,
            "compare_at_price": compare_at,
            "pack_qty": pack_qty,
            "unit_price": unit_price,
            "in_stock": in_stock,
            "option1": raw_v.get("option1"),
            "option2": raw_v.get("option2"),
            "option3": raw_v.get("option3"),
        })

    single_candidates = [v for v in normalized_variants if v["pack_qty"] == 1]
    bulk_candidates = sorted(
        [v for v in normalized_variants if v["pack_qty"] > 1],
        key=lambda v: (v["pack_qty"], v["price"] or 0.0),
    )

    single_tier: Optional[Dict[str, Any]] = None
    if single_candidates:
        in_stock_singles = [v for v in single_candidates if v["in_stock"] is True]
        single_tier = in_stock_singles[0] if in_stock_singles else single_candidates[0]

    bulk_tier: Optional[Dict[str, Any]] = None
    if bulk_candidates:
        in_stock_bulks = [v for v in bulk_candidates if v["in_stock"] is True]
        bulk_tier = in_stock_bulks[0] if in_stock_bulks else bulk_candidates[0]

    single_in_stock: Optional[bool] = None
    if single_candidates:
        avail_vals = [v["in_stock"] for v in single_candidates if v["in_stock"] is not None]
        if avail_vals:
            single_in_stock = any(avail_vals)

    bulk_in_stock: Optional[bool] = None
    if bulk_candidates:
        avail_vals = [v["in_stock"] for v in bulk_candidates if v["in_stock"] is not None]
        if avail_vals:
            bulk_in_stock = any(avail_vals)

    known_flags = [f for f in (single_in_stock, bulk_in_stock) if f is not None]
    if any(known_flags):
        availability = "in_stock"
    elif known_flags and not any(known_flags):
        availability = "out_of_stock"
    else:
        availability = "unknown"

    return {
        "variants": normalized_variants,
        "single_tier": single_tier,
        "bulk_tier": bulk_tier,
        "bulk_tiers": bulk_candidates,
        "single_in_stock": single_in_stock,
        "bulk_in_stock": bulk_in_stock,
        "availability": availability,
    }


def normalize_product_from_json(
    raw: Dict[str, Any],
    collections: Optional[List[str]] = None,
    base_url: str = "https://www.justcraftit.in",
) -> Dict[str, Any]:
    """
    Normalize a raw Shopify /products.json product object into canonical dual-tier schema.
    """
    handle = (raw.get("handle") or "").strip()
    tiers = classify_dual_tiers(raw.get("variants") or [], is_js_payload=False)

    images = [
        img.get("src")
        for img in (raw.get("images") or [])
        if isinstance(img, dict) and img.get("src")
    ]
    primary_image = images[0] if images else ""

    tags_raw = raw.get("tags") or []
    if isinstance(tags_raw, str):
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
    else:
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]

    first_sku = ""
    if tiers["single_tier"] and tiers["single_tier"].get("sku"):
        first_sku = tiers["single_tier"]["sku"]
    elif tiers["bulk_tier"] and tiers["bulk_tier"].get("sku"):
        first_sku = tiers["bulk_tier"]["sku"]
    elif tiers["variants"]:
        first_sku = tiers["variants"][0].get("sku", "")

    return {
        "id": generate_product_id(STORE_NAME, handle),
        "shopify_id": raw.get("id"),
        "source_store": STORE_NAME,
        "handle": handle,
        "title": (raw.get("title") or "").strip(),
        "vendor": (raw.get("vendor") or "justcraftit").strip(),
        "product_type": (raw.get("product_type") or "").strip(),
        "source_sku": first_sku,
        "url": f"{base_url.rstrip('/')}/products/{handle}",
        "image": primary_image,
        "images": images,
        "tags": tags,
        "collections": sorted(set(collections or [])),
        "options": raw.get("options") or [],
        "variants": tiers["variants"],
        "single_tier": tiers["single_tier"],
        "bulk_tier": tiers["bulk_tier"],
        "bulk_tiers": tiers["bulk_tiers"],
        "single_in_stock": tiers["single_in_stock"],
        "bulk_in_stock": tiers["bulk_in_stock"],
        "availability": tiers["availability"],
        "body_html": (raw.get("body_html") or "").strip(),
        "description_text": _strip_html(raw.get("body_html")),
        "published_at": raw.get("published_at"),
        "source_updated_at": raw.get("updated_at"),
        "delist_strikes": 0,
        "delisted": False,
        "last_verified_at": None,
    }


def merge_js_stock_payload(
    product: Dict[str, Any],
    js_payload: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Merge live /products/{handle}.js payload (paise prices + variant availability booleans)
    into an existing canonical product dict. Returns (updated_product, diff_summary).
    """
    old_single = product.get("single_tier") or {}
    old_bulk = product.get("bulk_tier") or {}
    old_single_price = old_single.get("price")
    old_bulk_price = old_bulk.get("price")
    old_single_stock = product.get("single_in_stock")
    old_bulk_stock = product.get("bulk_in_stock")

    # Preserve existing SKU/barcode by variant_id because .js occasionally omits barcode
    existing_by_id = {
        v.get("variant_id"): v for v in (product.get("variants") or []) if v.get("variant_id") is not None
    }

    tiers = classify_dual_tiers(js_payload.get("variants") or [], is_js_payload=True)
    for v in tiers["variants"]:
        prev = existing_by_id.get(v.get("variant_id"))
        if prev:
            if not v.get("sku") and prev.get("sku"):
                v["sku"] = prev["sku"]
            if not v.get("barcode") and prev.get("barcode"):
                v["barcode"] = prev["barcode"]

    # Re-run tier pointers so enriched sku/barcode carry through
    if tiers["single_tier"] and tiers["single_tier"].get("variant_id") in existing_by_id:
        prev = existing_by_id[tiers["single_tier"]["variant_id"]]
        if not tiers["single_tier"].get("sku") and prev.get("sku"):
            tiers["single_tier"]["sku"] = prev["sku"]
    if tiers["bulk_tier"] and tiers["bulk_tier"].get("variant_id") in existing_by_id:
        prev = existing_by_id[tiers["bulk_tier"]["variant_id"]]
        if not tiers["bulk_tier"].get("sku") and prev.get("sku"):
            tiers["bulk_tier"]["sku"] = prev["sku"]

    updated = dict(product)
    updated["variants"] = tiers["variants"]
    updated["single_tier"] = tiers["single_tier"]
    updated["bulk_tier"] = tiers["bulk_tier"]
    updated["bulk_tiers"] = tiers["bulk_tiers"]
    updated["single_in_stock"] = tiers["single_in_stock"]
    updated["bulk_in_stock"] = tiers["bulk_in_stock"]
    updated["availability"] = tiers["availability"]
    updated["delist_strikes"] = 0
    updated["delisted"] = False
    updated["last_verified_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if js_payload.get("title"):
        updated["title"] = str(js_payload["title"]).strip()

    js_desc = js_payload.get("description")
    if isinstance(js_desc, str) and js_desc.strip():
        updated["body_html"] = js_desc.strip()
        updated["description_text"] = _strip_html(js_desc)

    new_single_price = (tiers["single_tier"] or {}).get("price")
    new_bulk_price = (tiers["bulk_tier"] or {}).get("price")
    new_single_stock = tiers["single_in_stock"]
    new_bulk_stock = tiers["bulk_in_stock"]

    single_price_changed = (
        old_single_price is not None
        and new_single_price is not None
        and round(old_single_price, 2) != round(new_single_price, 2)
    )
    bulk_price_changed = (
        old_bulk_price is not None
        and new_bulk_price is not None
        and round(old_bulk_price, 2) != round(new_bulk_price, 2)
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

    changed_variants: List[Dict[str, Any]] = []
    changed_variant_prices: List[Dict[str, Any]] = []
    for v in tiers["variants"]:
        prev = existing_by_id.get(v.get("variant_id"))
        if not prev:
            continue
        old_in_stock = prev.get("in_stock")
        new_in_stock = v.get("in_stock")
        if old_in_stock is not None and new_in_stock is not None and old_in_stock != new_in_stock:
            changed_variants.append({
                "variant_id": v.get("variant_id"),
                "sku": v.get("sku", ""),
                "title": v.get("title", ""),
                "old_in_stock": old_in_stock,
                "new_in_stock": new_in_stock,
            })
        old_v_price = prev.get("price")
        new_v_price = v.get("price")
        if (
            old_v_price is not None
            and new_v_price is not None
            and round(float(old_v_price), 2) != round(float(new_v_price), 2)
        ):
            changed_variant_prices.append({
                "variant_id": v.get("variant_id"),
                "sku": v.get("sku", ""),
                "title": v.get("title", ""),
                "old_price": old_v_price,
                "new_price": new_v_price,
            })

    diff = {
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
        "has_any_change": any([
            single_price_changed,
            bulk_price_changed,
            single_stock_changed,
            bulk_stock_changed,
            bool(changed_variants),
            bool(changed_variant_prices),
        ]),
    }
    return updated, diff
