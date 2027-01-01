from pathlib import Path
from types import SimpleNamespace

from windows.onboarding_window import wizard_pages
from windows.onboarding_window.wizard_pages import ShortcutsPage


def test_linux_shortcut_creates_a_missing_applications_folder(monkeypatch, tmp_path):
    created = []
    monkeypatch.setattr(wizard_pages, "generate_program_shortcut", lambda destination, exe: created.append(destination))
    folder = tmp_path / ".local" / "share" / "applications"
    page = SimpleNamespace(
        platform="Linux",
        use_file_associations=SimpleNamespace(isChecked=lambda: True),
        select=SimpleNamespace(path=folder),
        prop_settings=SimpleNamespace(exe_location=Path("Blender Launcher")),
    )

    ShortcutsPage.evaluate(page)

    assert folder.is_dir()
    assert [path.parent for path in created] == [folder]
