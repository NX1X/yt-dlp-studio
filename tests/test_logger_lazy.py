"""Importing app modules must not write into the app data folder.

The checks run in a subprocess with HOME, APPDATA and XDG_CONFIG_HOME
pointing at a temp folder, so nothing can reach the real home folder.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

IMPORT_CODE = """
import importlib.util
import src.utils.constants, src.utils.logger, src.ui.theme, src.backend.yt_dlp_wrapper
import src.app, src.utils.crash_handler
spec = importlib.util.spec_from_file_location("gen", "scripts/generate_theme_icons.py")
importlib.util.module_from_spec(spec)
"""

START_CODE = """
from src.utils.constants import LOG_PATH
from src.utils.logger import get_logger, setup_logging
assert not LOG_PATH.exists()
get_logger().info("before setup")
assert not LOG_PATH.exists()
setup_logging()
setup_logging()
get_logger().info("marker-line-after-setup")
for handler in get_logger().handlers:
    handler.flush()
print(LOG_PATH)
"""


def _run(code: str, home: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / "AppData" / "Roaming"),
        XDG_CONFIG_HOME=str(home / ".config"),
        QT_QPA_PLATFORM="offscreen",
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_importing_app_modules_writes_nothing(tmp_path):
    result = _run(IMPORT_CODE, tmp_path)
    assert result.returncode == 0, result.stderr
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
    assert not (tmp_path / ".config" / "YT-DLP Studio").exists()
    assert not (tmp_path / "AppData" / "Roaming" / "YT-DLP Studio").exists()


def test_setup_logging_creates_and_writes_log_file(tmp_path):
    result = _run(START_CODE, tmp_path)
    assert result.returncode == 0, result.stderr
    log_path = Path(result.stdout.strip().splitlines()[-1])
    assert tmp_path in log_path.parents
    text = log_path.read_text(encoding="utf-8")
    assert "Logger initialized" in text
    assert "marker-line-after-setup" in text
    assert "before setup" not in text
