from __future__ import annotations

import logging
import shlex
import shutil
import sys
from pathlib import Path

from modules.file_utils import retry_on_permission_error
from modules.platform_utils import (
    UPDATER_DIR_NAME,
    _popen,
    get_cwd,
    get_default_install_folder,
    get_launcher_name,
    is_onedir,
)
from modules.settings import get_install_location

logger = logging.getLogger()

STAGING_DIR_NAME = ".bl_update"


def copy_onedir_launcher(destination: Path, exe_name: str) -> Path:
    """Copy only the launcher's own files, as its folder may also hold user files."""
    internal = Path(getattr(sys, "_MEIPASS", ""))
    exe = destination / exe_name
    shutil.copytree(internal, destination / internal.name, symlinks=True, dirs_exist_ok=True)
    retry_on_permission_error(shutil.copy, sys.executable, exe)
    return exe


def create_updater() -> Path:
    """Copy the launcher, so the original can be replaced while the copy runs."""
    bl_name, blu_name = get_launcher_name()
    cwd = get_cwd()

    if is_onedir():
        updater_dir = cwd / UPDATER_DIR_NAME
        shutil.rmtree(updater_dir, ignore_errors=True)
        return copy_onedir_launcher(updater_dir, blu_name)

    updater = cwd / blu_name
    retry_on_permission_error(shutil.copy, cwd / bl_name, updater)
    return updater


def replace_launcher_files(new_dir: Path, install_dir: Path, backup_dir: Path) -> bool:
    """Move the content of new_dir into install_dir, or restore the previous files on failure."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    backed_up: list[str] = []
    installed: list[str] = []
    try:
        names = [item.name for item in new_dir.iterdir()]
        for name in names:
            if (install_dir / name).exists():
                retry_on_permission_error((install_dir / name).rename, backup_dir / name)
                backed_up.append(name)
        for name in names:
            retry_on_permission_error((new_dir / name).rename, install_dir / name)
            installed.append(name)
    except OSError:
        logger.exception("Failed to install update; restoring previous version")
        for name in installed:
            retry_on_permission_error((install_dir / name).rename, new_dir / name)
        for name in backed_up:
            retry_on_permission_error((backup_dir / name).rename, install_dir / name)
        return False
    return True


def get_suggested_install_folder() -> Path:
    location = get_install_location()
    if location is not None and location.is_dir():
        return location
    return get_default_install_folder()


def install_launcher(destination: Path) -> Path:
    """Install the launcher in destination, replacing the version that is already there."""
    exe_name = get_launcher_name()[0]
    staging = destination / STAGING_DIR_NAME
    shutil.rmtree(staging, ignore_errors=True)
    copy_onedir_launcher(staging / "new", exe_name)
    installed = replace_launcher_files(staging / "new", destination, staging / "old")
    shutil.rmtree(staging, ignore_errors=True)
    if not installed:
        raise OSError(f"Could not replace the launcher in {destination}. Close Blender Launcher and try again.")
    return destination / exe_name


def delete_after_exit(folder: Path):
    """Delete a folder from a detached process, once this one had time to exit."""
    if sys.platform == "win32":
        _popen(f'cmd.exe /d /c "ping -n 5 127.0.0.1 > nul & rmdir /s /q "{folder}""')
    else:
        _popen(f"sleep 4 && rm -rf {shlex.quote(str(folder))}")
