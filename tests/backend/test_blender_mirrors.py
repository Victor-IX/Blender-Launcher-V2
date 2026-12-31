import hashlib
import re
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import Mock

import pytest
from semver import Version
from urllib3 import HTTPResponse

from source.modules.blender_mirrors import MIRROR_URLS, RELEASE_URL, checksum_names, find_checksum
from source.modules.build_info import BuildInfo
from source.modules.scraper_cache import ScraperCache
from source.threads import downloader
from source.threads.scraping import stable

NAME = "blender-4.5.9-linux-x64.tar.xz"
PATH = f"Blender4.5/{NAME}"
DATA = b"build" * 1000
DIGEST = hashlib.sha256(DATA).hexdigest()
CLARKSON = MIRROR_URLS[0]
INDEX = b'<a href="Blender4.5/">Blender4.5/</a>   21-Apr-2026 07:40   -\n'
FOLDER = f'<a href="{NAME}">{NAME}</a>   21-Apr-2026 07:40   1\n'.encode()


class FakeManager:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def request(self, method, url, headers=None, preload_content=True, **_):
        self.calls.append((url, headers))
        if url.startswith(RELEASE_URL):
            body, status, reply = b"Just a moment", 403, {"cf-mitigated": "challenge"}
        else:
            body = self.pages.get(url)
            status, reply = (404, {}) if body is None else (200, {"Content-Length": str(len(body))})
        return HTTPResponse(BytesIO(body or b""), headers=reply, status=status, preload_content=preload_content)


def make_scraper(monkeypatch, tmp_path, pages, cached_date=None):
    monkeypatch.setattr(stable, "stable_cache_path", lambda: tmp_path / "stable.json")
    monkeypatch.setattr(stable, "get_platform", lambda: "Linux")
    monkeypatch.setattr(stable, "get_minimum_blender_stable_version", lambda: "None")
    monkeypatch.setattr(stable, "regex_filter", lambda _: re.compile("linux.*tar"))
    scraper = stable.ScraperStable(FakeManager(pages), Mock())  # type: ignore
    if cached_date:
        cache = ScraperCache()
        folder = cache.new_build(Version(4, 5, 0), cached_date)
        folder.assets.append(BuildInfo("cached", "4.5.8", None, cached_date.astimezone(), "stable"))
        scraper.cache = cache
    return scraper


def test_scrape_falls_back_to_mirror_with_official_links(monkeypatch, tmp_path):
    scraper = make_scraper(monkeypatch, tmp_path, {CLARKSON: INDEX, CLARKSON + "Blender4.5/": FOLDER})
    assert {b.link for b in scraper.scrape()} == {RELEASE_URL + PATH}
    scraper.stable_error.emit.assert_not_called()
    assert "clarkson" not in (tmp_path / "stable.json").read_text()
    assert all(headers is None for _, headers in scraper.manager.calls)


@pytest.mark.parametrize(
    ("pages", "date", "errors"),
    [
        ({}, datetime(2026, 1, 1, tzinfo=UTC), 1),
        ({CLARKSON: INDEX}, datetime(2026, 1, 1, tzinfo=UTC), 0),
        ({CLARKSON: INDEX, CLARKSON + "Blender4.5/": FOLDER}, datetime(2026, 12, 1, tzinfo=UTC), 0),
    ],
    ids=["no mirror", "no folder", "outdated mirror"],
)
def test_scrape_keeps_cached_builds(monkeypatch, tmp_path, pages, date, errors):
    scraper = make_scraper(monkeypatch, tmp_path, pages, date)
    assert [b.link for b in scraper.scrape()] == ["cached"]
    assert scraper.stable_error.emit.call_count == errors


@pytest.mark.parametrize(
    "response", [None, HTTPResponse(b"Server error", status=500)], ids=["no connection", "server error"]
)
def test_scrape_reports_unavailable_server(monkeypatch, tmp_path, response):
    scraper = make_scraper(monkeypatch, tmp_path, {}, datetime(2026, 1, 1, tzinfo=UTC))
    scraper.manager = Mock(request=Mock(return_value=response))
    assert [b.link for b in scraper.scrape()] == ["cached"]
    scraper.stable_error.emit.assert_called_once()
    scraper.manager.request.assert_called_once()


def official_scraper(monkeypatch, tmp_path, pages):
    scraper = make_scraper(monkeypatch, tmp_path, {})
    scraper.manager.request = lambda _, url, **__: HTTPResponse(pages[url.removeprefix(RELEASE_URL)], status=200)
    return scraper


def test_new_builds_are_sent_once(monkeypatch, tmp_path):
    scraper = official_scraper(monkeypatch, tmp_path, {"": INDEX, "Blender4.5/": FOLDER})
    assert [b.link for b in scraper.scrape()] == [RELEASE_URL + PATH]
    assert [b.link for b in scraper.scrape()] == [RELEASE_URL + PATH]


def test_undated_build_uses_folder_date(monkeypatch, tmp_path):
    pages = {"": INDEX, "Blender4.5/": f'<a href="{NAME}">{NAME}</a>'.encode()}
    (build,) = official_scraper(monkeypatch, tmp_path, pages).scrape()
    assert build.commit_time == datetime(2026, 4, 21, 7, 40, tzinfo=UTC)


@pytest.mark.parametrize("date", [b"", b"??? ???"], ids=["missing", "unreadable"])
def test_undated_folder_is_scraped_without_caching(monkeypatch, tmp_path, date):
    index = b'<a href="Blender4.5/">Blender4.5/</a>  ' + date
    scraper = official_scraper(monkeypatch, tmp_path, {"": index, "Blender4.5/": FOLDER})
    assert [b.link for b in scraper.scrape()] == [RELEASE_URL + PATH]
    assert not scraper.cache.folders


def test_parse_error_keeps_cached_folder(monkeypatch, tmp_path):
    date = datetime(2026, 1, 1, tzinfo=UTC)
    scraper = make_scraper(monkeypatch, tmp_path, {CLARKSON: INDEX, CLARKSON + "Blender4.5/": FOLDER}, date)
    monkeypatch.setattr(scraper, "new_blender_build", Mock(side_effect=ValueError))
    with pytest.raises(ValueError):
        list(scraper.scrape())
    folder = scraper.cache[Version(4, 5, 0)]
    assert [b.link for b in folder.assets] == ["cached"]
    assert folder.modified_date == date
    assert len([url for url, _ in scraper.manager.calls if url.endswith("Blender4.5/")]) == 1


@pytest.mark.parametrize(
    ("architecture", "expected"),
    [("arm64", {"macos-arm64.dmg"}), ("x86_64", {"macos-x64.dmg", "macOS.dmg"})],
)
@pytest.mark.parametrize("cached", [True, False])
def test_macos_only_shows_matching_architecture(monkeypatch, tmp_path, architecture, expected, cached):
    suffixes = ("macos-arm64.dmg", "macos-x64.dmg", "macOS.dmg")
    names = [f"blender-4.5.9-{suffix}" for suffix in suffixes]
    folder = "".join(f'<a href="{n}">{n}</a>   21-Apr-2026 07:40   1\n' for n in names).encode()
    scraper = official_scraper(monkeypatch, tmp_path, {"": INDEX, "Blender4.5/": folder})
    monkeypatch.setattr(stable, "regex_filter", lambda _: re.compile("dmg$"))
    scraper.platform = "macOS"
    scraper.architecture = architecture
    if cached:
        list(scraper.scrape())
        scraper._fetch_folder_builds = Mock(side_effect=AssertionError)
    assert {b.link.partition("4.5.9-")[2] for b in scraper.scrape()} == expected
    assert len(scraper.cache[Version(4, 5, 0)].assets) == len(suffixes)


def run_download(monkeypatch, tmp_path, pages, link=RELEASE_URL + PATH):
    monkeypatch.setattr(downloader, "get_library_folder", lambda: tmp_path)
    manager = FakeManager(pages)
    task = downloader.DownloadTask(manager, link)  # type: ignore
    finished, failed = [], []
    task.finished.connect(finished.append)
    task.failed.connect(lambda: failed.append(True))
    task.run()
    return finished, failed, tmp_path / ".temp" / NAME


def checksums(*mirrors):
    return {f"{m}Blender4.5/blender-4.5.9.sha256": f"{DIGEST}  {NAME}\n".encode() for m in mirrors}


def test_download_skips_tampered_mirror(monkeypatch, tmp_path):
    pages = {MIRROR_URLS[0] + PATH: b"evil", MIRROR_URLS[1] + PATH: DATA, **checksums(*MIRROR_URLS)}
    finished, failed, dist = run_download(monkeypatch, tmp_path, pages)
    assert finished == [dist]
    assert not failed
    assert dist.read_bytes() == DATA


@pytest.mark.parametrize("sums", [{}, checksums(MIRROR_URLS[0])], ids=["no checksum", "only its own checksum"])
def test_download_refuses_unverified_build(monkeypatch, tmp_path, sums):
    finished, failed, dist = run_download(monkeypatch, tmp_path, {MIRROR_URLS[0] + PATH: DATA, **sums})
    assert not finished
    assert failed == [True]
    assert not dist.exists()


def test_mirror_link_is_verified(monkeypatch, tmp_path):
    pages = {CLARKSON + PATH: b"evil", **checksums(*MIRROR_URLS)}
    finished, failed, dist = run_download(monkeypatch, tmp_path, pages, link=CLARKSON + PATH)
    assert not finished
    assert failed == [True]
    assert not dist.exists()


def test_checksum_lookup():
    assert checksum_names("blender-2.79b-windows64.zip")[1] == "release279b.sha256"
    assert find_checksum(f"{DIGEST} *{NAME}", NAME, "sha256") == DIGEST
    assert find_checksum(f"{DIGEST}  other-{NAME}", NAME, "sha256") is None
