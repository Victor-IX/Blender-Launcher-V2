from __future__ import annotations

import logging
import re
import subprocess
import sys
from functools import partial
from pathlib import Path, PureWindowsPath

from modules.platform_utils import is_frozen

if sys.platform == "win32":
    import winreg

    import pywintypes
    import win32api

logger = logging.getLogger()

ELEVATED_COMMAND = "update-associations"

CURRENT_USER = "HKEY_CURRENT_USER"
ALL_USERS = "HKEY_LOCAL_MACHINE"
CLASSES = r"Software\Classes"

THUMBNAILER_ID = "{D45F043D-F17F-4e8a-8435-70971D9FA46D}"
THUMBNAILER_DLL_KEY = rf"CLSID\{THUMBNAILER_ID}\InProcServer32"
THUMBNAILER_HANDLER_KEY = r".blend\ShellEx\{e357fccd-a995-4576-b01f-234630154e96}"

# Blender 4.0+ registers "blender.X.Y", older versions share "blendfile"
_PROGID = re.compile(r"blendfile|blender\.\d+\.\d+", re.IGNORECASE)
_BUILD_SERIES = re.compile(r"blender-(\d+)\.(\d+)\.")
_TARGET = re.compile(r'[^"]+?\.(?:exe|dll)(?=["\s,]|$)', re.IGNORECASE)


def _open(scope: str, subkey: str, write: bool = False):
    access = winreg.KEY_SET_VALUE if write else winreg.KEY_READ
    return winreg.OpenKey(getattr(winreg, scope), rf"{CLASSES}\{subkey}", 0, access)


def _read_default(scope: str, subkey: str) -> str:
    try:
        with _open(scope, subkey) as key:
            return str(winreg.QueryValueEx(key, "")[0])
    except OSError:
        return ""


def _set_default(scope: str, subkey: str, value: str) -> None:
    with _open(scope, subkey, write=True) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)


def _delete_value(scope: str, subkey: str, name: str) -> None:
    try:
        with _open(scope, subkey, write=True) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _delete_tree(scope: str, subkey: str) -> None:
    win32api.RegDeleteTree(getattr(winreg, scope), rf"{CLASSES}\{subkey}")


def _progids(scope: str) -> list[str]:
    with winreg.OpenKey(getattr(winreg, scope), CLASSES) as key:
        names = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
    return [name for name in names if _PROGID.fullmatch(name)]


# LTS and daily builds of a series share the same ProgID, so entries are matched on their path
def _path_inside(value: str, folder: Path) -> PureWindowsPath | None:
    match = _TARGET.search(value)
    if match is None or not PureWindowsPath(match.group()).is_relative_to(PureWindowsPath(folder)):
        return None
    return PureWindowsPath(match.group()).relative_to(PureWindowsPath(folder))


def _path_in_abandoned_build(value: str, library: Path) -> PureWindowsPath | None:
    path = _path_inside(value, library)
    if path is None or len(path.parts) < 3:  # branch / build / file
        return None
    branch, build, *file = path.parts
    return None if (library / branch / build).exists() else PureWindowsPath(*file)


def _plan_move(scope: str, old_build: Path, new_build: Path) -> list[partial]:
    series = _BUILD_SERIES.match(new_build.name)
    progid_of_series = f"blender.{series[1]}.{series[2]}" if series else None

    entries = [
        (rf"{progid}\{location}", progid.lower() == progid_of_series)
        for progid in _progids(scope)
        for location in (r"shell\open\command", "DefaultIcon")
    ]

    changes = []
    for subkey, repair in [*entries, (THUMBNAILER_DLL_KEY, False)]:
        value = _read_default(scope, subkey)
        file = _path_inside(value, old_build)
        # A broken current user entry would keep hiding a valid all users one
        if file is None and repair:
            file = _path_in_abandoned_build(value, new_build.parent.parent)

        if file is not None and (new_build / file).is_file():
            new_value = _TARGET.sub(lambda _, target=new_build / file: str(target), value, count=1)
            changes.append(partial(_set_default, scope, subkey, new_value))
    return changes


def _plan_removal(scope: str, build: Path) -> list[partial]:
    changes = []
    for progid in _progids(scope):
        if _path_inside(_read_default(scope, rf"{progid}\shell\open\command"), build) is None:
            continue
        changes.append(partial(_delete_tree, scope, progid))
        changes.append(partial(_delete_value, scope, r".blend\OpenWithProgids", progid))
        if _read_default(scope, ".blend").lower() == progid.lower():
            changes.append(partial(_delete_value, scope, ".blend", ""))

    if _path_inside(_read_default(scope, THUMBNAILER_DLL_KEY), build) is not None:
        changes.append(partial(_delete_tree, scope, rf"CLSID\{THUMBNAILER_ID}"))
        if _read_default(scope, THUMBNAILER_HANDLER_KEY).lower() == THUMBNAILER_ID.lower():
            changes.append(partial(_delete_tree, scope, THUMBNAILER_HANDLER_KEY))
    return changes


def _plan(scope: str, build: Path, new_build: Path | None) -> list[partial]:
    return _plan_removal(scope, build) if new_build is None else _plan_move(scope, build, new_build)


def _apply(changes: list[partial]) -> bool:
    success = True
    for change in changes:
        description = f"{change.func.__name__}{change.args}"
        try:
            change()
            logger.info(f"Updated .blend association: {description}")
        except (OSError, pywintypes.error):
            logger.exception(f"Failed to update .blend association: {description}")
            success = False
    return success


def _notify_shell() -> None:
    import ctypes

    SHCNE_ASSOCCHANGED = 0x08000000
    ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)


def _is_elevated() -> bool:
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _run_elevated(build: Path, new_build: Path | None) -> bool:
    import pythoncom
    import win32event
    import win32process
    from win32comext.shell import shell, shellcon

    args = [] if is_frozen() else [str(Path(sys.argv[0]).resolve())]
    args += [ELEVATED_COMMAND, "--build", str(build)]
    if new_build is not None:
        args += ["--new-build", str(new_build)]

    pythoncom.CoInitialize()
    try:
        process = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            lpVerb="runas",
            lpFile=sys.executable,
            lpParameters=subprocess.list2cmdline(args),
            nShow=0,
        )["hProcess"]
        win32event.WaitForSingleObject(process, win32event.INFINITE)
        return win32process.GetExitCodeProcess(process) == 0
    except pywintypes.error as e:
        # Also raised when the user declines
        logger.warning(f"Could not update the all users associations: {e}")
        return False
    finally:
        pythoncom.CoUninitialize()


def update_all_users(build: Path, new_build: Path | None = None) -> bool:
    """The process must already be elevated."""
    return _apply(_plan(ALL_USERS, build, new_build))


def update_associations(build: Path, new_build: Path | None = None, scopes=(CURRENT_USER, ALL_USERS)) -> bool:
    """Move the associations of `build` to `new_build`, or remove them if there is none."""
    if sys.platform != "win32":
        return True

    results = []
    for scope in scopes:
        changes = _plan(scope, build, new_build)
        if not changes:
            continue
        if scope == ALL_USERS and not _is_elevated():
            results.append(_run_elevated(build, new_build))
        else:
            results.append(_apply(changes))

    if results:
        _notify_shell()
    return all(results)
