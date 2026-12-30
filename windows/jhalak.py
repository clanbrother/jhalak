"""Jhalak for Windows: shows a pairing QR and feeds the phone into a virtual camera."""
import ctypes
import io
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk

import numpy as np
import pyvirtualcam
import qrcode
from PIL import Image, ImageDraw, ImageOps, ImageTk

from receiver import Receiver

CAMERA_NAME = "Jhalak Camera"
WIDTH, HEIGHT, FPS = 1280, 720, 30
BG, TEXT, MUTED, ORANGE = "#0F1318", "#F2F5F8", "#A6B1BD", "#FFB454"


def resource(name):
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), name)


def install_camera(remove=False):
    """Runs elevated. Keeps the camera DLLs in Program Files, where only admins can change them."""
    target = os.path.join(os.environ["ProgramFiles"], "Jhalak")
    os.makedirs(target, exist_ok=True)
    regsvr32 = os.path.join(os.environ["SystemRoot"], "System32", "regsvr32.exe")
    for name in ("UnityCaptureFilter32.dll", "UnityCaptureFilter64.dll"):
        path = os.path.join(target, name)
        if remove:
            if os.path.exists(path):
                subprocess.run([regsvr32, "/s", "/u", path], check=True)
        else:
            if not os.path.exists(path):
                shutil.copyfile(resource(os.path.join("vendor", name)), path)
            subprocess.run([regsvr32, "/s", f"/i:UnityCaptureName={CAMERA_NAME}", path], check=True)


def run_elevated(argument):
    if getattr(sys, "frozen", False):
        params = argument
    else:
        params = f'"{os.path.abspath(__file__)}" {argument}'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 0) > 32


def settings():
    folder = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jhalak")
    path = os.path.join(folder, "settings.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)["token"]
    except (OSError, ValueError, KeyError):
        token = secrets.token_hex(16)
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"token": token}, handle)
        return token


def local_ip():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # sends nothing, only picks the network card
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def card(text):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#14112A")
    draw = ImageDraw.Draw(image)
    draw.text((WIDTH // 2, HEIGHT // 2), text, fill=ORANGE, anchor="mm", font_size=64)
    return image


class App:
    def __init__(self, root):
        self.root = root
        self.latest = None
        self.connected = False
        self.camera_message = "Starting camera..."
        self.stop = threading.Event()
        token = settings()
        self.receiver = Receiver(token, self.on_frame, self.on_state)
        self.receiver.start()

        root.title("Jhalak - Only for Growyourbrand.in")
        root.configure(bg=BG, padx=28, pady=20)
        root.resizable(False, False)
        self.label(f"Jhalak", 22, ORANGE)
        self.label("Only for Growyourbrand.in", 10, MUTED)
        self.status = self.label("Waiting for phone", 13, TEXT)
        url = f"jhalak://{local_ip()}:{self.receiver.port}/{token}"
        self.qr = ImageTk.PhotoImage(qrcode.make(url, box_size=7, border=3).convert("RGB"))
        self.view = tk.Label(root, image=self.qr, bg=BG)
        self.view.pack(pady=12)
        self.label("Open Jhalak on your phone and scan this code.\nBoth devices must be on the same Wi-Fi.", 11, MUTED)
        self.camera_status = self.label("", 11, TEXT)
        tk.Button(root, text="Install Jhalak Camera (once)", command=self.install).pack(pady=4)
        tk.Button(root, text="Remove Jhalak Camera", command=lambda: run_elevated("--remove-camera")).pack()

        threading.Thread(target=self.feed_camera, daemon=True).start()
        self.refresh()

    def label(self, text, size, color):
        widget = tk.Label(self.root, text=text, fg=color, bg=BG, font=("Segoe UI", size))
        widget.pack()
        return widget

    def install(self):
        if not run_elevated("--install-camera"):
            self.camera_message = "Camera install was cancelled."

    def on_frame(self, jpeg):
        try:
            image = Image.open(io.BytesIO(jpeg))
            if image.width * image.height > 4096 * 2160:
                return
            self.latest = image.convert("RGB")
        except Exception:
            pass  # one damaged frame is not worth dropping the call

    def on_state(self, connected):
        self.connected = connected
        if not connected:
            self.latest = None

    def feed_camera(self):
        waiting = np.asarray(card("Open Jhalak on your phone"))
        while not self.stop.is_set():
            try:
                with pyvirtualcam.Camera(WIDTH, HEIGHT, FPS, backend="unitycapture", device=CAMERA_NAME) as cam:
                    self.camera_message = f'Ready: choose "{CAMERA_NAME}" in Meet, Zoom or Teams.'
                    shown, pixels = None, waiting
                    while not self.stop.is_set():
                        frame = self.latest
                        if frame is None:
                            shown, pixels = None, waiting
                        elif frame is not shown:
                            shown = frame
                            pixels = np.asarray(ImageOps.pad(frame, (WIDTH, HEIGHT), color="black"))
                        cam.send(pixels)
                        cam.sleep_until_next_frame()
            except Exception as error:
                self.camera_message = f"Camera not ready. Press Install once. ({str(error)[:60]})"
                time.sleep(3)

    def refresh(self):
        frame = self.latest
        if self.connected and frame is not None:
            self.preview = ImageTk.PhotoImage(ImageOps.contain(frame, (480, 320)))
            self.view.configure(image=self.preview)
            self.status.configure(text="Jud gaya! Connected via Wi-Fi", fg="#3DDC97")
        else:
            self.view.configure(image=self.qr)
            self.status.configure(text="Waiting for phone", fg=TEXT)
        self.camera_status.configure(text=self.camera_message)
        self.root.after(50, self.refresh)


def main():
    if "--install-camera" in sys.argv or "--remove-camera" in sys.argv:
        remove = "--remove-camera" in sys.argv
        try:
            install_camera(remove)
            message = "Jhalak Camera removed." if remove else "Jhalak Camera installed. Reopen your meeting app."
        except Exception as error:
            message = f"That did not work: {error}\nClose Meet, Zoom and Teams, then try again."
        ctypes.windll.user32.MessageBoxW(None, message, "Jhalak", 0)
        return
    root = tk.Tk()
    try:
        app = App(root)
    except OSError:
        root.withdraw()
        ctypes.windll.user32.MessageBoxW(None, "Jhalak is already open.", "Jhalak", 0)
        return
    root.mainloop()
    app.stop.set()
    app.receiver.close()


if __name__ == "__main__":
    main()
