import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from modules import self_update

from source.modules import platform_utils
from source.windows import update_window
from source.windows.update_window import BlenderLauncherUpdater, release_asset_url


def test_release_asset_url_windows_matches_workflow():
    # windows_release.yml publishes Blender_Launcher_<tag>_Windows_x64.zip
    url = release_asset_url("v2.7.3", "Windows")
    assert url.endswith("/v2.7.3/Blender_Launcher_v2.7.3_Windows_x64.zip")


def test_release_asset_url_macos_matches_workflow():
    # macos_release.yml publishes Blender_Launcher_<tag>_macos_arm64.zip (lowercase)
    url = release_asset_url("v2.7.3", "macOS")
    assert url.endswith("/v2.7.3/Blender_Launcher_v2.7.3_macos_arm64.zip")


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("Windows", "Blender_Launcher_v2.7.3_Windows_x64_installer.zip"),
        ("Linux", "Blender_Launcher_v2.7.3_Linux_x64_installer.tar.xz"),
        ("macOS", "Blender_Launcher_v2.7.3_macos_arm64.zip"),
    ],
)
def test_release_asset_url_onedir(platform, expected):
    assert release_asset_url("v2.7.3", platform, onedir=True).endswith(f"/v2.7.3/{expected}")


@pytest.mark.parametrize(
    ("onedir", "expected"),
    [
        (False, "Blender_Launcher_v2.7.3_Ubuntu_x64.zip"),
        (True, "Blender_Launcher_v2.7.3_Ubuntu_x64_installer.tar.xz"),
    ],
)
def test_linux_update_keeps_the_installed_build_type(monkeypatch, onedir, expected):
    monkeypatch.setattr(update_window, "is_onedir", lambda: onedir)
    names = [
        "Blender_Launcher_v2.7.3_Ubuntu_x64.zip",
        "Blender_Launcher_v2.7.3_Ubuntu_x64_installer.tar.xz",
        "Blender_Launcher_v2.7.3_Windows_x64.zip",
        "Blender_Launcher_v2.7.3_Windows_x64_installer.zip",
        "Blender_Launcher_v2.7.3_macos_arm64.zip",
    ]
    response = {"assets": [{"url": "", "name": name, "browser_download_url": name} for name in names]}
    updater = SimpleNamespace(manager=object(), release_tag="v2.7.3", platform="Linux")
    assert BlenderLauncherUpdater.get_link(updater, response) == expected


@pytest.fixture
def onedir_update(tmp_path):
    install = tmp_path / "install"
    new = install / ".bl_update" / "Blender Launcher"
    for folder, content in ((install, "old"), (new, "new")):
        (folder / "_internal").mkdir(parents=True)
        (folder / "_internal" / f"{content}.dll").write_text(content)
        (folder / "Blender Launcher.exe").write_text(content)
    (install / "Blender Launcher.ini").write_text("user config")
    (install / "daily").mkdir()
    return new, install, install / ".bl_update" / "old"


def test_onedir_update_keeps_user_files(onedir_update):
    new, install, backup = onedir_update
    assert self_update.replace_launcher_files(new, install, backup)
    assert (install / "Blender Launcher.exe").read_text() == "new"
    assert [f.name for f in (install / "_internal").iterdir()] == ["new.dll"]
    assert (install / "Blender Launcher.ini").read_text() == "user config"
    assert (install / "daily").is_dir()


def test_onedir_update_restores_previous_version_on_failure(onedir_update, monkeypatch):
    new, install, backup = onedir_update
    rename = Path.rename

    def fail_on_new_exe(self, target):
        if self == new / "Blender Launcher.exe":
            raise OSError("locked")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_on_new_exe)
    assert not self_update.replace_launcher_files(new, install, backup)
    assert (install / "Blender Launcher.exe").read_text() == "old"
    assert [f.name for f in (install / "_internal").iterdir()] == ["old.dll"]


@pytest.mark.parametrize("already_installed", [False, True])
def test_install_launcher(monkeypatch, tmp_path, already_installed):
    source, destination = tmp_path / "unpacked", tmp_path / "apps" / "Blender Launcher"
    exe_name = self_update.get_launcher_name()[0]
    folders = [(source, "new")] + ([(destination, "old")] if already_installed else [])
    for folder, content in folders:
        (folder / "_internal").mkdir(parents=True)
        (folder / "_internal" / f"{content}.dll").write_text(content)
        (folder / exe_name).write_text(content)
    (source / "unrelated.txt").write_text("")
    monkeypatch.setattr(sys, "_MEIPASS", str(source / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(source / exe_name))

    exe = self_update.install_launcher(destination)

    assert exe.read_text() == "new"
    assert sorted(f.name for f in destination.iterdir()) == sorted([exe_name, "_internal"])
    assert [f.name for f in (destination / "_internal").iterdir()] == ["new.dll"]


@pytest.mark.parametrize(
    ("exe_name", "internal", "expected"),
    [
        (platform_utils.get_installer_name(), "_internal", True),
        (platform_utils.get_launcher_name()[0], "_internal", False),
        (platform_utils.get_launcher_name()[1], "_internal", False),
        (platform_utils.get_installer_name(), "_MEI1234", False),
    ],
)
def test_only_the_onedir_installer_executable_installs(monkeypatch, tmp_path, exe_name, internal, expected):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / exe_name))
    cached = (platform_utils.is_frozen, platform_utils.is_onedir, platform_utils.is_installer)
    for func in cached:
        func.cache_clear()
    try:
        assert platform_utils.is_installer() == expected
    finally:
        for func in cached:
            func.cache_clear()


def test_onedir_update_installs_under_the_launcher_name(tmp_path):
    staging = tmp_path / ".bl_update"
    new = staging / "Blender Launcher Installer"
    (new / "_internal").mkdir(parents=True)
    (new / platform_utils.get_installer_name()).write_text("new")
    exe_name = platform_utils.get_launcher_name()[0]
    (tmp_path / exe_name).write_text("old")

    updater = SimpleNamespace(install_dir=tmp_path, staging_dir=staging)
    exe = BlenderLauncherUpdater._install_onedir(updater, new)

    assert exe == tmp_path / exe_name
    assert exe.read_text() == "new"
    assert sorted(f.name for f in tmp_path.iterdir()) == sorted([exe_name, "_internal"])


def test_child_processes_do_not_get_the_bundle_folder_in_path(monkeypatch, tmp_path):
    internal, other = str(tmp_path / "_internal"), str(tmp_path / "other")
    monkeypatch.setattr(sys, "_MEIPASS", internal, raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([internal, other]))
    assert platform_utils.get_environment()["PATH"] == other


@pytest.mark.parametrize("folder", ["", platform_utils.UPDATER_DIR_NAME])
def test_onedir_updater_uses_the_install_folder(monkeypatch, tmp_path, folder):
    exe_dir = tmp_path / folder
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(exe_dir / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "Blender Launcher"))
    cached = (platform_utils.is_frozen, platform_utils.is_onedir, platform_utils.get_cwd)
    for func in cached:
        func.cache_clear()
    try:
        assert platform_utils.is_onedir()
        assert platform_utils.get_cwd() == tmp_path
    finally:
        for func in cached:
            func.cache_clear()


@pytest.mark.parametrize(
    ("platform_name", "expected"),
    [
        ("win32", ("Blender Launcher.exe", "Blender Launcher Updater.exe")),
        ("darwin", ("Blender Launcher.app", "Blender Launcher Updater.app")),
        ("linux", ("Blender Launcher", "Blender Launcher Updater")),
    ],
)
def test_get_launcher_name_per_platform(monkeypatch, platform_name, expected):
    monkeypatch.setattr(sys, "platform", platform_name)
    platform_utils.get_launcher_name.cache_clear()
    try:
        assert platform_utils.get_launcher_name() == expected
    finally:
        platform_utils.get_launcher_name.cache_clear()
