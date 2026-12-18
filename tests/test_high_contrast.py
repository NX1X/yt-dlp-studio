"""Tests for the high contrast theme: contrast ratios, config values and style sheet."""

import pytest

from src.models.app_config import TEXT_SCALES, AppConfig
from src.ui.theme import ModernTheme, ThemeMode, palette_name

HC = ModernTheme.COLORS["high_contrast"]


def luminance(color: str) -> float:
    """Relative luminance of a #rrggbb color (WCAG 2.x)."""
    channels = []
    for i in (1, 3, 5):
        value = int(color[i : i + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (foreground token, background token) pairs of text that must reach 7:1 (WCAG AAA).
TEXT_PAIRS = [
    ("text_primary", "bg_primary"),
    ("text_primary", "bg_secondary"),
    ("text_primary", "bg_tertiary"),
    ("text_primary", "bg_hover"),
    ("text_secondary", "bg_primary"),
    ("text_secondary", "bg_secondary"),
    ("text_disabled", "bg_primary"),
    ("text_disabled", "bg_secondary"),
    ("text_on_accent", "accent_primary"),
    ("text_on_accent", "accent_hover"),
    ("text_on_accent", "accent_pressed"),
    ("text_on_success", "success_bg"),
    ("accent_text", "bg_primary"),
    ("link", "bg_primary"),
    ("success", "bg_primary"),
    ("error", "bg_primary"),
    ("warning", "bg_primary"),
    ("status_running", "bg_primary"),
    ("log_info", "bg_primary"),
    ("text_primary", "danger_bg"),
    ("text_primary", "danger_hover"),
    ("progress_text", "progress_track"),
    ("progress_text", "progress_chunk"),
    ("progress_text", "progress_error"),
    ("progress_text", "progress_success"),
]

# Borders, focus and the progress chunk need 3:1 against what they touch.
NON_TEXT_PAIRS = [
    ("border_input", "bg_primary"),
    ("border", "bg_primary"),
    ("border_focus", "bg_primary"),
    ("border_focus", "bg_secondary"),
    ("scrollbar", "bg_primary"),
    ("accent_primary", "bg_primary"),
    ("status_running", "progress_track"),
    ("error", "progress_track"),
    ("success", "progress_track"),
]


@pytest.mark.parametrize(("fg", "bg"), TEXT_PAIRS)
def test_text_pairs_reach_aaa(fg, bg):
    assert contrast(HC[fg], HC[bg]) >= 7.0, f"{fg} on {bg}: {contrast(HC[fg], HC[bg]):.2f}"


@pytest.mark.parametrize(("fg", "bg"), NON_TEXT_PAIRS)
def test_borders_and_focus_reach_3_to_1(fg, bg):
    assert contrast(HC[fg], HC[bg]) >= 3.0, f"{fg} on {bg}: {contrast(HC[fg], HC[bg]):.2f}"


def test_disabled_text_differs_from_normal_text():
    assert HC["text_disabled"] != HC["text_secondary"]
    assert contrast(HC["text_disabled"], HC["text_primary"]) > 1.5


def test_status_colors_differ_from_each_other():
    colors = {HC["success"], HC["error"], HC["warning"], HC["status_running"]}
    assert len(colors) == 4


def test_the_palette_has_the_same_tokens_as_the_other_themes():
    assert set(HC) == set(ModernTheme.COLORS["dark"]) == set(ModernTheme.COLORS["light"])


def test_the_theme_value_is_saved_and_kept():
    assert AppConfig(output_directory="x", theme="high_contrast").theme == "high_contrast"
    assert ThemeMode.from_value("high_contrast") is ThemeMode.HIGH_CONTRAST


@pytest.mark.parametrize("value", ["dark", "light"])
def test_older_values_keep_their_theme(value):
    assert ThemeMode.from_value(value).value == value


@pytest.mark.parametrize("value", ["", "High contrast", "blue", None, 5, "auto"])
def test_an_unknown_value_falls_back_to_dark(value):
    assert ThemeMode.from_value(value) is ThemeMode.DARK


def test_the_palette_name_and_colors_follow_the_mode():
    assert palette_name(ThemeMode.HIGH_CONTRAST) == "high_contrast"
    assert palette_name(ThemeMode.AUTO) == "dark"
    assert ModernTheme.colors_for(ThemeMode.HIGH_CONTRAST) is HC


@pytest.mark.parametrize("scale", TEXT_SCALES)
def test_the_style_sheet_builds_at_every_text_size(scale):
    sheet = ModernTheme.get_stylesheet(ThemeMode.HIGH_CONTRAST, scale)
    assert "HIGH CONTRAST" in sheet
    assert HC["border_focus"] in sheet
    assert f"font-size: {round(10 * scale / 100, 1):g}pt" in sheet


def test_the_other_themes_have_no_high_contrast_rules():
    assert "HIGH CONTRAST" not in ModernTheme.get_stylesheet(ThemeMode.DARK)
    assert "HIGH CONTRAST" not in ModernTheme.get_stylesheet(ThemeMode.LIGHT)


def test_the_palette_is_built():
    palette = ModernTheme.palette(ThemeMode.HIGH_CONTRAST)
    assert palette.window().color().name() == HC["bg_primary"]
    assert palette.text().color().name() == HC["text_primary"]


def test_the_icons_for_the_theme_exist():
    from src.ui.theme import ICON_DIR

    for name in ("check", "chevron-down", "chevron-up", "chevron-down-disabled", "chevron-up-disabled"):
        stem = name.replace("-disabled", "")
        suffix = "-disabled" if name.endswith("-disabled") else ""
        assert (ICON_DIR / f"{stem}-high_contrast{suffix}.png").exists(), name


def test_the_settings_combo_offers_the_theme(qtbot, tmp_path):
    from src.backend.config_manager import ConfigManager
    from src.ui.settings_tab import SettingsTab

    config = ConfigManager(config_path=tmp_path / "c.json")
    config.load_config()
    config.update_config(theme="high_contrast")
    tab = SettingsTab(config)
    qtbot.addWidget(tab)
    values = [tab.theme_combo.itemData(i) for i in range(tab.theme_combo.count())]
    assert values == ["dark", "light", "high_contrast"]
    assert tab.theme_combo.currentData() == "high_contrast"
    tab._toggle_theme()
    assert tab.theme_combo.currentData() == "light"
