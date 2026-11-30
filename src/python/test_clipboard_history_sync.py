"""Clipboard history sync on connect: paced, in the background (Viktor 30.11.).

BOOK-Viktor's log: right after switching over, dozens of history items went
out at once ("clipboard transfer sent" 5 bytes .. 62784 bytes), then
"clipboard send failed: timed out", the same transfers again and again, and
"failed to send 1 event(s)" / "forwarding deactivated (fail-safe)".

Covered here without a second PC or Windows:
- the receiving PC asks only for what it lacks, a few items at a time, one
  portion after the other;
- it waits while someone controls a PC or the preview runs, and the time it
  waits does not count as "no answer";
- an item is tried at most SYNC_MAX_ATTEMPTS times with a growing pause, a
  failed request never raises;
- "Sync clipboard history on connect" off: nothing is asked for;
- the sending PC pauses a history item while busy, a paste is served meanwhile;
- over an artificially slow line (LinkWriter with a slow write) input frames
  are written well inside the fail-safe limit while the history sync runs.

Run: python3 -m unittest test_clipboard_history_sync
"""
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import clipboard_model as cbm
import clipboard_protocol as cbp
import clipboard_runtime as crt
import link_sender as lsend
from clipboard_runtime import ClipboardManager


def _settings(**extra):
    raw = {"enabled": True, "sync_on_activate": True, "history_max_items": 999,
           "history_max_total_gb": 10.0, "max_auto_transfer_mb": 100}
    raw.update(extra)
    return cbm.clipboard_settings({"clipboard": raw})


def _wait(cond, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class _Pair:
    """A and B with a threaded in-memory link; every B->A request is recorded."""

    def __init__(self, tmp, settings_a=None, settings_b=None, busy_a=None, busy_b=None,
                 a_send=None):
        self.to_a = queue.Queue()
        self.to_b = queue.Queue()
        self.requests = []          # (monotonic, item_ids, reason) B asked A for
        self.lock = threading.Lock()
        self.stop = threading.Event()
        sa = settings_a or _settings()
        sb = settings_b or _settings()

        def send_from_b(identity, msg):
            if msg.get("type") == cbp.T_REQUEST:
                with self.lock:
                    self.requests.append((time.monotonic(), list(msg["item_ids"]), msg["reason"]))
            self.to_a.put(("device:B", msg))

        self.A = ClipboardManager(os.path.join(tmp, "A"), "A",
                                  a_send or (lambda identity, msg: self.to_b.put(("device:A", msg))),
                                  lambda: sa, busy_fn=busy_a)
        self.B = ClipboardManager(os.path.join(tmp, "B"), "B", send_from_b, lambda: sb,
                                  busy_fn=busy_b)
        self.threads = [threading.Thread(target=self._deliver, args=(self.to_a, self.A), daemon=True),
                        threading.Thread(target=self._deliver, args=(self.to_b, self.B), daemon=True)]
        for t in self.threads:
            t.start()

    def _deliver(self, q, manager):
        while not self.stop.is_set():
            try:
                ident, msg = q.get(timeout=0.05)
            except queue.Empty:
                continue
            manager.handle(ident, msg)

    def b_items(self):
        return self.B.list_items("device:A")

    def all_available(self, n):
        items = self.b_items()
        return len(items) == n and all(it.get("available") for it in items)

    def close(self):
        self.stop.set()
        for t in self.threads:
            t.join(timeout=2)
        self.A.shutdown(timeout=2)
        self.B.shutdown(timeout=2)


class HistorySyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fs_histsync_")
        self.pairs = []

    def tearDown(self):
        for pair in self.pairs:
            pair.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _pair(self, **kw):
        pair = _Pair(os.path.join(self.tmp, str(len(self.pairs))), **kw)
        self.pairs.append(pair)
        return pair

    def test_only_missing_items_in_small_portions_one_after_the_other(self):
        pair = self._pair()
        for i in range(10):
            pair.A.capture_text("device:B", f"Eintrag {i}")
        # B already has the content of two of them: they are not asked for again.
        pair.B.capture_text("device:A", "Eintrag 0")
        pair.B.capture_text("device:A", "Eintrag 1")
        pair.A.on_profile_activated("device:B")
        self.assertTrue(_wait(lambda: all(it.get("available") for it in pair.b_items())
                              and len(pair.b_items()) >= 10))
        asked = [iid for _, ids, _ in pair.requests for iid in ids]
        self.assertEqual(len(asked), 8, "only the 8 items B lacks are asked for")
        self.assertEqual(len(set(asked)), 8, "no item asked for twice")
        self.assertTrue(all(len(ids) <= crt.SYNC_PORTION_ITEMS for _, ids, _ in pair.requests))
        self.assertGreaterEqual(len(pair.requests), 2, "more than one portion")
        self.assertTrue(all(reason == "auto_sync" for _, _, reason in pair.requests))
        self.assertTrue(_wait(lambda: not pair.B.history_sync_snapshot()["running"]))

    def test_waits_while_busy_then_goes_on(self):
        busy = {"why": "control"}
        pair = self._pair(busy_b=lambda: busy["why"])
        for i in range(5):
            pair.A.capture_text("device:B", f"Text {i}")
        pair.A.on_profile_activated("device:B")
        self.assertTrue(_wait(lambda: pair.B.history_sync_snapshot()["pending_items"] == 5))
        time.sleep(1.2)   # a few ticks of the sync thread
        self.assertEqual(pair.requests, [], "nothing is asked for while this PC is busy")
        snap = pair.B.history_sync_snapshot()
        self.assertEqual(snap["paused"], "control")
        self.assertEqual(snap["peers"]["device:A"]["pending_items"], 5)
        busy["why"] = ""
        self.assertTrue(_wait(lambda: pair.all_available(5)))
        self.assertTrue(_wait(lambda: not pair.B.history_sync_snapshot()["running"]))

    def test_history_sync_off_asks_for_nothing(self):
        pair = self._pair(settings_b=_settings(sync_on_activate=False))
        pair.A.capture_text("device:B", "nur geteilt")
        pair.A.on_profile_activated("device:B")
        self.assertTrue(_wait(lambda: len(pair.b_items()) == 1))
        time.sleep(0.6)
        self.assertEqual(pair.requests, [])
        self.assertFalse(pair.b_items()[0].get("available"))
        self.assertFalse(pair.B.history_sync_snapshot()["enabled"])


class AttemptLimitTests(unittest.TestCase):
    """Deterministic clock: the sync thread is not started, sync_pump(now=...) drives it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fs_histsync_lim_")
        self.sent = []
        self.fail = True
        self.busy = ""
        self.logs = []

        def send(identity, msg):
            self.sent.append(msg)
            if self.fail:
                raise TimeoutError("clipboard_request_items not sent within 20 s")

        self.m = ClipboardManager(self.tmp, "B", send, lambda: _settings(),
                                  log_fn=lambda lvl, text: self.logs.append(text),
                                  busy_fn=lambda: self.busy)
        self.m._sync_start_thread = lambda: None
        # One history item B knows from a manifest but has no content of.
        meta = cbm.version_item(cbm.make_text_item("fehlt hier", seq=0), origin_device_id="A")
        self.iid = meta["item_id"]
        self.m.store("device:A").add_item(ClipboardManager._item_from_meta(meta, available=False),
                                          data=None, make_current=False)

    def tearDown(self):
        self.m.shutdown(timeout=1)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _enqueue(self, t0):
        self.m._sync_enqueue("device:A", "p", [(self.iid, 100)])
        with self.m._lock:
            self.m._sync["device:A"]["last_step"] = t0

    def test_failed_request_backs_off_and_gives_up(self):
        t0 = 1000.0
        self._enqueue(t0)
        self.m.sync_pump(now=t0)                       # attempt 1 fails, never raises
        self.assertEqual(len(self.sent), 1)
        self.m.sync_pump(now=t0 + 1)                   # inside the pause: no new try
        self.m.sync_pump(now=t0 + crt.SYNC_RETRY_BASE_S - 0.1)
        self.assertEqual(len(self.sent), 1, "no immediate retry")
        self.m.sync_pump(now=t0 + crt.SYNC_RETRY_BASE_S)   # attempt 2
        self.assertEqual(len(self.sent), 2)
        t2 = t0 + crt.SYNC_RETRY_BASE_S
        self.m.sync_pump(now=t2 + 2 * crt.SYNC_RETRY_BASE_S - 0.1)
        self.assertEqual(len(self.sent), 2, "the pause grows")
        self.m.sync_pump(now=t2 + 2 * crt.SYNC_RETRY_BASE_S)  # attempt 3 -> gave up
        self.assertEqual(len(self.sent), crt.SYNC_MAX_ATTEMPTS)
        for k in range(10):
            self.m.sync_pump(now=t2 + 100 + k * 50)
        self.assertEqual(len(self.sent), crt.SYNC_MAX_ATTEMPTS, "upper limit for attempts")
        self.assertTrue(any("gave up" in line for line in self.logs))
        self.assertFalse(self.m.history_sync_snapshot()["running"])

    def test_no_answer_counts_only_while_not_paused(self):
        self.fail = False
        t0 = 2000.0
        self._enqueue(t0)
        self.m.sync_pump(now=t0)
        self.assertEqual(len(self.sent), 1)
        self.busy = "preview"
        self.m.sync_pump(now=t0 + 500)                 # long pause: does not count
        self.busy = ""
        self.m.sync_pump(now=t0 + 501)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.m.history_sync_snapshot()["peers"]["device:A"]["in_progress"], 1)
        self.m.sync_pump(now=t0 + 501 + crt.SYNC_PORTION_TIMEOUT_S + 1)   # no answer in time
        self.assertTrue(any("no answer in time" in line and "attempt 1/" in line
                            for line in self.logs))
        self.m.sync_pump(now=t0 + 501 + crt.SYNC_PORTION_TIMEOUT_S + 1 + crt.SYNC_RETRY_BASE_S)
        self.assertEqual(len(self.sent), 2, "asked again after the pause")


class SenderLaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fs_histsync_lane_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_history_item_pauses_while_busy_and_paste_goes_first(self):
        busy = {"why": "control"}
        pair = _Pair(self.tmp, busy_a=lambda: busy["why"])
        try:
            big = pair.A.capture_text("device:B", "x" * (900 * 1024))
            small = pair.A.capture_text("device:B", "gleich einfuegen")
            # Metadata only (as after an announcement), then the two requests.
            pair.A.send_manifest("device:B")
            pair.B._sync_start_thread = lambda: None
            with pair.B._lock:
                pair.B._sync.clear()
            self.assertTrue(_wait(lambda: len(pair.b_items()) == 2))
            pair.B.request_items("device:A", [big["item_id"]], reason="auto_sync")
            time.sleep(0.4)
            pair.B.request_items("device:A", [small["item_id"]], reason="manual_retry")
            self.assertTrue(_wait(lambda: pair.B.get_text("device:A", small["item_id"])
                                  == "gleich einfuegen", timeout=10))
            items = {it["item_id"]: it for it in pair.b_items()}
            self.assertFalse(items[big["item_id"]].get("available"),
                             "the history item waits while this PC is busy")
            busy["why"] = ""
            self.assertTrue(_wait(lambda: pair.all_available(2)))
        finally:
            pair.close()

    def test_link_chunk_size_is_small_and_valid(self):
        self.assertEqual(cbp.link_chunk_size(5), cbp.LINK_CHUNK_SIZE)
        self.assertLessEqual(cbp.link_chunk_size(10 ** 6), cbp.safe_chunk_size())
        huge = 40 * 1024 ** 3
        cs = cbp.link_chunk_size(huge)
        self.assertLessEqual(cbm.chunk_count(huge, cs), cbp.MAX_LEGACY_CHUNK_COUNT)
        self.assertGreaterEqual(cs, cbp.MIN_LEGACY_CHUNK_SIZE)


class SlowLineTests(unittest.TestCase):
    """Input goes out inside the fail-safe limit while the history sync fills a slow line."""

    RATE = 1024 * 1024    # bytes per second on the artificial line

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fs_histsync_slow_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_input_in_time_while_history_sync_runs(self):
        frames = queue.Queue()

        def slow_write(data):
            time.sleep(len(data) / float(self.RATE))
            frames.put(data)

        writer = lsend.LinkWriter(None, name="slow", write=slow_write)
        to_a = queue.Queue()
        stop = threading.Event()
        settings = _settings()
        # No busy_fn: the worst case, a portion already on its way (or an old peer).
        A = ClipboardManager(os.path.join(self.tmp, "A"), "A",
                             lambda identity, msg: writer.send(msg), lambda: settings)
        B = ClipboardManager(os.path.join(self.tmp, "B"), "B",
                             lambda identity, msg: to_a.put(msg), lambda: settings)
        sizes = []

        def deliver_b():
            while not stop.is_set():
                try:
                    data = frames.get(timeout=0.05)
                except queue.Empty:
                    continue
                msg = json.loads(data[4:].decode("utf-8"))
                sizes.append((msg.get("type"), len(data)))
                if msg.get("type") != "input":
                    B.handle("device:A", msg)

        def deliver_a():
            while not stop.is_set():
                try:
                    msg = to_a.get(timeout=0.05)
                except queue.Empty:
                    continue
                A.handle("device:B", msg)

        threads = [threading.Thread(target=deliver_b, daemon=True),
                   threading.Thread(target=deliver_a, daemon=True)]
        for t in threads:
            t.start()
        try:
            for i in range(6):
                A.capture_text("device:B", chr(65 + i) * (400 * 1024))
            A.on_profile_activated("device:B")
            waits, errors = [], []
            done = lambda: (len(B.list_items("device:A")) == 6
                            and all(it.get("available") for it in B.list_items("device:A")))
            deadline = time.monotonic() + 40
            while not done() and time.monotonic() < deadline:
                start = time.monotonic()
                try:
                    writer.send({"type": "input", "events": [{"type": "mouse_move", "dx": 1, "dy": 0}]},
                                timeout=lsend.INPUT_WAIT_TIMEOUT)
                    waits.append(time.monotonic() - start)
                except Exception as exc:
                    errors.append(exc)
                time.sleep(0.05)
            self.assertTrue(done(), "the history sync finished over the slow line")
            self.assertEqual(errors, [], "no input failed (forwarding would end)")
            self.assertGreater(len(waits), 10)
            biggest = max(n for kind, n in sizes if kind == "clipboard_transfer_chunk")
            self.assertLess(biggest, 400 * 1024, "clipboard frames stay small on the link")
            # One clipboard frame at most ahead of an input: ~0.35 s at 1 MB/s,
            # a 1 MiB chunk (old size) alone would take ~1.4 s.
            self.assertLess(max(waits), 0.9, f"input waited {max(waits):.2f} s")
            self.assertLess(max(waits), lsend.INPUT_WAIT_TIMEOUT / 3)
        finally:
            stop.set()
            for t in threads:
                t.join(timeout=2)
            writer.close()
            A.shutdown(timeout=2)
            B.shutdown(timeout=2)


if __name__ == "__main__":
    unittest.main()
