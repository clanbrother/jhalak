import json
import queue
import socket
import struct
import tempfile
import unittest

import numpy as np
from PIL import Image

import updater
from effects import Studio
from receiver import Receiver
from state import DEFAULTS, Store, clean
from video import H264, Pacer


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.frames, self.states, self.settings = queue.Queue(), queue.Queue(), queue.Queue()
        self.rx = Receiver("secret", self.frames.put, self.states.put, self.settings.put,
                           lambda: {"name": "A"}, port=0, host="127.0.0.1")
        self.rx.start()
        self.addCleanup(self.rx.close)

    def connect(self, token):
        conn = socket.create_connection(("127.0.0.1", self.rx.port), timeout=5)
        self.addCleanup(conn.close)
        reader = conn.makefile("rb")
        conn.sendall(f"JHALAK2 {token}\n".encode())
        return conn, reader, reader.readline()

    def test_frames_and_settings_both_ways(self):
        conn, reader, answer = self.connect("secret")
        self.assertEqual(answer, b"OK\n")
        self.assertEqual(json.loads(reader.readline()), {"name": "A"})
        self.assertTrue(self.states.get(timeout=5))
        conn.sendall(struct.pack(">cI", b"F", 5) + b"hello")
        self.assertEqual(self.frames.get(timeout=5), b"hello")
        conn.sendall(struct.pack(">cI", b"S", 12) + b'{"brb":true}')
        self.assertEqual(self.settings.get(timeout=5), {"brb": True})
        self.rx.send({"zoom": 10})
        self.assertEqual(json.loads(reader.readline()), {"zoom": 10})

    def test_wrong_code_is_refused(self):
        _, _, answer = self.connect("wrong")
        self.assertEqual(answer, b"NO\n")
        self.assertTrue(self.states.empty())

    def test_oversized_frame_drops_the_connection(self):
        conn, _, _ = self.connect("secret")
        self.states.get(timeout=5)
        conn.sendall(struct.pack(">cI", b"F", 2**31))
        self.assertFalse(self.states.get(timeout=5))


class VideoTest(unittest.TestCase):
    def encoded(self, count=10):
        import av
        encoder = av.CodecContext.create("libx264", "w")
        encoder.width, encoder.height, encoder.pix_fmt = 128, 72, "yuv420p"
        encoder.options = {"tune": "zerolatency", "profile": "baseline"}
        packets = []
        for i in range(count):
            array = np.zeros((72, 128, 3), np.uint8)
            array[:36] = 255  # white top half
            frame = av.VideoFrame.from_ndarray(array, format="rgb24").reformat(format="yuv420p")
            frame.pts = i
            packets += [bytes(p) for p in encoder.encode(frame)]
        return packets

    def test_every_frame_plays_at_once_and_turns_clockwise(self):
        decoder = H264()
        for i, packet in enumerate(self.encoded()):
            frames = decoder.decode(struct.pack(">BI", 1, i * 33) + packet)
            self.assertEqual(len(frames), 1, f"frame {i} was held back")
        image, captured = frames[0]
        self.assertEqual(image.shape, (128, 72, 3))
        self.assertGreater(image[:, 54].mean(), 200)  # the top is now on the right
        self.assertLess(image[:, 18].mean(), 55)
        self.assertAlmostEqual(captured, 0.297)

    def test_damaged_video_is_ignored(self):
        self.assertEqual(H264().decode(b"\x00" * 40), [])
        self.assertEqual(H264().decode(b""), [])

    def test_buffer_evens_out_a_burst(self):
        pacer = Pacer()
        pacer.push("a", 0.000, now=10.000)
        pacer.push("b", 0.033, now=10.080)  # late
        pacer.push("c", 0.066, now=10.081)
        self.assertIsNone(pacer.latest(now=10.05))
        self.assertEqual(pacer.latest(now=10.101), "a")
        self.assertEqual(pacer.latest(now=10.134), "b")
        self.assertEqual(pacer.latest(now=10.167), "c")

    def test_buffer_off_shows_the_newest(self):
        pacer = Pacer()
        pacer.push("a", 0, now=1)
        pacer.push("b", 0.033, now=1.01)
        self.assertEqual(pacer.latest(False, now=1.01), "b")


class StateTest(unittest.TestCase):
    def test_bad_values_are_ignored(self):
        self.assertEqual(clean({"zoom": 500, "brb": "yes", "token": "x", "name": "a\n b"}),
                         {"zoom": 100, "name": "a b"})

    def test_saved_between_runs_but_never_starts_hidden(self):
        folder = tempfile.mkdtemp()
        first = Store(folder)
        first.update({"name": "H", "brb": True})
        second = Store(folder)
        self.assertEqual(second.token, first.token)
        self.assertEqual(second.values["name"], "H")
        self.assertFalse(second.values["brb"])


class EffectsTest(unittest.TestCase):
    def setUp(self):
        self.frame = Image.new("RGB", (1280, 720), (90, 90, 90))
        self.plain = {**DEFAULTS, "overlay": False}

    def run_with(self, **patch):
        return Studio().process(self.frame, {**self.plain, **patch})

    def test_every_effect_gives_a_full_frame(self):
        for patch in ({}, {"framing": True}, {"mirror": True}, {"brb": True}, {"overlay": True}):
            self.assertEqual(self.run_with(**patch).shape, (720, 1280, 3), patch)

    def test_lighting_brightens_and_darkens(self):
        self.assertGreater(self.run_with(light=90).mean(), 100)
        self.assertLess(self.run_with(light=10).mean(), 80)

    def test_overlay_draws_bottom_left(self):
        out = self.run_with(overlay=True, name="Test")
        self.assertFalse(np.array_equal(out[600:680, 40:120], np.full((80, 80, 3), 90)))

    def test_portrait_frame_is_boxed_not_stretched(self):
        out = Studio().process(Image.new("RGB", (720, 1280), (200, 0, 0)), self.plain)
        self.assertEqual(tuple(out[360, 10]), (0, 0, 0))
        self.assertEqual(out[360, 640][0], 200)


class UpdaterTest(unittest.TestCase):
    def release(self, tag, digest="sha256:abc", url=None):
        url = url or f"https://github.com/{updater.REPO}/releases/download/{tag}/Jhalak.exe"
        return {"tag_name": tag, "assets": [{"name": "Jhalak.exe", "digest": digest, "browser_download_url": url}]}

    def test_only_newer_and_verifiable_builds_count(self):
        self.assertEqual(updater.newer(self.release("v1.0.10"), "1.0.9")[0], "1.0.10")
        self.assertIsNone(updater.newer(self.release("v1.0.9"), "1.0.9"))
        self.assertIsNone(updater.newer(self.release("v2.0", digest=""), "1.0"))
        self.assertIsNone(updater.newer(self.release("v2.0", url="https://example.com/x.exe"), "1.0"))


if __name__ == "__main__":
    unittest.main()
