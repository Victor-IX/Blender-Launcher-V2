from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import utils.i18n_init  # noqa: F401 -- loads the translations
from i18n import t
from items.base_list_widget_item import BaseListWidgetItem
from modules import blender_update_manager
from modules.blender_update_manager import UpdateScope, available_blender_updates
from modules.build_info import BuildInfo
from modules.icons import Icons
from PySide6.QtWidgets import QCheckBox, QWidget
from widgets import library_widget
from widgets.library_widget import LibraryWidget
from windows.popup_window import Popup
from windows.settings_window import blender_builds_tab

MAJOR, MINOR, PATCH = UpdateScope


def build(version: str, day: int = 1, build_hash: str | None = None, branch: str = "daily"):
    return BuildInfo(version, version, build_hash or f"{version}-{day}", datetime(2026, 1, day, tzinfo=UTC), branch)


def download(version: str, day: int = 1, branch: str = "daily"):
    return SimpleNamespace(
        build_info=build(version, day, branch=branch),
        is_working=lambda: False,
        init_downloader=Mock(),
    )


def installed(*versions: str):
    return [SimpleNamespace(build_info=build(v)) for v in versions]


@pytest.fixture
def behavior(monkeypatch):
    def set_behavior(scope: UpdateScope):
        monkeypatch.setattr(blender_update_manager, "_get_update_behavior", lambda _branch: int(scope))

    monkeypatch.setattr(blender_update_manager, "_branch_visibility", lambda _branch: True)
    monkeypatch.setattr(library_widget, "get_show_update_button", lambda: True)
    set_behavior(MAJOR)
    return set_behavior


def versions(updates):
    return {scope: d.build_info.subversion for scope, d in updates.by_scope.items()}


DOWNLOADS = ("4.2.1", "4.2.8", "4.2.9", "4.4.0", "4.5.2", "5.0.0", "5.1.0")


def test_every_scope_is_offered(behavior):
    updates = available_blender_updates(build("4.2.1"), [download(v) for v in DOWNLOADS], installed("4.2.1"))
    assert versions(updates) == {MAJOR: "5.1.0", MINOR: "4.5.2", PATCH: "4.2.9"}
    assert updates.default is updates.by_scope[MAJOR]


def test_older_scopes_are_offered_when_latest_major_is_installed(behavior):
    widgets = installed("4.2.1", "5.1.0")
    updates = available_blender_updates(build("4.2.1"), [download(v) for v in DOWNLOADS], widgets)
    assert updates.default is None
    assert versions(updates) == {MINOR: "4.5.2", PATCH: "4.2.9"}


def test_same_download_is_offered_once(behavior):
    updates = available_blender_updates(build("5.1.0"), [download("5.1.1")], installed("5.1.0"))
    assert versions(updates) == {PATCH: "5.1.1"}
    assert updates.default is updates.by_scope[PATCH]


def test_newer_build_of_same_version_is_a_patch(behavior):
    updates = available_blender_updates(build("5.1.0"), [download("5.1.0", day=2)], installed("5.1.0"))
    assert list(updates.by_scope) == [PATCH]


@pytest.mark.parametrize("scope", [MAJOR, MINOR])
def test_installed_builds_of_other_branches_do_not_hide_updates(behavior, scope):
    behavior(scope)
    current = build("5.1.2", branch="stable")
    widgets = [SimpleNamespace(build_info=b) for b in (current, build("5.3.1"), build("5.4.0"))]
    updates = available_blender_updates(current, [download("5.3.1", branch="stable")], widgets)
    assert versions(updates) == {MINOR: "5.3.1"}


@pytest.mark.parametrize("scope", [MAJOR, MINOR])
def test_stable_and_lts_builds_update_to_the_latest_release(behavior, scope):
    behavior(scope)
    current = [build("5.1.2", branch="stable"), *(build(v, branch="lts") for v in ("5.2.0", "5.2.1", "5.2.6"))]
    widgets = [SimpleNamespace(build_info=b) for b in current]
    downloads = [download("5.2.6", branch="lts"), download("5.3.1", branch="stable")]
    for info in current:
        updates = available_blender_updates(info, downloads, widgets)
        assert versions(updates) == {MINOR: "5.3.1"}


def test_stable_build_updates_to_lts(behavior):
    updates = available_blender_updates(
        build("4.4.0", branch="stable"), [download("4.5.2", branch="lts")], installed("4.4.0")
    )
    assert versions(updates) == {MINOR: "4.5.2"}


def test_hidden_branch_has_no_updates(behavior, monkeypatch):
    monkeypatch.setattr(blender_update_manager, "_branch_visibility", lambda _branch: False)
    updates = available_blender_updates(build("4.2.1"), [download("5.1.0")], installed("4.2.1"))
    assert updates.default is None
    assert not updates.by_scope


@pytest.fixture
def widget(behavior, qapplication, tmp_path):
    launcher = QWidget()
    launcher.icons = Icons.get()
    launcher.quick_launch_handler = MagicMock()
    list_widget = MagicMock(page=None)
    list_widget.items.return_value = installed("4.2.1", "5.1.0")
    w = LibraryWidget(launcher, BaseListWidgetItem(), Path(tmp_path), list_widget, build("4.2.1"))
    yield w
    launcher.deleteLater()


def menu_entries(w: LibraryWidget):
    updates = [w.updateBlenderBuildAction, *w.updateScopeActions.values()]
    return [a.text() for a in w.menu.actions() if a in updates and a.isVisible()]


def is_button_shown(w: LibraryWidget):
    return not w.updateButton.isHidden()


def test_menu_offers_updates_without_button(widget):
    widget.check_for_updates([download(v) for v in DOWNLOADS])
    assert not is_button_shown(widget)
    entries = menu_entries(widget)
    assert len(entries) == 2
    assert "4.5.2" in entries[0]
    assert "4.2.9" in entries[1]


def test_menu_update_keeps_its_target_until_finished(widget):
    widget.list_widget.items.return_value = installed("4.2.1")
    downloads = {v: download(v) for v in DOWNLOADS}
    widget.check_for_updates(list(downloads.values()))
    assert is_button_shown(widget)
    assert len(menu_entries(widget)) == 3

    widget.updateScopeActions[PATCH].trigger()
    downloads["4.2.9"].init_downloader.assert_called_once_with(updating_widget=widget)
    downloads["5.1.0"].init_downloader.assert_not_called()
    assert not is_button_shown(widget)
    assert not menu_entries(widget)

    # The library is checked again before the old build is removed
    widget.check_for_updates(list(downloads.values()))
    assert not is_button_shown(widget)
    callback = Mock()
    widget.confirm_major_version_update_removal(callback)
    callback.assert_called_once_with(True)

    widget.update_finished()
    assert is_button_shown(widget)
    assert len(menu_entries(widget)) == 3


def test_frozen_build_has_no_updates(widget):
    widget.build_info.is_frozen = True
    widget.check_for_updates([download(v) for v in DOWNLOADS])
    assert not is_button_shown(widget)
    assert not menu_entries(widget)


def test_hidden_update_button_hides_menu_entries(widget, monkeypatch):
    monkeypatch.setattr(library_widget, "get_show_update_button", lambda: False)
    widget.check_for_updates([download(v) for v in DOWNLOADS])
    assert not menu_entries(widget)


@pytest.mark.parametrize(
    ("scope", "button", "expected"),
    [
        (MAJOR, Popup.Button.MAJOR, "5.1.0"),
        (MAJOR, Popup.Button.PATCH, "4.2.9"),
        (MINOR, Popup.Button.MINOR, "4.5.2"),
        (MAJOR, Popup.Button.CANCEL, None),
    ],
)
def test_update_button_asks_for_version(widget, behavior, scope, button, expected):
    behavior(scope)
    widget.list_widget.items.return_value = installed("4.2.1")
    downloads = [download(v) for v in DOWNLOADS]
    widget.check_for_updates(downloads)
    widget.updateButton.click()

    popup = widget._update_popup
    assert (Popup.Button.MAJOR in popup.btns) == (scope == MAJOR)
    assert "4.2.9" in popup.message
    popup._custom_signal(button)
    assert [d.build_info.subversion for d in downloads if d.init_downloader.called] == ([expected] if expected else [])
    assert is_button_shown(widget) == (expected is None)


def test_update_button_skips_popup_for_single_choice(widget, behavior):
    behavior(PATCH)
    downloads = {v: download(v) for v in DOWNLOADS}
    widget.check_for_updates(list(downloads.values()))
    widget.updateButton.click()
    downloads["4.2.9"].init_downloader.assert_called_once_with(updating_widget=widget)


def test_changing_update_settings_checks_library(qapplication, monkeypatch):
    calls = []
    for name in ("set_update_behavior", "set_stable_update_behavior", "set_show_update_button"):
        monkeypatch.setattr(blender_builds_tab, name, lambda value, name=name: calls.append((name, value)))
    launcher = QWidget()
    launcher.check_library_for_updates = lambda: calls.append("check")
    tab = blender_builds_tab.BlenderBuildsTabWidget(launcher)

    tab.UpdateBehavior.activated.emit(0)
    tab.UpdateStableBehavior.activated.emit(1)
    assert calls == [("set_update_behavior", 0), "check", ("set_stable_update_behavior", 1), "check"]

    calls.clear()
    label = t("settings.blender_builds.show_update_button")
    checkbox = next(c for c in tab.findChildren(QCheckBox) if c.text() == label)
    checkbox.click()
    assert calls == [("set_show_update_button", checkbox.isChecked()), "check"]
    launcher.deleteLater()
