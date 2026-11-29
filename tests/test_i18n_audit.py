"""Guard: no new user-visible English text may skip tr().

``scripts/i18n_audit.py`` reads every file in src/ and lists string literals
that reach a widget, a dialog, the Activity log or the status bar without
``tr()``. This test fails when it finds one. Fix it in one of two ways:

1. Add the text to ``src/utils/translations.py`` (English and Hebrew) and use
   ``tr("key")`` in the code. This is the normal fix.
2. If the English text is intentional (a language code, a file name), add a
   comment ``# i18n-ok: <reason>`` on the same line. Keep these rare.

The second half of the guard is tests/test_hebrew_ui_has_no_english.py. It
opens the windows in Hebrew and reads the text the user sees.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("i18n_audit", ROOT / "scripts" / "i18n_audit.py")
i18n_audit = importlib.util.module_from_spec(_spec)
sys.modules["i18n_audit"] = i18n_audit  # dataclasses needs the module registered
_spec.loader.exec_module(i18n_audit)


def audit(source: str, rel: str = "src/ui/example.py"):
    return i18n_audit.audit_source(rel, source)


def test_src_has_no_untranslated_user_text():
    findings = i18n_audit.audit()
    report = "\n".join(f"{f.file}:{f.line} {f.kind}: {f.text!r} (suggested key: {f.key})" for f in findings)
    assert not findings, (
        "User-visible English text without tr(). Add a key to both languages in "
        "src/utils/translations.py, or mark intentional English with '# i18n-ok: reason'.\n" + report
    )


def test_every_intentional_english_mark_has_a_reason():
    """``# i18n-ok`` must say why, so the list stays reviewable."""
    bad = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "i18n-ok" in line and "i18n-ok:" not in line:
                bad.append(f"{path.relative_to(ROOT)}:{number}")
    assert not bad, f"Add a reason after 'i18n-ok:' at {bad}"


class TestAuditFindsWhatItShould:
    @pytest.mark.parametrize(
        "code",
        [
            'label.setText("Download finished")',
            'self.button.setToolTip("Open the folder")',
            'QPushButton("Download now")',
            'QMessageBox.warning(self, "Careful", "Something went wrong")',
            'self.log_widget.append_info(f"Started: {title}")',
            'show_status(self, "Saved")',
            'combo.addItems(["First choice", "Second choice"])',
            'table.setHorizontalHeaderLabels(["Title", "Status"])',
            'box.setWindowTitle("Update available")',
            'self.error.emit("Download failed")',
            'task.fail("Stopped for no reason")',
        ],
    )
    def test_reports_english_text(self, code):
        assert audit(code), code

    @pytest.mark.parametrize(
        "code",
        [
            'label.setText(tr("label_url"))',
            "label.setText(f\"{tr('label_url')}: {value}\")",
            'logger.info("Download finished")',
            'logger.warning(f"Could not open {path}")',
            'label.setText("MP4")',
            'label.setText("1080p")',
            'label.setText("https://example.com")',
            'label.setText("H.264 / AAC")',
            'label.setText("")',
            'label.setText(f"{value}")',
            "label.setText(name)",
            'label.setText("Download finished")  # i18n-ok: test only',
        ],
    )
    def test_ignores_translated_and_technical_text(self, code):
        assert not audit(code), code

    def test_scoped_functions_report_returned_text(self):
        source = 'def get_quality_description(name):\n    return "Best quality"\n'
        assert audit(source, "src/backend/format_handler.py")

    def test_scoped_functions_allow_translation_keys(self):
        source = 'def get_quality_description(name):\n    return tr("quality_desc_best")\n'
        assert not audit(source, "src/backend/format_handler.py")


def kinds_and_texts(source: str, rel: str = "src/ui/example.py"):
    return [(f.kind, f.text) for f in audit(source, rel)]


class TestLiteralText:
    """``_literal_text`` and ``_literals`` decide which expressions count as English text."""

    @staticmethod
    def text_of(expression: str):
        import ast

        return i18n_audit._literal_text(ast.parse(expression, mode="eval").body)

    def test_plain_and_non_string_constants(self):
        assert self.text_of('"Hello"') == "Hello"
        assert self.text_of("42") is None

    def test_f_string_marks_dynamic_parts(self):
        assert self.text_of('f"Saved {name} now"') == "Saved \x00 now"

    def test_concatenation_and_percent_format(self):
        assert self.text_of('"Saved " + name') == "Saved \x00"
        assert self.text_of('name + " saved"') == "\x00 saved"
        assert self.text_of('"Saved %s" % name') == "Saved %s\x00"
        assert self.text_of("a + b") is None

    def test_format_call_reads_the_template_only(self):
        assert self.text_of('"Saved {}".format(name)') == "Saved {}"

    def test_other_calls_are_not_literals(self):
        assert self.text_of('str("Hello")') is None
        assert self.text_of('tr("label_url")') is None
        assert self.text_of("name") is None

    def test_literals_look_inside_lists_and_ternaries(self):
        import ast

        node = ast.parse('["One thing", name, "Other thing" if flag else "Last thing"]', mode="eval").body
        assert [text for _node, text in i18n_audit._literals(node)] == ["One thing", "Other thing", "Last thing"]


class TestAuditSinks:
    """Which call shapes the visitor treats as a sink."""

    def test_static_dialog_reports_title_and_text_only(self):
        found = kinds_and_texts('QMessageBox.warning(self, "Careful title", "Something went wrong")')
        assert found == [("QMessageBox.warning", "Careful title"), ("QMessageBox.warning", "Something went wrong")]

    def test_constructor_sink(self):
        assert kinds_and_texts('QPushButton("Download now")') == [("QPushButton", "Download now")]

    def test_emit_only_for_text_signals(self):
        assert kinds_and_texts('self.error.emit("Download failed")') == [("error.emit", "Download failed")]
        assert not audit('self.progress.emit("Download failed")')

    def test_append_only_for_log_receivers(self):
        assert kinds_and_texts('self.log_widget.append("Started now")') == [("append", "Started now")]
        assert not audit('items.append("Started now")')

    def test_show_status_may_be_a_plain_function(self):
        assert kinds_and_texts('show_status(self, "Saved the file")') == [("show_status", "Saved the file")]

    def test_a_tr_call_hides_its_arguments(self):
        assert not audit('label.setText(tr("Hello there", "Other text"))')

    def test_logger_and_logging_receivers_are_skipped(self):
        assert not audit('logging.info("Plain English text")\nself.logger.warning("Plain English text")')

    def test_nested_call_inside_a_sink_is_still_visited(self):
        found = kinds_and_texts('label.setText(helper(QPushButton("Inner text")))')
        assert found == [("QPushButton", "Inner text")]

    def test_setter_with_the_text_at_the_wrong_index_is_ignored(self):
        assert not audit('tabs.addTab(widget, tr("tab_x"))')
        assert kinds_and_texts('tabs.addTab(widget, "Second tab")') == [("addTab", "Second tab")]


class TestDataScopes:
    """Inside a data scope function every literal counts, except the ones ``_skip_ids`` lists."""

    REL = "src/backend/format_handler.py"

    def scoped(self, body: str):
        source = "def get_quality_description(name):\n" + "".join(f"    {line}\n" for line in body.splitlines())
        return [f.text for f in audit(source, self.REL)]

    def test_returned_and_assigned_literals_count(self):
        assert self.scoped('text = "First sentence"\nreturn "Second sentence"') == [
            "First sentence",
            "Second sentence",
        ]

    def test_docstring_is_skipped(self):
        assert not self.scoped('"""A docstring with words."""\nreturn tr("key_x")')

    def test_tr_and_logger_calls_are_skipped(self):
        assert not self.scoped('logger.info("Some log text")\nreturn tr("Some other text")')

    def test_lookup_call_arguments_are_skipped(self):
        body = (
            'a = name.lower("Some text")\nb = name.startswith("Some text")\nc = name.endswith("Some text")\n'
            'd = options.get("Some text")\ne = name.split("Some text")\nf = name.replace("Some text", "More text")\n'
            'g = ", ".join(["Some text"])\nh = getattr(name, "Some text")'
        )
        assert not self.scoped(body)

    def test_comparisons_raise_and_assert_are_skipped(self):
        body = 'if name == "Some text":\n    raise ValueError("Some text")\nassert name, "Some text"'
        assert not self.scoped(body)

    def test_dict_keys_are_skipped_but_values_count(self):
        assert self.scoped('return {"Some key": "Some value"}') == ["Some value"]

    def test_dict_unpacking_does_not_crash(self):
        assert self.scoped('return {**other, "Some key": "Some value"}') == ["Some value"]

    def test_unscoped_function_name_is_ignored(self):
        source = 'def other_function(name):\n    return "Best quality"\n'
        assert not audit(source, self.REL)
