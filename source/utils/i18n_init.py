import locale
import logging
import os
import subprocess
import sys
from enum import StrEnum
from pathlib import Path

import i18n

logger = logging.getLogger(__name__)

if getattr(sys, "frozen", False):
    LOCALIZATION_PATH = Path(getattr(sys, "_MEIPASS", "")) / "localization/"
else:
    # Fix: use a path relative to the current file instead of hardcoding it
    LOCALIZATION_PATH = Path(__file__).parent.parent / "resources" / "localization"

i18n.load_path.append(LOCALIZATION_PATH)


class Language(StrEnum):
    AUTO = "auto"
    ENGLISH = "en"
    SPANISH = "es"
    FRENCH = "fr"
    JAPANESE = "ja"
    CHINESE = "zh"
    CHINESE_TRADITIONAL = "zh_TW"

    @property
    def display_name(self) -> str:
        names = {
            Language.AUTO: "Auto",
            Language.ENGLISH: "English",
            Language.SPANISH: "Español",
            Language.FRENCH: "Français",
            Language.JAPANESE: "日本語",
            Language.CHINESE: "中文",
            Language.CHINESE_TRADITIONAL: "正體中文 (台灣、香港)",
        }
        return names[self]


def _language_from_locale(loc: str) -> str:
    parts = loc.split(".", 1)[0].replace("-", "_").split("_")
    if parts[0] == "zh" and "Hans" not in parts and {"Hant", "TW", "HK", "MO"} & set(parts):
        return Language.CHINESE_TRADITIONAL
    return parts[0]


def _detect_os_locale() -> str:
    """Detect the language code from the OS locale settings."""
    if sys.platform == "win32":
        import ctypes

        windll = ctypes.windll.kernel32
        try:
            loc = locale.windows_locale[windll.GetUserDefaultUILanguage()]
        except (KeyError, OSError):
            loc = "en_US"
    elif sys.platform == "darwin":
        # On macOS, LANG and friends are not set when launched from Finder/Dock,
        # and Qt/Python's locale detection does not consult the system settings,
        # so read AppleLocale (e.g. "ja_JP") directly via `defaults`.
        try:
            result = subprocess.run(
                ["defaults", "read", "-g", "AppleLocale"],
                capture_output=True,
                text=True,
                timeout=2,
                check=True,
            )
            loc = result.stdout.strip() or "en_US"
        except (subprocess.SubprocessError, OSError):
            loc = os.environ.get("LANG") or locale.getlocale()[0] or "en_US"
    elif (x := os.environ.get("LANG")) is not None:
        loc = x
    elif (x := locale.getlocale()[0]) is not None:
        loc = x
    else:
        loc = "en_US"

    return _language_from_locale(loc)


def _get_saved_language() -> str | None:
    """Read the language setting directly from QSettings."""
    try:
        from modules.settings import get_language

        lang = get_language()
        if lang and lang != Language.AUTO:
            return lang
    except Exception:
        logger.debug("Could not read language setting, using auto-detection")
    return None


# Determine locale: saved preference takes priority over OS detection
loc = _get_saved_language() or _detect_os_locale()

if loc.lower() in ("chinese",):
    loc = "zh"

i18n.set("plural_few", 1)
i18n.set("enable_memoization", True)
i18n.set("locale", loc)
i18n.set("fallback", "en")
i18n.set("skip_locale_root_data", True)
