---
name: bug-hunt-daemon
description: Audit and diagnose justcraftit freshner daemon health, scrape errors, 429/403 rate limits, delist strikes, catalog freshness, and GitHub Pages auto-push status. Use whenever checking background sync daemon logs or investigating product scraper issues.
metadata:
  icon: bug_report
---

# Bug Hunt Daemon — `justcraftit` Log & Health Auditor

The **Bug Hunt Daemon** skill provides rapid, forensic auditing of the `justcraftit` 2-hour background freshner daemon (`scripts/run_freshner_daemon.py`), its Phase A/B scrape pipeline, rate-limiter/circuit-breaker events, 3-strike delist protection, and GitHub Pages auto-push health.

---

## Quick Reference Commands

Run the diagnostic tool from `c:\workspace\craftly-kapadia`:

```powershell
# 1. Audit last 24 hours of local daemon & scraper logs
python .agents/skills/bug-hunt-daemon/scripts/audit_daemon_logs.py --hours 24

# 2. Include sample warnings, errors, and recent price/stock shifts
python .agents/skills/bug-hunt-daemon/scripts/audit_daemon_logs.py --hours 24 --samples

# 3. Emit machine-readable JSON diagnostics
python .agents/skills/bug-hunt-daemon/scripts/audit_daemon_logs.py --hours 24 --json
```

---

## Architecture & Monitored Artifacts

| Component / Artifact | File Path | Monitored Metrics & Signatures |
| :--- | :--- | :--- |
| **Daemon PID Lockfile** | `storage/daemon.pid` | Singleton process liveliness via unbuffered offset-0 PID read + offset-1024 OS lock probe. |
| **Main Freshner Log** | `logs/freshner.log` | `Fast price sweep complete`, `Checkpoint X/Y`, `Cycle #N Completed`, `Next Cycle #N`, `WARNING` rate-limits/blocks, `[DELTA:UPDATE]` / `[DELTA:PRICE_SWEEP]`. |
| **Scrape & Runtime Errors** | `logs/errors.log` | `ERROR` / `CRITICAL` stack traces, unhandled exceptions, `git push` / `git commit` failures. |
| **Master Catalog Index** | `storage/db/index.json` | Freshness windows (`<=2h`, `<=24h`, never verified), Bulk/Single in-stock counts, active delist strikes, confirmed delists. |
| **Delta Event Queue** | `storage/db/history/delta_events.jsonl` | Append-only JSONL ledger of price, stock, and 404 delist transitions. |
| **Batch Run History** | `storage/db/history/delta_log.json` | Summary statistics across sync executions. |

---

## Diagnostic Sections & Remediation Playbook

### 1. Daemon Process Health
- **`[OK: ACTIVE]`**: `storage/daemon.pid` holds a live OS lock and its PID is running.
- **`[ALERT: INACTIVE]`**: No active daemon lock held, or PID in `storage/daemon.pid` is dead (stale lockfile).
  - **Fix**: Inspect `logs/errors.log`, remove stale `storage/daemon.pid` if dead, and restart:
    ```powershell
    python scripts/run_freshner_daemon.py --interval 120 --auto-push
    ```

### 2. Cycle Progression & Live Checkpoints
- Tracks both **completed cycles** (`Cycle #N Completed`) and the **latest in-progress checkpoint** (`Checkpoint X/Y`) + Phase A `Fast price sweep complete`.
- In normal 2-hour cadence (`check_interval_minutes: 120`), Phase A runs ~39 `/products.json` pages in ~40–60s and Phase B polls `/products/{handle}.js` sequentially at `1.5 req/s`.

### 3. Rate Limits, Challenge Blocks & Warnings
- **`HTTP 429`**: Transient rate limit; `throttle_threshold=5` hysteresis retries short `Retry-After <= 15s` before opening the circuit breaker.
- **`HTTP 403` / Challenge**: `human-signals-library` or `Verifying your connection` trips the escalating circuit breaker (`60s -> 120s -> 300s -> 900s -> 1200s -> 1800s`) without stamping `last_verified_at`.
  - **Fix**: If `429`/`403` warnings spike, reduce `requests_per_second` (e.g. `0.8`) and raise `delay_seconds` (e.g. `1.0`) in `config/delta_config.json`.

### 4. Delist Protection (3-Strike 404 / Redirect)
- Products returning `404`, homepage redirect, or empty payload increment `delist_strikes` up to `delist_strike_threshold: 3` before marking `delisted: true` while preserving historical Single/Bulk prices.

### 5. GitHub Pages Auto-Push Errors
- If `errors.log` shows `git push failed` or `GITHUB_TOKEN missing`, verify `.env` contains a valid `GITHUB_TOKEN` with `repo` and `workflow` scopes.
