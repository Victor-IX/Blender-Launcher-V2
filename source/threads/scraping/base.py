from __future__ import annotations

import re
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import TYPE_CHECKING

from modules.platform_utils import get_platform

if TYPE_CHECKING:
    from collections.abc import Generator

    from modules.build_info import BuildInfo


# Accepted values for the `--simulate-scrape-failure` debug flag: scraper branch names, plus extras
SIMULATED_FAILURE_SOURCES = (
    "all",
    "stable",
    "daily",
    "experimental",
    "patch",
    "bforartists",
    "upbge-stable",
    "upbge-weekly",
    "cloudflare",
)


class BuildScraper(ABC):
    @abstractmethod
    def scrape(self) -> Generator[BuildInfo, None, None]: ...

    @abstractmethod
    def get_branch_name(self) -> str:
        """Branch of the builds this scraper produces, matching the downloads tab filters."""


@lru_cache(maxsize=4)
def regex_filter(platform: str | None = None) -> re.Pattern:
    if platform is None:
        platform = get_platform()
    if platform == "Windows":
        regex_filter = r"blender-.+win.+64.+zip$"
    elif platform == "macOS":
        regex_filter = r"blender-.+(macOS|darwin).+dmg$"
    else:
        regex_filter = r"blender-.+lin.+64.+tar+(?!.*sha256).*"

    return re.compile(regex_filter, re.IGNORECASE)
