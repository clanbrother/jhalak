"""Talks to the Jhalak phone app over Wi-Fi or USB tethering.

The phone sends "JHALAK2 <token>\n" and the laptop answers "OK\n" or "NO\n".
Phone to laptop: 1 byte kind (F = JPEG frame, V = H.264 frame, see
video.py, S = settings JSON), 4 byte
big-endian length, payload. Laptop to phone: one settings JSON object per line.
"""
import hmac
import json
import socket
import struct
import threading

MAX_FRAME = 4 * 1024 * 1024
MAX_SETTINGS = 4096
HELLO_LIMIT = 200


def read_exact(conn, size):
    data = bytearray()
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise ConnectionError("phone disconnected")
        data.extend(chunk)
    return bytes(data)


class Receiver:
    def __init__(self, token, on_frame, on_state, on_settings, greeting, port=47800, host="0.0.0.0", on_video=None):
        self.token = token
        self.on_frame = on_frame
        self.on_video = on_video
        self.on_state = on_state
        self.on_settings = on_settings
        self.greeting = greeting  # returns the settings a new phone should start with
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind((host, port))
        self.server.listen(2)
        self.port = self.server.getsockname()[1]
        self._current = None
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.server.close()
        with self._lock:
            if self._current:
                self._current.close()

    def send(self, settings):
        with self._lock:
            conn = self._current
        if conn:
            self._write(conn, settings)

    def _write(self, conn, settings):
        line = (json.dumps(settings) + "\n").encode()
        try:
            with self._send_lock:
                conn.sendall(line)
        except OSError:
            pass

    def _accept(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        mine = False
        try:
            conn.settimeout(10)
            line = bytearray()
            while not line.endswith(b"\n"):
                if len(line) > HELLO_LIMIT:
                    return
                line.extend(read_exact(conn, 1))
            expected = f"JHALAK2 {self.token}\n".encode()
            if not hmac.compare_digest(bytes(line), expected):
                conn.sendall(b"NO\n")
                return
            conn.sendall(b"OK\n")
            self._write(conn, self.greeting())
            with self._lock:
                if self._current:  # a newer connection replaces a stale one
                    try:
                        self._current.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                self._current = conn
                mine = True
            self.on_state(True)
            while True:
                kind, size = struct.unpack(">cI", read_exact(conn, 5))
                limit = {b"F": MAX_FRAME, b"V": MAX_FRAME, b"S": MAX_SETTINGS}.get(kind, 0)
                if not 0 < size <= limit:
                    return
                payload = read_exact(conn, size)
                if kind == b"F":
                    self.on_frame(payload)
                elif kind == b"V":
                    if self.on_video:
                        self.on_video(payload)
                else:
                    try:
                        self.on_settings(json.loads(payload))
                    except (ValueError, RecursionError):
                        pass
        except (OSError, ConnectionError):
            pass
        finally:
            conn.close()
            if mine:
                with self._lock:
                    last = self._current is conn
                    if last:
                        self._current = None
                if last:
                    self.on_state(False)
