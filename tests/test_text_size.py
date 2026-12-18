"""Tests for the text size setting: config default and checks, font and style sheet."""

import pytest
from PySide6.QtWidgets import QApplication

from src.models.app_config import TEXT_SCALES, AppConfig
from src.ui.theme import ModernTheme, ThemeManager, ThemeMode, scale_stylesheet


def test_default_is_100():
    assert AppConfig(output_directory="x").text_scale == 100


def test_a_config_without_the_key_keeps_100():
    assert AppConfig.from_dict({"output_directory": "x"}).text_scale == 100


@pytest.mark.parametrize("value", [0, 99, 200, -5, "130", None, True, [115]])
def test_a_bad_value_becomes_100_and_keeps_other_settings(value):
    config = AppConfig(output_directory="x", text_scale=value, theme="light")
    assert config.text_scale == 100
    assert config.theme == "light"


@pytest.mark.parametrize("value", TEXT_SCALES)
def test_allowed_values_stay(value):
    assert AppConfig(output_directory="x", text_scale=value).text_scale == value


def test_scale_100_leaves_the_style_sheet_alone():
    sheet = ModernTheme.get_stylesheet(ThemeMode.DARK)
    assert scale_stylesheet(sheet, 100) == sheet


def test_scale_changes_font_sizes_and_large_minimums_only():
    sheet = "a { font-size: 10pt; min-height: 20px; } b { min-height: 8px; min-height: 0px; width: 10px; }"
    out = scale_stylesheet(sheet, 150)
    assert "font-size: 15pt" in out
    assert "min-height: 30px" in out
    assert "min-height: 8px" in out
    assert "min-height: 0px" in out
    assert "width: 10px" in out


@pytest.mark.parametrize("mode", [ThemeMode.DARK, ThemeMode.LIGHT])
def test_real_style_sheet_scales(mode):
    assert "font-size: 15pt" in ModernTheme.get_stylesheet(mode, 150)
    assert "font-size: 10pt" in ModernTheme.get_stylesheet(mode, 100)


def test_setting_the_scale_scales_the_application_font(qtbot):
    app = QApplication.instance()
    original = app.font()
    manager = ThemeManager()
    try:
        base = app.font().pointSizeF()
        manager.set_text_scale(150)
        assert app.font().pointSizeF() == pytest.approx(base * 1.5)
        assert "font-size: 15pt" in app.styleSheet()
        manager.set_text_scale(100)
        assert app.font().pointSizeF() == pytest.approx(base)
    finally:
        app.setFont(original)
        app.setStyleSheet("")


def test_an_unknown_scale_falls_back_to_100(qtbot):
    app = QApplication.instance()
    original = app.font()
    manager = ThemeManager()
    try:
        manager.set_text_scale(77)
        assert manager.text_scale == 100
    finally:
        app.setFont(original)
        app.setStyleSheet("")
