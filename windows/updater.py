"""Checks GitHub releases for a newer Jhalak and installs it."""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request

from version import REPO, VERSION

LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"


def numbers(version):
    try:
        return tuple(int(part) for part in version.lstrip("v").split("."))
    except ValueError:
        return (0,)


def newer(release, current=VERSION, asset_name="Jhalak.exe"):
    """Returns (version, url, sha256) if the release is newer and verifiable, else None."""
    tag = str(release.get("tag_name", ""))
    if numbers(tag) <= numbers(current):
        return None
    for asset in release.get("assets", []):
        digest = str(asset.get("digest") or "")
        url = str(asset.get("browser_download_url", ""))
        if asset.get("name") == asset_name and digest.startswith("sha256:") \
                and url.startswith(f"https://github.com/{REPO}/releases/download/"):
            return tag.lstrip("v"), url, digest[7:]
    return None


def check():
    request = urllib.request.Request(LATEST, headers={"Accept": "application/vnd.github+json", "User-Agent": "Jhalak"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return newer(json.load(response))


def install(update):
    """Swaps the running exe for the new one and starts it. The caller then quits."""
    _, url, sha256 = update
    target = sys.executable
    fresh, old = target + ".new", target + ".old"
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(fresh, "wb") as handle:
        while chunk := response.read(1 << 16):
            digest.update(chunk)
            handle.write(chunk)
    if digest.hexdigest() != sha256:
        os.remove(fresh)
        raise ValueError("download did not match, not installed")
    if os.path.exists(old):
        os.remove(old)
    os.rename(target, old)  # Windows allows renaming a running program
    try:
        os.rename(fresh, target)
    except OSError:
        os.rename(old, target)
        raise
    subprocess.Popen([target, "--updated"], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def tidy():
    if getattr(sys, "frozen", False):
        try:
            os.remove(sys.executable + ".old")
        except OSError:
            pass
