import argparse
import contextlib
import os
import platform
import sys
from functools import cache
from pathlib import Path
from subprocess import DEVNULL, PIPE, STDOUT, Popen, call, check_call, check_output
from tempfile import NamedTemporaryFile
from typing import Literal

UPDATER_DIR_NAME = ".bl_updater"


@cache
def get_platform() -> Literal["Windows", "Linux", "macOS"]:
    platforms: dict[str, Literal["Windows", "Linux", "macOS"]] = {
        "linux": "Linux",
        "linux1": "Linux",
        "linux2": "Linux",
        "darwin": "macOS",
        "win32": "Windows",
    }

    if sys.platform not in platforms:
        msg = f"Unsupported platform: {sys.platform}"
        raise RuntimeError(msg)

    return platforms[sys.platform]


@cache
def get_architecture() -> str:
    return platform.machine().lower()


@cache
def get_launcher_name() -> tuple[str, str]:
    if sys.platform == "win32":
        return ("Blender Launcher.exe", "Blender Launcher Updater.exe")

    if sys.platform == "darwin":
        return ("Blender Launcher.app", "Blender Launcher Updater.app")

    return ("Blender Launcher", "Blender Launcher Updater")


@cache
def get_installer_name() -> str:
    return "Blender Launcher Installer.exe" if sys.platform == "win32" else "Blender Launcher Installer"


@cache
def get_platform_full():
    return f"{get_platform()}-{platform.release()}"


def show_windows_help(parser: argparse.ArgumentParser):
    with NamedTemporaryFile("w+", suffix=".txt", delete=False) as help_txt_file:
        help_txt_file.write(parser.format_help())
        help_txt_file.flush()
        help_txt_file.close()

        call(["cmd", "/c", "type", help_txt_file.name, "&&", "pause"])
        with contextlib.suppress(FileNotFoundError):
            os.unlink(help_txt_file.name)


def get_environment():
    # Make a copy of the environment
    env = dict(os.environ)
    # For GNU/Linux and *BSD
    lp_key = "LD_LIBRARY_PATH"
    lp_orig = env.get(lp_key + "_ORIG")

    if lp_orig is not None:
        # Restore the original, unmodified value
        env[lp_key] = lp_orig
    else:
        # This happens when LD_LIBRARY_PATH was not set
        # Remove the env var as a last resort
        env.pop(lp_key, None)

    # Removing PyInstaller variables from the environment
    env.pop("_MEIPASS", None)

    for key in list(env.keys()):
        if key.startswith("_PYI"):
            env.pop(key)

    if "PATH" in env:
        paths = env["PATH"].split(os.pathsep)
        bundle_dir = getattr(sys, "_MEIPASS", None)
        paths = [p for p in paths if p != bundle_dir and "_MEI" not in p and "pyi" not in p.lower()]
        env["PATH"] = os.pathsep.join(paths)
    return env


def _popen(args, no_console: bool = True):
    env = get_environment()
    if get_platform() == "Windows":
        import subprocess

        CREATE_NEW_CONSOLE = 0x00000010

        if no_console:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0  # SW_HIDE
            return Popen(
                args,
                shell=False,
                stdin=None,
                stdout=None,
                stderr=None,
                close_fds=True,
                creationflags=CREATE_NEW_CONSOLE,
                startupinfo=startupinfo,
                start_new_session=True,
                env=env,
            )
        else:
            return Popen(
                args,
                shell=False,
                stdin=None,
                stdout=None,
                stderr=None,
                close_fds=True,
                creationflags=CREATE_NEW_CONSOLE,
                env=env,
            )

    return Popen(
        args,
        shell=True,
        stdout=None,
        stderr=None,
        close_fds=True,
        preexec_fn=getattr(os, "setpgrp", None),
        env=env,
    )


def _check_call(args):
    if sys.platform == "win32":
        from subprocess import CREATE_NO_WINDOW

        return check_call(args, creationflags=CREATE_NO_WINDOW, shell=True, stderr=DEVNULL, stdin=DEVNULL)

    return check_call(args, shell=False, stderr=DEVNULL, stdin=DEVNULL)


def _call(args):
    if sys.platform == "win32":
        from subprocess import CREATE_NO_WINDOW

        call(args, creationflags=CREATE_NO_WINDOW, shell=True, stdout=PIPE, stderr=STDOUT, stdin=DEVNULL)
    elif platform == "Linux":
        pass


def _check_output(args):
    if sys.platform == "win32":
        from subprocess import CREATE_NO_WINDOW

        return check_output(args, creationflags=CREATE_NO_WINDOW, shell=True, stderr=DEVNULL, stdin=DEVNULL)

    return check_output(args, shell=False, stderr=DEVNULL, stdin=DEVNULL)


@cache
def is_frozen():
    """
    This function checks if the application is running as a bundled executable
    using a package like PyInstaller. It returns True if the application is "frozen"
    (i.e., bundled as an executable) and False otherwise.
    """

    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


@cache
def is_onedir() -> bool:
    """True for the Windows and Linux builds that keep their dependencies next to the executable."""
    return is_frozen() and Path(getattr(sys, "_MEIPASS", "")).name == "_internal"


@cache
def is_installer() -> bool:
    """The onedir build ships under the installer name, and is installed under the launcher name."""
    return is_onedir() and Path(sys.executable).name == get_installer_name()


def find_app_bundle(executable_path: Path) -> Path | None:
    """
    Find the .app bundle containing the executable.
    Returns the .app directory path, or None if not found.

    First checks the standard macOS app structure (MyApp.app/Contents/MacOS/executable),
    then searches parent directories for any .app bundle.
    """
    # First, check if the executable is in the standard macOS app structure
    # Typical structure: MyApp.app/Contents/MacOS/executable
    # So we need to go up 3 levels
    try:
        potential_app = executable_path.parents[2]
        if potential_app.suffix == ".app" and potential_app.is_dir():
            return potential_app
    except IndexError:
        pass

    # If not found in standard location, search parent directories
    for parent in executable_path.parents:
        if parent.suffix == ".app" and parent.is_dir():
            return parent

    return None


def get_running_app_bundle() -> Path | None:
    """Return the .app bundle of the running process on macOS, else None."""
    if get_platform() != "macOS":
        return None
    return find_app_bundle(Path(sys.executable))


@cache
def get_cwd():
    if is_frozen():
        exe_dir = Path(os.path.dirname(sys.executable))
        # The updater runs from a subfolder but must use the portable config and paths of the install
        return exe_dir.parent if exe_dir.name == UPDATER_DIR_NAME else exe_dir

    return Path.cwd()


@cache
def get_default_library_folder():
    """
    Get the default folder for library storage.
    Windows: %LOCALAPPDATA%\\Blender Launcher
    Linux: $XDG_DATA_HOME/Blender Launcher (fallback: ~/.local/share/Blender Launcher)
    macOS: ~/Applications
    """
    platform = get_platform()
    if platform == "Windows":
        return Path(os.environ["LOCALAPPDATA"]) / "Blender Launcher"
    elif platform == "Linux":
        xdg_data_home = os.environ.get("XDG_DATA_HOME", "")
        if not xdg_data_home.strip():
            xdg_data_home = os.path.expanduser("~/.local/share")
        return Path(xdg_data_home) / "Blender Launcher"
    elif platform == "macOS":
        return Path.home() / "Applications" / "Blender Launcher"

    return get_cwd()


@cache
def get_default_install_folder() -> Path:
    """Per-user location, so that updates do not need administrator rights."""
    if get_platform() == "Windows":
        return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Blender Launcher"
    return Path.home() / ".local" / "opt" / "Blender Launcher"


@cache
def get_config_path():
    platform = get_platform()

    config_path = ""
    if platform == "Windows":
        config_path = os.getenv("LOCALAPPDATA")
    elif platform == "Linux":
        # Borrowed from platformdirs
        path = os.environ.get("XDG_CONFIG_HOME", "")
        if not path.strip():
            path = os.path.expanduser("~/.config")
        config_path = path
    elif platform == "macOS":
        config_path = os.path.expanduser("~/Library/Application Support")

    if not config_path:
        return get_cwd()
    return os.path.join(config_path, "Blender Launcher")


@cache
def local_config():
    return get_cwd() / "Blender Launcher.ini"


@cache
def user_config():
    return Path(get_config_path()) / "Blender Launcher.ini"


def get_config_file():
    # Prioritize local settings for portability
    if (local := local_config()).exists():
        return local
    return user_config()


@cache
def get_cache_path() -> Path:
    platform = get_platform()

    cache_path = ""
    if platform == "Windows":
        cache_path = os.getenv("LOCALAPPDATA")
    elif platform == "Linux":
        # Borrowed from platformdirs
        cache_path = os.environ.get("XDG_CACHE_HOME", "")
        if not cache_path.strip():
            cache_path = os.path.expanduser("~/.cache")
    elif platform == "macOS":
        cache_path = os.path.expanduser("~/Library/Logs")
    if not cache_path:
        return Path(os.getcwd())

    full_path = Path(cache_path) / "Blender Launcher"
    full_path.mkdir(parents=True, exist_ok=True)

    return full_path


def stable_cache_path() -> Path:
    return get_cache_path() / "stable_builds.json"


def bfa_cache_path() -> Path:
    return get_cache_path() / "bforartists_builds.json"


def labels_cache_path() -> Path:
    return get_cache_path() / "pr_labels"


def get_blender_config_folder(
    config_folder_name: str = "Blender Foundation", config_subfolder_name: str = "blender"
) -> Path | None:
    """
    Retrieves the Blender configuration folder.

    Args:
        config_folder_name: Configuration root folder name used on platforms that keep vendor-specific paths.
        config_subfolder_name: Blender configuration subfolder name.

    Returns:
        The detected Blender configuration folder path for the current platform, or ``None`` if unsupported.
    """
    platform = get_platform()

    if platform == "Windows":
        return Path(os.environ.get("APPDATA", ""), config_folder_name, config_subfolder_name)
    elif platform == "Linux":
        return Path(os.environ.get("XDG_CONFIG_HOME", "") or os.path.expanduser("~/.config"), config_subfolder_name)
    elif platform == "macOS":
        return Path(os.path.expanduser("~/Library/Application Support"), config_subfolder_name)
    return None
