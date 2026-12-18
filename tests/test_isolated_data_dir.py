"""The test run must never use the real app data folder of the person running it."""

from conftest import REAL_HOME
from src.utils import constants


def test_app_data_dir_is_not_under_the_real_home():
    assert not constants.APP_DATA_DIR.is_relative_to(REAL_HOME)


def test_log_file_is_not_under_the_real_home():
    assert not constants.LOG_PATH.is_relative_to(REAL_HOME)
