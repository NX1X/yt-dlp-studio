"""Root conftest.py for YT-DLP Studio test suite."""

import os
import sys
from pathlib import Path

# Ensure src is importable
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "src"))

# Headless Qt for CI
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Keep the test run away from the real app data folder. The app finds its
# data folder (config, history, queue, log) from APPDATA on Windows and from
# the home folder on Linux when src.utils.constants is first imported, so
# both point at a throwaway folder before any test module imports the app.
# Without this, every test run wrote to the real log file in
# ~/.config/YT-DLP Studio, and some tests could touch the real history.
import tempfile  # noqa: E402

_TEST_HOME = Path(tempfile.mkdtemp(prefix="ytdlp-studio-tests-"))
REAL_HOME = Path.home()
os.environ["HOME"] = str(_TEST_HOME)
os.environ["USERPROFILE"] = str(_TEST_HOME)
os.environ["APPDATA"] = str(_TEST_HOME / "AppData" / "Roaming")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_download_preferences():
    """Start every test with the default advanced download settings.

    ConfigManager publishes the settings to a module-level value; a test
    that saves a proxy or cookies must not leak them into the next test.
    """
    from src.backend import download_preferences

    download_preferences.set_download_preferences(download_preferences.DownloadPreferences())
    yield
    download_preferences.set_download_preferences(download_preferences.DownloadPreferences())
