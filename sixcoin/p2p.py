"""Minimal gossip P2P layer: newline-delimited JSON over TCP.

DoS-resilience measures (see docs/THREAT_MODEL.md section 3), all enforced
*before* any expensive work (block/tx validation) runs on a message's
contents:
  - MAX_MESSAGE_BYTES: a line longer than this disconnects the peer before
    it is even JSON-parsed.
  - a per-connection token-bucket rate limiter: a peer sending messages
    faster than PEER_RATE_LIMIT_MSGS_PER_SEC (with a small burst allowance)
    has excess messages dropped; sustained abuse disconnects it.
  - MAX_PEER_CONNECTIONS: new inbound connections beyond this are refused
    immediately at accept() time, before a thread or buffer is allocated.
  - MAX_INBOUND_PEER_CONNECTIONS (security audit finding #18, 2026-12-17):
    a stricter sub-cap on inbound connections alone, leaving at least
    MAX_PEER_CONNECTIONS - MAX_INBOUND_PEER_CONNECTIONS slots reserved so
    this node can always still make its own outbound connections -- an
    inbound flood that filled the single old shared cap could otherwise
    starve this node of any outbound connectivity at all, including to its
    own configured seed node.
  - PEER_HANDSHAKE_TIMEOUT_SECONDS (finding #18): a connection -- inbound
    or outbound -- that never sends a single byte is dropped after this
    many seconds instead of occupying a peer slot forever for free.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Callable, Optional

from . import params

MessageHandler = Callable[["Peer", dict], None]


class TokenBucket:
    def __init__(self, rate_per_sec: float, burst: int) -> None:
        self.rate = rate_per_sec
        self.capacity = burst
        self.tokens = float(burst)
        self.last = time.monotonic()
        self._lock = threading.Lock()

    def take(self, n: float = 1.0) -> bool:
        with self._lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= n:
                self.tokens -= n
                return True
            return False


@dataclass
class PeerStats:
    messages_received: int = 0
    messages_dropped_rate_limit: int = 0
    bytes_received: int = 0
    disconnected_reason: Optional[str] = None


class Peer:
    def __init__(self, sock: socket.socket, addr: tuple, node: "P2PNode", outbound: bool) -> None:
        self.sock = sock
        self.addr = addr
        self.node = node
        self.outbound = outbound
        self.alive = True
        self.send_lock = threading.Lock()
        self.bucket = TokenBucket(params.PEER_RATE_LIMIT_MSGS_PER_SEC, params.PEER_RATE_LIMIT_BURST)
        self.stats = PeerStats()
        self.best_height = -1
        self.best_hash: Optional[str] = None
        # Security audit finding #10 (2026-12-17): set True once Node has
        # sent ITS OWN "hello" to this peer (see Node._on_peer_connected).
        # broadcast() below excludes any peer where this is still False --
        # closing a race finding #9's fix exposed: a brand-new peer is
        # appended to self.peers (making it a broadcast target) BEFORE
        # on_peer_connected() sends our hello to it, so another thread's
        # already-in-flight broadcast (e.g. a block just mined, or a tx
        # just received from a different, already-connected peer) could
        # reach this socket before our own hello does. Once finding #9 made
        # the OTHER side require a completed handshake before processing
        # anything else, such a prematurely-delivered inv_block/inv_tx
        # would simply be silently dropped there -- not catastrophic (the
        # normal post-handshake height-comparison sync still catches up
        # the peer), but a real, observed intermittent desync in
        # tests/test_p2p_resilience.py's multi-node partition/reconnect
        # tests once finding #9 was fixed. Harmless to skip broadcasting to
        # a peer that hasn't had our hello sent yet: it will get fully
        # caught up via the explicit get_blocks exchange _on_hello already
        # does once both hellos have actually gone through.
        self.our_hello_sent = False
        # Security audit finding #9 (2026-12-17): not read or written by
        # this generic transport layer at all -- it exists here purely as a
        # place for a caller with its own handshake convention (Node's
        # "hello" message, see Node._on_hello and Node.__init__'s
        # _require_handshake-wrapped handler registration) to record
        # whether this peer has completed it, and gate its OWN handlers on
        # that. Before this fix, a peer that never sent "hello" at all
        # could still get every one of Node's other message types
        # processed (and, for read-only requests like get_block/get_tx,
        # answered), skipping the one cheap check ("are we even on the
        # same network?") Node's own comments claimed happened before any
        # other work. P2PNode._dispatch deliberately does NOT gate on this
        # itself -- this layer has no concept of "hello" or any other
        # message-level protocol, by design (see tests/test_dos_resilience.py
        # and tests/test_fuzz_parsers.py, which drive it directly without
        # ever sending a "hello").
        self.handshake_ok = False

    def send(self, msg: dict) -> None:
        if not self.alive:
            return
        try:
            data = (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")
            with self.send_lock:
                self.sock.sendall(data)
        except OSError:
            self.close("send failed")

    def close(self, reason: str) -> None:
        if not self.alive:
            return
        self.alive = False
        self.stats.disconnected_reason = reason
        try:
            self.sock.close()
        except OSError:
            pass
        self.node._on_peer_closed(self)

    def _drain_before_close(self) -> None:
        """Best-effort: reads and discards any bytes already sitting in
        the kernel's receive buffer before a size/rate-limit violation
        closes this connection. Without this, closing a socket that
        still has unread bytes can make the OS send a TCP RST instead of
        a clean FIN -- which on the peer's side surfaces not as a
        graceful recv() returning b'' but as a raw ConnectionResetError
        (reproduced on Windows as WinError 10054). Reproduced via
        tests/test_dos_resilience.py::
        test_oversized_message_disconnects_peer_without_crashing, which
        failed intermittently before this fix. Bounded by both a short
        idle timeout and a byte cap, so a peer that keeps streaming past
        the limit that triggered this close can't turn the drain itself
        into a reason to keep reading from it indefinitely.
        """
        try:
            self.sock.settimeout(0.2)
            drained = 0
            while drained < params.MAX_MESSAGE_BYTES:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass

    def _recv_loop(self) -> None:
        buf = b""
        try:
            while self.alive:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                # Security audit finding #18 (2026-12-17): the very first
                # recv() on this socket is given a bounded timeout (see
                # P2PNode._accept_loop/connect) so a connection that never
                # sends anything at all gets evicted instead of occupying a
                # peer slot forever for free -- socket.timeout is a plain
                # OSError subclass, caught below like any other I/O error,
                # which already correctly removes this peer and frees its
                # slot. Once real data has actually arrived, go back to
                # blocking indefinitely: a slow-but-legitimate peer that
                # just has nothing new to say for a while must not be
                # punished the same way.
                self.sock.settimeout(None)
                buf += chunk
                if len(buf) > params.MAX_MESSAGE_BYTES:
                    self._drain_before_close()
                    self.close("message too large")
                    return
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line:
                        continue
                    self.stats.bytes_received += len(line)
                    self.stats.messages_received += 1
                    if not self.bucket.take():
                        self.stats.messages_dropped_rate_limit += 1
                        if self.stats.messages_dropped_rate_limit > params.PEER_RATE_LIMIT_BURST * 5:
                            self._drain_before_close()
                            self.close("sustained rate-limit violation")
                            return
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue  # malformed message: ignored, not fatal
                    except RecursionError:
                        # json.loads() is recursive-descent: a message built from
                        # deeply nested arrays/objects (e.g. "[[[[...]]]]" tens of
                        # thousands deep, well under MAX_MESSAGE_BYTES) blows the
                        # interpreter's recursion limit instead of raising
                        # JSONDecodeError. Found by actually sending one: it killed
                        # this thread with an uncaught traceback instead of being
                        # silently ignored like any other malformed message (the
                        # node itself survived -- each peer has its own thread --
                        # but that one peer's connection died noisily and without
                        # the usual disconnect bookkeeping). Treated the same as
                        # any other unparseable line.
                        continue
                    if not isinstance(msg, dict) or "t" not in msg:
                        continue
                    try:
                        self.node._dispatch(self, msg)
                    except Exception:
                        traceback.print_exc()
        except OSError:
            pass
        finally:
            self.close(self.stats.disconnected_reason or "connection closed")


class P2PNode:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.peers: list[Peer] = []
        self._peers_lock = threading.Lock()
        self.handlers: dict[str, MessageHandler] = {}
        self._server_sock: Optional[socket.socket] = None
        self._stop = threading.Event()
        self.on_peer_connected: Optional[Callable[[Peer], None]] = None

    def on(self, msg_type: str, handler: MessageHandler) -> None:
        self.handlers[msg_type] = handler

    def start(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.port))
        s.listen(32)
        self._server_sock = s
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
        with self._peers_lock:
            peers_snapshot = list(self.peers)
        # close() each peer *without* holding _peers_lock: Peer.close() calls
        # back into _on_peer_closed(), which itself acquires _peers_lock --
        # holding it here too would self-deadlock (it is a plain Lock, not
        # an RLock). This was a real bug, caught by tests/test_dos_resilience.py
        # hanging every test's `finally: node.stop()` indefinitely.
        for p in peers_snapshot:
            p.close("node stopping")

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sock, addr = self._server_sock.accept()
            except OSError:
                return
            with self._peers_lock:
                inbound_count = sum(1 for p in self.peers if not p.outbound)
                # Security audit finding #18 (2026-12-17): the inbound-only
                # sub-cap is checked in addition to, not instead of, the
                # unchanged total cap -- see MAX_INBOUND_PEER_CONNECTIONS's
                # docstring in params.py for why reserving outbound headroom
                # matters even when overall capacity is still available.
                if inbound_count >= params.MAX_INBOUND_PEER_CONNECTIONS or len(self.peers) >= params.MAX_PEER_CONNECTIONS:
                    try:
                        sock.close()
                    except OSError:
                        pass
                    continue
                sock.settimeout(params.PEER_HANDSHAKE_TIMEOUT_SECONDS)
                peer = Peer(sock, addr, self, outbound=False)
                self.peers.append(peer)
            # Security audit finding #11 (2026-12-17): on_peer_connected
            # (which sends OUR hello) used to run AFTER the recv thread
            # below was already started. If the remote side replies fast
            # enough -- which it does, since both sides send hello
            # synchronously and immediately on connect -- this node's own
            # recv thread could process the remote's hello and react to it
            # (e.g. Node._on_hello sending "get_blocks") BEFORE this node
            # had sent its OWN hello out. That reverses the write order on
            # this socket to [get_blocks, hello] instead of
            # [hello, get_blocks], so the remote receives "get_blocks"
            # before this node's hello -- which finding #9's handshake gate
            # then silently drops, since the remote hasn't processed this
            # node's hello yet at that point. Never retried afterward: a
            # real, observed intermittent desync in
            # tests/test_p2p_resilience.py's reconnect-after-partition
            # tests once finding #9 was fixed. Harmless before finding #9,
            # since nothing gated on message order yet. Fixed by sending
            # our hello FIRST, guaranteeing it's the first thing we ever
            # write to this socket, before anything we receive can trigger
            # a reactive send of our own.
            if self.on_peer_connected:
                self.on_peer_connected(peer)
            threading.Thread(target=peer._recv_loop, daemon=True).start()

    def connect(self, host: str, port: int, timeout: float = 5.0) -> Optional[Peer]:
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError:
            return None
        # create_connection() leaves the socket's timeout set to the connect-phase
        # `timeout` above -- it does NOT reset it to blocking once connected. Left
        # alone, the very next recv() call in _recv_loop() silently raises
        # socket.timeout (an OSError subclass) after that many idle seconds,
        # which is swallowed by _recv_loop's `except OSError: pass` and causes a
        # spurious self-disconnect -- which then cascades into closing the other
        # side too, once it sees EOF. A real two-node sync hit this: both peers
        # looked connected for a few seconds, then both silently dropped to
        # peers=0 with no error anywhere, simply because neither side had sent
        # anything since the initial "hello" handshake. Fixed (originally) by
        # clearing the timeout outright; now superseded by the next line, which
        # sets a *deliberate*, much longer one instead -- see finding #18 below.
        #
        # Security audit finding #18 (2026-12-17): deliberately NOT cleared to
        # None here. A bounded handshake timeout, not an infinite one, is set
        # instead -- Peer._recv_loop clears it back to None the moment this
        # socket's first real chunk of data arrives, so this changes nothing
        # about the bug the paragraph above describes (still fixed, same as
        # before) while also making sure a peer we outbound-connected to, who
        # then never sends anything at all, doesn't tie up one of our scarce
        # reserved outbound slots (MAX_INBOUND_PEER_CONNECTIONS) forever.
        sock.settimeout(params.PEER_HANDSHAKE_TIMEOUT_SECONDS)
        with self._peers_lock:
            if len(self.peers) >= params.MAX_PEER_CONNECTIONS:
                sock.close()
                return None
            peer = Peer(sock, (host, port), self, outbound=True)
            self.peers.append(peer)
        # Security audit finding #11: see _accept_loop's identical fix
        # above -- our own hello must be the first thing written to this
        # socket, before the recv thread starts and can react to whatever
        # the remote sends back.
        if self.on_peer_connected:
            self.on_peer_connected(peer)
        threading.Thread(target=peer._recv_loop, daemon=True).start()
        return peer

    def connect_with_retry(self, host: str, port: int, initial_delay: float = 1.0,
                            max_delay: float = 30.0) -> threading.Thread:
        """Like connect(), but keeps retrying with exponential backoff instead
        of giving up after one failed attempt, and keeps doing so for the
        life of the node, not just until the first success.

        Fixes a real startup race: cmd_node previously called connect_peer()
        exactly once, immediately after starting -- if the target peer's
        listener wasn't up yet at that exact instant (a near-certainty when
        two independent operators start their nodes close together), the two
        nodes stayed disconnected forever with no error, no retry, and no
        way to recover short of restarting one of them. This runs in a
        background thread and keeps trying until connect() succeeds or the
        node is stopping.

        Also fixes a second, real outage: this used to return as soon as the
        first connection succeeded, on the theory that a peer dropping later
        was "a separate, already-handled disconnect". Nothing actually
        handled it -- a public seed node's only configured peer silently
        dropped (a VM restart elsewhere on the same network) and nothing
        ever redialed it, leaving it permanently stuck at peers=0 and its
        last-synced height, invisible to anyone until a human noticed and
        restarted a process by hand. Now, once connected, this waits for
        that peer to actually disconnect and then resumes retrying from
        `initial_delay`, so a transient drop heals itself the same way a
        slow startup already did.
        """
        def _loop() -> None:
            delay = initial_delay
            while not self._stop.is_set():
                peer = self.connect(host, port)
                if peer is None:
                    if self._stop.wait(delay):
                        return
                    delay = min(delay * 2, max_delay)
                    continue
                delay = initial_delay
                while peer.alive and not self._stop.is_set():
                    self._stop.wait(1.0)
        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        return t

    def broadcast(self, msg: dict, exclude: Optional[Peer] = None) -> None:
        # Security audit finding #10: skip a peer we haven't sent OUR OWN
        # hello to yet -- see Peer.our_hello_sent's docstring for the race
        # this closes. A peer connected via plain connect()/accept() (no
        # on_peer_connected callback set, e.g. in tests that drive P2PNode
        # directly) never has this set at all, so it's simply never a
        # broadcast target -- harmless, since nothing in that case ever
        # calls broadcast() either.
        with self._peers_lock:
            targets = [p for p in self.peers if p is not exclude and p.alive and p.our_hello_sent]
        for p in targets:
            p.send(msg)

    def _dispatch(self, peer: Peer, msg: dict) -> None:
        handler = self.handlers.get(msg["t"])
        if handler:
            handler(peer, msg)

    def _on_peer_closed(self, peer: Peer) -> None:
        with self._peers_lock:
            if peer in self.peers:
                self.peers.remove(peer)
