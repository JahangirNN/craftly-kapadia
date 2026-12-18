"""
Catalog Viewer Data Exporter
Compiles storage/db/justcraftit/products/*.json into lean static JSON bundles
for the React + Vite GitHub Pages viewer (frontend/public/data/catalog.json & meta.json).
Classifies every product into a clean primary Craft Collection and subcollection,
and omits empty 0-count collections so mobile/desktop navigation is crisp and complete.
Pure functions only, zero classes.
"""
import argparse
import html
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from storage.db import STORE_NAME, list_all_products, load_index
from storage.logger import init_logger, log_success

_COLLECTION_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("Silicone & Handmade Moulds", ("mould", "mold", "silicon mould", "handmade mould", "cavity")),
    ("Dry Flowers & Fillers", ("dry flower", "pressed flower", "dried flower", "grass", "moss", "leaf", "petal", "gypsophila")),
    ("Wax Seals & Stamps", ("wax seal", "sealing wax", "wax stamp", "melting spoon", "wax furnace", "envelope")),
    ("Candle & Soap Making", ("candle", "wick", "fragrance", "essential oil", "soap", "soy wax", "beeswax", "paraffin", "tealight", "jar")),
    ("Resin, Pigments & Glitters", ("resin", "epoxy", "pigment", "glitter", "mica", "pearl powder", "alcohol ink", "foil", "flakes", "firepit", "glass chips", "uv lamp")),
    ("Keychains, Rings & Findings", ("keychain", "key ring", "jump ring", "clasp", "lobster", "eye pin", "head pin", "chain", "bail", "stud", "stopper", "findings", "hook", "wire", "cord")),
    ("Beads, Pearls & Stones", ("bead", "pearl", "rhinestone", "kundan", "sequin", "stone", "crystal", "cabochon", "gem", "shell", "cowrie")),
    ("Jewellery, Charms & Bezels", ("bezel", "charm", "pendant", "earring", "bracelet", "necklace", "bangle", "ring base", "jewellery", "jewelry", "locket", "hair clip", "hairpin", "brooch")),
    ("Stickers & Scrapbooking", ("sticker", "washi", "tape", "scrapbook", "journal", "paper", "cardstock", "die cut", "bookmark", "planner")),
    ("Acrylic, MDF & Cutouts", ("acrylic", "mdf", "wooden", "wood", "cutout", "coaster", "tray", "plaque", "clock", "stand", "frame", "box", "key holder", "name plate")),
    ("Painting, Brushes & Art", ("paint", "brush", "canvas", "palette", "marker", "acrylic color", "gouache", "watercolor", "varnish", "gesso", "stencil", "easel", "pidilite", "fevicryl")),
    ("Floral Craft & Decor", ("stem wire", "floral", "artificial flower", "bouquet", "garland", "foam rose", "pollen", "stamen", "vase", "decor")),
    ("Ribbons, PomPoms & Fabrics", ("ribbon", "pompom", "pom pom", "tassel", "lace", "felt", "fabric", "jute", "burlap", "net", "organza", "velvet", "feather", "fur", "pipe cleaner")),
    ("Crochet, Yarn & Macrame", ("crochet", "yarn", "macrame", "knitting", "embroidery", "hoop", "needle", "thread", "wool", "cotton cord")),
    ("Miniatures & Clay", ("miniature", "clay", "polymer", "terracotta", "figurine", "dollhouse", "googly eye", "charm food")),
    ("Craft Tools & Adhesives", ("glue", "adhesive", "scissor", "cutter", "plier", "tweezer", "pakkad", "tool", "mat", "scale", "weighing", "cup", "stirrer", "pipette", "dropper", "heat gun", "drill", "sandpaper")),
]


def _keyword_matches(text: str, kw: str) -> bool:
    if " " in kw:
        return kw in text
    return bool(re.search(rf"\b{re.escape(kw)}s?\b", text)) or kw in text


def classify_primary_collection(product: Dict[str, Any]) -> str:
    """
    Classify any product into a primary Craft Collection using product_type,
    collections, tags, and title. Always returns a non-empty collection name.
    """
    pt = (product.get("product_type") or "").strip()
    cols = " ".join(str(c) for c in (product.get("collections") or []))
    tags = " ".join(str(t) for t in (product.get("tags") or []))
    title = (product.get("title") or "").strip()

    # Check structured metadata first (product_type + collections + title), then tags
    primary_text = f"{pt} {cols} {title}".lower()
    for category, keywords in _COLLECTION_RULES:
        if any(_keyword_matches(primary_text, kw) for kw in keywords):
            return category

    full_text = f"{primary_text} {tags}".lower()
    for category, keywords in _COLLECTION_RULES:
        if any(_keyword_matches(full_text, kw) for kw in keywords):
            return category

    return "Other Craft Supplies"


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
    """Strip body_html and verbose fields, preserving dual-tier pricing, stock, and collection tags."""
    single_tier = _lean_tier(product.get("single_tier"))
    bulk_tier = _lean_tier(product.get("bulk_tier"))
    bulk_tiers = [
        t for t in (_lean_tier(bt) for bt in (product.get("bulk_tiers") or [])) if t is not None
    ]

    category = classify_primary_collection(product)
    subcollection = (product.get("product_type") or "").strip()

    cols_list: List[str] = [category]
    for c in [subcollection, *(product.get("collections") or [])]:
        clean_c = str(c).strip()
        if clean_c and clean_c not in cols_list:
            cols_list.append(clean_c)

    return {
        "id": product.get("id", ""),
        "handle": product.get("handle", ""),
        "title": product.get("title", ""),
        "vendor": product.get("vendor", "justcraftit"),
        "product_type": subcollection,
        "category": category,
        "subcollection": subcollection,
        "source_sku": product.get("source_sku", ""),
        "tags": product.get("tags", []),
        "collections": cols_list,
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
    """Export lean catalog.json and enriched meta.json into frontend/public/data/."""
    init_logger()
    os.makedirs(output_dir, exist_ok=True)

    products = list_all_products(base_dir=db_dir, store=STORE_NAME)
    index_map = load_index(base_dir=db_dir)

    lean_catalog: List[Dict[str, Any]] = []
    primary_stats: Dict[str, Dict[str, Any]] = {}
    sub_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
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

        is_bulk_in = lean["bulk_in_stock"] is True
        is_single_in = lean["single_in_stock"] is True
        if is_bulk_in:
            bulk_in_stock_count += 1
        if is_single_in:
            single_in_stock_count += 1
        if lean["last_verified_at"]:
            verified_count += 1
        if lean["description"]:
            with_description_count += 1

        cat = lean["category"]
        if cat not in primary_stats:
            primary_stats[cat] = {
                "handle": cat,
                "title": cat,
                "count": 0,
                "bulk_in_stock_count": 0,
                "image": "",
                "is_primary": True,
            }
        primary_stats[cat]["count"] += 1
        if is_bulk_in:
            primary_stats[cat]["bulk_in_stock_count"] += 1
        if not primary_stats[cat]["image"] and lean["image"]:
            primary_stats[cat]["image"] = lean["image"]

        sub = lean["subcollection"]
        if sub:
            key = (cat, sub)
            if key not in sub_stats:
                sub_stats[key] = {
                    "handle": sub,
                    "title": sub,
                    "parent": cat,
                    "count": 0,
                    "bulk_in_stock_count": 0,
                }
            sub_stats[key]["count"] += 1
            if is_bulk_in:
                sub_stats[key]["bulk_in_stock_count"] += 1

    collections_summary = sorted(
        [c for c in primary_stats.values() if c["count"] > 0],
        key=lambda c: (-c["count"], str(c["title"]).lower()),
    )
    subcollections_summary = sorted(
        [s for s in sub_stats.values() if s["count"] > 0],
        key=lambda s: (-s["count"], str(s["title"]).lower()),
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
        "total_subcollections": len(subcollections_summary),
        "collections": collections_summary,
        "subcollections": subcollections_summary,
    }

    catalog_path = os.path.join(output_dir, "catalog.json")
    meta_path = os.path.join(output_dir, "meta.json")

    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(lean_catalog, f, separators=(",", ":"), ensure_ascii=False)

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    log_success(
        f"Exported {len(lean_catalog)} products, {len(collections_summary)} collections, "
        f"and {len(subcollections_summary)} subcollections to {output_dir}"
    )
    return {
        "catalog_path": catalog_path,
        "meta_path": meta_path,
        "total_products": len(lean_catalog),
        "bulk_in_stock_count": bulk_in_stock_count,
        "single_in_stock_count": single_in_stock_count,
        "with_description_count": with_description_count,
        "total_collections": len(collections_summary),
        "total_subcollections": len(subcollections_summary),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export justcraftit catalog JSON for Vite viewer")
    parser.add_argument("--db-dir", default="storage/db", help="Source JSON DB directory")
    parser.add_argument("--output-dir", default="frontend/public/data", help="Output static data directory")
    args = parser.parse_args()
    export_catalog_for_viewer(db_dir=args.db_dir, output_dir=args.output_dir)


if __name__ == "__main__":
    main()
