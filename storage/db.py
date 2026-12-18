"""
Partitioned Local JSON Database & Deduplication Engine
Atomic JSON persistence (.tmp + os.replace with Windows retry),
master index generation, and append-only JSONL delta queue.
Pure functions only, zero classes.
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional

STORE_NAME: str = "justcraftit"
_DELTA_LOG_LOCK = threading.Lock()
_DELTA_EVENT_LOCK = threading.Lock()


def sanitize_handle(handle: str, max_len: int = 100) -> str:
    """Sanitize product handle into a safe, Windows MAX_PATH-friendly filename slug."""
    raw = (handle or "").strip().lower()
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw).strip("-.")
    if not cleaned:
        return "unknown-product"
    if len(cleaned) > max_len:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        cleaned = f"{cleaned[:max_len - 9].rstrip('-.')}-{digest}"
    return cleaned


def generate_product_id(store: str, handle: str) -> str:
    """Generate deterministic 16-char hex primary key from store + handle."""
    clean_store = (store or STORE_NAME).strip().lower()
    clean_handle = (handle or "").strip().lower()
    raw_key = f"{clean_store}::{clean_handle}".encode("utf-8")
    return hashlib.sha256(raw_key).hexdigest()[:16]


def get_product_file_path(
    handle: str,
    base_dir: str = "storage/db",
    store: str = STORE_NAME,
) -> str:
    """Return path to partitioned product file: storage/db/{store}/products/{handle}.json."""
    safe_handle = sanitize_handle(handle)
    return os.path.join(base_dir, store, "products", f"{safe_handle}.json")


def _atomic_write_json_with_retry(target_file: str, data: Any, max_retries: int = 5) -> None:
    """Atomically write JSON via unique temp file + os.replace with Windows retry."""
    target_dir = os.path.dirname(target_file)
    if target_dir:
        os.makedirs(target_dir, exist_ok=True)

    unique_suffix = f"{os.getpid()}_{threading.get_ident()}"
    tmp_file = f"{target_file}.{unique_suffix}.tmp"

    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    for attempt in range(max_retries):
        try:
            os.replace(tmp_file, target_file)
            return
        except (PermissionError, OSError):
            if attempt == max_retries - 1:
                try:
                    if os.path.exists(tmp_file):
                        os.remove(tmp_file)
                except Exception:
                    pass
                with open(target_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                return
            time.sleep(0.05 * (2 ** attempt))


def save_product(product: Dict[str, Any], base_dir: str = "storage/db") -> Dict[str, Any]:
    """
    Atomically save or merge-upsert a canonical product record.
    Preserves created_at, existing collections, and existing stock hydration when re-ingested from /products.json.
    """
    store = product.get("source_store", STORE_NAME)
    handle = product.get("handle", "")
    if not handle:
        raise ValueError("Product must include a non-empty 'handle'")

    product_id = product.get("id") or generate_product_id(store, handle)
    product["id"] = product_id
    product["source_store"] = store

    file_path = get_product_file_path(handle, base_dir=base_dir, store=store)
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if os.path.exists(file_path):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            product["created_at"] = existing.get("created_at", now_iso)
            merged_cols = sorted(
                set(existing.get("collections", [])) | set(product.get("collections", []))
            )
            product["collections"] = merged_cols

            # Preserve last_verified_at and delist_strikes if incoming dict didn't set them
            if not product.get("last_verified_at") and existing.get("last_verified_at"):
                product["last_verified_at"] = existing["last_verified_at"]
            if "delist_strikes" not in product and "delist_strikes" in existing:
                product["delist_strikes"] = existing["delist_strikes"]
        except Exception:
            product["created_at"] = product.get("created_at", now_iso)
    else:
        product["created_at"] = product.get("created_at", now_iso)

    product["updated_at"] = now_iso
    product["file_path"] = os.path.relpath(file_path, base_dir).replace("\\", "/")

    _atomic_write_json_with_retry(file_path, product)
    return product


def load_product(
    handle: str,
    base_dir: str = "storage/db",
    store: str = STORE_NAME,
    file_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Load a product JSON document from disk by handle or relative file_path."""
    candidates: List[str] = []
    if file_path:
        candidates.append(
            os.path.join(base_dir, file_path) if not os.path.isabs(file_path) else file_path
        )
    candidates.append(get_product_file_path(handle, base_dir=base_dir, store=store))

    for cand in candidates:
        if os.path.exists(cand):
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                continue
    return None


def list_all_products(base_dir: str = "storage/db", store: str = STORE_NAME) -> List[Dict[str, Any]]:
    """Read all product JSON files for the store."""
    products_dir = os.path.join(base_dir, store, "products")
    if not os.path.exists(products_dir):
        return []

    results: List[Dict[str, Any]] = []
    for filename in sorted(os.listdir(products_dir)):
        if not filename.endswith(".json"):
            continue
        full_path = os.path.join(products_dir, filename)
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                results.append(json.load(f))
        except Exception:
            continue
    return results


def save_collections(collections: List[Dict[str, Any]], base_dir: str = "storage/db") -> None:
    """Atomically persist discovered collections metadata to storage/db/collections.json."""
    target = os.path.join(base_dir, "collections.json")
    _atomic_write_json_with_retry(target, collections)


def load_collections(base_dir: str = "storage/db") -> List[Dict[str, Any]]:
    """Load discovered collections metadata from storage/db/collections.json."""
    target = os.path.join(base_dir, "collections.json")
    if not os.path.exists(target):
        return []
    try:
        with open(target, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def build_index_entry(product: Dict[str, Any], store: str = STORE_NAME) -> Dict[str, Any]:
    """Build a canonical index.json summary entry from a product dict."""
    handle = product.get("handle", "")
    single_tier = product.get("single_tier") or {}
    bulk_tier = product.get("bulk_tier") or {}
    rel_path = product.get("file_path") or f"{store}/products/{sanitize_handle(handle)}.json"
    return {
        "id": product.get("id") or generate_product_id(store, handle),
        "handle": handle,
        "title": product.get("title", ""),
        "sku": single_tier.get("sku") or bulk_tier.get("sku") or product.get("source_sku", ""),
        "collections": product.get("collections", []),
        "single_price": single_tier.get("price"),
        "bulk_price": bulk_tier.get("price"),
        "bulk_unit_price": bulk_tier.get("unit_price"),
        "bulk_pack_qty": bulk_tier.get("pack_qty"),
        "single_in_stock": product.get("single_in_stock"),
        "bulk_in_stock": product.get("bulk_in_stock"),
        "availability": product.get("availability", "unknown"),
        "delist_strikes": product.get("delist_strikes", 0),
        "delisted": product.get("delisted", False),
        "source_updated_at": product.get("source_updated_at"),
        "last_verified_at": product.get("last_verified_at"),
        "updated_at": product.get("updated_at"),
        "file_path": rel_path.replace("\\", "/"),
    }


def save_index(index_map: Dict[str, Any], base_dir: str = "storage/db") -> Dict[str, Any]:
    """Atomically persist an in-memory index_map directly to storage/db/index.json."""
    index_path = os.path.join(base_dir, "index.json")
    _atomic_write_json_with_retry(index_path, index_map)
    return index_map


def build_and_save_index(base_dir: str = "storage/db", store: str = STORE_NAME) -> Dict[str, Any]:
    """Scan all product files and compile storage/db/index.json keyed by handle."""
    products = list_all_products(base_dir=base_dir, store=store)
    index_map: Dict[str, Any] = {}

    for p in products:
        handle = p.get("handle")
        if not handle:
            continue
        index_map[handle] = build_index_entry(p, store=store)

    return save_index(index_map, base_dir=base_dir)


def load_index(base_dir: str = "storage/db") -> Dict[str, Any]:
    """Load master index.json from disk (returns empty dict if missing)."""
    index_path = os.path.join(base_dir, "index.json")
    if not os.path.exists(index_path):
        return {}
    try:
        with open(index_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def append_delta_log(delta_entry: Dict[str, Any], base_dir: str = "storage/db") -> None:
    """Append a sync batch summary record to storage/db/history/delta_log.json."""
    history_dir = os.path.join(base_dir, "history")
    os.makedirs(history_dir, exist_ok=True)
    log_file = os.path.join(history_dir, "delta_log.json")

    with _DELTA_LOG_LOCK:
        existing_logs: List[Dict[str, Any]] = []
        if os.path.exists(log_file):
            try:
                with open(log_file, "r", encoding="utf-8") as f:
                    existing_logs = json.load(f)
            except Exception:
                existing_logs = []

        if "timestamp" not in delta_entry:
            delta_entry["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        existing_logs.append(delta_entry)
        _atomic_write_json_with_retry(log_file, existing_logs)


def append_delta_event(
    event_entry: Dict[str, Any],
    queue_file: str = "storage/db/history/delta_events.jsonl",
) -> None:
    """Append a price/stock shift event to the JSONL delta queue with cross-process OS file lock."""
    if "timestamp" not in event_entry:
        event_entry["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    line = json.dumps(event_entry, ensure_ascii=False) + "\n"
    queue_dir = os.path.dirname(queue_file)
    if queue_dir:
        os.makedirs(queue_dir, exist_ok=True)

    with _DELTA_EVENT_LOCK:
        lock_path = queue_file + ".lock"
        lock_f = None
        try:
            lock_f = open(lock_path, "a+b")
            if sys.platform == "win32":
                import msvcrt
                lock_f.seek(0)
                msvcrt.locking(lock_f.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)

            if os.path.exists(queue_file) and os.path.getsize(queue_file) > 10 * 1024 * 1024:
                old_file = queue_file + ".old"
                if os.path.exists(old_file):
                    os.remove(old_file)
                os.replace(queue_file, old_file)

            with open(queue_file, "a", encoding="utf-8") as qf:
                qf.write(line)
                qf.flush()

            if sys.platform == "win32":
                lock_f.seek(0)
                msvcrt.locking(lock_f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
        finally:
            if lock_f is not None:
                try:
                    lock_f.close()
                except Exception:
                    pass


def read_delta_events(
    queue_file: str = "storage/db/history/delta_events.jsonl",
) -> List[Dict[str, Any]]:
    """Read all delta events from the JSONL queue file."""
    events: List[Dict[str, Any]] = []
    for target_path in (queue_file + ".old", queue_file):
        if not os.path.exists(target_path):
            continue
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        events.append(json.loads(stripped))
                    except json.JSONDecodeError:
                        continue
        except Exception:
            continue
    return events
