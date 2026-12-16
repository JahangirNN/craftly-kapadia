"""
1-Command Viewer Export & Vite Build Script
Runs export_viewer_data.py and builds the React + Vite frontend bundle.
Pure functions only, zero classes.
"""
import os
import shutil
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.export_viewer_data import export_catalog_for_viewer
from storage.logger import init_logger, log_error, log_info, log_success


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
