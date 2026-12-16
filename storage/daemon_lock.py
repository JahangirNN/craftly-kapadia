"""
Daemon Process Singleton Lock & Lifecycle Utilities
Implements OS-level non-blocking file locking and craftly-kapadia-scoped orphan cleanup.
Pure functions only, zero classes (ADR 0005, ADR 0008, ADR 0009).
"""
import os
import re
import signal
import subprocess
import sys
import time
from typing import BinaryIO, List, Optional, Tuple

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

DEFAULT_PID_PATH: str = os.path.join("storage", "daemon.pid")
LOCK_BYTE_OFFSET: int = 1024
_PROJECT_SLUG: str = "craftly-kapadia"


def read_active_daemon_pid(pid_path: str = DEFAULT_PID_PATH) -> Optional[int]:
    """
    Read the active daemon PID using unbuffered I/O from byte offset 0
    to avoid contention with the byte-range lock at offset 1024 on Windows.
    """
    if not os.path.exists(pid_path):
        return None
    try:
        fd = os.open(pid_path, os.O_RDONLY)
        try:
            raw = os.read(fd, 64)
            val = raw.decode("utf-8", errors="ignore").strip()
            tokens = val.split()
            if tokens and tokens[0].isdigit():
                return int(tokens[0])
            return None
        finally:
            os.close(fd)
    except Exception:
        return None


def is_pid_alive(pid: int) -> bool:
    """Check whether a PID is currently running (cross-platform Windows + POSIX)."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True

    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes
            kernel32 = ctypes.windll.kernel32
            process_query_limited_info = 0x1000
            still_active = 259
            handle = kernel32.OpenProcess(process_query_limited_info, False, pid)
            if not handle:
                return kernel32.GetLastError() == 5
            try:
                exit_code = ctypes.wintypes.DWORD()
                success = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                if not success:
                    return False
                return exit_code.value == still_active
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            pass

    try:
        os.kill(pid, 0)
        return True
    except OSError as err:
        winerr = getattr(err, "winerror", None)
        errno = getattr(err, "errno", None)
        if winerr == 87 or errno == 3:
            return False
        if winerr == 5 or errno == 1:
            return True
        return False


def terminate_pid(pid: int) -> bool:
    """Terminate a process cleanly by PID (SIGTERM / TerminateProcess, then taskkill/SIGKILL)."""
    if not is_pid_alive(pid):
        return False
    try:
        if sys.platform == "win32":
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                h = kernel32.OpenProcess(1, False, pid)
                if h:
                    kernel32.TerminateProcess(h, 1)
                    kernel32.CloseHandle(h)
            except Exception:
                pass
            time.sleep(0.1)
            if is_pid_alive(pid):
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
            time.sleep(0.1)
            if is_pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
        return not is_pid_alive(pid)
    except Exception:
        return False


def is_daemon_locked(pid_path: str = DEFAULT_PID_PATH) -> bool:
    """Non-destructively probe whether another process holds the lock on pid_path."""
    if not os.path.exists(pid_path):
        return False
    try:
        f = open(pid_path, "a+b")
        try:
            if sys.platform == "win32":
                f.seek(LOCK_BYTE_OFFSET)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                f.seek(LOCK_BYTE_OFFSET)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                return False
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                return False
        finally:
            f.close()
    except (OSError, PermissionError, IOError):
        return True


def get_process_uptime_seconds(pid: int) -> float:
    """Return process uptime in seconds on Windows or POSIX."""
    if pid <= 0:
        return 0.0
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes
            kernel32 = ctypes.windll.kernel32
            h = kernel32.OpenProcess(0x1000, False, pid)
            if h:
                try:
                    creation = ctypes.wintypes.FILETIME()
                    exit_t = ctypes.wintypes.FILETIME()
                    kernel_t = ctypes.wintypes.FILETIME()
                    user_t = ctypes.wintypes.FILETIME()
                    if kernel32.GetProcessTimes(
                        h,
                        ctypes.byref(creation),
                        ctypes.byref(exit_t),
                        ctypes.byref(kernel_t),
                        ctypes.byref(user_t),
                    ):
                        ft = (creation.dwHighDateTime << 32) + creation.dwLowDateTime
                        created_epoch = (ft - 116444736000000000) / 10000000.0
                        return max(0.0, time.time() - created_epoch)
                finally:
                    kernel32.CloseHandle(h)
        except Exception:
            pass
        return 0.0
    else:
        try:
            stat_path = f"/proc/{pid}/stat"
            if os.path.exists(stat_path):
                with open(stat_path, "r", encoding="utf-8") as f:
                    fields = f.read().split()
                if len(fields) > 21:
                    clk_tck = os.sysconf("SC_CLK_TCK")
                    starttime_ticks = int(fields[21])
                    with open("/proc/uptime", "r", encoding="utf-8") as uf:
                        system_uptime = float(uf.read().split()[0])
                    return max(0.0, system_uptime - (starttime_ticks / clk_tck))
        except Exception:
            pass
        return 0.0


def _extract_pid_file_arg(cmd: str) -> Optional[str]:
    m = re.search(r'--pid-file(?:\s+|=)(?:"([^"]+)"|\'([^\']+)\'|([^\s]+))', cmd, re.IGNORECASE)
    if m:
        return m.group(1) or m.group(2) or m.group(3)
    return None


def terminate_orphan_daemons(
    current_pid: Optional[int] = None,
    pid_path: str = DEFAULT_PID_PATH,
) -> int:
    """
    Scan and terminate orphaned craftly-kapadia run_freshner_daemon processes.
    Strictly scoped to craftly-kapadia / target pid_path so other projects' daemons are never touched.
    """
    curr = current_pid or os.getpid()
    terminated = 0

    active_pid: Optional[int] = None
    if is_daemon_locked(pid_path):
        active_pid = read_active_daemon_pid(pid_path)
        if active_pid is None:
            for _ in range(5):
                time.sleep(0.02)
                active_pid = read_active_daemon_pid(pid_path)
                if active_pid is not None:
                    break
        if active_pid is None:
            return 0

    if not is_daemon_locked(pid_path):
        stale_pid = read_active_daemon_pid(pid_path)
        if stale_pid and stale_pid != curr and is_pid_alive(stale_pid):
            if terminate_pid(stale_pid):
                terminated += 1
        if os.path.exists(pid_path):
            try:
                os.remove(pid_path)
            except Exception:
                pass

    ppid = os.getppid() if hasattr(os, "getppid") else -1
    target_pid_norm = os.path.normpath(os.path.abspath(pid_path)).lower()
    default_pid_norm = os.path.normpath(os.path.abspath(DEFAULT_PID_PATH)).lower()

    candidates: List[Tuple[int, str]] = []
    if sys.platform == "win32":
        try:
            cmd = [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f'Get-CimInstance Win32_Process | Where-Object {{ $_.Name -like "*python*" -and $_.CommandLine -like "*run_freshner_daemon*" -and $_.ProcessId -ne {curr} }} | ForEach-Object {{ "$($_.ProcessId)|$($_.CommandLine)" }}',
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            for line in res.stdout.strip().splitlines():
                if "|" not in line:
                    continue
                pid_str, cmdline = line.split("|", 1)
                if pid_str.strip().isdigit():
                    candidates.append((int(pid_str.strip()), cmdline.strip()))
        except Exception:
            pass
    else:
        try:
            res = subprocess.run(["pgrep", "-af", "run_freshner_daemon"], capture_output=True, text=True, timeout=5)
            for line in res.stdout.strip().splitlines():
                parts = line.strip().split(None, 1)
                if parts and parts[0].isdigit():
                    candidates.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
        except Exception:
            pass

    for opid, cmdline in candidates:
        if opid == curr or (active_pid is not None and opid == active_pid) or opid == ppid:
            continue

        cmd_lower = (cmdline or "").lower()
        specified_pid_file = _extract_pid_file_arg(cmdline) if cmdline else None
        matches_pid_file = (
            specified_pid_file is not None
            and os.path.normpath(os.path.abspath(specified_pid_file)).lower() == target_pid_norm
        )

        # Strict isolation: require craftly-kapadia in cmdline OR exact pid_path match
        if _PROJECT_SLUG not in cmd_lower and not matches_pid_file:
            continue

        if specified_pid_file and not matches_pid_file:
            continue
        if not specified_pid_file and target_pid_norm != default_pid_norm:
            continue

        if get_process_uptime_seconds(opid) < 30.0:
            continue

        if is_pid_alive(opid) and terminate_pid(opid):
            terminated += 1

    return terminated


def acquire_daemon_lock(
    pid_path: str = DEFAULT_PID_PATH,
) -> Tuple[bool, Optional[BinaryIO], Optional[int]]:
    """Acquire non-blocking exclusive OS file lock on pid_path and write current PID at offset 0."""
    abs_dir = os.path.dirname(os.path.abspath(pid_path))
    if abs_dir:
        os.makedirs(abs_dir, exist_ok=True)

    existing_pid = read_active_daemon_pid(pid_path)
    f: Optional[BinaryIO] = None
    try:
        f = open(pid_path, "a+b")
        if sys.platform == "win32":
            f.seek(LOCK_BYTE_OFFSET)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        f.seek(0)
        f.truncate(0)
        f.write(f"{os.getpid()}\n".encode("utf-8"))
        f.flush()
        return True, f, os.getpid()
    except (OSError, PermissionError, IOError):
        if f is not None:
            try:
                f.close()
            except Exception:
                pass
        active_pid = read_active_daemon_pid(pid_path) or existing_pid
        if active_pid is None:
            for _ in range(5):
                time.sleep(0.02)
                active_pid = read_active_daemon_pid(pid_path)
                if active_pid is not None:
                    break
        return False, None, active_pid or existing_pid


def release_daemon_lock(
    lock_file: Optional[BinaryIO],
    pid_path: str = DEFAULT_PID_PATH,
) -> None:
    """Release OS file lock, close file handle, and remove PID file."""
    if lock_file is not None:
        try:
            if sys.platform == "win32":
                lock_file.seek(LOCK_BYTE_OFFSET)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            lock_file.close()
        except Exception:
            pass

    if os.path.exists(pid_path):
        try:
            os.remove(pid_path)
        except Exception:
            pass
