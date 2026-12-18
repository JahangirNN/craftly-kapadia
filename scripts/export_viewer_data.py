"""
Catalog Viewer Data Exporter
Compiles storage/db/justcraftit/products/*.json into lean static JSON bundles
for the React + Vite GitHub Pages viewer (frontend/public/data/catalog.json & meta.json).
Strips body_html and raw bloat so all ~8,827 products stay compact and fast to filter.
Pure functions only, zero classes.
"""
import argparse
import html
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from storage.db import STORE_NAME, list_all_products, load_collections, load_index
from storage.logger import init_logger, log_success


def _lean_tier(tier: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(tier, dict):
        return None
    return {
        "variant_id": tier.get("variant_id"),
        "title": tier.get("title"),
        "sku": tier.get("sku", ""),
        "price": tier.get("price"),
        "compare_at_price": tier.get("compare_at_price"),
        "pack_qty": tier.get("pack_qty", 1),
        "unit_price": tier.get("unit_price"),
        "in_stock": tier.get("in_stock"),
    }


def build_lean_viewer_product(product: Dict[str, Any]) -> Dict[str, Any]:
    """Strip body_html and verbose fields, preserving dual-tier pricing & stock flags."""
    single_tier = _lean_tier(product.get("single_tier"))
    bulk_tier = _lean_tier(product.get("bulk_tier"))
    bulk_tiers = [
        t for t in (_lean_tier(bt) for bt in (product.get("bulk_tiers") or [])) if t is not None
    ]

    return {
        "id": product.get("id", ""),
        "handle": product.get("handle", ""),
        "title": product.get("title", ""),
        "vendor": product.get("vendor", "justcraftit"),
        "product_type": product.get("product_type", ""),
        "source_sku": product.get("source_sku", ""),
        "tags": product.get("tags", []),
        "collections": product.get("collections", []),
        "image": product.get("image", ""),
        "url": product.get("url", ""),
        "description": html.unescape(product.get("description_text") or "").strip(),
        "single_tier": single_tier,
        "bulk_tier": bulk_tier,
        "bulk_tiers": bulk_tiers,
        "single_in_stock": product.get("single_in_stock"),
        "bulk_in_stock": product.get("bulk_in_stock"),
        "availability": product.get("availability", "unknown"),
        "delisted": bool(product.get("delisted", False)),
        "last_verified_at": product.get("last_verified_at"),
        "updated_at": product.get("updated_at"),
    }


def export_catalog_for_viewer(
    db_dir: str = "storage/db",
    output_dir: str = "frontend/public/data",
) -> Dict[str, Any]:
    """Export lean catalog.json and meta.json into frontend/public/data/."""
    init_logger()
    os.makedirs(output_dir, exist_ok=True)

    products = list_all_products(base_dir=db_dir, store=STORE_NAME)
    index_map = load_index(base_dir=db_dir)
    stored_collections = load_collections(base_dir=db_dir)
    col_title_map = {
        c.get("handle"): c.get("title") or c.get("handle")
        for c in stored_collections
        if c.get("handle")
    }

    lean_catalog: List[Dict[str, Any]] = []
    collection_counts: Dict[str, int] = {}
    bulk_in_stock_count = 0
    single_in_stock_count = 0
    verified_count = 0
    with_description_count = 0

    for p in products:
        lean = build_lean_viewer_product(p)
        idx_entry = index_map.get(lean["handle"])
        if idx_entry and idx_entry.get("last_verified_at"):
            idx_ts = idx_entry["last_verified_at"]
            if not lean.get("last_verified_at") or idx_ts > lean["last_verified_at"]:
                lean["last_verified_at"] = idx_ts
        lean_catalog.append(lean)

        if lean["bulk_in_stock"] is True:
            bulk_in_stock_count += 1
        if lean["single_in_stock"] is True:
            single_in_stock_count += 1
        if lean["last_verified_at"]:
            verified_count += 1
        if lean["description"]:
            with_description_count += 1

        for col in lean["collections"]:
            collection_counts[col] = collection_counts.get(col, 0) + 1

    # Include known collections even if 0 mapped locally yet, sorted by count desc then title
    all_col_keys = set(collection_counts.keys()) | set(col_title_map.keys())
    collections_summary = sorted(
        [
            {
                "handle": key,
                "title": col_title_map.get(key, key),
                "count": collection_counts.get(key, 0),
            }
            for key in all_col_keys
        ],
        key=lambda c: (-c["count"], str(c["title"]).lower()),
    )

    meta = {
        "store": STORE_NAME,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_products": len(lean_catalog),
        "bulk_in_stock_count": bulk_in_stock_count,
        "single_in_stock_count": single_in_stock_count,
        "verified_count": verified_count,
        "with_description_count": with_description_count,
        "total_collections": len(collections_summary),
        "collections": collections_summary,
    }

    catalog_path = os.path.join(output_dir, "catalog.json")
    meta_path = os.path.join(output_dir, "meta.json")

    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(lean_catalog, f, separators=(",", ":"), ensure_ascii=False)

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    log_success(
        f"Exported {len(lean_catalog)} products and {len(collections_summary)} collections to {output_dir}"
    )
    return {
        "catalog_path": catalog_path,
        "meta_path": meta_path,
        "total_products": len(lean_catalog),
        "bulk_in_stock_count": bulk_in_stock_count,
        "single_in_stock_count": single_in_stock_count,
        "with_description_count": with_description_count,
        "total_collections": len(collections_summary),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export justcraftit catalog JSON for Vite viewer")
    parser.add_argument("--db-dir", default="storage/db", help="Source JSON DB directory")
    parser.add_argument("--output-dir", default="frontend/public/data", help="Output static data directory")
    args = parser.parse_args()
    export_catalog_for_viewer(db_dir=args.db_dir, output_dir=args.output_dir)


if __name__ == "__main__":
    main()
