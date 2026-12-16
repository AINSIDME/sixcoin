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

    def _recv_loop(self) -> None:
        buf = b""
        try:
            while self.alive:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > params.MAX_MESSAGE_BYTES:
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
                if len(self.peers) >= params.MAX_PEER_CONNECTIONS:
                    try:
                        sock.close()
                    except OSError:
                        pass
                    continue
                peer = Peer(sock, addr, self, outbound=False)
                self.peers.append(peer)
            threading.Thread(target=peer._recv_loop, daemon=True).start()
            if self.on_peer_connected:
                self.on_peer_connected(peer)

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
        # anything since the initial "hello" handshake. Accepted (inbound)
        # sockets from _accept_loop never had this problem -- only the
        # connecting side's socket carries this leftover timeout.
        sock.settimeout(None)
        with self._peers_lock:
            if len(self.peers) >= params.MAX_PEER_CONNECTIONS:
                sock.close()
                return None
            peer = Peer(sock, (host, port), self, outbound=True)
            self.peers.append(peer)
        threading.Thread(target=peer._recv_loop, daemon=True).start()
        if self.on_peer_connected:
            self.on_peer_connected(peer)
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
        with self._peers_lock:
            targets = [p for p in self.peers if p is not exclude and p.alive]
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
