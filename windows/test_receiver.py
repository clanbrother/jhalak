import queue
import socket
import struct
import unittest

from receiver import Receiver


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.frames, self.states = queue.Queue(), queue.Queue()
        self.rx = Receiver("secret", self.frames.put, self.states.put, port=0, host="127.0.0.1")
        self.rx.start()
        self.addCleanup(self.rx.close)

    def connect(self, token):
        conn = socket.create_connection(("127.0.0.1", self.rx.port), timeout=5)
        self.addCleanup(conn.close)
        conn.sendall(f"JHALAK1 {token}\n".encode())
        return conn, conn.recv(3)

    def test_frames_arrive(self):
        conn, answer = self.connect("secret")
        self.assertEqual(answer, b"OK\n")
        self.assertTrue(self.states.get(timeout=5))
        conn.sendall(struct.pack(">I", 5) + b"hello")
        self.assertEqual(self.frames.get(timeout=5), b"hello")
        conn.close()
        self.assertFalse(self.states.get(timeout=5))

    def test_wrong_code_is_refused(self):
        _, answer = self.connect("wrong")
        self.assertEqual(answer, b"NO\n")
        self.assertTrue(self.states.empty())

    def test_oversized_frame_drops_the_connection(self):
        conn, _ = self.connect("secret")
        self.states.get(timeout=5)
        conn.sendall(struct.pack(">I", 2**31))
        self.assertFalse(self.states.get(timeout=5))


if __name__ == "__main__":
    unittest.main()
