from __future__ import annotations

import re

RELEASE_URL = "https://download.blender.org/release/"
MIRROR_URLS = (
    "https://mirror.clarkson.edu/blender/release/",
    "https://mirrors.dotsrc.org/blender/release/",
    "https://mirrors.ocf.berkeley.edu/blender/release/",
)

_CHALLENGE_MARKERS = (b"Just a moment", b"cf_chl_opt", b"challenge-platform")
_VERSION_RE = re.compile(r"blender-(\d+\.\d+(?:\.\d+)?[a-z]?(?:rc\d+)?)(?=[-.])")
_DIGEST_LENGTHS = {"sha256": 64, "md5": 32}


def is_cloudflare_challenge(headers, content: bytes = b"") -> bool:
    return headers.get("cf-mitigated") == "challenge" or any(marker in content for marker in _CHALLENGE_MARKERS)


def official_url(url: str) -> str:
    for mirror in MIRROR_URLS:
        if url.startswith(mirror):
            return RELEASE_URL + url.removeprefix(mirror)
    return url


def checksum_names(filename: str) -> list[str]:
    """Checksum files that may list a build, strongest algorithm first."""
    match = _VERSION_RE.match(filename)
    if match is None:
        return []
    version = match.group(1)
    stems = (f"blender-{version}", f"release{version.replace('.', '')}")
    return [f"{stem}.{algorithm}" for algorithm in _DIGEST_LENGTHS for stem in stems]


def find_checksum(text: str, filename: str, algorithm: str) -> str | None:
    for line in text.splitlines():
        digest, _, name = line.strip().partition(" ")
        if name.strip().lstrip("*") == filename and re.fullmatch(
            rf"[0-9a-fA-F]{{{_DIGEST_LENGTHS[algorithm]}}}", digest
        ):
            return digest.lower()
    return None
