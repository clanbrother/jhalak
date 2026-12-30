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

import numpy as np
import qrcode
import pyvirtualcam
from PIL import Image, ImageGrab, ImageTk

import cable
import updater
from state import DEFAULTS
from effects import HEIGHT, WIDTH, Studio
from receiver import Receiver
from state import Store
from video import H264, Pacer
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
    TOGGLES = [("overlay", "Name card"), ("brb", "Be right back"), ("framing", "Auto-framing"),
               ("mirror", "Mirror video"), ("torch", "Torch"), ("smooth", "Smooth video"),
               ("steady", "Steady 30 fps"), ("buffer", "Buffer")]

    def __init__(self, root, folder, port=PORT):
        self.root = root
        self.store = Store(folder)
        self.studio = Studio()
        self.pacer = Pacer()  # frames from the phone, waiting to be shown
        self.decoder = None
        self.adb_folder = os.path.join(folder, "platform-tools")
        self.cable_message = ""
        self.output = None    # latest processed frame, shown here and sent to the meeting
        self.connected = False
        self.camera_ready = None
        self.camera_message = "Starting camera..."
        self.update = None
        self.arrived = 0     # frames from the phone since the last reading
        self.fps = 0
        self.fps_since = time.monotonic()
        self.busy = False
        self.phone_window = None
        self.stop = threading.Event()
        self.receiver = Receiver(self.store.token, self.on_frame, self.on_state, self.on_settings,
                                 lambda: {**self.store.snapshot(), "h264": True}, port=port, on_video=self.on_video)
        self.receiver.start()
        self.shown_addresses = None
        self.shown_state = None
        self.build()
        threading.Thread(target=self.feed_camera, daemon=True).start()
        threading.Thread(target=self.watch_cable, daemon=True).start()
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

        head = tk.Frame(root, bg=BG, padx=20, pady=12)
        head.pack(fill="x")
        tk.Label(head, image=self.logo, bg=BG).pack(side="left")
        names = tk.Frame(head, bg=BG, padx=10)
        names.pack(side="left")
        label(names, "Jhalak", 14, ORANGE, bold=True).pack(anchor="w")
        label(names, "Only for Growyourbrand.in", 8, MUTED).pack(anchor="w")
        more = button(head, "\u22ee", lambda: self.menu.tk_popup(more.winfo_rootx(), more.winfo_rooty() + more.winfo_height()),
                      bg=BG, font=("Segoe UI", 14))
        more.pack(side="right")
        self.bell = button(head, "\U0001F514", self.show_updates, bg=BG, font=("Segoe UI Symbol", 12))
        self.bell.pack(side="right")
        self.status = label(head, "Waiting for phone", 10, MUTED)
        self.status.pack(side="right", padx=16)
        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label="Get the phone app", command=self.show_phone_app)
        self.menu.add_command(label="Set up cable link", command=self.setup_cable)
        self.menu.add_command(label="Check for updates", command=self.show_updates)
        self.menu.add_separator()
        self.menu.add_command(label="Remove Jhalak Camera", command=lambda: run_elevated("--remove-camera"))

        foot = tk.Frame(root, bg=PANEL, padx=20, pady=8)
        foot.pack(side="bottom", fill="x")
        self.camera_status = label(foot, "", 9, MUTED, PANEL)
        self.camera_status.pack(side="left")
        label(foot, f"v{VERSION}", 9, MUTED, PANEL).pack(side="right")
        self.cable_status = label(foot, "", 9, MUTED, PANEL)
        self.cable_status.pack(side="right", padx=12)
        self.install_button = button(foot, "Install Jhalak Camera", self.install, bg=BLUE, fg=BG)

        self.pair = tk.Frame(root, bg=BG, padx=48, pady=24)
        self.qr_label = tk.Label(self.pair, bg=BG)
        self.qr_label.pack(side="left")
        right = tk.Frame(self.pair, bg=BG, padx=36)
        right.pack(side="left")
        label(right, "Scan to connect", 22, bold=True).pack(anchor="w")
        label(right, "Ek scan, aur aap live", 12, ORANGE).pack(anchor="w", pady=(0, 14))
        label(right, "1.  Connect phone and laptop to the same Wi-Fi\n2.  Open Jhalak on your phone\n3.  Scan this code",
              11, TEXT, justify="left").pack(anchor="w")
        label(right, "No Wi-Fi? Plug in USB and turn on USB tethering.", 9, MUTED).pack(anchor="w", pady=(10, 14))
        button(right, "Get the phone app", self.show_phone_app).pack(anchor="w")

        self.live = tk.Frame(root, bg=BG, padx=20, pady=4)
        self.view = tk.Label(self.live, bg=PANEL, bd=0)
        self.view.pack(side="left", anchor="n")
        side = tk.Frame(self.live, bg=BG, padx=16)
        side.pack(side="left", fill="y")
        self.toggles = {}
        grid = tk.Frame(side, bg=BG)
        grid.pack(fill="x")
        self.front = button(grid, "Front camera", lambda: self.change(front=True))
        self.back = button(grid, "Back camera", lambda: self.change(front=False))
        self.front.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.back.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        for index, (key, text) in enumerate(self.TOGGLES):
            widget = button(grid, text, lambda k=key: self.change(**{k: not self.store.snapshot()[k]}))
            widget.grid(row=1 + index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
            self.toggles[key] = widget
        self.sliders = {}
        for key, text in (("zoom", "Zoom"), ("light", "Lighting")):
            label(side, text, 9, MUTED).pack(anchor="w", pady=(6, 0))
            slider = tk.Scale(side, from_=0, to=100, orient="horizontal", showvalue=False, bg=MUTED,
                              troughcolor=PANEL, highlightthickness=0, bd=0, length=240,
                              command=lambda value, k=key: self.change(**{k: int(float(value))}))
            slider.pack(fill="x")
            self.sliders[key] = slider
        self.entries = {}
        for key, text in (("name", "Name"), ("role", "Title"), ("extra", "Extra line")):
            label(side, text, 9, MUTED).pack(anchor="w", pady=(6, 0))
            entry = tk.Entry(side, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
            entry.pack(fill="x", ipady=4)
            entry.bind("<KeyRelease>", lambda event, k=key: self.change(**{k: event.widget.get()}))
            self.entries[key] = entry
        self.pair.pack()

    def show_phone_app(self):
        if self.phone_window and self.phone_window.winfo_exists():
            self.phone_window.lift()
            return
        window = self.phone_window = tk.Toplevel(self.root, bg=BG, padx=28, pady=20)
        window.title("Get Jhalak for Android")
        window.resizable(False, False)
        self.android_qr = qr_image(ANDROID_URL, 5)
        tk.Label(window, image=self.android_qr, bg=BG).pack()
        label(window, "Scan with your phone camera\nto download the Android app.", 10).pack(pady=(10, 0))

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
            self.pacer.push(np.asarray(image.convert("RGB")))
            self.arrived += 1
        except Exception:
            pass  # one damaged frame is not worth dropping the call

    def on_video(self, payload):
        decoder = self.decoder
        if decoder is None:
            decoder = self.decoder = H264()
        for image, captured in decoder.decode(payload):
            self.pacer.push(image, captured)
            self.arrived += 1

    # ---- direct cable ----
    def watch_cable(self):
        while not self.stop.is_set():
            adb = cable.find(self.adb_folder)
            if adb:
                self.cable_message = cable.link(adb, self.receiver.port)
            self.stop.wait(4)

    def setup_cable(self):
        from tkinter import messagebox
        if cable.find(self.adb_folder):
            messagebox.showinfo("Jhalak", "The cable link is already set up.\n\nOn the phone turn on USB debugging, "
                                          "plug in the cable and tap Allow.")
            return
        if self.busy or not messagebox.askyesno(
                "Jhalak", "Download Google's adb tool (platform-tools) for the cable link?\n\n"
                          f"By downloading you accept Google's terms:\n{cable.TERMS}"):
            return

        def done(_, error):
            self.busy = False
            if error:
                messagebox.showerror("Jhalak", f"Download failed: {error}")
            else:
                messagebox.showinfo("Jhalak", "Done. On the phone turn on USB debugging, plug in the cable "
                                              "and tap Allow.")

        self.busy = True
        self.in_background(lambda: cable.install(self.adb_folder), done)

    def on_state(self, connected):
        self.connected = connected
        self.decoder = None  # each connection is a new video stream
        self.pacer.clear()

    def on_settings(self, patch):
        self.store.update(patch)

    # ---- camera ----
    def feed_camera(self):
        while not self.stop.is_set():
            try:
                camera = pyvirtualcam.Camera(WIDTH, HEIGHT, 30, backend="unitycapture", device=CAMERA_NAME)
                self.camera_message = f'Camera ready. In your meeting, choose "{CAMERA_NAME}".'
                self.camera_ready = True
            except Exception:
                camera = None
                self.camera_message = "One-time step: install the camera."
                self.camera_ready = False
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
            frame = self.pacer.latest(self.store.snapshot()["buffer"])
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
        elapsed = time.monotonic() - self.fps_since
        if elapsed >= 2:
            self.fps = round(self.arrived / elapsed)
            self.arrived, self.fps_since = 0, time.monotonic()
        self.status.configure(text=f"Jud gaya! Connected  |  {self.fps} fps" if live else "Waiting for phone", fg=GREEN if live else MUTED)
        self.show_settings()
        self.camera_status.configure(text=self.camera_message)
        self.cable_status.configure(text=self.cable_message)
        if self.camera_ready is not None and self.camera_ready == bool(self.install_button.winfo_manager()):
            if self.camera_ready:
                self.install_button.pack_forget()
            else:
                self.install_button.pack(side="left", padx=12)
        if not self.busy:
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

        def done_checking(found, error):
            if error:
                self.busy = False
                messagebox.showinfo("Jhalak", "Could not check for updates right now.")
                return
            self.update = found
            if not found:
                self.busy = False
                messagebox.showinfo("Jhalak", f"You are up to date (v{VERSION}).")
            elif messagebox.askyesno("Jhalak", f"Version {found[0]} is ready. Update and restart now?"):
                self.bell.configure(text="Downloading...")
                self.in_background(lambda: updater.install(found), done_installing)
            else:
                self.busy = False

        def done_installing(_, error):
            if error:
                self.busy = False
                messagebox.showerror("Jhalak", f"Update failed: {error}")
            else:
                self.root.destroy()

        if not self.busy:
            self.busy = True
            self.in_background(updater.check, done_checking)

    def in_background(self, work, then):
        """Runs work off the window thread, then calls then(result, error) back on it."""
        box = []

        def run():
            try:
                box.append((work(), None))
            except Exception as error:
                box.append((None, error))

        def poll():
            if box:
                then(*box[0])
            else:
                self.root.after(100, poll)

        threading.Thread(target=run, daemon=True).start()
        poll()


def screenshots(folder):
    """Used by the build to check what the window looks like."""
    import tempfile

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
        app.pacer.push(np.asarray(person))
        app.connected = True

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


def selftest():
    """Run by the build inside the packaged exe: every effect must work there."""
    studio = Studio()
    if studio.faces.empty():
        sys.exit(2)
    H264().decode(b"\x00" * 16)  # the video decoder must load too
    settings = dict(DEFAULTS, framing=True, light=70, mirror=True, name="Test")
    for _ in range(8):
        studio.process(Image.new("RGB", (720, 1280)), settings)
    sys.exit(0)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    main()
