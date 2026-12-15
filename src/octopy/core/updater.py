"""Lightweight, zero-dependency GitHub Releases update checker for OCToPy.

Strictly on-demand and read-only: queries the public GitHub Releases API over HTTPS
without sending telemetry or downloading/executing binaries automatically.
"""

from __future__ import annotations

import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from octopy import APP_NAME, __version__

GITHUB_REPO_SLUG = "alexgomb/octopy"
GITHUB_RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO_SLUG}/releases"

_VERSION_RE = re.compile(r"^\s*[vV]?(\d+(?:\.\d+)*)(.*)$")


@dataclass(frozen=True)
class ReleaseAsset:
    """Downloadable binary asset attached to a GitHub Release."""

    name: str
    download_url: str
    size_bytes: int = 0

    @property
    def size_mb_str(self) -> str:
        if self.size_bytes <= 0:
            return ""
        return f"{self.size_bytes / (1024.0 * 1024.0):.1f} MB"


@dataclass(frozen=True)
class UpdateCheckResult:
    """Structured result of checking GitHub Releases for a newer OCToPy version."""

    current_version: str
    latest_version: str = ""
    update_available: bool = False
    release_url: str = GITHUB_RELEASES_PAGE_URL
    release_name: str = ""
    published_at: str = ""
    release_notes: str = ""
    assets: list[ReleaseAsset] = field(default_factory=list)
    recommended_asset: ReleaseAsset | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


def parse_version_tuple(version: str) -> tuple[tuple[int, ...], int, str]:
    """Parse a semantic version string into a sortable ``(nums, stability, pre)`` key.

    Examples:
        - ``"v3.1.1"`` -> ``((3, 1, 1), 1, "")``
        - ``"3.1.1-rc1"`` -> ``((3, 1, 1), 0, "rc1")``  (sorts strictly before ``3.1.1``)
        - ``"3.10.0"`` > ``"3.2.0"``
    """
    m = _VERSION_RE.match(version or "")
    if not m:
        return ((0,), 0, "")
    raw_nums = tuple(int(part) for part in m.group(1).split("."))
    # Strip trailing zeros so "3.1" and "3.1.0" compare equal
    trimmed = list(raw_nums)
    while len(trimmed) > 1 and trimmed[-1] == 0:
        trimmed.pop()
    suffix = m.group(2).strip()
    # Ignore build metadata (+...) for precedence; hyphen/alpha suffix marks pre-release
    pre = suffix.split("+", 1)[0].lstrip("-.").strip().lower()
    stability = 0 if pre else 1
    return (tuple(trimmed), stability, pre)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if ``latest`` represents a strictly newer version than ``current``."""
    if not latest or not current:
        return False
    return parse_version_tuple(latest) > parse_version_tuple(current)


def pick_recommended_asset(
    assets: list[ReleaseAsset],
    platform_name: str | None = None,
) -> ReleaseAsset | None:
    """Pick the most suitable release binary asset for the active operating system."""
    plat = (platform_name or sys.platform).lower()
    if not assets:
        return None

    if plat.startswith("win"):
        # Prefer portable ZIP (fast launch, fewer antivirus false positives), fallback .exe
        for asset in assets:
            low = asset.name.lower()
            if "windows" in low and low.endswith(".zip"):
                return asset
        for asset in assets:
            if asset.name.lower().endswith(".exe"):
                return asset
        return None

    if plat == "darwin":
        for asset in assets:
            if asset.name.lower().endswith(".dmg"):
                return asset
        for asset in assets:
            low = asset.name.lower()
            if "macos" in low and low.endswith(".zip"):
                return asset
        return None

    # Linux installs run from source / git checkout rather than a single prebuilt binary
    return None


def detect_git_checkout_dir() -> Path | None:
    """Return the local Git repository root if running from an unfrozen source checkout."""
    if getattr(sys, "frozen", False):
        return None
    candidate = Path(__file__).resolve().parents[3]
    if (candidate / ".git").exists():
        return candidate
    return None


def build_linux_update_command(repo_dir: Path | None = None) -> str:
    """Return the copy-paste shell commands to update OCToPy on a Linux source install."""
    target = repo_dir or detect_git_checkout_dir()
    if target is not None:
        return (
            f"cd {target}\n"
            "git checkout main\n"
            "git pull origin main\n"
            "pip install -e . --no-deps"
        )
    return (
        "git checkout main\n"
        "git pull origin main\n"
        "pip install -e . --no-deps"
    )


def _build_ssl_context() -> ssl.SSLContext:
    """Build a verified HTTPS SSLContext across Linux, Windows, and frozen macOS bundles."""
    try:
        import certifi  # type: ignore[import-not-found]

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
        if sys.platform == "darwin":
            mac_ca = Path("/etc/ssl/cert.pem")
            if mac_ca.is_file():
                try:
                    ctx.load_verify_locations(cafile=str(mac_ca))
                except Exception:
                    pass
        return ctx


def check_for_updates(
    current_version: str = __version__,
    *,
    api_url: str = GITHUB_RELEASES_API_URL,
    timeout: float = 8.0,
    platform_name: str | None = None,
) -> UpdateCheckResult:
    """Query GitHub Releases for the latest published OCToPy version (never raises)."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{current_version}",
        },
        method="GET",
    )
    try:
        ctx = _build_ssl_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            msg = (
                "GitHub API rate limit reached for this network. "
                "You can check the Releases page directly in your browser."
            )
        elif exc.code == 404:
            msg = "No published releases were found on GitHub yet."
        else:
            msg = f"GitHub returned HTTP {exc.code} while checking for updates."
        return UpdateCheckResult(current_version=current_version, error=msg)
    except (urllib.error.URLError, TimeoutError, OSError):
        return UpdateCheckResult(
            current_version=current_version,
            error=(
                "Could not reach GitHub (offline workstation, firewall, or connection timeout). "
                "OCToPy works fully offline; open the Releases page when connected to check manually."
            ),
        )
    except (ValueError, TypeError):
        return UpdateCheckResult(
            current_version=current_version,
            error="Received an unexpected response from GitHub while checking for updates.",
        )

    if not isinstance(data, dict):
        return UpdateCheckResult(
            current_version=current_version,
            error="Received an unexpected release payload from GitHub.",
        )

    tag = str(data.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV").strip()
    if not latest_ver:
        return UpdateCheckResult(
            current_version=current_version,
            error="Latest GitHub release is missing a version tag.",
        )

    release_url = str(data.get("html_url") or GITHUB_RELEASES_PAGE_URL).strip()
    release_name = str(data.get("name") or tag).strip()
    published_raw = str(data.get("published_at") or "").strip()
    published_date = published_raw[:10] if len(published_raw) >= 10 else published_raw
    notes = str(data.get("body") or "").strip()

    assets: list[ReleaseAsset] = []
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        aname = str(item.get("name") or "").strip()
        aurl = str(item.get("browser_download_url") or "").strip()
        asize = int(item.get("size") or 0)
        if aname and aurl:
            assets.append(ReleaseAsset(name=aname, download_url=aurl, size_bytes=asize))

    recommended = pick_recommended_asset(assets, platform_name=platform_name)
    return UpdateCheckResult(
        current_version=current_version.lstrip("vV").strip(),
        latest_version=latest_ver,
        update_available=is_newer_version(latest_ver, current_version),
        release_url=release_url,
        release_name=release_name,
        published_at=published_date,
        release_notes=notes,
        assets=assets,
        recommended_asset=recommended,
    )
