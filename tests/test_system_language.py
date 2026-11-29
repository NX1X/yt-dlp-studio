"""System language detection without locale.getdefaultlocale (removed in Python 3.15)."""

import locale

import pytest

import src.utils.translations as tr_module

ENV_VARS = ("LC_ALL", "LC_CTYPE", "LANG", "LANGUAGE")


@pytest.fixture
def clean_env(monkeypatch):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(locale, "getlocale", lambda *a, **k: (None, None))
    monkeypatch.setattr(tr_module, "_windows_ui_locale", lambda: None)
    return monkeypatch


def test_lc_all_wins(clean_env):
    clean_env.setenv("LANG", "en_US.UTF-8")
    clean_env.setenv("LC_ALL", "he_IL.UTF-8")
    assert tr_module._system_locale_name() == "he_IL"


def test_lang_with_modifier(clean_env):
    clean_env.setenv("LANG", "de_DE.UTF-8@euro")
    assert tr_module._system_locale_name() == "de_DE"


def test_language_variable_uses_first_entry(clean_env):
    clean_env.setenv("LANGUAGE", "he:en")
    assert tr_module._system_locale_name() == "he"


def test_c_locale_is_skipped(clean_env):
    clean_env.setenv("LANG", "C.UTF-8")
    clean_env.setenv("LC_ALL", "POSIX")
    assert tr_module._system_locale_name() is None


def test_falls_back_to_process_locale(clean_env):
    clean_env.setattr(locale, "getlocale", lambda *a, **k: ("he_IL", "UTF-8"))
    assert tr_module._system_locale_name() == "he_IL"


def test_falls_back_to_windows_locale(clean_env):
    clean_env.setattr(tr_module, "_windows_ui_locale", lambda: "he_IL")
    assert tr_module._system_locale_name() == "he_IL"


def test_getlocale_error_is_ignored(clean_env):
    def boom(*a, **k):
        raise ValueError("bad locale")

    clean_env.setattr(locale, "getlocale", boom)
    assert tr_module._system_locale_name() is None


def test_windows_locale_off_windows_is_none(monkeypatch):
    monkeypatch.setattr(tr_module.sys, "platform", "linux")
    assert tr_module._windows_ui_locale() is None


def test_windows_locale_reads_lcid(monkeypatch):
    import ctypes
    import types

    kernel = types.SimpleNamespace(GetUserDefaultLCID=lambda: 0x040D)
    monkeypatch.setattr(tr_module.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel), raising=False)
    assert tr_module._windows_ui_locale() == "he_IL"


@pytest.mark.parametrize(
    ("name", "expected"),
    [("he_IL", "he"), ("iw_IL", "he"), ("en_US", "en"), ("fr_FR", "en"), (None, "en")],
)
def test_detect_system_language(monkeypatch, name, expected):
    monkeypatch.setattr(tr_module, "load_saved_language", lambda: None)
    monkeypatch.setattr(tr_module, "_system_locale_name", lambda: name)
    manager = tr_module.TranslationManager()
    assert manager.get_language() == expected
