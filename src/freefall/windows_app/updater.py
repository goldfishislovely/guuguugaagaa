"""Upstream walidboulanouar/freefall release checker & SHA-256-verified MSI updater."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

CURRENT_UPSTREAM_VERSION = "0.3.0"
GITHUB_RELEASES_API = "https://api.github.com/repos/walidboulanouar/freefall/releases/latest"


def parse_version(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (tag or "").strip())
    return tuple(int(n) for n in nums) if nums else (0,)


def detect_windows_graduated(release_body: str) -> bool:
    """True when release notes indicate Windows is no longer only a preview."""
    text = (release_body or "").lower()
    if not text:
        return False
    still_preview = (
        "windows (preview)" in text
        or "windows and linux are in preview" in text
        or "windows preview" in text
        or "linux and windows are in preview" in text
    )
    if still_preview:
        return False
    graduated_signals = (
        "windows gui" in text
        or "windows app" in text
        or "windows is out of preview" in text
        or "windows full release" in text
        or "drive mode on windows" in text
        or "freefall-windows-x64.msi" in text
    )
    return graduated_signals


def check_upstream_release(current_version: str = CURRENT_UPSTREAM_VERSION) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            resp = client.get(
                GITHUB_RELEASES_API,
                headers={"User-Agent": "Freefall-Ultron-Updater", "Accept": "application/vnd.github+json"},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        return {"ok": False, "status": f"Update check failed: {exc}"}

    tag = str(data.get("tag_name") or "")
    body = str(data.get("body") or "")
    assets = data.get("assets") or []
    msi_url = ""
    sums_url = ""
    for a in assets:
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if name.lower().endswith(".msi"):
            msi_url = url
        elif name == "SHA256SUMS":
            sums_url = url

    is_newer = parse_version(tag) > parse_version(current_version)
    graduated = detect_windows_graduated(body)
    return {
        "ok": True,
        "tag": tag,
        "current_version": current_version,
        "published_at": str(data.get("published_at") or ""),
        "is_newer": is_newer,
        "windows_graduated": graduated,
        "msi_url": msi_url,
        "sha256sums_url": sums_url,
        "summary": body[:800],
    }


def verify_sha256(file_path: Path, sums_text: str, asset_name: str | None = None) -> str:
    target = asset_name or file_path.name
    expected = ""
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*").endswith(target):
            expected = parts[0].lower()
            break
    if not expected:
        raise ValueError(f"No SHA-256 entry for {target} in SHA256SUMS")
    digest = hashlib.sha256(file_path.read_bytes()).hexdigest().lower()
    if digest != expected:
        raise ValueError(f"SHA-256 mismatch for {target}: expected {expected}, got {digest}")
    return digest


def download_and_verify_msi(msi_url: str, sha256sums_url: str, dest_dir: Path) -> Path:
    if not msi_url or not sha256sums_url:
        raise ValueError("Missing MSI or SHA256SUMS download URL")
    dest_dir.mkdir(parents=True, exist_ok=True)
    msi_path = dest_dir / "Freefall-windows-x64.msi"
    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        sums_resp = client.get(sha256sums_url, headers={"User-Agent": "Freefall-Ultron-Updater"})
        sums_resp.raise_for_status()
        with client.stream("GET", msi_url, headers={"User-Agent": "Freefall-Ultron-Updater"}) as stream:
            stream.raise_for_status()
            with msi_path.open("wb") as fh:
                for chunk in stream.iter_bytes():
                    fh.write(chunk)
    verify_sha256(msi_path, sums_resp.text, asset_name="Freefall-windows-x64.msi")
    return msi_path


def launch_msi_installer(msi_path: Path) -> None:
    subprocess.Popen(["msiexec.exe", "/i", str(msi_path), "/qb", "/norestart"])
