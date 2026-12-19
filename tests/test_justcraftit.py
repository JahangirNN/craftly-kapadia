"""
Comprehensive Unit & Integration Tests for justcraftit Scraper, Delta Engine & Exporter.
Runnable via: python -m unittest discover -s tests -v
"""
import json
import os
import shutil
import tempfile
import time
import unittest

from scraper.delta import apply_delta_result, fetch_product_js
from scraper.parser import (
    classify_dual_tiers,
    extract_pack_quantity,
    merge_js_stock_payload,
    normalize_product_from_json,
    parse_price,
)
from scripts.export_viewer_data import classify_primary_collection, export_catalog_for_viewer
from storage.daemon_lock import acquire_daemon_lock, is_daemon_locked, release_daemon_lock
from storage.db import (
    append_delta_event,
    build_and_save_index,
    build_index_entry,
    generate_product_id,
    load_index,
    load_product,
    read_delta_events,
    save_collections,
    save_index,
    save_product,
)
from storage.network import is_challenge_response
from storage.rate_limiter import (
    CircuitBreakerOpenError,
    acquire_permit,
    configure_store_rate_limits,
    is_circuit_open,
    parse_retry_after,
    record_throttle,
    reset_rate_limiter,
)
from sync_catalog import (
    apply_price_sweep_product,
    apply_tier1_product_diff,
    run_tier1_catalog_sweep,
    select_due_products,
    select_vanished_handles,
)


class TestDualTierParser(unittest.TestCase):
    def test_extract_pack_quantity_variants(self) -> None:
        self.assertEqual(extract_pack_quantity("1 Pc"), 1)
        self.assertEqual(extract_pack_quantity("Default Title"), 1)
        self.assertEqual(extract_pack_quantity("Pack Of 10"), 10)
        self.assertEqual(extract_pack_quantity("25 Pcs"), 25)
        self.assertEqual(extract_pack_quantity("Set of 6"), 6)
        self.assertEqual(extract_pack_quantity("Box of 12"), 12)
        self.assertEqual(extract_pack_quantity("Dozen"), 12)
        self.assertEqual(extract_pack_quantity("2 Dozen"), 24)

    def test_parse_price_json_and_js_cents(self) -> None:
        self.assertEqual(parse_price("120.00", is_cents=False), 120.0)
        self.assertEqual(parse_price(12000, is_cents=True), 120.0)
        self.assertEqual(parse_price(4995, is_cents=True), 49.95)
        self.assertIsNone(parse_price(None, is_cents=True))

    def test_classify_dual_tiers_single_and_bulk(self) -> None:
        variants = [
            {"id": 101, "title": "1 Pc", "option1": "1 Pc", "sku": "SKU-1", "price": "45.00", "compare_at_price": "60.00"},
            {"id": 102, "title": "Pack Of 10", "option1": "Pack Of 10", "sku": "SKU-10", "price": "350.00", "compare_at_price": "450.00"},
            {"id": 103, "title": "25 Pcs", "option1": "25 Pcs", "sku": "SKU-25", "price": "750.00", "compare_at_price": "1000.00"},
        ]
        res = classify_dual_tiers(variants, is_js_payload=False)
        self.assertIsNotNone(res["single_tier"])
        self.assertEqual(res["single_tier"]["price"], 45.0)
        self.assertIsNotNone(res["bulk_tier"])
        self.assertEqual(res["bulk_tier"]["pack_qty"], 10)
        self.assertEqual(res["bulk_tier"]["price"], 350.0)
        self.assertEqual(res["bulk_tier"]["unit_price"], 35.0)
        self.assertEqual(len(res["bulk_tiers"]), 2)
        self.assertIsNone(res["single_in_stock"])
        self.assertIsNone(res["bulk_in_stock"])
        self.assertEqual(res["availability"], "unknown")

    def test_single_variant_fallback(self) -> None:
        variants = [{"id": 201, "title": "Default Title", "sku": "ONLY-1", "price": "99.00"}]
        res = classify_dual_tiers(variants, is_js_payload=False)
        self.assertEqual(res["single_tier"]["sku"], "ONLY-1")
        self.assertIsNone(res["bulk_tier"])
        self.assertEqual(res["bulk_tiers"], [])

    def test_merge_js_payload_converts_paise_and_detects_diff(self) -> None:
        raw_json = {
            "id": 9001,
            "handle": "resin-charm-pack",
            "title": "Resin Charm",
            "body_html": "<p>Pretty resin charm</p>",
            "variants": [
                {"id": 1, "title": "1 Pc", "sku": "RC-1", "price": "50.00"},
                {"id": 2, "title": "Pack Of 10", "sku": "RC-10", "price": "400.00"},
            ],
        }
        canonical = normalize_product_from_json(raw_json, collections=["charms"])
        self.assertEqual(canonical["single_tier"]["price"], 50.0)
        self.assertEqual(canonical["bulk_tier"]["price"], 400.0)

        js_payload = {
            "title": "Resin Charm",
            "variants": [
                {"id": 1, "title": "1 Pc", "option1": "1 Pc", "sku": "RC-1", "price": 5500, "available": False},
                {"id": 2, "title": "Pack Of 10", "option1": "Pack Of 10", "sku": "RC-10", "price": 38000, "available": True},
            ],
        }
        updated, diff = merge_js_stock_payload(canonical, js_payload)
        self.assertEqual(updated["single_tier"]["price"], 55.0)
        self.assertEqual(updated["bulk_tier"]["price"], 380.0)
        self.assertEqual(updated["bulk_tier"]["unit_price"], 38.0)
        self.assertFalse(updated["single_in_stock"])
        self.assertTrue(updated["bulk_in_stock"])
        self.assertTrue(diff["single_price_changed"])
        self.assertTrue(diff["bulk_price_changed"])
        self.assertIsNotNone(updated["last_verified_at"])


class TestRateLimiterAndResilience(unittest.TestCase):
    def setUp(self) -> None:
        reset_rate_limiter()

    def tearDown(self) -> None:
        reset_rate_limiter()

    def test_parse_retry_after_and_escalating_cooldown(self) -> None:
        self.assertEqual(parse_retry_after("45"), 45.0)
        self.assertEqual(parse_retry_after(None, default_cooldown=60.0), 60.0)

        configure_store_rate_limits(
            "justcraftit",
            requests_per_second=10.0,
            delay_seconds=0.0,
            jitter_min_seconds=0.0,
            jitter_max_seconds=0.0,
            cooldown_schedule_seconds=[60.0, 120.0, 300.0],
        )
        tripped1, exp1 = record_throttle("justcraftit", threshold=1, cooldown_seconds=None)
        self.assertTrue(tripped1)
        self.assertTrue(is_circuit_open("justcraftit"))
        self.assertGreaterEqual(exp1 - time.time(), 55.0)

        with self.assertRaises(CircuitBreakerOpenError):
            acquire_permit("justcraftit", fail_on_circuit_open=True)

        # Second consecutive throttle escalates to >= 120s
        tripped2, exp2 = record_throttle("justcraftit", threshold=1, cooldown_seconds=None)
        self.assertTrue(tripped2)
        self.assertGreaterEqual(exp2 - time.time(), 115.0)

    def test_challenge_detection(self) -> None:
        self.assertEqual(is_challenge_response(429, "Too many requests"), "rate_limited")
        self.assertEqual(
            is_challenge_response(403, '<script id="human-signals-library"></script>'),
            "blocked",
        )
        self.assertEqual(
            is_challenge_response(200, "<html>Verifying your connection...</html>"),
            "blocked",
        )
        self.assertIsNone(is_challenge_response(200, '{"product": {}}'))

    def test_never_stamp_last_verified_on_failure(self) -> None:
        product = normalize_product_from_json(
            {
                "id": 1,
                "handle": "test-item",
                "title": "Test Item",
                "variants": [{"id": 11, "title": "1 Pc", "sku": "T1", "price": "20.00"}],
            }
        )
        self.assertIsNone(product["last_verified_at"])

        for status in ("rate_limited", "blocked", "error"):
            updated, evt = apply_delta_result(product, {"status": status, "error": "fail"})
            self.assertIsNone(updated["last_verified_at"])
            self.assertIsNone(evt)


class TestAtomicDbAndScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.mkdtemp(prefix="jci_test_")
        self.db_dir = os.path.join(self.tmp_dir, "db")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_atomic_upsert_and_delta_queue(self) -> None:
        p1 = normalize_product_from_json(
            {
                "id": 10,
                "handle": "beads-mix",
                "title": "Beads Mix",
                "body_html": "<b>Long HTML</b>",
                "variants": [
                    {"id": 1, "title": "1 Pc", "sku": "BM-1", "price": "30.00"},
                    {"id": 2, "title": "Pack Of 10", "sku": "BM-10", "price": "250.00"},
                ],
            },
            collections=["beads"],
        )
        saved1 = save_product(p1, base_dir=self.db_dir)
        self.assertEqual(saved1["id"], generate_product_id("justcraftit", "beads-mix"))
        created_at = saved1["created_at"]

        # Re-save with new collection merges collections and keeps created_at
        p1_again = normalize_product_from_json(
            {
                "id": 10,
                "handle": "beads-mix",
                "title": "Beads Mix",
                "variants": [
                    {"id": 1, "title": "1 Pc", "sku": "BM-1", "price": "30.00"},
                    {"id": 2, "title": "Pack Of 10", "sku": "BM-10", "price": "250.00"},
                ],
            },
            collections=["craft-supplies"],
        )
        saved2 = save_product(p1_again, base_dir=self.db_dir)
        self.assertEqual(saved2["created_at"], created_at)
        self.assertEqual(saved2["collections"], ["beads", "craft-supplies"])

        # First hydration establishes baseline stock=True
        hydrated, evt1 = apply_delta_result(
            saved2,
            {
                "status": "success",
                "data": {
                    "variants": [
                        {"id": 1, "title": "1 Pc", "price": 3000, "available": True},
                        {"id": 2, "title": "Pack Of 10", "price": 25000, "available": True},
                    ]
                },
            },
        )
        self.assertIsNone(evt1)
        self.assertTrue(hydrated["bulk_in_stock"])

        # Second hydration flips bulk stock -> False and price -> 260.00
        flipped, evt2 = apply_delta_result(
            hydrated,
            {
                "status": "success",
                "data": {
                    "variants": [
                        {"id": 1, "title": "1 Pc", "price": 3000, "available": True},
                        {"id": 2, "title": "Pack Of 10", "price": 26000, "available": False},
                    ]
                },
            },
        )
        self.assertIsNotNone(evt2)
        self.assertTrue(evt2["bulk_stock_changed"])
        self.assertTrue(evt2["bulk_price_changed"])
        self.assertFalse(flipped["bulk_in_stock"])

        queue_file = os.path.join(self.db_dir, "history", "delta_events.jsonl")
        append_delta_event(evt2, queue_file=queue_file)
        events = read_delta_events(queue_file=queue_file)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["handle"], "beads-mix")

        save_product(flipped, base_dir=self.db_dir)
        reloaded = load_product("beads-mix", base_dir=self.db_dir)
        self.assertEqual(reloaded["bulk_tier"]["price"], 260.0)

        idx = build_and_save_index(base_dir=self.db_dir)
        self.assertIn("beads-mix", idx)
        self.assertEqual(idx["beads-mix"]["bulk_price"], 260.0)

    def test_three_strike_404_preserves_prices(self) -> None:
        prod = normalize_product_from_json(
            {
                "id": 20,
                "handle": "vanishing-item",
                "title": "Vanishing Item",
                "variants": [
                    {"id": 1, "title": "1 Pc", "sku": "V-1", "price": "80.00"},
                    {"id": 2, "title": "Pack Of 5", "sku": "V-5", "price": "350.00"},
                ],
            }
        )
        prod["single_in_stock"] = True
        prod["bulk_in_stock"] = True

        for strike in (1, 2):
            prod, evt = apply_delta_result(prod, {"status": "not_found"}, delist_strike_threshold=3)
            self.assertEqual(prod["delist_strikes"], strike)
            self.assertFalse(prod["delisted"])
            self.assertIsNone(evt)

        prod, evt3 = apply_delta_result(prod, {"status": "not_found"}, delist_strike_threshold=3)
        self.assertEqual(prod["delist_strikes"], 3)
        self.assertTrue(prod["delisted"])
        self.assertFalse(prod["bulk_in_stock"])
        self.assertEqual(prod["bulk_tier"]["price"], 350.0)
        self.assertIsNotNone(evt3)
        self.assertEqual(evt3["reason"], "delisted_404")

    def test_fair_lru_scheduler_and_exporter(self) -> None:
        now = 1_800_000_000.0
        old_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 500 * 60))
        fresh_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 10 * 60))

        index_map = {
            "fresh-item": {"handle": "fresh-item", "bulk_in_stock": True, "last_verified_at": fresh_iso},
            "stale-nonprio": {"handle": "stale-nonprio", "bulk_in_stock": False, "last_verified_at": old_iso},
            "stale-prio": {"handle": "stale-prio", "bulk_in_stock": True, "last_verified_at": old_iso},
            "never-verified": {"handle": "never-verified", "bulk_in_stock": None, "last_verified_at": None},
        }
        due = select_due_products(
            index_map,
            priority_interval_minutes=180,
            full_interval_minutes=720,
            now_ts=now,
        )
        due_handles = [d["handle"] for d in due]
        self.assertEqual(due_handles, ["never-verified", "stale-prio"])

        # Test viewer exporter strips body_html / description_text bloat
        p = normalize_product_from_json(
            {
                "id": 99,
                "handle": "export-test",
                "title": "Export Test",
                "body_html": "<div>Huge HTML description</div>",
                "variants": [{"id": 1, "title": "Pack Of 10", "sku": "EX-10", "price": "199.00"}],
            },
            collections=["charms"],
        )
        save_product(p, base_dir=self.db_dir)
        save_collections([{"id": 1, "handle": "charms", "title": "Charms"}], base_dir=self.db_dir)
        out_dir = os.path.join(self.tmp_dir, "viewer_data")
        summary = export_catalog_for_viewer(db_dir=self.db_dir, output_dir=out_dir)
        self.assertEqual(summary["total_products"], 1)

        with open(os.path.join(out_dir, "catalog.json"), "r", encoding="utf-8") as f:
            exported = json.load(f)
        self.assertNotIn("body_html", exported[0])
        self.assertNotIn("description_text", exported[0])
        self.assertEqual(exported[0]["description"], "Huge HTML description")
        self.assertEqual(exported[0]["bulk_tier"]["price"], 199.0)
        self.assertEqual(summary["with_description_count"], 1)


class TestGuruTechniques(unittest.TestCase):
    def setUp(self) -> None:
        reset_rate_limiter()
        self.tmp_dir = tempfile.mkdtemp(prefix="jci_guru_")

    def tearDown(self) -> None:
        reset_rate_limiter()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_daemon_singleton_lock_and_release(self) -> None:
        pid_path = os.path.join(self.tmp_dir, "daemon.pid")
        acquired, handle, pid = acquire_daemon_lock(pid_path=pid_path)
        self.assertTrue(acquired)
        self.assertIsNotNone(handle)
        self.assertEqual(pid, os.getpid())
        self.assertTrue(is_daemon_locked(pid_path=pid_path))

        # Duplicate acquire must fail and report active PID
        acquired2, handle2, pid2 = acquire_daemon_lock(pid_path=pid_path)
        self.assertFalse(acquired2)
        self.assertIsNone(handle2)
        self.assertEqual(pid2, os.getpid())

        release_daemon_lock(handle, pid_path=pid_path)
        self.assertFalse(os.path.exists(pid_path))

    def test_throttle_threshold_5_hysteresis(self) -> None:
        configure_store_rate_limits(
            "justcraftit",
            requests_per_second=10.0,
            delay_seconds=0.0,
            jitter_min_seconds=0.0,
            jitter_max_seconds=0.0,
        )
        for i in range(4):
            tripped, _ = record_throttle("justcraftit", threshold=5, cooldown_seconds=60.0)
            self.assertFalse(tripped, f"Throttle #{i + 1} should not trip threshold=5")
            self.assertFalse(is_circuit_open("justcraftit"))

        tripped5, _ = record_throttle("justcraftit", threshold=5, cooldown_seconds=60.0)
        self.assertTrue(tripped5)
        self.assertTrue(is_circuit_open("justcraftit"))

    def test_redirect_to_homepage_and_empty_payload_delist_detection(self) -> None:
        import httpx

        def _handler_redirect(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "https://www.justcraftit.in/"})

        def _handler_home(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/":
                return httpx.Response(200, json={"home": True})
            return httpx.Response(302, headers={"Location": "https://www.justcraftit.in/"})

        transport_redir = httpx.MockTransport(_handler_home)
        with httpx.Client(transport=transport_redir, follow_redirects=True) as client:
            res = fetch_product_js("deleted-slug", client=client, limiter={
                "acquire_permit": lambda: 0.0,
                "record_success": lambda: None,
                "record_throttle": lambda **kw: (False, 0.0),
            })
        self.assertEqual(res["status"], "not_found")
        self.assertEqual(res.get("reason"), "redirect_to_homepage")

        transport_empty = httpx.MockTransport(lambda req: httpx.Response(200, json={}))
        with httpx.Client(transport=transport_empty) as client:
            res2 = fetch_product_js("empty-slug", client=client, limiter={
                "acquire_permit": lambda: 0.0,
                "record_success": lambda: None,
                "record_throttle": lambda **kw: (False, 0.0),
            })
        self.assertEqual(res2["status"], "not_found")
        self.assertEqual(res2.get("reason"), "empty_payload")

    def test_two_hour_interval_skip_and_true_lru_order(self) -> None:
        now = 1_800_000_000.0
        fresh_1h = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 60 * 60))
        stale_3h = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 180 * 60))
        stale_5h = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 300 * 60))

        index_map = {
            "fresh-1h": {"handle": "fresh-1h", "bulk_in_stock": True, "last_verified_at": fresh_1h},
            "stale-3h": {"handle": "stale-3h", "bulk_in_stock": True, "last_verified_at": stale_3h},
            "stale-5h": {"handle": "stale-5h", "bulk_in_stock": False, "last_verified_at": stale_5h},
            "unverified": {"handle": "unverified", "bulk_in_stock": None, "last_verified_at": None},
        }
        due = select_due_products(index_map, check_interval_minutes=120.0, now_ts=now)
        self.assertEqual([d["handle"] for d in due], ["unverified", "stale-5h", "stale-3h"])

    def test_fast_price_sweep_preserves_stock_and_timestamp(self) -> None:
        existing = normalize_product_from_json(
            {
                "id": 50,
                "handle": "acrylic-bead",
                "title": "Acrylic Bead",
                "variants": [
                    {"id": 1, "title": "1 Pc", "sku": "AB-1", "price": "20.00"},
                    {"id": 2, "title": "Pack Of 10", "sku": "AB-10", "price": "180.00"},
                ],
            },
            collections=["beads"],
        )
        existing["single_in_stock"] = True
        existing["bulk_in_stock"] = False
        existing["availability"] = "in_stock"
        existing["last_verified_at"] = "2026-12-16T01:00:00Z"
        existing["variants"][0]["in_stock"] = True
        existing["variants"][1]["in_stock"] = False

        raw_new = {
            "id": 50,
            "handle": "acrylic-bead",
            "title": "Acrylic Bead",
            "variants": [
                {"id": 1, "title": "1 Pc", "sku": "AB-1", "price": "22.00"},
                {"id": 2, "title": "Pack Of 10", "sku": "AB-10", "price": "165.00"},
            ],
        }
        updated, evt, is_new = apply_price_sweep_product(raw_new, existing, base_url="https://www.justcraftit.in")
        self.assertFalse(is_new)
        self.assertIsNotNone(evt)
        self.assertEqual(evt["reason"], "price_sweep")
        self.assertEqual(updated["single_tier"]["price"], 22.0)
        self.assertEqual(updated["bulk_tier"]["price"], 165.0)
        self.assertTrue(updated["single_in_stock"])
        self.assertFalse(updated["bulk_in_stock"])
        self.assertEqual(updated["last_verified_at"], "2026-12-16T01:00:00Z")
        self.assertEqual(updated["collections"], ["beads"])

    def test_description_unescaping_and_js_merge(self) -> None:
        raw = {
            "id": 77,
            "handle": "resin-mould",
            "title": "Resin Mould",
            "body_html": "<p>Craft &amp; Art</p><p>Line 2<br/>Line 3</p>",
            "variants": [{"id": 1, "title": "1 Pc", "sku": "RM-1", "price": "99.00"}],
        }
        norm = normalize_product_from_json(raw)
        self.assertEqual(norm["body_html"], "<p>Craft &amp; Art</p><p>Line 2<br/>Line 3</p>")
        self.assertEqual(norm["description_text"], "Craft & Art\nLine 2\nLine 3")

        js_payload = {
            "id": 77,
            "title": "Resin Mould",
            "description": "<p>Updated &amp; Clean</p>",
            "variants": [{"id": 1, "title": "1 Pc", "price": 9900, "available": True}],
        }
        updated, _ = merge_js_stock_payload(norm, js_payload)
        self.assertEqual(updated["body_html"], "<p>Updated &amp; Clean</p>")
        self.assertEqual(updated["description_text"], "Updated & Clean")

    def test_bug_hunt_daemon_auditor(self) -> None:
        import importlib.util
        from datetime import datetime, timedelta, timezone

        spec = importlib.util.spec_from_file_location(
            "audit_daemon_logs",
            os.path.join(os.path.dirname(os.path.dirname(__file__)), ".agents", "skills", "bug-hunt-daemon", "scripts", "audit_daemon_logs.py"),
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        now_local = datetime.now()
        ts = now_local.strftime("%Y-%m-%d %H:%M:%S")
        fresh_log = os.path.join(self.tmp_dir, "freshner.log")
        err_log = os.path.join(self.tmp_dir, "errors.log")
        idx_file = os.path.join(self.tmp_dir, "index.json")
        events_file = os.path.join(self.tmp_dir, "delta_events.jsonl")

        with open(fresh_log, "w", encoding="utf-8") as f:
            f.write(f"{ts}.100 | INFO     | sync_catalog:339 - Fast price sweep complete: {{'pages': 39, 'scanned': 9600}}\n")
            f.write(f"{ts}.200 | WARNING  | storage.network:108 - HTTP 429 rate-limited on https://www.justcraftit.in/products/a.js\n")
            f.write(f"{ts}.300 | INFO     | scraper.delta:139 - [DELTA:UPDATE] item-a -> BulkStock True -> False\n")
            f.write(f"{ts}.350 | INFO     | sync_catalog:358 - [DELTA:TIER1] item-b -> SingleStock True -> False\n")
            f.write(f"{ts}.400 | INFO     | sync_catalog:488 - Checkpoint 500/9700: checked=500, price_changes=1, stock_changes=2\n")
            f.write(f"{ts}.500 | SUCCESS  | __main__:118 - Cycle #1 Completed | Checked: 500, Skipped: 10, Price Shifts: 1, Stock Shifts: 2, Errors: 0\n")

        with open(err_log, "w", encoding="utf-8") as f:
            f.write(f"{ts}.250 | ERROR    | scripts.publish_viewer:110 - git push failed: timeout\n")

        now_utc = datetime.now(timezone.utc)
        idx_data = {
            "item-a": {
                "handle": "item-a",
                "bulk_in_stock": False,
                "single_in_stock": True,
                "delisted": False,
                "delist_strikes": 1,
                "last_verified_at": (now_utc - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            "item-b": {
                "handle": "item-b",
                "bulk_in_stock": None,
                "single_in_stock": None,
                "delisted": False,
                "delist_strikes": 0,
                "last_verified_at": None,
            },
        }
        with open(idx_file, "w", encoding="utf-8") as f:
            json.dump(idx_data, f)
        with open(events_file, "w", encoding="utf-8") as f:
            f.write('{"event_id":"evt_1"}\n')

        cutoff = now_local - timedelta(hours=1)
        f_res = mod.audit_freshner_log(fresh_log, cutoff)
        e_res = mod.audit_errors_log(err_log, cutoff)
        c_res = mod.audit_catalog_freshness(idx_file, events_file, now_utc=now_utc)

        self.assertEqual(len(f_res["completed_cycles"]), 1)
        self.assertEqual(f_res["latest_checkpoint"]["current"], 500)
        self.assertEqual(f_res["warnings_total"], 1)
        self.assertEqual(f_res["warning_categories"]["http_429_rate_limit"], 1)
        self.assertEqual(f_res["delta_updates"], 2)
        self.assertEqual(e_res["total_errors"], 1)
        self.assertEqual(c_res["total_indexed"], 2)
        self.assertEqual(c_res["verified_within_2h"], 1)
        self.assertEqual(c_res["never_verified"], 1)
        self.assertEqual(c_res["active_delist_strikes"], 1)
        self.assertEqual(c_res["delta_events_total"], 1)

    def test_incremental_index_and_tier1_fast_path(self) -> None:
        import httpx

        db_dir = os.path.join(self.tmp_dir, "db")
        queue_file = os.path.join(db_dir, "history", "delta_events.jsonl")

        raw_unchanged = {
            "id": 101,
            "handle": "unchanged-item",
            "title": "Unchanged Item",
            "updated_at": "2026-12-16T10:00:00+05:30",
            "body_html": "<p>Unchanged</p>",
            "variants": [
                {"id": 1001, "title": "1 Pc", "sku": "U-1", "price": "50.00", "available": True},
                {"id": 1002, "title": "Pack Of 10", "sku": "U-10", "price": "400.00", "available": True},
            ],
        }
        raw_changed = {
            "id": 102,
            "handle": "changed-item",
            "title": "Changed Item",
            "updated_at": "2026-12-16T10:00:00+05:30",
            "body_html": "<p>Changed</p>",
            "variants": [
                {"id": 2001, "title": "1 Pc", "sku": "C-1", "price": "60.00", "available": True},
                {"id": 2002, "title": "Pack Of 10", "sku": "C-10", "price": "500.00", "available": True},
            ],
        }

        p1 = normalize_product_from_json(raw_unchanged, collections=["beads"])
        p1["last_verified_at"] = "2026-12-16T00:00:00Z"
        p2 = normalize_product_from_json(raw_changed, collections=["charms"])
        p2["last_verified_at"] = "2026-12-16T00:00:00Z"
        p1 = save_product(p1, base_dir=db_dir)
        p2 = save_product(p2, base_dir=db_dir)

        idx_map = {
            "unchanged-item": build_index_entry(p1),
            "changed-item": build_index_entry(p2),
        }
        save_index(idx_map, base_dir=db_dir)
        loaded_idx = load_index(base_dir=db_dir)
        self.assertEqual(loaded_idx["unchanged-item"]["source_updated_at"], "2026-12-16T10:00:00+05:30")

        # Bump updated_at only on unchanged-item to verify fast-path ignores updated_at-only bumps
        raw_unchanged_bumped = dict(raw_unchanged)
        raw_unchanged_bumped["updated_at"] = "2026-12-19T12:00:00+05:30"

        # Now changed-item flips bulk available -> False and price -> 480.00
        raw_changed_live = dict(raw_changed)
        raw_changed_live["updated_at"] = "2026-12-17T08:00:00+05:30"
        raw_changed_live["variants"] = [
            {"id": 2001, "title": "1 Pc", "sku": "C-1", "price": "60.00", "available": True},
            {"id": 2002, "title": "Pack Of 10", "sku": "C-10", "price": "480.00", "available": False},
        ]

        transport = httpx.MockTransport(
            lambda req: httpx.Response(200, json={"products": [raw_unchanged_bumped, raw_changed_live]})
        )
        noop_limiter = {
            "acquire_permit": lambda: 0.0,
            "record_success": lambda: None,
            "record_throttle": lambda **kw: (False, 0.0),
            "is_circuit_open": lambda: False,
        }
        with httpx.Client(transport=transport) as client:
            stats, seen, changed = run_tier1_catalog_sweep(
                client=client,
                limiter=noop_limiter,
                base_url="https://www.justcraftit.in",
                target_db=db_dir,
                queue_file=queue_file,
                index_map=loaded_idx,
            )

        self.assertEqual(stats["scanned"], 2)
        self.assertEqual(stats["fast_path_hits"], 1)
        self.assertEqual(stats["disk_writes"], 1)
        self.assertEqual(stats["price_changes"], 1)
        self.assertEqual(stats["stock_changes"], 1)
        self.assertEqual(seen, {"unchanged-item", "changed-item"})
        self.assertEqual(changed, ["changed-item"])
        self.assertNotEqual(loaded_idx["unchanged-item"]["last_verified_at"], "2026-12-16T00:00:00Z")
        self.assertFalse(loaded_idx["changed-item"]["bulk_in_stock"])
        self.assertEqual(loaded_idx["changed-item"]["bulk_price"], 480.0)

        events = read_delta_events(queue_file=queue_file)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["reason"], "tier1_sweep")

    def test_vanished_handles_safety_guard(self) -> None:
        idx_map = {
            f"item-{i}": {"handle": f"item-{i}", "delisted": False}
            for i in range(10)
        }
        # Early stop must return []
        self.assertEqual(select_vanished_handles(idx_map, {"item-0"}, stopped_early=True), [])
        # Coverage < 80% (7/10) must return []
        self.assertEqual(
            select_vanished_handles(idx_map, {f"item-{i}" for i in range(7)}, stopped_early=False),
            [],
        )
        # Coverage >= 80% (8/10) returns the 2 vanished handles
        self.assertEqual(
            select_vanished_handles(idx_map, {f"item-{i}" for i in range(8)}, stopped_early=False),
            ["item-8", "item-9"],
        )

    def test_apply_tier1_product_diff_restores_delisted(self) -> None:
        raw = {
            "id": 300,
            "handle": "restored-item",
            "title": "Restored Item",
            "updated_at": "2026-12-17T09:00:00+05:30",
            "variants": [{"id": 1, "title": "Pack Of 10", "sku": "R-10", "price": "200.00", "available": True}],
        }
        existing = normalize_product_from_json(raw, collections=["moulds"])
        existing["delisted"] = True
        existing["delist_strikes"] = 3
        existing["bulk_in_stock"] = False

        updated, evt, is_new, needs_write = apply_tier1_product_diff(
            raw, existing, base_url="https://www.justcraftit.in"
        )
        self.assertFalse(is_new)
        self.assertTrue(needs_write)
        self.assertFalse(updated["delisted"])
        self.assertEqual(updated["delist_strikes"], 0)
        self.assertTrue(updated["bulk_in_stock"])
        self.assertEqual(updated["collections"], ["moulds"])
        self.assertIsNotNone(evt)
        self.assertEqual(evt["reason"], "tier1_restored")

    def test_collection_classification_and_enriched_meta_export(self) -> None:
        self.assertEqual(
            classify_primary_collection({"title": "Round Silicone Mould 6 Cavity"}),
            "Silicone & Handmade Moulds",
        )
        self.assertEqual(
            classify_primary_collection({"title": "1:1 Epoxy Resin Kit", "product_type": "RESIN"}),
            "Resin, Pigments & Glitters",
        )
        self.assertEqual(
            classify_primary_collection({"title": "Gold Keychain Ring 25mm"}),
            "Keychains, Rings & Findings",
        )

        db_dir = os.path.join(self.tmp_dir, "col_db")
        p1 = normalize_product_from_json({
            "id": 1,
            "handle": "mould-1",
            "title": "Heart Silicone Mould",
            "product_type": "Silicon Mould",
            "images": [{"src": "https://cdn.example.com/m1.jpg"}],
            "variants": [{"id": 11, "title": "Pack Of 10", "price": "150.00", "available": True}],
        })
        p2 = normalize_product_from_json({
            "id": 2,
            "handle": "wax-1",
            "title": "Gold Sealing Wax Beads",
            "product_type": "WAX SEAL",
            "images": [{"src": "https://cdn.example.com/w1.jpg"}],
            "variants": [{"id": 22, "title": "Pack Of 10", "price": "200.00", "available": False}],
        })
        save_product(p1, base_dir=db_dir)
        save_product(p2, base_dir=db_dir)
        # Empty stored collections must NOT pollute meta.json with 0-count entries
        save_collections([{"id": 999, "handle": "empty-col", "title": "Empty Col"}], base_dir=db_dir)

        out_dir = os.path.join(self.tmp_dir, "out_viewer")
        summary = export_catalog_for_viewer(db_dir=db_dir, output_dir=out_dir)
        self.assertEqual(summary["total_collections"], 2)

        with open(os.path.join(out_dir, "meta.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
        self.assertTrue(all(c["count"] > 0 for c in meta["collections"]))
        mould_col = next(c for c in meta["collections"] if c["handle"] == "Silicone & Handmade Moulds")
        self.assertEqual(mould_col["bulk_in_stock_count"], 1)
        self.assertEqual(mould_col["image"], "https://cdn.example.com/m1.jpg")
        self.assertEqual(len(meta["subcollections"]), 2)


if __name__ == "__main__":
    unittest.main()
