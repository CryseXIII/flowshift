"""Sending order on a peer link: input before clipboard before preview pictures.

Viktor 29.11. (BOOK-Viktor under preview load: clipboard send timed out, the
preview ack timed out, input could not be sent, forwarding switched off).
Without a second PC: a writer whose socket is artificially slow, and a real
socket pair whose reader reads slowly.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_sender as ls
import preview_stream as ps
import runtime_model as rm


class _SlowWire:
    """``write`` that blocks every frame until the test lets it through."""

    def __init__(self):
        self.frames = []
        self.gate = threading.Semaphore(0)
        self.started = threading.Event()
        self.fail_next = None

    def write(self, data):
        self.started.set()
        if not self.gate.acquire(timeout=5):
            raise TimeoutError("test gate never opened")
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        self.frames.append(data)


def _type_of(frame):
    import json
    return json.loads(frame[4:].decode("utf-8"))["type"]


def _send_async(writer, msg, results, key, **kwargs):
    def run():
        try:
            writer.send(msg, **kwargs)
            results[key] = "ok"
        except Exception as exc:   # noqa: BLE001 - the test looks at the kind
            results[key] = exc
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _wait_pending(writer, count, timeout=2.0):
    deadline = time.monotonic() + timeout
    while writer.pending() < count and time.monotonic() < deadline:
        time.sleep(0.005)
    return writer.pending()


class PriorityTests(unittest.TestCase):
    def test_types_get_their_priority(self):
        self.assertEqual(ls.priority_for({"type": "input", "events": []}), ls.PRIO_INPUT)
        self.assertEqual(ls.priority_for({"type": "edge_enter"}), ls.PRIO_INPUT)
        self.assertEqual(ls.priority_for({"type": "fwd_state"}), ls.PRIO_INPUT)
        self.assertEqual(ls.priority_for({"type": "preview_ack"}), ls.PRIO_CONTROL)
        self.assertEqual(ls.priority_for({"type": "hello"}), ls.PRIO_CONTROL)
        self.assertEqual(ls.priority_for({"type": "clipboard_chunk"}), ls.PRIO_BULK)
        self.assertEqual(ls.priority_for({"type": "preview_frame"}), ls.PRIO_PREVIEW)
        self.assertEqual(ls.priority_for(None), ls.PRIO_CONTROL)


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.wire = _SlowWire()
        self.broken = []
        self.writer = ls.LinkWriter(None, name="test", write=self.wire.write,
                                    on_broken=self.broken.append, preview_max_wait=5.0)

    def tearDown(self):
        for _ in range(16):
            self.wire.gate.release()
        self.writer.close("test end")

    def test_input_overtakes_queued_clipboard_and_pictures(self):
        results = {}
        # A picture part is on the wire (slow line), more data queues up behind it.
        first = _send_async(self.writer, {"type": "preview_frame", "part": 0}, results, "p0")
        self.assertTrue(self.wire.started.wait(2))
        threads = [
            _send_async(self.writer, {"type": "preview_frame", "part": 1}, results, "p1"),
            _send_async(self.writer, {"type": "clipboard_chunk", "n": 1}, results, "clip"),
            _send_async(self.writer, {"type": "preview_ack", "seq": 4}, results, "ack"),
        ]
        self.assertEqual(_wait_pending(self.writer, 3), 3)
        threads.append(_send_async(self.writer, {"type": "input", "events": [{"type": "key"}]},
                                   results, "input"))
        self.assertEqual(_wait_pending(self.writer, 4), 4)
        for _ in range(5):
            self.wire.gate.release()
        for thread in [first] + threads:
            thread.join(3)
        self.assertEqual([_type_of(f) for f in self.wire.frames],
                         ["preview_frame", "input", "preview_ack", "clipboard_chunk", "preview_frame"])
        self.assertEqual(set(results.values()), {"ok"})
        self.assertEqual(self.broken, [])

    def test_picture_part_waiting_too_long_is_dropped_not_queued(self):
        self.writer.preview_max_wait = 0.05
        results = {}
        first = _send_async(self.writer, {"type": "input", "events": []}, results, "input")
        self.assertTrue(self.wire.started.wait(2))
        late = _send_async(self.writer, {"type": "preview_frame", "part": 3}, results, "late")
        self.assertEqual(_wait_pending(self.writer, 1), 1)
        time.sleep(0.12)                     # longer than preview_max_wait behind the input
        self.wire.gate.release()
        first.join(2)
        late.join(2)
        self.assertEqual(results["input"], "ok")
        self.assertIsInstance(results["late"], ls.Dropped)
        self.assertEqual([_type_of(f) for f in self.wire.frames], ["input"])
        self.assertEqual(self.writer.stats["preview_dropped"], 1)
        # The link stays usable.
        self.wire.gate.release()
        self.assertTrue(self.writer.send({"type": "input", "events": []}, timeout=2))

    def test_failed_write_breaks_the_link_for_everyone_waiting(self):
        results = {}
        self.wire.fail_next = socket.timeout("timed out")
        first = _send_async(self.writer, {"type": "clipboard_chunk"}, results, "clip")
        self.assertTrue(self.wire.started.wait(2))
        waiting = _send_async(self.writer, {"type": "input", "events": []}, results, "input")
        self.assertEqual(_wait_pending(self.writer, 1), 1)
        self.wire.gate.release()
        first.join(2)
        waiting.join(2)
        self.assertIsInstance(results["clip"], socket.timeout)
        self.assertIsInstance(results["input"], ls.LinkBroken)
        self.assertEqual(len(self.broken), 1)           # runtime closes the socket once
        with self.assertRaises(ls.LinkBroken):
            self.writer.send({"type": "input", "events": []})
        self.assertEqual(self.wire.frames, [])

    def test_message_not_started_in_time_is_never_written_later(self):
        results = {}
        first = _send_async(self.writer, {"type": "clipboard_chunk"}, results, "clip")
        self.assertTrue(self.wire.started.wait(2))
        with self.assertRaises(TimeoutError):
            self.writer.send({"type": "hello"}, timeout=0.05)
        self.wire.gate.release()
        first.join(2)
        self.wire.gate.release()
        self.assertTrue(self.writer.send({"type": "input", "events": []}, timeout=2))
        self.assertEqual([_type_of(f) for f in self.wire.frames], ["clipboard_chunk", "input"])

    def test_too_large_message_fails_before_queueing(self):
        with self.assertRaises(ValueError):
            self.writer.send({"type": "clipboard_chunk", "data": "x" * (rm.MAX_FRAME_SIZE + 1)})
        self.assertEqual(self.writer.pending(), 0)
        self.assertIsNone(self.writer.broken)


class SlowSocketTests(unittest.TestCase):
    """Real socket pair, slow reader, small buffers: whole frames, input first."""

    def setUp(self):
        self.a, self.b = socket.socketpair()
        for sock in (self.a, self.b):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
            except OSError:
                pass
        self.a.settimeout(ls.SEND_TIMEOUT)
        self.writer = ls.LinkWriter(self.a, name="slow", preview_max_wait=10.0)

    def tearDown(self):
        self.writer.close("test end")
        for sock in (self.a, self.b):
            sock.close()

    def test_read_poll_no_longer_limits_sending(self):
        # The old read loop set the socket timeout to its poll interval; that
        # timeout also cut sendall off. keep_timeout leaves it as it is.
        reader = rm.FramedReader(self.a, keep_timeout=True)
        self.assertIsNone(reader.read_message(0.05))
        self.assertEqual(self.a.gettimeout(), ls.SEND_TIMEOUT)
        old = rm.FramedReader(self.b)
        self.assertIsNone(old.read_message(0.05))
        self.assertEqual(self.b.gettimeout(), 0.05)

    def test_pictures_and_input_on_a_slow_line(self):
        jpeg = os.urandom(200 * 1024)
        parts = ps.frame_messages("s1", 1, jpeg, 960, 540)
        results = {}
        picture_done = threading.Event()

        def stream():
            for msg in parts:
                self.writer.send(msg)
            picture_done.set()
        streamer = threading.Thread(target=stream, daemon=True)
        streamer.start()
        time.sleep(0.05)
        inputs = [_send_async(self.writer, {"type": "input", "events": [{"type": "key", "n": i}]},
                              results, f"in{i}") for i in range(3)]

        reader = rm.FramedReader(self.b, keep_timeout=True)
        got = []
        deadline = time.monotonic() + 10
        while len(got) < len(parts) + 3 and time.monotonic() < deadline:
            time.sleep(0.01)                 # slow reader
            msg = reader.read_message(1.0)
            if msg is not None:
                got.append(msg)
        streamer.join(5)
        for thread in inputs:
            thread.join(2)
        self.assertTrue(picture_done.is_set())
        self.assertEqual(sorted(results.values()), ["ok"] * 3)
        kinds = [m["type"] for m in got]
        self.assertEqual(kinds.count("input"), 3)
        # Every input arrived before the last picture part (it did not wait behind the picture).
        last_input = max(i for i, k in enumerate(kinds) if k == "input")
        self.assertLess(last_input, len(kinds) - 1)
        # Every frame arrived whole: the picture is put together and matches.
        assembler = ps.FrameAssembler()
        done = None
        for msg in got:
            if msg["type"] == ps.PREVIEW_FRAME:
                ok, fields = ps.parse_stream_message(msg)
                self.assertTrue(ok, fields)
                done = assembler.add(fields) or done
        self.assertIsNotNone(done)
        self.assertEqual(done["jpeg"], jpeg)
        self.assertLess(self.writer.stats["max_input_wait_ms"], 2000)


if __name__ == "__main__":
    unittest.main()
