import shutil
import uuid

import pytest

from source.modules.platform_utils import get_config_file
from tests.config import SKIP_TESTS_THAT_MODIFY_CONFIG

cfg = get_config_file()
cfg_bak = cfg.parent / "Blender Launcher.ini.bak"
cfg_existed = cfg.exists()


def pytest_sessionstart(session: pytest.Session):
    if not SKIP_TESTS_THAT_MODIFY_CONFIG:  # noqa: SIM102
        # move the dev's config to a different spot
        if cfg_existed:
            # print("MOVE ", cfg, "TO", cfg_bak)
            shutil.copy(cfg, cfg_bak)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode):
    if not SKIP_TESTS_THAT_MODIFY_CONFIG:
        # move the dev's config back
        if cfg_existed:
            # print("MOVE ", cfg_bak, "TO", cfg)
            shutil.copy(cfg_bak, cfg)
        elif cfg.exists():  # the cfg was made by tests and should be deleted
            cfg.unlink()


@pytest.fixture(scope="session", autouse=True)
def qapplication():
    from PySide6.QtWidgets import QApplication

    app = QApplication(["blender-launcher-v2"])
    yield app


@pytest.fixture
def temp_registry(monkeypatch: pytest.MonkeyPatch):
    """
    Point winreg.HKEY_CURRENT_USER at an empty throwaway subkey, so code under test uses the
    real winreg without ever reaching the user's own entries. Windows only.
    """
    import winreg

    import win32api

    real_hkcu = winreg.HKEY_CURRENT_USER
    subkey = rf"Software\BlenderLauncherV2Tests-{uuid.uuid4().hex}"

    with winreg.CreateKey(real_hkcu, subkey) as root:
        monkeypatch.setattr(winreg, "HKEY_CURRENT_USER", root)
        try:
            yield root
        finally:
            win32api.RegDeleteTree(real_hkcu, subkey)
