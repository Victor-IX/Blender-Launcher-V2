from __future__ import annotations

import logging
from datetime import datetime
from time import localtime, mktime
from typing import TYPE_CHECKING

from i18n import t
from modules.build_info import BuildInfo
from modules.platform_utils import get_architecture, get_platform
from modules.settings import (
    get_check_for_new_builds_automatically,
    get_last_time_checked_utc,
    get_new_builds_check_frequency,
    get_scrape_bfa_builds,
    get_scrape_daily_builds,
    get_scrape_experimental_builds,
    get_scrape_stable_builds,
    get_scrape_upbge_builds,
    get_scrape_upbge_weekly_builds,
    get_show_daily_archive_builds,
    get_show_experimental_archive_builds,
    get_show_patch_archive_builds,
    set_last_time_checked_utc,
)
from PySide6.QtCore import QThread, QTimer, Signal
from threads.scraping.automated import ScraperAutomated, ScraperPatch
from threads.scraping.bfa import ScraperBfa
from threads.scraping.launcher_updates import LauncherDataUpdater
from threads.scraping.stable import ScraperStable
from threads.scraping.upbge import ScraperUpbgeStable, ScraperUpbgeWeekly

if TYPE_CHECKING:
    from modules.connection_manager import ConnectionManager
    from threads.scraping.base import BuildScraper

logger = logging.getLogger()


class Scraper(QThread):
    links = Signal(BuildInfo)
    new_bl_version = Signal(str, object)
    error = Signal()
    stable_error = Signal(str)
    scraper_failed = Signal(str)  # display name of the scraper that raised

    def __init__(
        self,
        parent,
        man: ConnectionManager,
        build_cache=False,
        simulated_failures: frozenset[str] = frozenset(),
    ):
        QThread.__init__(self)
        self.setObjectName("Scraper Thread")
        self.parent = parent
        self._manager = man
        self.build_cache = build_cache
        self.simulated_failures = simulated_failures
        self.current_version = parent.version

        self.last_time_checked = get_last_time_checked_utc()
        self.finished.connect(self.update_last_time_checked)

        self.platform = get_platform()
        self.architecture = get_architecture()

        self.scrape_stable = get_scrape_stable_builds()
        self.scrape_daily = get_scrape_daily_builds()
        self.scrape_experimental = get_scrape_experimental_builds()
        self.scrape_bfa = get_scrape_bfa_builds()
        self.scrape_upbge = get_scrape_upbge_builds()
        self.scrape_upbge_weekly = get_scrape_upbge_weekly_builds()

        # these are saved because they hold caches
        self.scraper_stable = ScraperStable(self.manager, self.stable_error, self.build_cache)
        self.scraper_bfa = ScraperBfa(self.manager)
        self.scraper_upbge_stable = ScraperUpbgeStable(self.manager)
        self.scraper_upbge_weekly = ScraperUpbgeWeekly(self.manager)
        self.scraper_patch = ScraperPatch(self.manager, "patch")

        self.launcher_data_updater = LauncherDataUpdater(self.manager)

        self._latest_tag_cache = None

        self.timer = QTimer(self)
        self.timer.setInterval(get_new_builds_check_frequency() * 3600000)  # `N`h to ms
        # self.timer.setInterval(20_000)  # 20s to ms
        self.timer.setSingleShot(True)

    @property
    def manager(self):
        return self._manager

    @manager.setter
    def manager(self, man: ConnectionManager):
        self._manager = man
        self.scraper_stable.manager = man
        self.scraper_bfa.manager = man
        self.scraper_upbge_stable.manager = man
        self.scraper_upbge_weekly.manager = man
        self.scraper_patch.manager = man
        self.scraper_patch.label_fetcher.manager = man

    def run(self):
        self.launcher_data_updater.get_api_data_updates()
        self.scraper_stable.refresh_cache()

        self.get_download_links()

        rel = self.launcher_data_updater.check_for_new_releases(self.current_version)
        if rel is not None:
            self.new_bl_version.emit(*rel)

    def scrapers(self):
        scrapers: list[BuildScraper] = []
        if self.scrape_stable:
            scrapers.append(self.scraper_stable)
        if self.scrape_daily:
            scrapers.extend(self.scrape_daily_releases())
        if self.scrape_experimental:
            scrapers.extend(self.scrape_experimental_releases())
        if self.scrape_bfa:
            scrapers.append(self.scraper_bfa)
        if self.scrape_upbge:
            scrapers.append(self.scraper_upbge_stable)
        if self.scrape_upbge_weekly:
            scrapers.append(self.scraper_upbge_weekly)
        return scrapers

    def get_download_links(self):
        ss = self.scrapers()

        for scraper in ss:
            try:
                if self.simulate_failure(scraper):
                    continue
                self.scrape_single(scraper)
            except Exception:
                logger.error("Error when scraping with " + str(scraper) + "!", exc_info=True)
                self.scraper_failed.emit(scraper.display_name())

    def simulate_failure(self, s: BuildScraper) -> bool:
        """Debug hook for --simulate-scrape-failure. Raises to fake a scraper crash"""
        if not self.simulated_failures:
            return False

        if isinstance(s, ScraperStable) and "cloudflare" in self.simulated_failures:
            logger.warning("Simulating a Cloudflare block for stable builds (--simulate-scrape-failure)")
            self.stable_error.emit(t("msg.err.stable.cloudflare_blocked"))
            return True

        if isinstance(s, ScraperAutomated):
            key = "daily" if s.branch.startswith("daily") else "experimental"
        else:
            key = {
                ScraperStable: "stable",
                ScraperBfa: "bfa",
                ScraperUpbgeStable: "upbge",
                ScraperUpbgeWeekly: "upbge-weekly",
            }.get(type(s))

        if "all" in self.simulated_failures or key in self.simulated_failures:
            raise RuntimeError(f"Simulated failure for {key!r} (--simulate-scrape-failure)")
        return False

    def scrape_single(self, s: BuildScraper):
        for build in s.scrape():
            # Filter out builds that don't match the current platform for Windows
            if self.platform.lower() == "windows":
                if self.architecture == "arm64" and "arm64" in build.link:
                    self.links.emit(build)
                    continue
                if self.architecture == "amd64" and (
                    ("x64" in build.link or "windows64" in build.link)
                    or "amd64" in build.link
                    or "bforartists" in build.link.lower()
                    or "upbge" in build.link.lower()
                ):
                    self.links.emit(build)
                    continue

                logger.debug(f"Skipping {build.link} as it doesn't match the current platform")

            else:
                self.links.emit(build)
                continue

    def scrape_daily_releases(self):
        b = "daily"
        if get_show_daily_archive_builds():
            b += "/archive"
        yield ScraperAutomated(self.manager, b)

    def scrape_experimental_releases(self):
        b = "experimental"
        if get_show_experimental_archive_builds():
            b += "/archive"
        yield ScraperAutomated(self.manager, b)
        b = "patch"
        if get_show_patch_archive_builds():
            b += "/archive"
        if b != self.scraper_patch.branch:
            self.scraper_patch = ScraperPatch(self.manager, b)
        yield self.scraper_patch

    def update_last_time_checked(self):
        utcnow = localtime()
        dt = datetime.fromtimestamp(mktime(utcnow)).astimezone()
        set_last_time_checked_utc(dt)
        self.last_time_checked = dt

    def start_timer_if_allowed(self, force=False):
        if force or (get_check_for_new_builds_automatically() and get_new_builds_check_frequency() > 0):
            self.timer.start()
            logging.debug("Scrape timer started.")

    def stop_timer(self):
        self.timer.stop()
        logging.debug("Scrape timer stopped.")
