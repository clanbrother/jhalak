"""Plays the phone's H.264 video and evens out uneven arrival."""
import struct
import threading
import time
from collections import deque

import av
import numpy as np

MAX_PIXELS = 4096 * 2160


class H264:
    """Payload: rotation in quarter turns (1 byte), capture time in ms (4 bytes), one H.264 frame."""

    def __init__(self):
        self.context = av.CodecContext.create("h264", "r")
        self.context.thread_type = "SLICE"  # frame threads would add delay
        self.context.flags |= av.codec.context.Flags.low_delay

    def decode(self, payload):
        """Returns [(rgb array, capture time in seconds)]; a damaged frame gives []."""
        if len(payload) <= 5:
            return []
        turns, millis = struct.unpack(">BI", payload[:5])
        try:
            frames = self.context.decode(av.Packet(payload[5:]))
            result = []
            for frame in frames:
                if frame.width * frame.height > MAX_PIXELS:
                    continue
                image = frame.to_ndarray(format="rgb24")
                if turns % 4:
                    image = np.ascontiguousarray(np.rot90(image, -(turns % 4)))  # clockwise
                result.append((image, millis / 1000))
            return result
        except (av.error.FFmpegError, ValueError):
            return []


class Pacer:
    """Holds frames briefly and releases them with the spacing the camera captured them at."""
    DELAY = 0.1

    def __init__(self):
        self.lock = threading.Lock()
        self.clear()

    def clear(self):
        with self.lock:
            self.queue = deque(maxlen=12)
            self.lags = deque(maxlen=90)  # arrival time minus capture time
            self.current = None

    def push(self, image, captured=None, now=None):
        now = time.monotonic() if now is None else now
        captured = now if captured is None else captured
        with self.lock:
            if self.lags and abs((now - captured) - min(self.lags)) > 2:
                self.lags.clear()  # the phone's clock restarted
                self.queue.clear()
            self.lags.append(now - captured)
            self.queue.append((captured, image))

    def latest(self, buffered=True, now=None):
        """The frame to show now, or None before the first one."""
        now = time.monotonic() if now is None else now
        with self.lock:
            while self.queue and (not buffered or self.queue[0][0] + min(self.lags) + self.DELAY <= now):
                self.current = self.queue.popleft()[1]
            return self.current
