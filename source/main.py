from __future__ import annotations

import argparse
import gettext
import logging
import os
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Sequence

import modules._resources_rc  # noqa: F401
import utils.i18n_init  # noqa: F401
from modules import argument_parsing as ap
from modules.blend_association import ELEVATED_COMMAND, update_all_users
from modules.cli_launching import cli_launch
from modules.file_utils import retry_on_permission_error
from modules.fonts import Fonts
from modules.platform_utils import (
    _check_call,
    _popen,
    get_cache_path,
    get_cwd,
    get_launcher_name,
    get_platform,
    get_running_app_bundle,
    is_frozen,
)
from modules.settings import get_auto_register_winget, get_log_level
from modules.shortcut import register_windows_filetypes, unregister_windows_filetypes
from modules.uninstall import perform_uninstall
from modules.version_matcher import VALID_FULL_QUERIES, VERSION_SEARCH_SYNTAX
from modules.winget_integration import register_with_winget
from PySide6.QtCore import QFile, QTextStream
from PySide6.QtWidgets import QApplication
from semver import Version
from threads.scraping.base import SIMULATED_FAILURE_SOURCES
from utils.dpi import apply_scale_factor
from utils.logger import setup_logging

version = Version(
    2,
    8,
    3,
    # prerelease="rc.1",
)


_ = gettext.gettext
logger = logging.getLogger(__name__)


def handle_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    logger.error(
        f"{get_platform()} - Blender Launcher {version}",
        exc_info=(exc_type, exc_value, exc_traceback),
    )


def add_help(parser: ArgumentParser):
    parser.add_argument(
        parser.prefix_chars + "h",
        parser.prefix_chars * 2 + "help",
        action="store_true",
        help="show this help message and exit",
    )


def main():
    parser = ArgumentParser(description=f"Blender Launcher ({version})", add_help=False)
    add_help(parser)

    subparsers = parser.add_subparsers(dest="command")

    update_parser = subparsers.add_parser(
        "update",
        help="Update the application to a new version. Run 'update --help' to see available options.",
        add_help=False,
    )
    add_help(update_parser)
    update_parser.add_argument("version", help="Version to update to.", nargs="?")

    parser.add_argument("-d", "-debug", "--debug", help="Enable debug logging.", action="store_true")
    parser.add_argument("-set-library-folder", help="Set library folder", type=Path)
    parser.add_argument("-force-first-time", help="Force the first time setup", action="store_true")
    parser.add_argument(
        "--offline",
        "-offline",
        help="Run the application offline. (Disables scraper threads and update checks)",
        action="store_true",
    )
    parser.add_argument(
        "--build-cache",
        help="Launch the app and cache all the available builds.",
        action="store_true",
    )
    parser.add_argument(
        "--instanced",
        "-instanced",
        help="Do not check for existing instance.",
        action="store_true",
    )
    parser.add_argument(
        "--simulate-scrape-failure",
        nargs="+",
        choices=SIMULATED_FAILURE_SOURCES,
        default=[],
        metavar="SOURCE",
        help=(
            "Debug: make the given build scrapers fail to test error feedback. "
            f"Choices: {', '.join(SIMULATED_FAILURE_SOURCES)}. "
            "'cloudflare' fakes a Cloudflare block on stable builds."
        ),
    )

    launch_parser = subparsers.add_parser(
        "launch",
        help=(
            "Launch a specific version of Blender. If not file or version is specified, "
            "Quick launch is chosen. Run 'launch --help' to see available options."
        ),
        add_help=False,
    )
    add_help(launch_parser)
    grp = launch_parser.add_mutually_exclusive_group()
    grp.add_argument("-f", "--file", type=Path, help="Path to a specific Blender file to launch.")
    grp.add_argument(
        "-ol",
        "--open-last",
        action="store_true",
        help="Open the last file in the specified blender build",
    )

    launch_parser.add_argument("-v", "--version", help=f"Version to launch. {VERSION_SEARCH_SYNTAX}")
    launch_parser.add_argument(
        "-c",
        "--cli",
        action="store_true",
        help="Launch Blender from CLI. does not open any QT frontend. WARNING: LIKELY DOES NOT WORK IN WINDOWS BUNDLED EXECUTABLE",
    )
    launch_parser.add_argument(
        "blender_args",
        nargs=argparse.REMAINDER,
        help="Additional arguments to pass to Blender, should be provided after double dash. E.g. 'launch -- --background',",
    )

    if sys.platform == "win32":
        subparsers.add_parser(
            "register",
            help="Registers the program to read .blend builds. Adds Blender Launcher to the Open With window. (WIN ONLY)",
        )
        subparsers.add_parser("unregister", help="Undoes the changes that `register` makes. (WIN ONLY)")

        associations_parser = subparsers.add_parser(ELEVATED_COMMAND, add_help=False)
        associations_parser.add_argument("--build", type=Path, required=True)
        associations_parser.add_argument("--new-build", type=Path)

        uninstall_parser = subparsers.add_parser(
            "uninstall",
            help="Fully uninstall Blender Launcher: removes settings, registry entries, shortcuts, and cached data. (WINDOWS ONLY)",
            add_help=False,
        )
        add_help(uninstall_parser)
        uninstall_parser.add_argument(
            "--quiet",
            "-q",
            action="store_true",
            help="Uninstall without confirmation prompt (used by winget).",
        )

    input_args = None

    # Shortcut for launching
    small_parser = ArgumentParser(add_help=False)
    small_parser.add_argument("file", nargs="?", type=Path)
    args, argv = small_parser.parse_known_args()
    if args.file is not None and args.file.exists():
        input_args = ["launch", "-f", str(args.file)]

    args, argv = parser.parse_known_args(input_args)

    if argv:
        msg = _("unrecognized arguments: ") + " ".join(argv)
        ap.error(parser, msg)

    # Custom help is necessary for frozen Windows builds
    if args.help:
        ap.show_help(parser, update_parser, launch_parser, args)
        sys.exit(0)

    setup_logging(
        log_path=get_cache_path().absolute() / "blender-launcher.log",
        level="DEBUG" if args.debug else get_log_level(),
        max_bytes=1 * 1024 * 1024,  # 1 MB
        backup_count=2,
        format_string="[%(asctime)s:%(levelname)s] %(message)s",
    )
    sys.excepthook = handle_exception

    # Log Blender Launcher version
    logger.info(f"Blender Launcher Version: {version}")

    if args.command == ELEVATED_COMMAND:
        sys.exit(0 if update_all_users(args.build, args.new_build) else 1)

    with apply_scale_factor():
        # Create an instance of application and set its core properties
        app = QApplication(["blender-launcher-v2"])
        app.setApplicationName("blender-launcher-v2")
        app.setStyle("Fusion")
        app.setApplicationVersion(str(version))

        # app style
        file = QFile(":resources/styles/global.qss")
        file.open(QFile.OpenModeFlag.ReadOnly | QFile.OpenModeFlag.Text)
        style_sheet = QTextStream(file).readAll()
        app.setStyleSheet(style_sheet)
        app.setFont(Fonts.get().font_10)

    set_lib_folder: Path | None = args.set_library_folder
    if set_lib_folder is not None:
        start_set_library_folder(app, str(set_lib_folder))

    if args.command == "update":
        start_update(app, args.instanced, args.version)

    if args.command == "launch":
        blender_args: list[str] = args.blender_args.copy()
        # Skip only first `--`, as it also can be a valid argument to pass to Blender.
        if "--" in blender_args:
            blender_args.remove("--")
        start_launch(
            app,
            args.file,
            args.version,
            args.open_last,
            cli=args.cli,
            blender_args=blender_args,
        )

    if args.command == "register":
        start_register()
    if args.command == "unregister":
        start_unregister()
    if args.command == "uninstall":
        perform_uninstall(args.quiet)

    if not args.instanced:
        check_for_instance()

    # Register with WinGet on startup
    if get_platform() == "Windows" and get_auto_register_winget():
        register_with_winget(sys.executable, str(version))

    from windows.main_window import BlenderLauncher

    app.setQuitOnLastWindowClosed(False)

    BlenderLauncher(
        app=app,
        version=version,
        offline=args.offline,
        build_cache=args.build_cache,
        force_first_time=args.force_first_time,
        simulated_scrape_failures=frozenset(args.simulate_scrape_failure),
    )
    sys.exit(app.exec())


def start_set_library_folder(app: QApplication, lib_folder: str):
    from i18n import t
    from modules.settings import set_library_folder
    from windows.popup_window import Popup

    if set_library_folder(str(lib_folder)):
        logging.info(f"Library folder set to {lib_folder!s}")
    else:
        logging.error("Failed to set library folder")
        Popup.warning(
            message=t("msg.err.folder_invalid"),
            buttons=Popup.Button.QUIT,
        ).show()
        sys.exit(app.exec())


def start_update(app: QApplication, is_instanced: bool, tag: str | None):
    import shutil

    from windows.update_window import BlenderLauncherUpdater

    if is_instanced or not is_frozen():
        BlenderLauncherUpdater(app=app, version=version, release_tag=tag)
        sys.exit(app.exec())
    else:
        # Copy the launcher to the updater position
        bl_name, blu_name = get_launcher_name()

        if get_platform() == "macOS":
            # The launcher is a .app bundle: ditto copies the whole bundle, then
            # relaunch it as the instanced updater.
            app_bundle = get_running_app_bundle()
            if app_bundle is None:
                logger.error("Could not locate the running .app bundle; cannot self-update.")
                sys.exit(1)
            updater_bundle = app_bundle.parent / blu_name
            if updater_bundle.exists():
                shutil.rmtree(updater_bundle, ignore_errors=True)
            _check_call(["ditto", app_bundle.as_posix(), updater_bundle.as_posix()])
            _popen(f'open -n "{updater_bundle.as_posix()}" --args --instanced update')
            sys.exit(0)

        cwd = get_cwd()
        source = cwd / bl_name
        dist = cwd / blu_name
        retry_on_permission_error(shutil.copy, source, dist)

        # Run the updater with the instanced flag
        if get_platform() == "Windows":
            _popen([blu_name, "--instanced", "update"], no_console=False)
        elif get_platform() == "Linux":
            os.chmod(blu_name, 0o744)
            _popen(f' "{blu_name}" --instanced update')
        sys.exit(0)


def start_launch(
    app: QApplication,
    file: Path | None = None,
    version_query: str | None = None,
    open_last: bool = False,
    cli: bool = False,
    blender_args: Sequence[str] = (),
) -> NoReturn:
    from modules.version_matcher import VersionSearchQuery
    from windows.launching_window import LaunchingWindow

    # convert version_query to VersionSearchQuery
    if version_query is not None:
        try:
            query = VersionSearchQuery.parse(version_query)
        except Exception:
            print("Failed to parse query")
            print(VERSION_SEARCH_SYNTAX)
            print("Valid version queries include: ")
            print(VALID_FULL_QUERIES)
            sys.exit(1)
    else:
        query = None

    # remove quotes around file path if they exist
    if file is not None:
        file = Path(str(file).strip('"'))

    if cli:
        cli_launch(
            file=file,
            version_query=query,
            open_last=open_last,
            blender_args=blender_args,
        )
        sys.exit(1)
    else:
        LaunchingWindow(app, version_query=query, blendfile=file, open_last=open_last).show()
        sys.exit(app.exec())


def start_register():
    import sys

    register_windows_filetypes()

    sys.exit(0)


def start_unregister():
    import sys

    unregister_windows_filetypes()
    sys.exit(0)


def check_for_instance():
    from PySide6.QtCore import QByteArray
    from PySide6.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer("blender-launcher-server")
    is_running = socket.waitForConnected()
    if is_running:
        socket.write(QByteArray(str(version).encode()))
        socket.waitForBytesWritten()
        socket.close()
        sys.exit()


if __name__ == "__main__":
    main()
