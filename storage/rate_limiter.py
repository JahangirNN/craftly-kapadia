"""
Store-Agnostic Rate Limiter & Escalating Circuit Breaker
Thread-safe polite pacing, jitter, Retry-After parsing, and 429/403 circuit breaking.
Pure functions only (except CircuitBreakerOpenError).
"""
import email.utils
import random
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

_STORE_LOCKS: Dict[str, threading.RLock] = {}
_STORE_COOLDOWNS: Dict[str, float] = {}
_NEXT_AVAILABLE_TS: Dict[str, float] = {}
_STORE_CONFIGS: Dict[str, Dict[str, Any]] = {}
_CONSECUTIVE_THROTTLES: Dict[str, int] = {}
_GLOBAL_LOCK = threading.RLock()

DEFAULT_REQUESTS_PER_SECOND: float = 0.4
DEFAULT_DELAY_SECONDS: float = 2.0
DEFAULT_JITTER_MIN: float = 0.5
DEFAULT_JITTER_MAX: float = 1.5
DEFAULT_COOLDOWN_SECONDS: float = 60.0
DEFAULT_COOLDOWN_SCHEDULE: List[float] = [60.0, 120.0, 300.0, 900.0, 1800.0]
MAX_COOLDOWN_SECONDS: float = 1800.0


class CircuitBreakerOpenError(Exception):
    """Raised when request permit is denied due to an active circuit breaker cooldown."""
    pass


def _get_store_lock(store_name: str) -> threading.RLock:
    clean_store = (store_name or "default").strip()
    with _GLOBAL_LOCK:
        if clean_store not in _STORE_LOCKS:
            _STORE_LOCKS[clean_store] = threading.RLock()
        return _STORE_LOCKS[clean_store]


def configure_store_rate_limits(
    store_name: str,
    requests_per_second: float = DEFAULT_REQUESTS_PER_SECOND,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    jitter_min_seconds: float = DEFAULT_JITTER_MIN,
    jitter_max_seconds: float = DEFAULT_JITTER_MAX,
    cooldown_schedule_seconds: Optional[List[float]] = None,
) -> None:
    """Configure rate limiting and escalating cooldown parameters for a store."""
    store = (store_name or "default").strip()
    schedule = [
        min(MAX_COOLDOWN_SECONDS, max(1.0, float(s)))
        for s in (cooldown_schedule_seconds or DEFAULT_COOLDOWN_SCHEDULE)
    ]
    if not schedule:
        schedule = list(DEFAULT_COOLDOWN_SCHEDULE)

    rps_val = DEFAULT_REQUESTS_PER_SECOND if requests_per_second is None else float(requests_per_second)
    delay_val = DEFAULT_DELAY_SECONDS if delay_seconds is None else float(delay_seconds)
    j_min = max(0.0, float(jitter_min_seconds))
    j_max = max(j_min, float(jitter_max_seconds))

    store_lock = _get_store_lock(store)
    with store_lock:
        _STORE_CONFIGS[store] = {
            "requests_per_second": max(0.01, rps_val),
            "delay_seconds": max(0.0, delay_val),
            "jitter_min_seconds": j_min,
            "jitter_max_seconds": j_max,
            "cooldown_schedule_seconds": schedule,
        }


def get_store_rate_limits(store_name: str) -> Tuple[float, float]:
    """Return (requests_per_second, delay_seconds) for a store."""
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        cfg = _STORE_CONFIGS.get(store) or _STORE_CONFIGS.get("default") or {}
        return (
            float(cfg.get("requests_per_second", DEFAULT_REQUESTS_PER_SECOND)),
            float(cfg.get("delay_seconds", DEFAULT_DELAY_SECONDS)),
        )


def _get_store_full_config(store_name: str) -> Dict[str, Any]:
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        cfg = _STORE_CONFIGS.get(store) or _STORE_CONFIGS.get("default") or {}
        return {
            "requests_per_second": float(cfg.get("requests_per_second", DEFAULT_REQUESTS_PER_SECOND)),
            "delay_seconds": float(cfg.get("delay_seconds", DEFAULT_DELAY_SECONDS)),
            "jitter_min_seconds": float(cfg.get("jitter_min_seconds", DEFAULT_JITTER_MIN)),
            "jitter_max_seconds": float(cfg.get("jitter_max_seconds", DEFAULT_JITTER_MAX)),
            "cooldown_schedule_seconds": list(cfg.get("cooldown_schedule_seconds", DEFAULT_COOLDOWN_SCHEDULE)),
        }


def parse_retry_after(
    header_value: Optional[Union[str, int, float]],
    default_cooldown: float = DEFAULT_COOLDOWN_SECONDS,
) -> float:
    """Parse Retry-After header (seconds or RFC 1123 HTTP-date) clamped to [1.0, MAX_COOLDOWN_SECONDS]."""
    base_default = DEFAULT_COOLDOWN_SECONDS if default_cooldown is None else float(default_cooldown)
    if header_value is None:
        return min(MAX_COOLDOWN_SECONDS, max(1.0, base_default))

    val = str(header_value).strip()
    if not val:
        return min(MAX_COOLDOWN_SECONDS, max(1.0, base_default))

    try:
        sec = float(val)
        return min(MAX_COOLDOWN_SECONDS, max(1.0, sec))
    except ValueError:
        pass

    try:
        parsed_tuple = email.utils.parsedate_tz(val)
        if parsed_tuple:
            target_ts = email.utils.mktime_tz(parsed_tuple)
            diff = target_ts - time.time()
            return min(MAX_COOLDOWN_SECONDS, max(1.0, diff))
    except Exception:
        pass

    return min(MAX_COOLDOWN_SECONDS, max(1.0, base_default))


def trip_circuit_breaker(
    store_name: str,
    cooldown_seconds: Optional[float] = None,
) -> float:
    """
    Trip the circuit breaker for a store.
    If cooldown_seconds is None, selects from the store's escalating cooldown schedule
    based on consecutive throttle count (e.g. 60 -> 120 -> 300 -> 900 -> 1800).
    Returns the epoch timestamp when the cooldown expires.
    """
    store = (store_name or "default").strip()
    cfg = _get_store_full_config(store)
    schedule = cfg["cooldown_schedule_seconds"]

    store_lock = _get_store_lock(store)
    with store_lock:
        if cooldown_seconds is None:
            curr = _CONSECUTIVE_THROTTLES.get(store, 0)
            idx = min(max(0, curr - 1), len(schedule) - 1) if curr > 0 else 0
            actual_cooldown = float(schedule[idx])
        else:
            actual_cooldown = min(MAX_COOLDOWN_SECONDS, max(0.001, float(cooldown_seconds)))

        now = time.time()
        expiry = now + actual_cooldown
        new_cooldown = max(_STORE_COOLDOWNS.get(store, 0.0), expiry)
        _STORE_COOLDOWNS[store] = new_cooldown
        _NEXT_AVAILABLE_TS[store] = max(_NEXT_AVAILABLE_TS.get(store, 0.0), new_cooldown)
        return new_cooldown


def record_throttle(
    store_name: str,
    threshold: int = 1,
    cooldown_seconds: Optional[float] = None,
) -> Tuple[bool, float]:
    """
    Record a rate-limit/block encounter for a store.
    Increments consecutive throttle count and trips the escalating circuit breaker
    when count >= threshold. Returns (tripped, cooldown_expiry_ts).
    """
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        curr = _CONSECUTIVE_THROTTLES.get(store, 0) + 1
        _CONSECUTIVE_THROTTLES[store] = curr
        if curr >= max(1, threshold):
            expiry = trip_circuit_breaker(store, cooldown_seconds)
            return True, expiry
        return False, 0.0


def record_success(store_name: str) -> None:
    """Reset consecutive throttle counter on a successful HTTP response."""
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        _CONSECUTIVE_THROTTLES[store] = 0


def reset_store_throttles(store_name: Optional[str] = None) -> None:
    """Reset consecutive throttle counter(s)."""
    with _GLOBAL_LOCK:
        if store_name:
            _CONSECUTIVE_THROTTLES[store_name.strip()] = 0
        else:
            _CONSECUTIVE_THROTTLES.clear()


def is_circuit_open(store_name: str) -> bool:
    """Return True if the store's circuit breaker is currently in cooldown."""
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        return _STORE_COOLDOWNS.get(store, 0.0) > time.time()


def get_cooldown_remaining(store_name: str) -> float:
    """Return remaining cooldown seconds (0.0 if closed)."""
    store = (store_name or "default").strip()
    store_lock = _get_store_lock(store)
    with store_lock:
        return max(0.0, _STORE_COOLDOWNS.get(store, 0.0) - time.time())


def acquire_permit(
    store_name: str,
    requests_per_second: Optional[float] = None,
    delay_seconds: Optional[float] = None,
    fail_on_circuit_open: bool = True,
    apply_jitter: bool = True,
) -> float:
    """
    Thread-safe permit acquisition with polite pacing and jitter.
    Fails fast with CircuitBreakerOpenError if the circuit breaker is open.
    Returns actual seconds slept.
    """
    store = (store_name or "default").strip()
    cfg = _get_store_full_config(store)
    store_lock = _get_store_lock(store)

    with store_lock:
        now = time.time()
        cooldown_end = _STORE_COOLDOWNS.get(store, 0.0)
        if cooldown_end > now:
            if fail_on_circuit_open:
                rem = cooldown_end - now
                raise CircuitBreakerOpenError(
                    f"Circuit breaker open for '{store}' ({rem:.1f}s cooldown remaining)"
                )
            return 0.0

        rps_val = float(requests_per_second) if requests_per_second is not None else cfg["requests_per_second"]
        delay_val = float(delay_seconds) if delay_seconds is not None else cfg["delay_seconds"]
        jitter = (
            random.uniform(cfg["jitter_min_seconds"], cfg["jitter_max_seconds"])
            if apply_jitter and cfg["jitter_max_seconds"] > 0
            else 0.0
        )
        min_interval = max(delay_val, 1.0 / rps_val if rps_val > 0 else 0.0) + jitter

        prev_next = _NEXT_AVAILABLE_TS.get(store, 0.0)
        scheduled_slot = max(now, prev_next)
        _NEXT_AVAILABLE_TS[store] = scheduled_slot + min_interval
        sleep_duration = scheduled_slot - now

    if sleep_duration > 0:
        time.sleep(min(sleep_duration, 10.0))
        return min(sleep_duration, 10.0)
    return 0.0


def create_store_limiter(store_name: str) -> Dict[str, Any]:
    """Create a pure-functional closure bundle scoped to a single store."""
    store = (store_name or "default").strip()

    return {
        "store": store,
        "acquire_permit": lambda rps=None, delay=None, fail_on_circuit_open=True, apply_jitter=True: acquire_permit(
            store,
            requests_per_second=rps,
            delay_seconds=delay,
            fail_on_circuit_open=fail_on_circuit_open,
            apply_jitter=apply_jitter,
        ),
        "trip_circuit_breaker": lambda cooldown_seconds=None: trip_circuit_breaker(store, cooldown_seconds),
        "record_throttle": lambda threshold=1, cooldown_seconds=None: record_throttle(
            store, threshold=threshold, cooldown_seconds=cooldown_seconds
        ),
        "record_success": lambda: record_success(store),
        "reset_throttles": lambda: reset_store_throttles(store),
        "is_circuit_open": lambda: is_circuit_open(store),
        "get_cooldown_remaining": lambda: get_cooldown_remaining(store),
        "configure": lambda rps=DEFAULT_REQUESTS_PER_SECOND, delay=DEFAULT_DELAY_SECONDS, j_min=DEFAULT_JITTER_MIN, j_max=DEFAULT_JITTER_MAX, schedule=None: configure_store_rate_limits(
            store,
            requests_per_second=rps,
            delay_seconds=delay,
            jitter_min_seconds=j_min,
            jitter_max_seconds=j_max,
            cooldown_schedule_seconds=schedule,
        ),
        "get_limits": lambda: get_store_rate_limits(store),
    }


def reset_rate_limiter(store_name: Optional[str] = None) -> None:
    """Clear rate limiter and circuit breaker state (useful for unit tests)."""
    with _GLOBAL_LOCK:
        if store_name:
            store = store_name.strip()
            _STORE_COOLDOWNS.pop(store, None)
            _NEXT_AVAILABLE_TS.pop(store, None)
            _STORE_CONFIGS.pop(store, None)
            _STORE_LOCKS.pop(store, None)
            _CONSECUTIVE_THROTTLES.pop(store, None)
        else:
            _STORE_COOLDOWNS.clear()
            _NEXT_AVAILABLE_TS.clear()
            _STORE_CONFIGS.clear()
            _STORE_LOCKS.clear()
            _CONSECUTIVE_THROTTLES.clear()
