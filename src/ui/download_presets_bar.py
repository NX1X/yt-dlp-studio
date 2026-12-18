"""
The Presets row of the Download tab.

A combo box with the saved download presets and one "Manage" button with a
menu: Save, Rename, Delete, Export and Import. The built-in presets come
first in the combo, then the user's own. Only the user's presets can be
renamed or deleted, and only they are exported. Picking a preset in the combo
applies it at once. The Download tab gives two functions: one that captures
the current choices as a ``DownloadPreset`` and one that applies a preset.
The presets themselves are checked in ``backend/download_presets.py``.
"""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..backend.config_manager import ConfigManager
from ..backend.download_presets import (
    BUILTIN_PRESETS,
    DEFAULT_EXPORT_NAME,
    MAX_NAME_LENGTH,
    MAX_PRESETS,
    DownloadPreset,
    PresetFileError,
    find_name,
    load_presets,
    name_error,
    presets_to_config,
    read_presets_file,
    write_presets_file,
)
from ..utils.logger import get_logger
from ..utils.translations import tr, tr_count
from .display_format import ltr
from .status_messages import show_status

logger = get_logger()

CaptureFn = Callable[[str, bool], DownloadPreset]
ApplyFn = Callable[[DownloadPreset], bool]
# A built-in item has no data (so it never equals a user name) and holds its
# id in this extra role.
BUILTIN_ROLE = Qt.UserRole + 1


class SavePresetDialog(QDialog):
    """Asks for the preset name and whether to save the download folder."""

    def __init__(self, parent=None, name: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("dialog_preset_save"))
        layout = QVBoxLayout(self)
        label = QLabel(tr("label_preset_name"))
        self.name_input = QLineEdit(name)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.setAccessibleName(tr("label_preset_name"))
        label.setBuddy(self.name_input)
        self.folder_checkbox = QCheckBox(tr("checkbox_preset_folder"))
        note = QLabel(tr("text_preset_contents"))
        note.setWordWrap(True)
        note.setProperty("labelStyle", "secondary")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("button_save"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("button_cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(label)
        layout.addWidget(self.name_input)
        layout.addWidget(self.folder_checkbox)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.setMinimumWidth(380)

    def values(self) -> tuple[str, bool]:
        return self.name_input.text(), self.folder_checkbox.isChecked()


class DownloadPresetsBar(QWidget):
    """The preset combo and the Manage button."""

    def __init__(self, config_manager: ConfigManager, capture: CaptureFn, apply: ApplyFn, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self._capture = capture
        self._apply = apply
        # The checked presets, read once. Every change goes through _store.
        self._presets: list[DownloadPreset] = load_presets(config_manager.get_config())
        self._setup_ui()
        self.refresh()

    # ---------- layout ----------

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.combo = QComboBox()
        self.combo.setAccessibleName(tr("label_presets"))
        self.combo.setToolTip(tr("tooltip_presets"))
        self.combo.setMinimumContentsLength(16)
        self.combo.activated.connect(self._on_activated)
        self.combo.currentIndexChanged.connect(self._update_actions)

        self.menu_button = QPushButton(tr("button_preset_menu"))
        self.menu_button.setProperty("buttonStyle", "secondary")
        self.menu_button.setToolTip(tr("tooltip_preset_menu"))
        self.menu_button.setAccessibleName(tr("tooltip_preset_menu"))
        menu = QMenu(self.menu_button)
        self.save_action = menu.addAction(tr("action_preset_save"), self.save_current)
        self.rename_action = menu.addAction(tr("action_preset_rename"), self.rename_selected)
        self.delete_action = menu.addAction(tr("action_preset_delete"), self.delete_selected)
        menu.addSeparator()
        self.export_action = menu.addAction(tr("action_preset_export"), self.export_presets)
        self.import_action = menu.addAction(tr("action_preset_import"), self.import_presets)
        self.menu_button.setMenu(menu)

        layout.addWidget(self.combo)
        layout.addWidget(self.menu_button)
        layout.addStretch(1)

    # ---------- data ----------

    def presets(self) -> list[DownloadPreset]:
        """The saved presets (a copy of the list; the presets are frozen)."""
        return list(self._presets)

    def reload(self) -> None:
        """Read the presets from the config again (for example after a config change elsewhere)."""
        self._presets = load_presets(self.config_manager.get_config())
        self.refresh()

    def _store(self, presets: list[DownloadPreset], select: str = "") -> bool:
        ok = self.config_manager.update_config(download_presets=presets_to_config(presets))
        if ok:
            self._presets = list(presets)
        self.refresh(select)
        return ok

    def refresh(self, select: str = "") -> None:
        """Fill the combo again. ``select`` is the name to show, if any."""
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(tr("preset_placeholder"), None)
        self._add_group(tr("preset_group_builtin"))
        for item in BUILTIN_PRESETS:
            self.combo.addItem(tr(item.name_key), None)
            self.combo.setItemData(self.combo.count() - 1, item.id, BUILTIN_ROLE)
        if self._presets:
            self._add_group(tr("preset_group_user"))
        for preset in self.presets():
            self.combo.addItem(preset.name, preset.name)
        index = self.combo.findData(select) if select else 0
        self.combo.setCurrentIndex(max(index, 0))
        self.combo.blockSignals(False)
        self._update_actions()

    def _add_group(self, text: str) -> None:
        """A heading in the list. It cannot be picked."""
        self.combo.addItem(text, None)
        item = self.combo.model().item(self.combo.count() - 1)
        item.setEnabled(False)
        item.setSelectable(False)

    def selected_name(self) -> str | None:
        """The name of the selected user preset, or None (nothing, or a built-in)."""
        data = self.combo.currentData()
        return data if isinstance(data, str) else None

    def _selected_preset(self) -> DownloadPreset | None:
        """The selected user preset, or None."""
        name = self.selected_name()
        return next((p for p in self.presets() if p.name == name), None) if name else None

    def _selected_builtin(self) -> DownloadPreset | None:
        """The selected built-in preset, with its name in the UI language, or None."""
        builtin_id = self.combo.currentData(BUILTIN_ROLE)
        item = next((b for b in BUILTIN_PRESETS if b.id == builtin_id), None) if builtin_id else None
        return item.to_preset(tr(item.name_key)) if item else None

    def _update_actions(self, *_args) -> None:
        has_selection = self.selected_name() is not None
        self.rename_action.setEnabled(has_selection)
        self.delete_action.setEnabled(has_selection)
        self.export_action.setEnabled(bool(self._presets))

    # ---------- apply ----------

    def _on_activated(self, _index: int) -> None:
        preset = self._selected_preset() or self._selected_builtin()
        if preset is not None:
            self.apply_preset(preset)

    def apply_preset(self, preset: DownloadPreset) -> None:
        """Apply ``preset`` to the Download tab and say so in the status bar."""
        folder_used = self._apply(preset)
        key = "status_preset_applied" if folder_used else "status_preset_applied_folder_missing"
        show_status(self, tr(key, name=preset.name))
        logger.info("Download preset applied")

    # ---------- save, rename, delete ----------

    def save_current(self) -> None:
        """Ask for a name and save the current options as a preset."""
        presets = self.presets()
        dialog = SavePresetDialog(self, self.selected_name() or "")
        while dialog.exec() == QDialog.Accepted:
            raw_name, include_folder = dialog.values()
            error = name_error(raw_name)
            if error:
                QMessageBox.warning(self, tr("dialog_preset_save"), tr(error, max=MAX_NAME_LENGTH))
                continue
            name = " ".join(raw_name.split())
            existing = find_name(name, (p.name for p in presets))
            if existing is not None:
                answer = QMessageBox.question(
                    self,
                    tr("dialog_preset_save"),
                    tr("msg_preset_replace", name=existing),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    continue
                presets = [p for p in presets if p.name != existing]
            elif len(presets) >= MAX_PRESETS:
                QMessageBox.warning(self, tr("dialog_preset_save"), tr("preset_error_limit", max=MAX_PRESETS))
                return
            presets.append(self._capture(name, include_folder))
            if self._store(presets, select=name):
                show_status(self, tr("status_preset_saved", name=name))
            else:
                QMessageBox.critical(self, tr("dialog_preset_save"), tr("preset_error_store"))
            return

    def rename_selected(self) -> None:
        """Rename the preset shown in the combo."""
        preset = self._selected_preset()
        if preset is None:
            return
        presets = self.presets()
        others = [p.name for p in presets if p.name != preset.name]
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("dialog_preset_rename"))
        layout = QVBoxLayout(dialog)
        label = QLabel(tr("label_preset_name"))
        name_input = QLineEdit(preset.name)
        name_input.setMaxLength(MAX_NAME_LENGTH)
        name_input.setAccessibleName(tr("label_preset_name"))
        label.setBuddy(name_input)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("button_rename"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("button_cancel"))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(label)
        layout.addWidget(name_input)
        layout.addWidget(buttons)
        dialog.setMinimumWidth(340)
        while dialog.exec() == QDialog.Accepted:
            error = name_error(name_input.text(), others)
            if error:
                QMessageBox.warning(self, tr("dialog_preset_rename"), tr(error, max=MAX_NAME_LENGTH))
                continue
            name = " ".join(name_input.text().split())
            renamed = [p.with_name(name) if p.name == preset.name else p for p in presets]
            if self._store(renamed, select=name):
                show_status(self, tr("status_preset_renamed", name=name))
            else:
                QMessageBox.critical(self, tr("dialog_preset_rename"), tr("preset_error_store"))
            return

    def delete_selected(self) -> None:
        """Delete the preset shown in the combo, after a question."""
        preset = self._selected_preset()
        if preset is None:
            return
        answer = QMessageBox.question(
            self,
            tr("dialog_preset_delete"),
            tr("msg_preset_delete", name=preset.name),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if self._store([p for p in self.presets() if p.name != preset.name]):
            show_status(self, tr("status_preset_deleted", name=preset.name))
        else:
            QMessageBox.critical(self, tr("dialog_preset_delete"), tr("preset_error_store"))

    # ---------- export and import ----------

    def export_presets(self) -> None:
        """Write all presets to a JSON file the user picks."""
        presets = self.presets()
        if not presets:
            QMessageBox.information(self, tr("dialog_preset_export"), tr("msg_preset_export_none"))
            return
        start = str(Path(self.config_manager.get_config().output_directory or ".") / DEFAULT_EXPORT_NAME)
        path, _filter = QFileDialog.getSaveFileName(self, tr("dialog_preset_export"), start, tr("file_filter_json"))
        if not path:
            return
        try:
            write_presets_file(path, presets)
        except OSError as error:
            logger.warning(f"Could not export presets: {type(error).__name__}")
            QMessageBox.critical(self, tr("dialog_preset_export"), tr("msg_preset_export_error"))
            return
        QMessageBox.information(
            self, tr("dialog_preset_export"), tr_count("msg_preset_exported", len(presets), path=ltr(path))
        )

    def import_presets(self) -> None:
        """Read presets from a JSON file the user picks and add them."""
        start = self.config_manager.get_config().output_directory or ""
        path, _filter = QFileDialog.getOpenFileName(self, tr("dialog_preset_import"), start, tr("file_filter_json"))
        if path:
            self.import_from_path(path)

    def import_from_path(self, path: str) -> int:
        """Import the presets of ``path``. Shows the result. Returns the number added."""
        presets = self.presets()
        try:
            result = read_presets_file(path, taken=[p.name for p in presets], room=MAX_PRESETS - len(presets))
        except PresetFileError as error:
            QMessageBox.warning(self, tr("dialog_preset_import"), tr(error.key, max=MAX_PRESETS))
            return 0
        if not result.presets:
            text = tr("msg_preset_import_nothing")
            if result.skipped:
                text += "\n\n" + tr_count("msg_preset_import_skipped", result.skipped, max=MAX_PRESETS)
            QMessageBox.warning(self, tr("dialog_preset_import"), text)
            return 0
        if not self._store(presets + result.presets, select=result.presets[0].name):
            QMessageBox.critical(self, tr("dialog_preset_import"), tr("preset_error_store"))
            return 0
        lines = [tr_count("msg_preset_imported", len(result.presets))]
        if result.renamed:
            lines.append(tr_count("msg_preset_import_renamed", result.renamed))
        if result.adjusted:
            lines.append(tr_count("msg_preset_import_adjusted", result.adjusted))
        if result.skipped:
            lines.append(tr_count("msg_preset_import_skipped", result.skipped, max=MAX_PRESETS))
        QMessageBox.information(self, tr("dialog_preset_import"), "\n\n".join(lines))
        logger.info(f"Imported {len(result.presets)} download presets")
        return len(result.presets)
