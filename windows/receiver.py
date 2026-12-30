"""Receives camera frames from the Jhalak phone app over the local network.

Protocol: the phone sends one line "JHALAK1 <token>\n", the laptop answers
"OK\n" or "NO\n", then each frame is a 4-byte big-endian length and a JPEG.
"""
import hmac
import socket
import struct
import threading

MAX_FRAME = 4 * 1024 * 1024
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
    def __init__(self, token, on_frame, on_state, port=47800, host="0.0.0.0"):
        self.token = token
        self.on_frame = on_frame
        self.on_state = on_state
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind((host, port))
        self.server.listen(2)
        self.port = self.server.getsockname()[1]
        self._current = None
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.server.close()
        with self._lock:
            if self._current:
                self._current.close()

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
            expected = f"JHALAK1 {self.token}\n".encode()
            if not hmac.compare_digest(bytes(line), expected):
                conn.sendall(b"NO\n")
                return
            conn.sendall(b"OK\n")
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
                size = struct.unpack(">I", read_exact(conn, 4))[0]
                if not 0 < size <= MAX_FRAME:
                    return
                self.on_frame(read_exact(conn, size))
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
