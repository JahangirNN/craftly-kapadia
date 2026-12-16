"""
Polite Standard HTTP Network Client
Uses httpx.Client with conservative connection limits, ADR 0027 429 retry/hysteresis,
and explicit challenge detection. Never attempts to bypass CAPTCHAs or bot-management gates.
Pure functions only, zero classes.
"""
import random
import time
from typing import Any, Dict, Optional, Tuple
import httpx

from storage.logger import log_warning
from storage.rate_limiter import (
    CircuitBreakerOpenError,
    acquire_permit,
    parse_retry_after,
    record_success,
    record_throttle,
)

CHALLENGE_MARKERS: Tuple[str, ...] = (
    "human-signals-library",
    "verifying your connection",
    "cf-turnstile",
    "hcaptcha",
    "g-recaptcha",
)


def get_default_headers(accept_json: bool = True) -> Dict[str, str]:
    """Return standard, honest HTTP request headers."""
    return {
        "User-Agent": "justcraftit-catalog-sync/1.0 (+https://www.justcraftit.in)",
        "Accept": "application/json, text/plain, */*" if accept_json else "application/xml, text/xml, text/html, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }


def create_http_client(timeout_seconds: float = 15.0, accept_json: bool = True) -> httpx.Client:
    """Create a standard pooled httpx.Client."""
    limits = httpx.Limits(max_keepalive_connections=2, max_connections=4)
    return httpx.Client(
        timeout=httpx.Timeout(timeout_seconds),
        limits=limits,
        headers=get_default_headers(accept_json=accept_json),
        follow_redirects=True,
    )


def is_challenge_response(status_code: int, body_text: str = "") -> Optional[str]:
    """
    Detect HTTP rate-limiting or bot-management challenge responses.
    Returns 'rate_limited' on 429, 'blocked' on 403 or challenge markers, else None.
    """
    if status_code == 429:
        return "rate_limited"
    if status_code == 403:
        return "blocked"
    lowered = (body_text or "")[:8192].lower()
    if any(marker in lowered for marker in CHALLENGE_MARKERS):
        return "blocked"
    return None


def _execute_get(
    url: str,
    client: httpx.Client,
    limiter: Optional[Dict[str, Any]] = None,
    store_name: str = "justcraftit",
    accept_json: bool = True,
    throttle_threshold: int = 5,
    max_429_retries: int = 2,
) -> Dict[str, Any]:
    """
    Acquire a polite rate-limiter permit and execute HTTP GET with transient 429 retry
    and ADR 0027 throttle hysteresis. Immediately stops on 403 / challenge HTML.
    """
    for attempt in range(max_429_retries + 1):
        try:
            if limiter is not None:
                limiter["acquire_permit"]()
            else:
                acquire_permit(store_name)
        except CircuitBreakerOpenError as err:
            return {"status": "blocked", "http_status": 0, "error": str(err), "circuit_open": True}

        try:
            resp = client.get(url, headers=get_default_headers(accept_json=accept_json))
        except httpx.HTTPError as err:
            return {"status": "error", "http_status": 0, "error": str(err)}

        challenge = is_challenge_response(resp.status_code, resp.text)
        if challenge == "rate_limited":
            retry_after_short = parse_retry_after(resp.headers.get("Retry-After"), default_cooldown=3.0)
            if retry_after_short <= 15.0 and attempt < max_429_retries:
                time.sleep(retry_after_short + random.uniform(0.5, 1.5))
                continue

            cooldown = parse_retry_after(resp.headers.get("Retry-After"), default_cooldown=60.0)
            if limiter is not None:
                tripped, expiry = limiter["record_throttle"](
                    threshold=throttle_threshold, cooldown_seconds=cooldown
                )
            else:
                tripped, expiry = record_throttle(
                    store_name, threshold=throttle_threshold, cooldown_seconds=cooldown
                )
            log_warning(
                f"HTTP 429 rate-limited on {url}; tripped={tripped} (cooldown={cooldown:.0f}s, expiry={expiry:.0f})"
            )
            return {
                "status": "rate_limited",
                "http_status": resp.status_code,
                "retry_after": cooldown,
                "circuit_tripped": tripped,
                "error": "HTTP 429 Too Many Requests",
            }

        if challenge == "blocked":
            if limiter is not None:
                _, expiry = limiter["record_throttle"](threshold=1, cooldown_seconds=None)
            else:
                _, expiry = record_throttle(store_name, threshold=1, cooldown_seconds=None)
            log_warning(
                f"HTTP {resp.status_code} challenge/block detected on {url}; "
                f"tripped escalating circuit breaker (until epoch {expiry:.0f})."
            )
            return {
                "status": "blocked",
                "http_status": resp.status_code,
                "circuit_tripped": True,
                "error": f"HTTP {resp.status_code} challenge/blocked",
            }

        if resp.status_code == 404:
            if limiter is not None:
                limiter["record_success"]()
            else:
                record_success(store_name)
            return {"status": "not_found", "http_status": 404}

        if resp.status_code >= 400:
            return {
                "status": "error",
                "http_status": resp.status_code,
                "error": f"HTTP {resp.status_code}",
            }

        if limiter is not None:
            limiter["record_success"]()
        else:
            record_success(store_name)

        return {
            "status": "ok",
            "http_status": resp.status_code,
            "final_url": str(getattr(resp, "url", "") or ""),
            "response": resp,
        }

    return {"status": "rate_limited", "http_status": 429, "error": "HTTP 429 retries exhausted"}


def fetch_json(
    url: str,
    client: httpx.Client,
    limiter: Optional[Dict[str, Any]] = None,
    store_name: str = "justcraftit",
    throttle_threshold: int = 5,
    max_429_retries: int = 2,
) -> Dict[str, Any]:
    """Fetch and parse JSON from url with polite rate limiting and challenge detection."""
    res = _execute_get(
        url,
        client=client,
        limiter=limiter,
        store_name=store_name,
        accept_json=True,
        throttle_threshold=throttle_threshold,
        max_429_retries=max_429_retries,
    )
    if res["status"] != "ok":
        return res

    resp: httpx.Response = res["response"]
    try:
        data = resp.json()
        return {
            "status": "success",
            "http_status": resp.status_code,
            "final_url": res.get("final_url", ""),
            "data": data,
        }
    except Exception as err:
        return {
            "status": "error",
            "http_status": resp.status_code,
            "error": f"Invalid JSON response: {err}",
        }


def fetch_text(
    url: str,
    client: httpx.Client,
    limiter: Optional[Dict[str, Any]] = None,
    store_name: str = "justcraftit",
    throttle_threshold: int = 5,
    max_429_retries: int = 2,
) -> Dict[str, Any]:
    """Fetch text/XML from url with polite rate limiting and challenge detection."""
    res = _execute_get(
        url,
        client=client,
        limiter=limiter,
        store_name=store_name,
        accept_json=False,
        throttle_threshold=throttle_threshold,
        max_429_retries=max_429_retries,
    )
    if res["status"] != "ok":
        return res

    resp: httpx.Response = res["response"]
    return {
        "status": "success",
        "http_status": resp.status_code,
        "final_url": res.get("final_url", ""),
        "text": resp.text,
    }
