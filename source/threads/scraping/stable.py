from __future__ import annotations

import contextlib
import json
import logging
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin

import dateparser
from bs4 import BeautifulSoup
from bs4.filter import SoupStrainer
from i18n import t
from modules.blender_mirrors import MIRROR_URLS, RELEASE_URL, is_cloudflare_challenge, official_url
from modules.build_info import BuildInfo, parse_blender_ver
from modules.platform_utils import get_architecture, get_platform, stable_cache_path
from modules.scraper_cache import ScraperCache
from modules.settings import get_minimum_blender_stable_version
from semver import Version
from threads.scraping.base import BuildScraper, regex_filter

if TYPE_CHECKING:
    from collections.abc import Generator

    from modules.connection_manager import ConnectionManager
    from PySide6.QtCore import SignalInstance

logger = logging.getLogger()


HASH_RE = re.compile(r"\w{12}")
BLENDER_X_X = re.compile(r"Blender(\d+\.\d+)")


class ScraperStable(BuildScraper):
    def __init__(self, man: ConnectionManager, stable_error: SignalInstance, force_build_cache: bool = False):
        super().__init__()
        self.manager = man
        self.stable_error = stable_error
        self.force_build_cache: bool = force_build_cache

        self.cache_path = stable_cache_path()
        self.cache = ScraperCache.from_file_or_default(self.cache_path)
        self.architecture = get_architecture()
        self.platform = get_platform()

    def refresh_cache(self):
        self.cache = ScraperCache.from_file_or_default(self.cache_path)

    def get_branch_name(self) -> str:
        return "stable"

    def scrape(self) -> Generator[BuildInfo, None, None]:
        if not self.force_build_cache:
            yield from self.scrape_stable_releases()
            return

        for platform in ["Windows", "linux", "macOS"]:
            yield from self.scrape_stable_releases(platform)

    def scrape_stable_releases(self, platform=None):
        self._prepare_force_build_cache(platform)

        link_filter = regex_filter(platform)
        minimum_smver_version = self._get_minimum_smver_version()

        url, content, was_challenged = self._fetch_release_index()
        releases = BeautifulSoup(content, "lxml").find_all(href=BLENDER_X_X) if content else []
        if not releases:
            self._report_no_releases(content, was_challenged)
            yield from self._cached_builds(minimum_smver_version)
            return

        cache_modified = False
        for release in releases:
            release_cache_modified = yield from self._process_release(
                release, url, link_filter, minimum_smver_version, platform
            )
            cache_modified = cache_modified or release_cache_modified

        if cache_modified:
            self._save_cache()

    def _prepare_force_build_cache(self, platform):
        # Use for cache building only
        if self.force_build_cache and platform is not None:
            self.platform = platform
            self.cache_path = stable_cache_path().with_name(f"stable_builds_{platform}.json")
            self.cache = ScraperCache.from_file_or_default(self.cache_path)
            logging.debug(f"Scraping stable releases for {platform}")

    def _fetch_release_index(self) -> tuple[str, bytes | None, bool]:
        content, was_challenged = self._fetch_listing(RELEASE_URL)
        if not was_challenged:
            return RELEASE_URL, content, False

        mirror = MIRROR_URLS[0]
        logger.warning(f"download.blender.org returned a Cloudflare challenge page; using {mirror}")
        content, _ = self._fetch_listing(mirror)
        return mirror, content, True

    def _cached_builds(self, minimum_version: Version) -> Generator[BuildInfo, None, None]:
        if self.force_build_cache:
            return
        for version, folder in self.cache.folders.items():
            if version >= minimum_version:
                yield from folder.assets

    def _fetch_listing(self, url) -> tuple[bytes | None, bool]:
        r = self.manager.request("GET", url, timeout=10)
        if r is None:
            return None, False

        content = r.data
        r.release_conn()
        r.close()

        if is_cloudflare_challenge(r.headers, content):
            return None, True
        if r.status >= 400:
            logger.warning(f"HTTP {r.status} for {url}")
            return None, False
        return content, False

    def _report_no_releases(self, content, was_challenged):
        logger.info(f"Failed to gather stable releases for {self.platform}")
        logger.info(content)
        if was_challenged:
            self.stable_error.emit(t("msg.err.stable.cloudflare_blocked"))
        else:
            self.stable_error.emit(t("msg.err.stable.no_releases"))

    def _get_minimum_smver_version(self):
        minimum_version_str = get_minimum_blender_stable_version()
        if minimum_version_str == "None":
            minimum_smver_version = Version(2, 48, 0)
        else:
            major, minor = minimum_version_str.split(".")
            minimum_smver_version = Version(int(major), int(minor), 0)

        if self.force_build_cache:
            minimum_smver_version = Version(2, 48, 0)

        return minimum_smver_version

    def _process_release(self, release, url, link_filter, minimum_smver_version, platform):
        """Yield builds discovered for a single release entry; returns whether the cache was modified."""
        href = release["href"]
        if not isinstance(href, str):
            logger.warning(f"Unexpected type for href: {href}")
            return False
        match = re.search(pattern=BLENDER_X_X, string=href)
        if match is None:
            return False

        ver = parse_blender_ver(match.group(1))
        if ver < minimum_smver_version:
            return False

        # Check modified dates of folders, if available
        date_sibling = release.find_next_sibling(string=True)
        if date_sibling:
            date_str = " ".join(date_sibling.strip().split()[:2])
            with contextlib.suppress(ValueError):
                modified_date = dateparser.parse(date_str)
                if modified_date is None:
                    return False
                if ver not in self.cache:
                    logger.debug(f"Creating new folder for version {ver}")
                    folder = self.cache.new_build(ver)
                else:
                    folder = self.cache[ver]

                cache_modified = False
                # out-of-date mirrors shouldn't replace newer cached builds
                outdated = url != RELEASE_URL and modified_date.replace(tzinfo=None) < folder.modified_date.replace(
                    tzinfo=None
                )
                if folder.modified_date != modified_date and not outdated:
                    folder_url = urljoin(url, href)
                    folder_content, _ = self._fetch_listing(folder_url)
                    if folder_content is None:
                        if not self.force_build_cache:
                            yield from folder.assets
                        return False

                    folder.assets.clear()
                    for build in self.scrap_download_links(folder_url, link_filter, folder_content):
                        folder.assets.append(build)
                        yield build

                    logger.debug(
                        f"Caching {href}: {modified_date} (previous was {folder.modified_date}) for platform {platform}"
                    )
                    folder.modified_date = modified_date
                    cache_modified = True
                else:
                    logger.debug(f"Skipping {href}: {modified_date} for platform {platform}")

                builds = self.cache[ver].assets

                if not self.force_build_cache:
                    yield from builds
                return cache_modified

        folder_url = urljoin(url, href)
        folder_content, _ = self._fetch_listing(folder_url)
        if folder_content is not None:
            yield from self.scrap_download_links(folder_url, link_filter, folder_content)
        return False

    def _save_cache(self):
        cache_path = self.cache_path
        new_file_ver = "0.1"
        # Get Local API file instead of the generated one
        # TODO: Make a function to get app file path if not already done
        if self.force_build_cache:
            cache_path = (
                Path(getattr(sys, "_MEIPASS", "")) / f"files/stable_builds_api_{get_platform().lower()}.json"
                if getattr(sys, "frozen", False)
                else Path(f"source/resources/api/stable_builds_api_{get_platform().lower()}.json").resolve()
            )
            new_file_ver = "1.0"

        try:
            with open(cache_path) as f:
                current_data = json.load(f)
                file_ver = current_data.get("api_file_version", "0.0")
                major, minor = map(int, file_ver.split("."))
                if self.force_build_cache:
                    major += 1
                else:
                    minor += 1
                new_file_ver = f"{major}.{minor}"
                logger.debug(f"Updating cache file version to {new_file_ver}")
        except FileNotFoundError:
            logger.warning("api_file_version file does not exist. Using default 0.1")
        except json.JSONDecodeError:
            logger.exception("Failed to read api_file_version file. Using default 0.1")
        except ValueError:
            logger.exception("Invalid api_file_version version format. Using default 0.1")
        except Exception as e:
            logger.exception(f"Failed to read api_file_version version, using default 0.1: {e}")

        cache_path = self.cache_path
        cache_data = self.cache.to_dict()
        cache_data = {"api_file_version": new_file_ver, **cache_data}

        try:
            with cache_path.open("w", encoding="utf-8") as f:
                json.dump(cache_data, f, indent=1)
                logging.info(f"Saved updated cache to {cache_path}")
        except OSError:
            logger.exception(f"Failed to write cache to {cache_path}")

    def scrap_download_links(self, url, link_filter: re.Pattern, content: bytes, _limit=None):
        soup_stainer = SoupStrainer("a", href=True)
        soup = BeautifulSoup(content, "lxml", parse_only=soup_stainer)

        for tag in soup.find_all(limit=_limit, href=link_filter):
            build_info = self.new_blender_build(tag, url, content)

            if build_info is not None:
                yield build_info

    def new_blender_build(self, tag, url, content):
        link = official_url(urljoin(url, tag["href"])).rstrip("/")

        # Get commit time from content instead of creating a new request for each build
        pattern = re.compile(r'href="[^"]*' + re.escape(tag["href"]) + r'"')

        for line in content.decode("utf-8").splitlines():
            if pattern.search(line):
                time_pattern = r"(\d{1,2}-\w{3}-\d{4})\s+(\d{2}:\d{2})"
                match = re.search(time_pattern, line)
                if match:
                    date = match.group(1)
                    time = match.group(2)
                    datetime_str = f"{date} {time} GMT"
                    parsed_time = dateparser.parse(datetime_str)
                    if parsed_time is not None:
                        commit_time = parsed_time.astimezone()

        build_hash: str | None = None
        stem = Path(link).stem
        match = re.findall(HASH_RE, stem)

        if match:
            build_hash = match[-1].replace("-", "")

        subversion = parse_blender_ver(stem, search=True)

        if self.platform == "macOS":
            # Skip Intel builds on Apple Silicon
            if self.architecture == "arm64" and "arm64" not in link:
                return None

            # Skip Apple Silicon builds on Intel
            if self.architecture == "x64" and "x64" not in link:
                return None

        return BuildInfo(link, str(subversion), build_hash, commit_time, "stable")
