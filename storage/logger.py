"""
Centralized Structured Logging Module
Dual-sink Loguru logger (logs/freshner.log + logs/errors.log + console)
with graceful stdlib logging fallback. Pure functions only, zero classes.
"""
import os
import sys
from typing import Any, Optional

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_INITIALIZED: bool = False

try:
    from loguru import logger as _loguru_logger
    _HAS_LOGURU: bool = True
except ImportError:
    _loguru_logger = None
    _HAS_LOGURU = False
    import logging as _std_logging
    import logging.handlers as _std_logging_handlers

_PROJECT_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def init_logger(
    log_dir: str = "logs",
    general_log_name: str = "freshner.log",
    error_log_name: str = "errors.log",
    rotation_general: str = "20 MB",
    rotation_error: str = "10 MB",
    retention_general: str = "14 days",
    retention_error: str = "30 days",
    console_level: str = "INFO",
) -> None:
    """Initialize dual-sink logging cleanly (idempotent)."""
    global _INITIALIZED
    if _INITIALIZED:
        return

    full_log_dir = os.path.join(_PROJECT_ROOT, log_dir) if not os.path.isabs(log_dir) else log_dir
    os.makedirs(full_log_dir, exist_ok=True)
    general_log_path = os.path.join(full_log_dir, general_log_name)
    error_log_path = os.path.join(full_log_dir, error_log_name)

    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.remove()
        console_fmt = (
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{line}</cyan> - "
            "<level>{message}</level>"
        )
        _loguru_logger.add(
            sys.stdout,
            format=console_fmt,
            level=console_level,
            colorize=True,
            enqueue=True,
        )

        file_fmt = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{line} - {message}"
        _loguru_logger.add(
            general_log_path,
            format=file_fmt,
            level="INFO",
            rotation=rotation_general,
            retention=retention_general,
            compression="gz",
            encoding="utf-8",
            enqueue=True,
        )

        error_fmt = (
            "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{line} - {message}\n"
            "{exception}"
        )
        _loguru_logger.add(
            error_log_path,
            format=error_fmt,
            level="ERROR",
            rotation=rotation_error,
            retention=retention_error,
            compression="gz",
            encoding="utf-8",
            backtrace=True,
            diagnose=True,
            enqueue=True,
        )
    else:
        root = _std_logging.getLogger("justcraftit")
        root.setLevel(_std_logging.DEBUG)
        formatter = _std_logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d - %(message)s"
        )

        sh = _std_logging.StreamHandler(sys.stdout)
        sh.setLevel(getattr(_std_logging, console_level.upper(), _std_logging.INFO))
        sh.setFormatter(formatter)
        root.addHandler(sh)

        fh_gen = _std_logging_handlers.RotatingFileHandler(
            general_log_path, maxBytes=20 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        fh_gen.setLevel(_std_logging.INFO)
        fh_gen.setFormatter(formatter)
        root.addHandler(fh_gen)

        fh_err = _std_logging_handlers.RotatingFileHandler(
            error_log_path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        fh_err.setLevel(_std_logging.ERROR)
        fh_err.setFormatter(formatter)
        root.addHandler(fh_err)

    _INITIALIZED = True


def log_debug(message: str, **kwargs: Any) -> None:
    """Log debug message."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.opt(depth=1).debug(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").debug(message)


def log_info(message: str, **kwargs: Any) -> None:
    """Log informational message."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.opt(depth=1).info(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").info(message)


def log_success(message: str, **kwargs: Any) -> None:
    """Log success message."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.opt(depth=1).success(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").info(f"[SUCCESS] {message}")


def log_warning(message: str, **kwargs: Any) -> None:
    """Log warning message."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.opt(depth=1).warning(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").warning(message)


def log_error(message: str, exc: Optional[BaseException] = None, **kwargs: Any) -> None:
    """Log error message with optional exception."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        if exc is not None:
            _loguru_logger.opt(depth=1, exception=exc).error(message, **kwargs)
        else:
            _loguru_logger.opt(depth=1).error(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").error(message, exc_info=exc)


def log_critical(message: str, exc: Optional[BaseException] = None, **kwargs: Any) -> None:
    """Log critical error message."""
    if not _INITIALIZED:
        init_logger()
    if _HAS_LOGURU and _loguru_logger is not None:
        if exc is not None:
            _loguru_logger.opt(depth=1, exception=exc).critical(message, **kwargs)
        else:
            _loguru_logger.opt(depth=1).critical(message, **kwargs)
    else:
        _std_logging.getLogger("justcraftit").critical(message, exc_info=exc)


def log_delta(action: str, handle: str, details: str) -> None:
    """Log a price or stock delta event."""
    if not _INITIALIZED:
        init_logger()
    msg = f"[DELTA:{action.upper()}] {handle} -> {details}"
    if _HAS_LOGURU and _loguru_logger is not None:
        _loguru_logger.opt(depth=1).info(msg)
    else:
        _std_logging.getLogger("justcraftit").info(msg)
