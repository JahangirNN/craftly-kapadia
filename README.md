# `justcraftit` Single-Site Catalog Scraper, Delta Updater & Viewer

Single-site catalog ingestion, dual-tier (Single vs. Bulk) pricing & stock delta tracking, and static GitHub Pages viewer for `https://www.justcraftit.in`.

## Architecture
- **Tier 1 Discovery (`scraper/discover.py`)**: Fetches `/collections.json`, `/products.json`, and optional `sitemap_products_*.xml` into `storage/db/justcraftit/products/{handle}.json`, normalizing Single (`1 Pc`) and Bulk (`Pack Of N`) tiers.
- **Tier 2 Stock Hydration (`scraper/delta.py`, `sync_catalog.py`)**: Fair LRU + priority scheduler polling `/products/{handle}.js` (converting integer paise prices `/ 100.0` and reading per-variant `available` booleans).
- **Polite Rate Limiter & Circuit Breaker (`storage/rate_limiter.py`, `storage/network.py`)**: Single-worker polite pacing (`0.4 req/s`, `2.0s` delay + `0.5–1.5s` jitter) with escalating cooldowns (`60s → 120s → 300s → 900s → 1800s`) on `429`/`403`. Failed/blocked checks never stamp `last_verified_at`, so unverified items are automatically retried after cooldown.
- **Background Daemon (`scripts/run_freshner_daemon.py`)**: Recurring sync loop with graceful `SIGINT`/`SIGTERM` shutdown.
- **GitHub Pages Viewer (`frontend/`, `scripts/export_viewer_data.py`, `.github/workflows/deploy-pages.yml`)**: React 18 + Vite 6 + Tailwind CSS v3 client-side catalog explorer with Collection filter, **Bulk In Stock Only** toggle, side-by-side Single vs. Bulk pricing, and raw JSON inspector.

## Quickstart

```powershell
# 1. Install Python dependencies
pip install -r requirements.txt

# 2. Run smoke discovery (first 5 products)
python -m scraper.discover --smoke 5

# 3. Hydrate Single & Bulk stock booleans via /products/{handle}.js
python sync_catalog.py --limit 5 --force

# 4. Export viewer JSON & build frontend
python scripts/export_viewer_data.py
cd frontend
npm install
npm run build
```

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

## Daemon Usage

```powershell
# Single cycle
python scripts/run_freshner_daemon.py --once --limit 50

# Continuous background daemon (default 180m priority cycle)
python scripts/run_freshner_daemon.py --interval 180
```
