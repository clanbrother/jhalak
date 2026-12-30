"""Jhalak for Windows: pairs with the phone and feeds it into a virtual camera."""
import ctypes
import io
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk

import qrcode
import pyvirtualcam
from PIL import Image, ImageGrab, ImageTk

import updater
from effects import HEIGHT, WIDTH, Studio
from receiver import Receiver
from state import Store
from version import REPO, VERSION

CAMERA_NAME = "Jhalak Camera"
PORT = 47800
BG, PANEL, TEXT, MUTED = "#0F1318", "#1A212A", "#F2F5F8", "#A6B1BD"
ORANGE, BLUE, GREEN, RED = "#FFB454", "#4DA3FF", "#3DDC97", "#FF6B6B"
ANDROID_URL = f"https://github.com/{REPO}/releases/latest/download/Jhalak.apk"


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
    params = argument if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}" {argument}'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 0) > 32


def addresses():
    """Every network address of this laptop, so Wi-Fi and USB tethering both work."""
    found = []
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # sends nothing, only picks the main network card
        found.append(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    usable = [a for a in dict.fromkeys(found) if not a.startswith(("127.", "169.254."))]
    return usable[:6] or ["127.0.0.1"]


def qr_image(text, box):
    return ImageTk.PhotoImage(qrcode.make(text, box_size=box, border=2).convert("RGB"))


def button(parent, text, command, **extra):
    options = dict(bg=PANEL, fg=TEXT, activebackground="#2D3743", activeforeground=TEXT, relief="flat",
                   font=("Segoe UI", 10), padx=12, pady=6, cursor="hand2")
    options.update(extra)
    return tk.Button(parent, text=text, command=command, **options)


def label(parent, text, size=10, color=TEXT, bg=BG, bold=False, **extra):
    return tk.Label(parent, text=text, fg=color, bg=bg, font=("Segoe UI", size, "bold" if bold else "normal"), **extra)


class App:
    TOGGLES = [("overlay", "Overlay"), ("brb", "Be right back"), ("framing", "Auto-framing"),
               ("touch", "Touch-up"), ("mirror", "Mirror"), ("torch", "Torch")]

    def __init__(self, root, folder, port=PORT):
        self.root = root
        self.store = Store(folder)
        self.studio = Studio()
        self.raw = None       # latest frame from the phone
        self.output = None    # latest processed frame, shown here and sent to the meeting
        self.connected = False
        self.camera_message = "Starting camera..."
        self.update = None
        self.stop = threading.Event()
        self.receiver = Receiver(self.store.token, self.on_frame, self.on_state, self.on_settings,
                                 self.store.snapshot, port=port)
        self.receiver.start()
        self.shown_addresses = None
        self.shown_state = None
        self.build()
        threading.Thread(target=self.feed_camera, daemon=True).start()
        threading.Thread(target=self.look_for_update, daemon=True).start()
        self.refresh()
        self.refresh_qr()

    # ---- window ----
    def build(self):
        root = self.root
        root.title("Jhalak - Only for Growyourbrand.in")
        root.configure(bg=BG)
        root.resizable(False, False)
        self.logo = ImageTk.PhotoImage(Image.open(resource("assets/logo.png")).resize((34, 34), Image.LANCZOS))
        root.iconphoto(True, self.logo)

        head = tk.Frame(root, bg=BG, padx=18, pady=10)
        head.pack(fill="x")
        tk.Label(head, image=self.logo, bg=BG).pack(side="left")
        label(head, "Jhalak", 15, ORANGE, bold=True).pack(side="left", padx=8)
        label(head, "Only for Growyourbrand.in", 9, MUTED).pack(side="left")
        self.bell = button(head, "\U0001F514", self.show_updates, font=("Segoe UI Symbol", 12))
        self.bell.pack(side="right")
        self.status = label(head, "Waiting for phone", 10, MUTED)
        self.status.pack(side="right", padx=12)

        self.pair = tk.Frame(root, bg=BG, padx=40, pady=10)
        left = tk.Frame(self.pair, bg=BG)
        left.pack(side="left")
        self.qr_label = tk.Label(left, bg=BG)
        self.qr_label.pack()
        right = tk.Frame(self.pair, bg=BG, padx=32)
        right.pack(side="left", fill="y")
        label(right, "Scan to connect", 22, bold=True).pack(anchor="w")
        label(right, "Ek scan, aur aap live", 13, ORANGE).pack(anchor="w", pady=(0, 8))
        label(right, "1. Open Jhalak on your phone\n2. Point it at this code\n3. Done! Next time it connects by itself\n\n"
              "Same Wi-Fi, or plug in USB and turn on\nUSB tethering on the phone, then scan again.",
              10, MUTED, justify="left").pack(anchor="w")
        box = tk.Frame(right, bg=PANEL, padx=10, pady=10)
        box.pack(anchor="w", pady=14)
        self.android_qr = qr_image(ANDROID_URL, 2)
        tk.Label(box, image=self.android_qr, bg=PANEL).pack(side="left")
        label(box, "No app on your phone yet?\nScan with the phone camera to\ndownload Jhalak for Android.",
              9, TEXT, PANEL, justify="left").pack(side="left", padx=10)

        self.live = tk.Frame(root, bg=BG, padx=18)
        self.view = tk.Label(self.live, bg=PANEL)
        self.view.pack(side="left", anchor="n")
        side = tk.Frame(self.live, bg=BG, padx=14)
        side.pack(side="left", fill="y")
        grid = tk.Frame(side, bg=BG)
        grid.pack(fill="x")
        self.front = button(grid, "Front", lambda: self.change(front=True))
        self.back = button(grid, "Back", lambda: self.change(front=False))
        self.front.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.back.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.toggles = {}
        for index, (key, text) in enumerate(self.TOGGLES):
            widget = button(grid, text, lambda k=key: self.change(**{k: not self.store.snapshot()[k]}))
            widget.grid(row=1 + index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
            self.toggles[key] = widget
        self.sliders = {}
        for key, text in (("zoom", "Zoom"), ("light", "Lighting")):
            label(side, text, 9, MUTED).pack(anchor="w")
            slider = tk.Scale(side, from_=0, to=100, orient="horizontal", showvalue=False, bg=BG,
                              troughcolor=PANEL, highlightthickness=0, length=220,
                              command=lambda value, k=key: self.change(**{k: int(float(value))}))
            slider.pack(fill="x")
            self.sliders[key] = slider
        self.entries = {}
        for key, text in (("name", "Name"), ("role", "Title"), ("extra", "Extra line")):
            label(side, text, 9, MUTED).pack(anchor="w")
            entry = tk.Entry(side, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
            entry.pack(fill="x", ipady=4)
            entry.bind("<KeyRelease>", lambda event, k=key: self.change(**{k: event.widget.get()}))
            self.entries[key] = entry
        label(side, f"In Meet, Zoom, Teams or Lark,\nchoose {CAMERA_NAME}", 9, GREEN).pack(pady=8)

        foot = tk.Frame(root, bg=BG, padx=18, pady=8)
        foot.pack(side="bottom", fill="x")
        button(foot, "Install Jhalak Camera (once)", self.install).pack(side="left")
        button(foot, "Remove", lambda: run_elevated("--remove-camera")).pack(side="left", padx=6)
        self.camera_status = label(foot, "", 9, MUTED)
        self.camera_status.pack(side="left", padx=8)
        label(foot, f"v{VERSION}", 9, MUTED).pack(side="right")
        self.pair.pack()

    # ---- settings ----
    def change(self, **patch):
        changed = self.store.update(patch)
        if changed:
            self.receiver.send(changed)

    def show_settings(self):
        state = self.store.snapshot()
        if state == self.shown_state:
            return
        self.shown_state = state
        for key, widget in self.toggles.items():
            widget.configure(bg="#1F4D3A" if state[key] else PANEL)
        self.front.configure(bg="#1D3A5C" if state["front"] else PANEL)
        self.back.configure(bg=PANEL if state["front"] else "#1D3A5C")
        for key, slider in self.sliders.items():
            if int(slider.get()) != state[key]:
                slider.set(state[key])
        for key, entry in self.entries.items():
            if entry is not self.root.focus_get() and entry.get() != state[key]:
                entry.delete(0, "end")
                entry.insert(0, state[key])

    # ---- phone ----
    def on_frame(self, jpeg):
        try:
            image = Image.open(io.BytesIO(jpeg))
            if image.width * image.height > 4096 * 2160:
                return
            self.raw = image.convert("RGB")
        except Exception:
            pass  # one damaged frame is not worth dropping the call

    def on_state(self, connected):
        self.connected = connected
        if not connected:
            self.raw = None

    def on_settings(self, patch):
        self.store.update(patch)

    # ---- camera ----
    def feed_camera(self):
        while not self.stop.is_set():
            try:
                camera = pyvirtualcam.Camera(WIDTH, HEIGHT, 30, backend="unitycapture", device=CAMERA_NAME)
                self.camera_message = f"{CAMERA_NAME} is ready"
            except Exception:
                camera = None
                self.camera_message = "Camera not installed yet. Press Install once."
            try:
                self.pump(camera)
            except Exception as error:
                self.camera_message = f"Camera problem: {str(error)[:60]}"
                time.sleep(2)
            finally:
                if camera:
                    camera.close()

    def pump(self, camera):
        """Processes frames; without an installed camera it still feeds the preview for a few seconds."""
        waiting = self.studio.message("Open Jhalak on your phone")
        retry_at = time.monotonic() + 3
        while not self.stop.is_set() and (camera or time.monotonic() < retry_at):
            started = time.monotonic()
            frame = self.raw
            if frame is None:
                self.output = None
                pixels = waiting
            else:
                pixels = self.studio.process(frame, self.store.snapshot())
                self.output = pixels
            if camera:
                camera.send(pixels)
                camera.sleep_until_next_frame()
            else:
                time.sleep(max(0.0, 1 / 30 - (time.monotonic() - started)))

    # ---- refresh ----
    def refresh(self):
        pixels = self.output
        live = self.connected and pixels is not None
        if live:
            self.preview = ImageTk.PhotoImage(Image.fromarray(pixels).resize((640, 360)))
            self.view.configure(image=self.preview)
        if live != bool(self.live.winfo_manager()):
            (self.pair if live else self.live).pack_forget()
            (self.live if live else self.pair).pack()
        self.status.configure(text="Jud gaya! Connected" if live else "Waiting for phone", fg=GREEN if live else MUTED)
        self.show_settings()
        self.camera_status.configure(text=self.camera_message)
        self.bell.configure(fg=RED if self.update else TEXT, text="\U0001F514 1" if self.update else "\U0001F514")
        self.root.after(50, self.refresh)

    def refresh_qr(self):
        current = addresses()
        if current != self.shown_addresses:
            self.shown_addresses = current
            url = f"jhalak://pair?h={','.join(current)}&p={self.receiver.port}&t={self.store.token}"
            self.qr = qr_image(url, 6)
            self.qr_label.configure(image=self.qr)
        self.root.after(4000, self.refresh_qr)

    def install(self):
        if not run_elevated("--install-camera"):
            self.camera_message = "Camera install was cancelled."

    # ---- updates ----
    def look_for_update(self):
        while not self.stop.is_set():
            try:
                self.update = updater.check()
            except Exception:
                pass  # offline, or no release yet
            self.stop.wait(6 * 3600)

    def show_updates(self):
        from tkinter import messagebox
        try:
            self.update = updater.check()
        except Exception:
            messagebox.showinfo("Jhalak", "Could not check for updates right now.")
            return
        if not self.update:
            messagebox.showinfo("Jhalak", f"You are up to date (v{VERSION}).")
        elif messagebox.askyesno("Jhalak", f"Version {self.update[0]} is ready. Update and restart now?"):
            try:
                updater.install(self.update)
                self.root.destroy()
            except Exception as error:
                messagebox.showerror("Jhalak", f"Update failed: {error}")


def screenshots(folder):
    """Used by the build to check what the window looks like."""
    import tempfile
    import numpy as np

    os.makedirs(folder, exist_ok=True)
    root = tk.Tk()
    app = App(root, tempfile.mkdtemp(), port=0)
    root.attributes("-topmost", True)
    root.geometry("+0+0")

    def grab(name):
        root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(os.path.join(folder, name))

    def go_live():
        grab("pair.png")
        app.change(name="Your name", role="Your title")
        person = Image.fromarray(np.full((720, 1280, 3), 60, np.uint8))
        app.connected, app.raw = True, person

    root.after(2500, go_live)
    root.after(6000, lambda: (grab("live.png"), root.destroy()))
    root.mainloop()
    app.stop.set()
    app.receiver.close()


def main():
    if "--install-camera" in sys.argv or "--remove-camera" in sys.argv:
        remove = "--remove-camera" in sys.argv
        try:
            install_camera(remove)
            message = "Jhalak Camera removed." if remove else "Jhalak Camera installed. Restart your meeting app."
        except Exception as error:
            message = f"That did not work: {error}\nClose Meet, Zoom and Teams, then try again."
        ctypes.windll.user32.MessageBoxW(None, message, "Jhalak", 0)
        return
    if "--screenshot" in sys.argv:
        screenshots(sys.argv[sys.argv.index("--screenshot") + 1])
        return
    updater.tidy()
    root = tk.Tk()
    folder = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jhalak")
    for attempt in range(10):  # after an update the old copy needs a moment to close
        try:
            app = App(root, folder)
            break
        except OSError:
            if "--updated" not in sys.argv or attempt == 9:
                root.withdraw()
                ctypes.windll.user32.MessageBoxW(None, "Jhalak is already open.", "Jhalak", 0)
                return
            time.sleep(1)
    root.mainloop()
    app.stop.set()
    app.receiver.close()


if __name__ == "__main__":
    main()
