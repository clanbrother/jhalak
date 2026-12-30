"""Direct USB cable link, using Google's adb tool and the phone's USB debugging."""
import io
import os
import shutil
import subprocess
import urllib.request
import zipfile

URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
TERMS = "https://developer.android.com/studio/terms"
FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find(folder):
    mine = os.path.join(folder, "adb.exe")
    return mine if os.path.exists(mine) else shutil.which("adb")


def install(folder):
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    os.makedirs(folder, exist_ok=True)
    for name in reversed(FILES):  # adb.exe last: its presence means the set is complete
        with open(os.path.join(folder, name), "wb") as handle:
            handle.write(archive.read("platform-tools/" + name))


def link(adb, port):
    """Lets the phone reach this laptop through the cable. Returns a status line."""
    try:
        done = subprocess.run([adb, "reverse", f"tcp:{port}", f"tcp:{port}"],
                              capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return "Cable link: could not start"
    if done.returncode == 0:
        return "Cable link ready"
    error = done.stderr.lower()
    if "unauthorized" in error:
        return "Cable link: tap Allow on your phone"
    if "more than one" in error:
        return "Cable link: connect only one phone"
    return "Cable link: no phone found"
