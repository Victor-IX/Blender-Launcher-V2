import sys

import pytest

from source.modules import shortcut

if sys.platform != "win32":
    pytest.skip("Invalid outside of Windows", allow_module_level=True)

import winreg

PROGID = "blenderlauncherv2.blend"
COMMAND_KEY = rf"Software\Classes\{PROGID}\shell\open\command"
ICON_KEY = rf"Software\Classes\{PROGID}\DefaultIcon"
OPEN_WITH_KEY = r"Software\Classes\.blend\OpenWithProgids"
LEGACY_OPEN_WITH_KEY = r"Software\Classes\.blend1\OpenWithProgids"


@pytest.fixture(autouse=True)
def cache_path(temp_registry, tmp_path, monkeypatch):
    """Keep every test in this file away from the real registry and the real cache folder"""
    monkeypatch.setattr(shortcut, "get_cache_path", lambda: tmp_path)
    return tmp_path


def values(key: str) -> dict[str, str]:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        return {name: value for name, value, _ in (winreg.EnumValue(k, i) for i in range(winreg.QueryInfoKey(k)[1]))}


@pytest.mark.parametrize("frozen", [False, True])
def test_register(frozen, cache_path, monkeypatch):
    main_py = cache_path / "source" / "main.py"
    exe = cache_path / "Blender Launcher.exe"
    monkeypatch.setattr(sys, "argv", [str(main_py)])
    monkeypatch.setattr(shortcut, "is_frozen", lambda: frozen)

    assert not shortcut.association_is_registered()
    shortcut.register_windows_filetypes(exe=str(exe))
    assert shortcut.association_is_registered()

    target = exe if frozen else main_py
    icon = cache_path / "bl_file.ico"
    assert values(COMMAND_KEY) == {"": f'"{target.resolve()}" "%1"'}
    assert values(OPEN_WITH_KEY) == {PROGID: ""}
    assert values(ICON_KEY) == {"": str(icon)}
    assert icon.read_bytes() == shortcut.get_bl_file_location().read_bytes()


def test_unregister():
    # Entries of other programs, and the .blend1 entry written by older launcher versions
    for key, name in (
        (OPEN_WITH_KEY, "blender.5.0"),
        (LEGACY_OPEN_WITH_KEY, "blender.5.0"),
        (LEGACY_OPEN_WITH_KEY, PROGID),
    ):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, "")

    shortcut.register_windows_filetypes()
    assert values(OPEN_WITH_KEY) == {"blender.5.0": "", PROGID: ""}

    shortcut.unregister_windows_filetypes()

    # This checks the ProgID's root key, which Windows only deletes once it has no subkeys left
    assert not shortcut.association_is_registered()
    assert values(OPEN_WITH_KEY) == {"blender.5.0": ""}
    assert values(LEGACY_OPEN_WITH_KEY) == {"blender.5.0": ""}


def test_unregister_when_not_registered():
    shortcut.unregister_windows_filetypes()
    assert not shortcut.association_is_registered()
