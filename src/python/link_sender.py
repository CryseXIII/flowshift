"""Sending on a peer link in order of importance (Viktor 29.11.).

BOOK-Viktor's log under preview load: "clipboard send failed: timed out",
"remote_preview ack failed TimeoutError", "failed to send 1 event(s) to peer",
then "forward send failed -> deactivating forwarding" and the edge session
ended. Input, clipboard and preview pictures shared one socket per direction
with one send lock, and the link's read loop set the socket timeout to 1 s for
its polling, which also limited every ``sendall``: a picture part or a
clipboard message that needed longer than 1 s on a busy WLAN was cut off in
the middle of its frame, so the stream was broken for everything after it.

Now every link slot has one ``LinkWriter``:

- One writer thread per socket writes whole frames only; callers hand over a
  message and wait until it is written (``send``), so errors still reach the
  caller as before.
- Order: input and control of the switch (``PRIO_INPUT``) before protocol and
  answers (``PRIO_CONTROL``) before clipboard (``PRIO_BULK``) before preview
  pictures (``PRIO_PREVIEW``). A waiting input goes out right after the frame
  being written, never behind a queue of pictures.
- Preview parts are dropped instead of piling up: a part that waited longer
  than ``PREVIEW_MAX_WAIT`` seconds raises ``Dropped`` (the streamer skips that
  picture and takes a new one when the line is free again).
- A failed or timed out write leaves a cut frame on the line, so the writer
  marks the link broken, fails every waiting message with ``LinkBroken`` and
  calls ``on_broken`` (the runtime closes the socket, the read loop ends and
  the connector dials again, also over another way).

The socket's own timeout (set once by the runtime, ``SEND_TIMEOUT``) limits
one frame; the read loop waits with ``select`` (``runtime_model.FramedReader``
with ``keep_timeout=True``) and no longer changes it.

Pure module (standard library only), unit-testable on any OS.
"""
from __future__ import annotations

import heapq
import itertools
import threading
import time

from runtime_model import pack_frame

PRIO_INPUT = 0
PRIO_CONTROL = 1
PRIO_BULK = 2
PRIO_PREVIEW = 3

SEND_TIMEOUT = 15.0        # socket timeout of a link: one frame must be written in this time
WAIT_TIMEOUT = 20.0        # a caller waits at most this long for its message to be written
INPUT_WAIT_TIMEOUT = 3.0   # input not on its way after this: forwarding ends (fail-safe)
PREVIEW_MAX_WAIT = 0.5     # a preview part waiting longer than this is dropped

_INPUT_TYPES = frozenset({
    "input", "fwd_state", "fwd_control", "fwd_control_result",
    "edge_enter", "edge_enter_ack", "edge_enter_reject", "edge_return", "edge_cancel",
})
_PREVIEW_PICTURE_TYPES = frozenset({"preview_frame"})


def priority_for(msg):
    """Priority of a link message by its type."""
    kind = str(msg.get("type", "")) if isinstance(msg, dict) else ""
    if kind in _INPUT_TYPES:
        return PRIO_INPUT
    if kind in _PREVIEW_PICTURE_TYPES:
        return PRIO_PREVIEW
    if kind.startswith("clipboard_"):
        return PRIO_BULK
    return PRIO_CONTROL


class Dropped(Exception):
    """A preview part was thrown away instead of waiting behind more important data."""


class LinkBroken(ConnectionError):
    """The link can no longer be written to (an earlier write failed or it was closed)."""


class _Item:
    __slots__ = ("priority", "order", "data", "kind", "queued_at", "done", "error", "started",
                 "cancelled")

    def __init__(self, priority, order, data, kind, queued_at):
        self.priority = priority
        self.order = order
        self.data = data
        self.kind = kind
        self.queued_at = queued_at
        self.done = threading.Event()
        self.error = None
        self.started = False
        self.cancelled = False

    def __lt__(self, other):
        return (self.priority, self.order) < (other.priority, other.order)


class LinkWriter:
    """Write the frames of one link socket in order of importance (see module text).

    ``write(data)`` writes one whole frame (default ``sock.sendall``). ``clock``
    and ``write`` are injectable for tests.
    """

    def __init__(self, sock, name="", log=None, on_broken=None, write=None,
                 preview_max_wait=PREVIEW_MAX_WAIT, wait_timeout=WAIT_TIMEOUT,
                 clock=time.monotonic):
        self.sock = sock
        self.name = name
        self.log = log or (lambda level, text: None)
        self.on_broken = on_broken
        self._write = write or sock.sendall
        self.preview_max_wait = float(preview_max_wait)
        self.wait_timeout = float(wait_timeout)
        self.clock = clock
        self._cond = threading.Condition()
        self._heap = []
        self._order = itertools.count()
        self._broken = None
        self._closed = False
        self.stats = {"frames": 0, "bytes": 0, "preview_dropped": 0, "max_input_wait_ms": 0.0}
        self.written = []          # (priority, type) of the last frames, for tests and diagnosis
        self._thread = threading.Thread(target=self._run, name=f"link-writer-{name}"[:40],
                                        daemon=True)
        self._thread.start()

    # -- callers ---------------------------------------------------------
    @property
    def broken(self):
        return self._broken

    def send(self, msg, priority=None, timeout=None):
        """Write ``msg`` (whole frame) and return when it is on the socket.

        Raises ``ValueError`` (too large, before anything is queued),
        ``Dropped`` (preview part waited too long), ``LinkBroken`` (the link
        failed) or ``TimeoutError`` (not written within ``timeout``).
        """
        priority = priority_for(msg) if priority is None else int(priority)
        data = pack_frame(msg)
        kind = str(msg.get("type", "")) if isinstance(msg, dict) else ""
        with self._cond:
            if self._broken is not None:
                raise LinkBroken(f"link to {self.name or 'peer'} broken: {self._broken}")
            item = _Item(priority, next(self._order), data, kind, self.clock())
            heapq.heappush(self._heap, item)
            self._cond.notify_all()
        wait = self.wait_timeout if timeout is None else float(timeout)
        if not item.done.wait(wait):
            with self._cond:
                if not item.started:
                    item.cancelled = True
                    item.done.set()
                    raise TimeoutError(f"{kind or 'message'} not sent within {wait:g} s "
                                       f"(the connection to {self.name or 'peer'} is busy)")
            # Being written: the socket timeout bounds it, wait for the outcome.
            item.done.wait()
        if item.error is not None:
            raise item.error
        return True

    def close(self, reason="closed"):
        """Stop the writer; waiting and later messages fail with ``LinkBroken``."""
        with self._cond:
            self._closed = True
            if self._broken is None:
                self._broken = reason
            self._fail_all_locked(LinkBroken(f"link to {self.name or 'peer'} {reason}"))
            self._cond.notify_all()

    def pending(self):
        with self._cond:
            return sum(1 for item in self._heap if not item.cancelled)

    # -- writer thread ---------------------------------------------------
    def _fail_all_locked(self, error):
        while self._heap:
            item = heapq.heappop(self._heap)
            if not item.done.is_set():
                item.error = error
                item.done.set()

    def _next_locked(self):
        while self._heap:
            item = heapq.heappop(self._heap)
            if item.cancelled:
                continue
            if item.priority == PRIO_PREVIEW and \
                    self.clock() - item.queued_at > self.preview_max_wait:
                self.stats["preview_dropped"] += 1
                item.error = Dropped(f"preview part waited longer than {self.preview_max_wait:g} s")
                item.done.set()
                continue
            item.started = True
            return item
        return None

    def _run(self):
        while True:
            with self._cond:
                item = None
                while item is None:
                    if self._closed:
                        return
                    item = self._next_locked()
                    if item is None:
                        self._cond.wait()
            if item.priority == PRIO_INPUT:
                waited = (self.clock() - item.queued_at) * 1000.0
                if waited > self.stats["max_input_wait_ms"]:
                    self.stats["max_input_wait_ms"] = round(waited, 1)
            try:
                self._write(item.data)
            except Exception as exc:
                reason = f"{item.kind or 'frame'} could not be written: {exc!r}"
                with self._cond:
                    self._broken = reason
                    self._closed = True
                    item.error = exc
                    item.done.set()
                    self._fail_all_locked(LinkBroken(f"link to {self.name or 'peer'} broken: {reason}"))
                self.log("WARN", f"link to {self.name or 'peer'} broken: {reason}; "
                                 "closing it so it connects again")
                if self.on_broken:
                    try:
                        self.on_broken(exc)
                    except Exception:
                        pass
                return
            self.stats["frames"] += 1
            self.stats["bytes"] += len(item.data)
            self.written.append((item.priority, item.kind))
            del self.written[:-64]
            item.done.set()
