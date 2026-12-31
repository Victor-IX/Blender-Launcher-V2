import datetime
from pathlib import Path

import pytest
from semver import Version

from source.modules import build_info
from source.modules.build_info import (
    BuildInfo,
    LaunchOpenLast,
    LaunchWithBlendFile,
    get_args,
    parse_blender_ver,
)


def test_parser():
    args = [
        (("Blender1.0", True), Version(1, 0, 0)),
        (("blender-4.3.0-alpha-linux", True), Version(4, 3, 0, prerelease="alpha")),
        (("3.6.14", False), Version(3, 6, 14)),
        (("4.3.0-alpha+daily.ddc9f92777cd", True), Version(4, 3, 0, prerelease="alpha", build="daily.ddc9f92777cd")),
        (
            ("blender-3.3.21-stable+v33.e016c21db151-linux.x86_64-release.tar.xz", True),
            Version(3, 3, 21, prerelease="stable", build="v33.e016c21db151"),
        ),
        (("blender-4.1.0-linux-x64.tar.xz", False), Version(4, 1, 0)),
        (("2.80 (sub 75)", False), Version(2, 80, 0, prerelease="(sub 75)")),
        (("2.79rc1", False), Version(2, 79, 0, prerelease="rc1")),
        (("3.6", False), Version(3, 6, 0)),
        (("v4.4.4", True), Version(4, 4, 4)),
        (("BLENDER1.0", True), Version(1, 0, 0)),
        (("4.4.0 Alpha", False), Version(4, 4, 0, prerelease="alpha")),
    ]
    for (txt, search), ver in args:
        print(txt, search, ver)
        assert parse_blender_ver(txt, search) == ver
        if not search:  # things that do not need to be searched should also work when searched
            assert parse_blender_ver(txt, True) == ver


WIN_EXE = str(Path("/blender/blender.exe"))
MAC_OPEN = "open -W -n /blender/Blender/Blender.app --args"


@pytest.mark.parametrize("nohup", [False, True])
@pytest.mark.parametrize(
    ("kwargs", "windows", "linux", "macos"),
    [
        ({}, [WIN_EXE], '{nohup} "/blender/blender" ', MAC_OPEN),
        ({"linux_nohup": False}, [WIN_EXE], ' "/blender/blender" ', MAC_OPEN),
        ({"linux_nohup": True}, [WIN_EXE], 'nohup "/blender/blender" ', MAC_OPEN),
        (
            {"exe": "bforartists.exe"},
            ["cmd", "/C", str(Path("/blender/bforartists.exe"))],
            '{nohup} "/blender/blender" ',
            MAC_OPEN,
        ),
        (
            {"custom_executable": "bforartists"},
            [str(Path("/blender/bforartists"))],
            '{nohup} "/blender/bforartists" ',
            "open -W -n /blender/bforartists --args",
        ),
        (
            {"launch_mode": LaunchOpenLast()},
            [WIN_EXE, "--open-last"],
            '{nohup} "/blender/blender"  --open-last',
            f"{MAC_OPEN} --open-last",
        ),
        (
            {"launch_mode": LaunchWithBlendFile(Path("/file.blend"))},
            [WIN_EXE, str(Path("/file.blend"))],
            '{nohup} "/blender/blender"  "/file.blend"',
            f'{MAC_OPEN} "/file.blend"',
        ),
    ],
    ids=["default", "nohup_off", "nohup_on", "exe", "custom_executable", "open_last", "blend_file"],
)
@pytest.mark.parametrize("platform", ["Windows", "Linux", "macOS"])
def test_get_args(monkeypatch, platform, kwargs, windows, linux, macos, nohup):
    monkeypatch.setattr(build_info, "get_platform", lambda: platform)
    monkeypatch.setattr(build_info, "get_library_folder", lambda: Path("/library"))
    monkeypatch.setattr(build_info, "get_blender_startup_arguments", lambda: "")
    monkeypatch.setattr(build_info, "get_bash_arguments", lambda: "")
    monkeypatch.setattr(build_info, "get_use_nohup", lambda: nohup)

    kwargs = dict(kwargs)
    info = BuildInfo(
        "/blender",
        "4.0.0",
        "ffffffff",
        datetime.datetime(2024, 12, 12, tzinfo=datetime.UTC),
        "daily",
        custom_executable=kwargs.pop("custom_executable", None),
    )
    expected = {
        "Windows": windows,
        "Linux": linux.format(nohup="nohup" if nohup else ""),
        "macOS": macos,
    }
    assert get_args(info, **kwargs) == expected[platform]
