from __future__ import annotations

import logging
import os
import shutil
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from i18n import t
from modules.platform_utils import get_platform, is_installer, local_config
from modules.settings import set_first_time_setup_seen
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget, QWizard
from windows.base_window import BaseWindow

from .wizard_pages import (
    AppearancePage,
    BackgroundRunningPage,
    BasicOnboardingPage,
    ChooseLibraryPage,
    CommittingPage,
    ErrorOccurredPage,
    InstallPage,
    PropogatedSettings,
    RepoSelectPage,
    ShortcutsPage,
    WelcomePage,
)

if TYPE_CHECKING:
    from PySide6.QtGui import QCloseEvent
    from semver import Version
    from windows.main_window import BlenderLauncher


@dataclass
class Committer(QThread):
    pages: list[BasicOnboardingPage]

    def __post_init__(self):
        super().__init__()
        self.setObjectName("OnboardingCommitter")


    completed = Signal()
    err = Signal(tuple)

    def run(self):
        finished_pages = ""
        try:
            for page in self.pages:
                page.evaluate()
                txt = t("wizard.committing.finished_page", page=page)
                logging.info(txt)
                finished_pages += txt + "\n"
            self.completed.emit()
        except Exception:
            # show the exception
            exc = traceback.format_exc()
            text = t(
                "wizard.error.occurred",
                finished_pages=finished_pages,
                page=page.title(),
                exc=exc,
            )
            self.err.emit((exc, text))


class OnboardingWindow(BaseWindow):
    accepted = Signal()
    cancelled = Signal()

    def __init__(self, version: Version, parent: BlenderLauncher, install_only: bool = False):
        super().__init__()

        self.launcher = parent

        self.setWindowTitle(t("wizard.install.title" if install_only else "wizard.title"))
        self.setMinimumWidth(768)
        self.setMinimumHeight(512)
        # A wizard showing the settings being configured
        self.wizard = QWizard(self)
        self.wizard.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.wizard.setPixmap(QWizard.WizardPixmap.LogoPixmap, parent.icons.taskbar.pixmap(64, 64))
        self.wizard.button(QWizard.WizardButton.NextButton).setProperty("CreateButton", True)
        self.wizard.button(QWizard.WizardButton.BackButton).setProperty("CreateButton", True)
        self.wizard.button(QWizard.WizardButton.CancelButton).setProperty("CancelButton", True)
        self.wizard.button(QWizard.WizardButton.FinishButton).setProperty("LaunchButton", True)
        self.wizard.setButtonText(QWizard.WizardButton.NextButton, f"> {t('act.next')}")
        self.wizard.setButtonText(QWizard.WizardButton.BackButton, f"< {t('act.back')}")
        self.wizard.setButtonText(QWizard.WizardButton.CancelButton, t("act.cancel"))
        self.wizard.setButtonText(QWizard.WizardButton.FinishButton, t("act.finish"))

        # A wizard shown during the execution stage
        self.commit_wizard = QWizard(self)
        self.commit_wizard.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.commit_wizard.setButtonLayout([])

        # A wizard shown when an error occurs
        self.error_wizard = QWizard(self)
        self.error_wizard.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.error_wizard.button(QWizard.WizardButton.CancelButton).setProperty("CancelButton", True)
        self.error_wizard.button(QWizard.WizardButton.FinishButton).setProperty("LaunchButton", True)
        self.error_wizard.setButtonText(QWizard.WizardButton.CancelButton, t("act.cancel"))
        self.error_wizard.setButtonText(QWizard.WizardButton.FinishButton, t("act.ok"))

        self.prop_settings = PropogatedSettings()

        self.pages: list[BasicOnboardingPage]
        if install_only:
            self.pages = [
                InstallPage(self.prop_settings, parent),
                ShortcutsPage(self.prop_settings, parent),
            ]
        else:
            self.pages = [
                WelcomePage(version, self.prop_settings, parent),
                *([InstallPage(self.prop_settings, parent)] if is_installer() else []),
                ChooseLibraryPage(self.prop_settings, parent),
                RepoSelectPage(self.prop_settings, parent),
                ShortcutsPage(self.prop_settings, parent),
                AppearancePage(self.prop_settings, parent),
                BackgroundRunningPage(self.prop_settings, parent),
            ]

        for page in self.pages:
            self.wizard.addPage(page)

        self.committer = Committer(self.pages)
        self.committer.completed.connect(self.__commiter_completed)
        self.committer.err.connect(self.__commiter_errored)
        self.committing_page = CommittingPage(parent)
        self.commit_wizard.addPage(self.committing_page)
        self.error_page = ErrorOccurredPage(parent)
        self.error_wizard.addPage(self.error_page)

        widget = QWidget(self)
        self.central_layout = QVBoxLayout(widget)
        self.central_layout.setContentsMargins(1, 1, 1, 1)
        self.central_layout.addWidget(self.wizard)
        self.central_layout.addWidget(self.commit_wizard)
        self.central_layout.addWidget(self.error_wizard)

        self.setCentralWidget(widget)

        self.wizard.accepted.connect(self.__accepted)
        self.wizard.rejected.connect(self.__rejected)
        self.error_wizard.accepted.connect(self.__accept_ignore_errors)
        self.error_wizard.rejected.connect(self.__rejected)
        self._rejected = False
        self._accepted = False
        self.commit_wizard.hide()
        self.error_wizard.hide()

    def __accepted(self):
        # Run all of the page evaluation
        self.wizard.hide()
        self.commit_wizard.show()
        self.committer.start()

    def __commiter_completed(self):
        if is_installer():
            self.__finish_install()
            return

        self.accepted.emit()
        self._accepted = True
        set_first_time_setup_seen(True)
        if self.prop_settings.exe_changed:
            logging.info(f"Deleting {sys.executable} after restarting")
            if get_platform() == "Windows":
                self.delete_with_timeout(Path(sys.executable))
            self.launcher.restart_app(self.prop_settings.exe_location.parent)
        self.close()

    def __finish_install(self):
        self._accepted = True
        set_first_time_setup_seen(True)
        install_dir = self.prop_settings.exe_location.parent
        if local_config().exists() and not (install_dir / local_config().name).exists():
            shutil.copy(local_config(), install_dir)
        # The installed launcher would otherwise keep the installer folder locked on Windows
        os.chdir(install_dir)
        self.launcher.restart_app(install_dir)
        self.close()

    def __commiter_errored(self, exc_str):
        self.commit_wizard.hide()
        exc, s = exc_str
        logging.error(exc)
        self.error_page.output.setText(s)
        self.error_wizard.show()

    def __rejected(self):
        self.cancelled.emit()
        self._rejected = True
        self.close()

    def __accept_ignore_errors(self):
        if is_installer():
            if self.prop_settings.exe_changed:
                self.__finish_install()
            else:
                self.__rejected()
            return

        self.accepted.emit()
        self._accepted = True
        set_first_time_setup_seen(True)
        self.close()

    def closeEvent(self, event: QCloseEvent):
        if self._accepted:
            event.accept()
            return

        if not self._rejected:
            event.ignore()
            self.__rejected()

    def delete_with_timeout(self, pth: Path):
        """Creates a batch script that deletes the path"""
        assert sys.platform == "win32", "There is no reason to call OnboardingWindow.delete_with_timeout on Linux/Mac"
        # create the batch script
        temploc = os.environ["TEMP"]
        batpth = os.path.join(temploc, "blv2-cleanup.bat")
        with open(batpth, "w") as file:
            file.write(
                "\n".join(
                    [
                        "timeout /t 2",
                        f'DEL /F "{pth}"',
                        f'DEL /F "{batpth}"',
                    ]
                )
            )
        os.startfile(batpth, show_cmd=0)
