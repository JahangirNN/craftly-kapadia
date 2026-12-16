"""
1-Command Viewer Export, Build & GitHub Pages Publisher
Exports static catalog JSON, builds frontend bundle, and optionally pushes
updated frontend/public/data/ snapshots to GitHub using .env credentials.
Pure functions only, zero classes.
"""
import os
import shutil
import subprocess
import sys
import time
from typing import Dict, Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.export_viewer_data import export_catalog_for_viewer
from storage.logger import init_logger, log_error, log_info, log_success, log_warning

MINGIT_FALLBACK: str = r"C:\workspace\dropship-scraper-portable-20260905\tools\mingit\cmd\git.exe"


def _resolve_git_exe() -> Optional[str]:
    git_cmd = shutil.which("git")
    if git_cmd:
        return git_cmd
    if os.path.exists(MINGIT_FALLBACK):
        return MINGIT_FALLBACK
    return None


def _load_env_map(project_root: str) -> Dict[str, str]:
    env_path = os.path.join(project_root, ".env")
    env_map: Dict[str, str] = {}
    if not os.path.exists(env_path):
        return env_map
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                k, v = stripped.split("=", 1)
                env_map[k.strip()] = v.strip()
    except Exception:
        pass
    return env_map


def push_viewer_data_to_github(
    project_root: str = _ROOT,
    commit_msg: Optional[str] = None,
) -> bool:
    """
    Stage frontend/public/data/{catalog.json,meta.json}, commit if changed,
    and push ephemerally to origin/main using GITHUB_TOKEN from .env (never persisted to .git/config).
    """
    init_logger()
    git_exe = _resolve_git_exe()
    if not git_exe:
        log_warning("Git executable not found; skipping GitHub Pages push.")
        return False

    env_map = _load_env_map(project_root)
    token = env_map.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    username = env_map.get("GITHUB_USERNAME", "JahangirNN")
    repo = env_map.get("GITHUB_REPO", "craftly-kapadia")
    if not token:
        log_warning("GITHUB_TOKEN missing in .env/environment; skipping GitHub Pages push.")
        return False

    targets = ["frontend/public/data/catalog.json", "frontend/public/data/meta.json"]
    existing_targets = [t for t in targets if os.path.exists(os.path.join(project_root, t))]
    if not existing_targets:
        log_warning("No exported viewer data files found to stage.")
        return False

    add_res = subprocess.run(
        [git_exe, "add", *existing_targets],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    if add_res.returncode != 0:
        log_error(f"git add failed: {add_res.stderr.strip()}")
        return False

    diff_res = subprocess.run(
        [git_exe, "diff", "--cached", "--quiet"],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    if diff_res.returncode == 0:
        log_info("No catalog viewer changes to commit/push.")
        return True

    msg = commit_msg or f"chore(catalog): sync viewer snapshot ({time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())})"
    commit_res = subprocess.run(
        [git_exe, "commit", "-m", msg],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    if commit_res.returncode != 0:
        log_error(f"git commit failed: {commit_res.stderr.strip()} {commit_res.stdout.strip()}")
        return False

    push_url = f"https://x-access-token:{token}@github.com/{username}/{repo}.git"
    push_res = subprocess.run(
        [git_exe, "-c", "credential.helper=", "push", push_url, "main"],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    safe_err = (push_res.stderr or "").replace(token, "***REDACTED***")
    safe_out = (push_res.stdout or "").replace(token, "***REDACTED***")
    if push_res.returncode != 0:
        log_error(f"git push failed: {safe_err.strip()} {safe_out.strip()}")
        return False

    log_success(f"Pushed updated viewer snapshot to {username}/{repo} (main).")
    return True


def publish_viewer_bundle(
    db_dir: str = "storage/db",
    frontend_dir: str = "frontend",
) -> int:
    """Export static catalog JSON and execute `npm run build` in frontend/."""
    init_logger()
    output_data_dir = os.path.join(frontend_dir, "public", "data")
    export_catalog_for_viewer(db_dir=db_dir, output_dir=output_data_dir)

    npm_cmd = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm_cmd:
        log_error("npm executable not found on PATH.")
        return 1

    node_modules = os.path.join(frontend_dir, "node_modules")
    if not os.path.exists(node_modules):
        log_info("Installing frontend dependencies...")
        install_res = subprocess.run([npm_cmd, "install"], cwd=frontend_dir, check=False)
        if install_res.returncode != 0:
            log_error("npm install failed.")
            return install_res.returncode

    log_info("Building Vite viewer bundle...")
    build_res = subprocess.run([npm_cmd, "run", "build"], cwd=frontend_dir, check=False)
    if build_res.returncode != 0:
        log_error("npm run build failed.")
        return build_res.returncode

    dist_index = os.path.join(frontend_dir, "dist", "index.html")
    dist_catalog = os.path.join(frontend_dir, "dist", "data", "catalog.json")
    if os.path.exists(dist_index) and os.path.exists(dist_catalog):
        log_success(f"Viewer bundle ready at {os.path.join(frontend_dir, 'dist')}")
        return 0

    log_error("Build finished but expected dist artifacts are missing.")
    return 1


if __name__ == "__main__":
    sys.exit(publish_viewer_bundle())
