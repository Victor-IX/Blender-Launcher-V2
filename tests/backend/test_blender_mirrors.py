import hashlib
import re
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import Mock

import pytest
from modules.blender_mirrors import MIRROR_URLS, RELEASE_URL, checksum_names, find_checksum
from modules.build_info import BuildInfo
from modules.scraper_cache import ScraperCache
from semver import Version
from threads import downloader
from threads.scraping import stable
from urllib3 import HTTPResponse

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
    scraper = stable.ScraperStable(FakeManager(pages), Mock())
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


def run_download(monkeypatch, tmp_path, pages):
    monkeypatch.setattr(downloader, "get_library_folder", lambda: tmp_path)
    manager = FakeManager(pages)
    task = downloader.DownloadTask(manager, RELEASE_URL + PATH)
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


def test_checksum_lookup():
    assert checksum_names("blender-2.79b-windows64.zip")[1] == "release279b.sha256"
    assert find_checksum(f"{DIGEST} *{NAME}", NAME, "sha256") == DIGEST
    assert find_checksum(f"{DIGEST}  other-{NAME}", NAME, "sha256") is None
