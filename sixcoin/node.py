"""Ties together chainstate, mempool and the P2P layer into a running node.

All chain/mempool mutation happens under a single lock: P2P message
handlers, the mining loop and the RPC server all call into this node from
different threads, and the chainstate's snapshot/rollback reorg logic is
not safe to interleave with itself.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import miner, params
from .block import Block
from .chainstate import Blockchain, ConsensusError
from .mempool import Mempool, MempoolRejectError
from .p2p import P2PNode, Peer
from .transaction import Transaction


@dataclass
class _PeerSyncState:
    """Per-peer bookkeeping for Node._sync_reconcile_loop (security audit
    finding #22's real fix -- see that method's docstring). Lives in Node,
    not in Peer itself: sixcoin/p2p.py is deliberately protocol-agnostic
    (see its own docstring), and all of this is specific to the
    block-sync protocol Node layers on top of it."""
    last_ping_sent: float = 0.0
    sync_in_flight_from: Optional[int] = None  # the from_height of an outstanding get_blocks request, or None
    sync_requested_at: float = 0.0
    consecutive_failures: int = 0
    backoff_until: float = 0.0
    stale: bool = False
    incoming_get_blocks_times: list = field(default_factory=list)  # for this node's own request-amplification guard


class Node:
    def __init__(self, host: str, port: int, genesis: Block, require_hybrid_pq: bool = params.HYBRID_PQ_REQUIRED_DEFAULT,
                 name: str = "", chain_store: Optional[str] = None) -> None:
        self.name = name or f"{host}:{port}"
        self.chain = Blockchain(genesis, require_hybrid_pq=require_hybrid_pq)
        self.mempool = Mempool(self.chain)
        self.p2p = P2PNode(host, port)
        self.orphans: dict[str, Block] = {}
        self.lock = threading.RLock()
        self.log: list[str] = []
        self._mining = False
        self.chain_store = chain_store
        # Lazily-built, read-only convenience index for tooling (the public
        # explorer/API) -- see find_tx()'s docstring. Never consulted by
        # consensus, P2P or mining: those all look blocks up by hash/height,
        # never by txid.
        self._txid_index: dict[str, tuple[str, int]] = {}
        self._txid_index_height = -1
        self._txid_index_hash_at: Optional[str] = None

        # Security audit finding #22 (2026-12-18): see _sync_reconcile_loop's
        # docstring for the full mechanism. _peer_sync_state is keyed by the
        # Peer object itself (identity, not value, equality -- the default
        # for a plain object -- which is exactly what's wanted: each live
        # TCP connection gets its own independent bookkeeping, even if two
        # successive connections happen to be to the same host:port).
        # Pruned of dead peers once per reconciliation tick, not on every
        # disconnect, to avoid adding a new P2PNode-level callback for it.
        self._peer_sync_state: dict[Peer, _PeerSyncState] = {}
        self._sync_stop = threading.Event()
        self.sync_stats = {
            "reconcile_ticks": 0, "get_blocks_sent": 0, "get_blocks_timed_out": 0,
            "retries": 0, "stale_peers_detected": 0, "implausible_heights_ignored": 0,
        }

        self.p2p.on_peer_connected = self._on_peer_connected
        self.p2p.on("hello", self._on_hello)
        self.p2p.on("get_blocks", self._require_handshake(self._on_get_blocks))
        self.p2p.on("blocks", self._require_handshake(self._on_blocks))
        self.p2p.on("inv_block", self._require_handshake(self._on_inv_block))
        self.p2p.on("get_block", self._require_handshake(self._on_get_block))
        self.p2p.on("block", self._require_handshake(self._on_block))
        self.p2p.on("inv_tx", self._require_handshake(self._on_inv_tx))
        self.p2p.on("get_tx", self._require_handshake(self._on_get_tx))
        self.p2p.on("tx", self._require_handshake(self._on_tx))
        self.p2p.on("ping", self._require_handshake(self._on_ping))
        self.p2p.on("pong", self._require_handshake(self._on_pong))

    @staticmethod
    def _require_handshake(handler):
        """Security audit finding #9 (2026-12-17): Node._on_hello's own
        comment already CLAIMED "no get_blocks, no further sync, nothing"
        happens before a peer's network_magic is checked -- that was
        aspirational, not actually enforced anywhere. Every handler except
        "hello" itself is now wrapped with this, so a peer that never sent
        a "hello" with a matching network_magic gets every other message
        type silently dropped, not processed (and, for the several
        read-only request types, not answered either). Lives here, not in
        P2PNode._dispatch, because handshake is a Node-level convention
        the generic P2P transport layer has no concept of -- see
        Peer.handshake_ok's docstring in sixcoin/p2p.py.
        """
        def wrapped(peer: Peer, msg: dict) -> None:
            if not peer.handshake_ok:
                return
            handler(peer, msg)
        return wrapped

    def _logmsg(self, msg: str) -> None:
        self.log.append(msg)
        if len(self.log) > 2000:
            self.log = self.log[-2000:]

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        self.p2p.start()
        threading.Thread(target=self._sync_reconcile_loop, daemon=True).start()

    def stop(self) -> None:
        self._sync_stop.set()
        self.p2p.stop()

    def connect_peer(self, host: str, port: int) -> Optional[Peer]:
        return self.p2p.connect(host, port)

    def connect_peer_with_retry(self, host: str, port: int, initial_delay: float = 1.0,
                                 max_delay: float = 30.0) -> threading.Thread:
        return self.p2p.connect_with_retry(host, port, initial_delay, max_delay)

    # -- synchronization reconciliation (security audit finding #22) ------
    def _sync_reconcile_loop(self) -> None:
        """The real fix for finding #22 (2026-12-18), not just the partial
        inv_block-gap mitigation that preceded it (still in place, as a
        fast path -- this loop is the self-healing backstop underneath it).

        Gossip (inv_block) is fundamentally a best-effort, fire-and-forget
        mechanism: this node's own per-peer rate limiter can silently drop
        a message, and until now nothing ever re-checked "am I actually
        caught up?" independent of whatever gossip happened to arrive. This
        loop does, on a fixed timer, for as long as this node runs --
        completely independent of whether any new block is ever announced
        or mined again, which is exactly what makes it a real fix rather
        than a better guess at how big a gap to tolerate:

          1. Every PING_INTERVAL_SECONDS, ping each peer with this node's
             own current height/hash piggybacked -- and (see _on_ping/
             _on_pong) use whatever height/hash a peer sends back (or pings
             us with) to refresh our otherwise-stale picture of them,
             independent of inv_block entirely.
          2. Every SYNC_RECONCILE_INTERVAL_SECONDS, compare this node's own
             tip against each peer's last-known height. If behind, and no
             sync request is already outstanding to that peer (dedup) and
             any backoff window has elapsed, send exactly one bounded
             get_blocks request (capped at 50 blocks per response by
             _on_get_blocks, same as ever) and record it as in-flight.
          3. If a request has been in-flight past SYNC_REQUEST_TIMEOUT_SECONDS
             with no progress, it's timed out: clear it, double this peer's
             backoff (capped at SYNC_MAX_BACKOFF_SECONDS), and count the
             failure. SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE such
             failures in a row marks the peer "stale" for monitoring (see
             sync_status()) -- still retried forever, just slowly, never
             given up on outright (a real but temporarily-struggling peer
             should not be permanently abandoned over a transient issue).

        Runs until Node.stop() sets self._sync_stop. Never raises out of
        the loop body itself: an unexpected error talking to one peer must
        not stop reconciliation for every other peer, forever, for the
        rest of this node's life."""
        last_tick = 0.0
        while not self._sync_stop.is_set():
            self._sync_stop.wait(0.1)
            now = time.monotonic()
            if now - last_tick < params.SYNC_RECONCILE_INTERVAL_SECONDS:
                continue
            last_tick = now
            try:
                # Held for the whole tick, not just the snapshot: every
                # other mutation of self._peer_sync_state (_on_get_blocks,
                # _on_blocks, _try_accept_block) already happens under
                # self.lock, and peer.send() is already called while
                # holding it elsewhere in this file (_on_peer_connected) --
                # matching that existing, deliberately coarse-locking
                # pattern here too, rather than introducing a second,
                # narrower locking scheme just for this loop.
                with self.lock:
                    peers_snapshot = list(self.p2p.peers)
                    tip_height, tip_hash = self.chain.tip_height, self.chain.tip_hash
                    self.sync_stats["reconcile_ticks"] += 1
                    # Prune sync state for peers no longer connected, rather
                    # than hooking a new P2PNode-level disconnect callback --
                    # bounded by how often this loop runs, not by how many
                    # peers have ever connected over this node's lifetime.
                    alive = set(peers_snapshot)
                    for stale_peer in list(self._peer_sync_state):
                        if stale_peer not in alive:
                            del self._peer_sync_state[stale_peer]
                    for peer in peers_snapshot:
                        if not peer.alive or not peer.handshake_ok:
                            continue
                        self._reconcile_one_peer(peer, now, tip_height, tip_hash)
            except Exception:
                import traceback
                traceback.print_exc()

    def _reconcile_one_peer(self, peer: Peer, now: float, tip_height: int, tip_hash: str) -> None:
        state = self._get_sync_state(peer)
        if now - state.last_ping_sent >= params.PING_INTERVAL_SECONDS:
            state.last_ping_sent = now
            peer.send({"t": "ping", "height": tip_height, "hash": tip_hash})

        if state.sync_in_flight_from is not None:
            if now - state.sync_requested_at <= params.SYNC_REQUEST_TIMEOUT_SECONDS:
                return  # still within its timeout -- let it resolve or expire naturally
            # Timed out: no "blocks" response (not even an empty/duplicate
            # one) arrived in time. Back off and count the failure.
            state.sync_in_flight_from = None
            state.consecutive_failures += 1
            state.backoff_until = now + min(
                params.SYNC_INITIAL_BACKOFF_SECONDS * (2 ** (state.consecutive_failures - 1)),
                params.SYNC_MAX_BACKOFF_SECONDS,
            )
            self.sync_stats["get_blocks_timed_out"] += 1
            if state.consecutive_failures >= params.SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE and not state.stale:
                state.stale = True
                self.sync_stats["stale_peers_detected"] += 1
                self._logmsg(f"peer {peer.addr} marked stale: "
                             f"{state.consecutive_failures} consecutive sync timeouts")

        if peer.best_height <= tip_height:
            return  # not behind this peer (or we have no plausible height for them at all)
        if now < state.backoff_until:
            return  # still in this peer's backoff window since the last failure
        if state.sync_in_flight_from is not None:
            return  # a fresh request was just sent above this tick; never double up

        peer.send({"t": "get_blocks", "from_height": tip_height})
        state.sync_in_flight_from = tip_height
        state.sync_requested_at = now
        self.sync_stats["get_blocks_sent"] += 1
        if state.consecutive_failures > 0:
            self.sync_stats["retries"] += 1

    def sync_status(self) -> dict:
        """Synchronization monitoring (finding #22's follow-up
        requirements, §6): a point-in-time snapshot of what
        _sync_reconcile_loop currently knows, for RPC/operator visibility
        -- see sixcoin/rpc.py's /sync_status endpoint."""
        with self.lock:
            tip_height = self.chain.tip_height
            peers = []
            for peer in self.p2p.peers:
                state = self._peer_sync_state.get(peer)
                peers.append({
                    "addr": f"{peer.addr[0]}:{peer.addr[1]}" if peer.addr else None,
                    "handshake_ok": peer.handshake_ok,
                    "best_height": peer.best_height,
                    "behind_by": max(0, peer.best_height - tip_height) if peer.best_height >= 0 else 0,
                    "sync_in_flight": state.sync_in_flight_from if state else None,
                    "consecutive_failures": state.consecutive_failures if state else 0,
                    "stale": state.stale if state else False,
                })
            return {"tip_height": tip_height, "peers": peers, "stats": dict(self.sync_stats)}

    # -- persistence ------------------------------------------------------
    # Deliberately simple and auditable: the whole active chain is stored as
    # a list of block dicts, the same wire format used by P2P and RPC. On
    # load, every block (except genesis, already built from genesis.json) is
    # replayed through the normal accept_block() consensus path -- loading
    # from disk re-validates everything exactly as receiving it from a peer
    # would, it is never trusted blindly. This trades compactness (no
    # separate UTXO-set snapshot format) for having only one code path that
    # can ever build chain state.
    def load_chain_store(self) -> int:
        """Replays previously-persisted blocks from chain_store, if any.
        Returns the number of blocks loaded. No-op if chain_store is unset
        or the file does not exist yet."""
        if not self.chain_store:
            return 0
        path = Path(self.chain_store)
        if not path.exists():
            return 0
        data = json.loads(path.read_text())
        stored_blocks = data.get("blocks", [])
        if not stored_blocks:
            return 0
        stored_genesis_hash = Block.from_dict(stored_blocks[0]).block_hash()
        if stored_genesis_hash != self.chain.tip_hash and self.chain.tip_height == 0:
            raise ValueError(
                f"chain store genesis ({stored_genesis_hash[:16]}) does not match "
                f"this node's genesis.json ({self.chain.tip_hash[:16]})"
            )
        loaded = 0
        with self.lock:
            for bd in stored_blocks[1:]:
                block = Block.from_dict(bd)
                result = self.chain.accept_block(block)
                if result not in ("connected", "reorged", "accepted-side-branch", "duplicate"):
                    raise ConsensusError(f"unexpected accept_block result while loading chain store: {result}")
                loaded += 1
        return loaded

    def find_tx(self, txid: str) -> Optional[dict]:
        """Read-only convenience lookup for tooling (the public block
        explorer/API) -- NOT used anywhere in consensus, P2P or mining,
        which only ever look a block up by hash or height, never a
        transaction by txid. Lazily builds and incrementally extends an
        in-memory txid -> (block_hash, height) index as the active chain
        grows; the whole index is thrown away and rebuilt from scratch
        (via load_chain_store's own replay machinery, not touched here)
        only in the rare case a reorg moved the chain below the last
        height this index had already scanned -- detected by checking that
        the hash this index remembers for that height is still the one on
        the active chain. Returns None if txid is unknown or malformed."""
        with self.lock:
            tip = self.chain.tip_height
            if self._txid_index_height >= 0:
                check_height = min(self._txid_index_height, tip)
                if self.chain.hash_at_height(check_height) != self._txid_index_hash_at:
                    self._txid_index.clear()
                    self._txid_index_height = -1
                    self._txid_index_hash_at = None
            for h in range(self._txid_index_height + 1, tip + 1):
                bh = self.chain.hash_at_height(h)
                block = self.chain.get_block(bh) if bh else None
                if block is None:
                    break
                for tx in block.txs:
                    self._txid_index[tx.txid()] = (bh, h)
                self._txid_index_height = h
                self._txid_index_hash_at = bh
            loc = self._txid_index.get(txid)
            if loc is None:
                return None
            block_hash, height = loc
            block = self.chain.get_block(block_hash)
            if block is None:
                return None
            for i, tx in enumerate(block.txs):
                if tx.txid() == txid:
                    return {"block_hash": block_hash, "height": height, "index_in_block": i, "tx": tx.to_dict()}
            return None

    def _persist_chain(self) -> None:
        """Security audit finding #7 (2026-12-17): this used to snapshot the
        chain under self.lock, then release it BEFORE doing the actual
        write+rename to disk. _persist_chain() is called from multiple
        threads that can race each other (a P2P-received block via
        _try_accept_block, and the local miner's own accepted block via
        mine_blocks, can each trigger a persist at nearly the same moment).
        Since both write to the exact same fixed ".tmp" path, two concurrent
        calls could interleave their writes to that shared temp file, or --
        even without corrupting the temp file's bytes -- whichever call's
        os.replace() happens to run last wins, with no guarantee that call
        is the one holding the newer chain state. Either way, the file that
        ends up on disk after a crash/restart is not reliably the latest one
        this node had actually accepted, which could force extra P2P resync
        on restart (self.lock is an RLock, so holding it across the full
        snapshot+write+rename here is safe to call from anywhere this method
        was already called from, with or without the lock already held)."""
        if not self.chain_store:
            return
        with self.lock:
            blocks = [self.chain.get_block(h).to_dict() for h in self.chain.active_chain]
            path = Path(self.chain_store)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps({"blocks": blocks}))
            tmp.replace(path)

    # -- P2P handlers -----------------------------------------------------
    def _on_peer_connected(self, peer: Peer) -> None:
        with self.lock:
            peer.send({"t": "hello", "network_magic": params.NETWORK_MAGIC,
                       "best_height": self.chain.tip_height, "best_hash": self.chain.tip_hash})
        peer.our_hello_sent = True  # security audit finding #10: see Peer.our_hello_sent's docstring

    def _on_hello(self, peer: Peer, msg: dict) -> None:
        # Reject a peer on a different network before doing anything else with
        # it -- no get_blocks, no further sync, nothing. NETWORK_MAGIC already
        # makes a signature from one profile invalid under another (it's part
        # of the sighash), but without this check the two nodes would still
        # stay connected and gossip blocks/transactions neither can ever use,
        # wasting bandwidth and giving no indication of what's wrong. A peer
        # that omits network_magic entirely (an old or malformed client) is
        # treated the same as a mismatch, not given a free pass.
        if msg.get("network_magic") != params.NETWORK_MAGIC:
            peer.close(f"network magic mismatch (peer sent {msg.get('network_magic')!r}, "
                       f"this node is {params.NETWORK_MAGIC!r})")
            return
        # Security audit finding #9: this comment above already claimed "no
        # get_blocks, no further sync, nothing" happens before this check --
        # that was aspirational, not actually enforced: P2PNode._dispatch
        # had no gate of its own, so any OTHER message type from a peer that
        # never sent "hello" at all was still processed in full. Fixed by
        # setting this flag, which _dispatch now checks for every message
        # type except "hello" itself.
        peer.handshake_ok = True
        with self.lock:
            self._update_peer_height(peer, msg.get("best_height"), msg.get("best_hash"))
            if peer.best_height > self.chain.tip_height:
                peer.send({"t": "get_blocks", "from_height": self.chain.tip_height})

    def _get_sync_state(self, peer: Peer) -> _PeerSyncState:
        state = self._peer_sync_state.get(peer)
        if state is None:
            state = _PeerSyncState()
            self._peer_sync_state[peer] = state
        return state

    def _update_peer_height(self, peer: Peer, height, block_hash) -> None:
        """Security audit finding #22 (2026-12-18): a peer's self-reported
        height is never trusted for consensus (every block is independently
        validated and chain selection is by cumulative chainwork, not by
        announced height -- see Blockchain.accept_block) -- but it IS used
        to decide whether this node should bother asking that peer for more
        blocks at all (see _sync_reconcile_loop). An implausible claim (far
        beyond anything a real chain at this node's own tip could have
        produced) is ignored for that purpose rather than trusted, so a
        peer that simply lies about being far ahead can waste at most one
        bounded, timed-out sync attempt, never an unbounded one. Must be
        called with self.lock held."""
        if height is None:
            return
        if height - self.chain.tip_height > params.MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD:
            self.sync_stats["implausible_heights_ignored"] += 1
            self._logmsg(f"ignoring implausible height {height} claimed by {peer.addr} "
                         f"(own tip is {self.chain.tip_height})")
            return
        peer.best_height = height
        peer.best_hash = block_hash

    def _on_ping(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            self._update_peer_height(peer, msg.get("height"), msg.get("hash"))
            tip_height, tip_hash = self.chain.tip_height, self.chain.tip_hash
        peer.send({"t": "pong", "height": tip_height, "hash": tip_hash})

    def _on_pong(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            self._update_peer_height(peer, msg.get("height"), msg.get("hash"))

    def _on_get_blocks(self, peer: Peer, msg: dict) -> None:
        # Security audit finding #22 (2026-12-18): bound how many of these
        # requests this node will *answer* from a single peer, independent
        # of the generic per-message token bucket in p2p.py (which counts
        # every message type together and would otherwise let a burst of
        # legitimate inv_block gossip crowd out this node's own budget for
        # noticing a sync-request flood). A legitimate peer's own retry/
        # backoff schedule (_sync_reconcile_loop) never comes close to this
        # limit; a peer sending far more than that is bounded, not served.
        now = time.monotonic()
        with self.lock:
            state = self._get_sync_state(peer)
            state.incoming_get_blocks_times = [t for t in state.incoming_get_blocks_times if now - t < 60.0]
            if len(state.incoming_get_blocks_times) >= params.MAX_GET_BLOCKS_REQUESTS_PER_PEER_PER_MINUTE:
                return
            state.incoming_get_blocks_times.append(now)
            h = msg["from_height"] + 1
            out = []
            while h <= self.chain.tip_height and len(out) < 50:
                bh = self.chain.hash_at_height(h)
                out.append(self.chain.get_block(bh).to_dict())
                h += 1
        peer.send({"t": "blocks", "blocks": out})

    def _on_blocks(self, peer: Peer, msg: dict) -> None:
        for bd in msg["blocks"]:
            self._try_accept_block(Block.from_dict(bd), peer)
        with self.lock:
            caught_up = self.chain.tip_height >= peer.best_height
            # Security audit finding #22: this response (however partial --
            # even zero accepted blocks, e.g. all duplicates) is real
            # progress on an outstanding sync request to this peer: clear
            # it so _sync_reconcile_loop can issue the next bounded batch
            # immediately instead of waiting out a timeout that already
            # didn't happen.
            state = self._get_sync_state(peer)
            state.sync_in_flight_from = None
            state.consecutive_failures = 0
            state.backoff_until = 0.0
        if not caught_up:
            peer.send({"t": "get_blocks", "from_height": self.chain.tip_height})

    def _on_inv_block(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            known = msg["hash"] in self.chain.blocks or msg["hash"] in self.orphans
            tip_height = self.chain.tip_height
        if known:
            return
        # Security audit finding #22 (2026-12-18): a burst of individually
        # gossiped blocks -- one inv_block/get_block round trip each --
        # that outpaces how fast this peer can request and receive them
        # one at a time builds up orphans (see params.MAX_ORPHAN_BLOCKS)
        # faster than this node can resolve them. Once eviction starts
        # dropping orphans still waiting on their real parent, nothing
        # ever re-requests the evicted one, and this peer is stuck below
        # the tip permanently -- reproduced directly by mining 105 blocks
        # in quick succession on one node while a second, already-
        # connected peer tried to keep up purely via gossip; it stalled
        # partway through every time, with no symptom beyond a height
        # that stopped advancing (see
        # tests/test_security_audit.py::test_finding22_...). If the gap
        # to the just-announced height is already large, request a batch
        # via get_blocks instead -- the same safe, bounded catch-up path
        # a reconnecting or newly-joining peer already uses in
        # _on_hello -- rather than trusting single-block orphan-chaining
        # to ever catch up on its own.
        announced_height = msg.get("height")
        if announced_height is not None and announced_height - tip_height > params.MAX_ORPHAN_BLOCKS // 2:
            peer.send({"t": "get_blocks", "from_height": tip_height})
        else:
            peer.send({"t": "get_block", "hash": msg["hash"]})

    def _on_get_block(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            block = self.chain.get_block(msg["hash"])
        if block:
            peer.send({"t": "block", "block": block.to_dict()})

    def _on_block(self, peer: Peer, msg: dict) -> None:
        self._try_accept_block(Block.from_dict(msg["block"]), peer)

    def _on_inv_tx(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            known = msg["txid"] in self.mempool.txs
        if not known:
            peer.send({"t": "get_tx", "txid": msg["txid"]})

    def _on_get_tx(self, peer: Peer, msg: dict) -> None:
        with self.lock:
            tx = self.mempool.txs.get(msg["txid"])
        if tx:
            peer.send({"t": "tx", "tx": tx.to_dict()})

    def _on_tx(self, peer: Peer, msg: dict) -> None:
        tx = Transaction.from_dict(msg["tx"])
        try:
            self.accept_transaction(tx, from_peer=peer)
        except MempoolRejectError as e:
            self._logmsg(f"rejected tx {tx.txid()[:12]} from {peer.addr}: {e}")

    # -- core operations, callable directly (same-process) or from RPC ---
    def accept_transaction(self, tx: Transaction, from_peer: Optional[Peer] = None) -> int:
        with self.lock:
            fee = self.mempool.accept(tx)
        self.p2p.broadcast({"t": "inv_tx", "txid": tx.txid()}, exclude=from_peer)
        self._logmsg(f"accepted tx {tx.txid()[:12]} fee={fee}")
        return fee

    def _try_accept_block(self, block: Block, from_peer: Optional[Peer]) -> None:
        bhash = block.block_hash()
        with self.lock:
            if bhash in self.chain.blocks:
                return
            old_chain = list(self.chain.active_chain)
            try:
                result: Optional[str] = self.chain.accept_block(block)
            except KeyError:
                # Security audit finding #8: bound self.orphans -- see
                # params.MAX_ORPHAN_BLOCKS's docstring for why this is
                # needed (an unknown-parent block costs its sender nothing
                # to produce, unlike a real mined block).
                if bhash not in self.orphans and len(self.orphans) >= params.MAX_ORPHAN_BLOCKS:
                    self.orphans.pop(next(iter(self.orphans)))  # evict oldest (dicts preserve insertion order)
                self.orphans[bhash] = block
                result = None
            except ConsensusError as e:
                self._logmsg(f"rejected block {bhash[:12]}: {e}")
                return

        if result is None:  # orphan: ask whoever sent it for the missing parent
            if from_peer:
                from_peer.send({"t": "get_block", "hash": block.prev_hash})
            return

        with self.lock:
            self._sync_mempool_after_accept(old_chain, result)
            # Security audit finding #22: any real block accepted from a
            # peer -- even a single one via the old inv_block/get_block
            # path, not just a batched "blocks" response -- is evidence
            # that peer is actually responsive, independent of whether a
            # batched sync request happens to be in flight to it right
            # now. Reset its failure count so a brief, resolved hiccup
            # doesn't count toward "stale" (see _sync_reconcile_loop).
            if from_peer is not None:
                state = self._get_sync_state(from_peer)
                state.consecutive_failures = 0
                state.stale = False
        # Security audit finding #19 (2026-12-17): _persist_chain() used to be
        # called unguarded here. A disk I/O error (full disk, revoked
        # permissions, a flaky mount) would propagate out of this method,
        # which is called from a per-peer receive thread (via _dispatch,
        # itself wrapped in a catch-all that only logs and moves on) -- so
        # the block's already-applied chain/mempool state would silently
        # keep the persistence failure from ever reaching the broadcast and
        # _resolve_orphans() calls below, every time, with no retry. An
        # orphan waiting on exactly this block as its parent would then never
        # get resolved until something else happened to call
        # _resolve_orphans() for this same hash again, which nothing else
        # does. Rust's equivalent (rust/node/src/node.rs::try_accept_block)
        # already caught and logged this instead of propagating it; this
        # brings Python to the same, more robust behavior. See
        # tests/test_security_audit.py::test_finding19_... .
        try:
            self._persist_chain()
        except OSError as e:
            self._logmsg(f"failed to persist chain: {e}")
        self._logmsg(f"{result} block {bhash[:12]} height={block.height}")
        self.p2p.broadcast({"t": "inv_block", "hash": bhash, "height": block.height}, exclude=from_peer)
        self._resolve_orphans(bhash)

    def _resolve_orphans(self, parent_hash: str) -> None:
        ready = [h for h, b in self.orphans.items() if b.prev_hash == parent_hash]
        for h in ready:
            block = self.orphans.pop(h)
            self._try_accept_block(block, None)

    def _sync_mempool_after_accept(self, old_chain: list[str], result: str) -> None:
        """Reconciles the mempool with whatever accept_block() just did to the
        active chain. Must be called under self.lock, right after the
        accept_block() call that produced `result`, with `old_chain` the
        active chain exactly as it stood before that call.

        'duplicate' and 'accepted-side-branch' never change the active
        chain -- nothing is newly confirmed, and nothing already in the
        mempool needs to move, so those are a no-op here. The bug this
        fixes: the previous code called reject_conflicts_with/remove_confirmed
        for every accepted block unconditionally, including one that only
        became a recorded side branch (not the active tip) -- silently
        dropping that block's transactions from the mempool even though
        they were never actually confirmed on the live chain. 'reorged' can
        also disconnect more than one block at once; each disconnected
        block's non-coinbase transactions are re-queued into the mempool
        (dropped silently if no longer valid, e.g. a now-conflicting input)
        unless they got re-confirmed by the winning branch too.
        """
        if result in ("duplicate", "accepted-side-branch"):
            return
        new_chain = self.chain.active_chain
        fork_idx = 0
        limit = min(len(old_chain), len(new_chain))
        while fork_idx < limit and old_chain[fork_idx] == new_chain[fork_idx]:
            fork_idx += 1
        disconnected_hashes = old_chain[fork_idx:]
        connected_hashes = new_chain[fork_idx:]

        connected_txs: list[Transaction] = []
        connected_txids: set[str] = set()
        for h in connected_hashes:
            block = self.chain.get_block(h)
            if block is None:
                continue
            for tx in block.txs:
                connected_txs.append(tx)
                connected_txids.add(tx.txid())

        self.mempool.reject_conflicts_with(connected_txs)
        self.mempool.remove_confirmed(connected_txs)

        for h in disconnected_hashes:
            block = self.chain.get_block(h)
            if block is None:
                continue
            for tx in block.txs[1:]:  # skip coinbase: never mempool-eligible
                if tx.txid() in connected_txids:
                    continue  # re-confirmed by the winning branch already
                try:
                    self.mempool.accept(tx)
                except MempoolRejectError:
                    pass  # no longer valid against the new chain state

    def mine_blocks(self, count: int, reward_address: str, max_attempts_per_block: int = 50_000_000) -> list[str]:
        mined = []
        for _ in range(count):
            with self.lock:
                txs = self.mempool.select_for_block()
                template = self.chain.build_block_template(self.chain.tip_height + 1, txs, reward_address)
            found = miner.mine(template, max_attempts_per_block)
            if found is None:
                break
            with self.lock:
                old_chain = list(self.chain.active_chain)
                try:
                    result = self.chain.accept_block(found)
                except (ConsensusError, KeyError):
                    continue  # chain moved under us (another node/thread beat us); just retry next iteration
                self._sync_mempool_after_accept(old_chain, result)
            # Security audit finding #19 (2026-12-17): see the identical fix
            # and comment in _try_accept_block above -- unguarded here too,
            # a persist I/O error would abort the whole mining loop (and
            # whatever called it, e.g. an RPC /mine request) after this
            # block's chain state was already applied, skipping the log,
            # the broadcast, and every remaining block in `count`.
            try:
                self._persist_chain()
            except OSError as e:
                self._logmsg(f"failed to persist chain: {e}")
            bhash = found.block_hash()
            mined.append(bhash)
            self._logmsg(f"mined block {bhash[:12]} height={found.height}")
            self.p2p.broadcast({"t": "inv_block", "hash": bhash, "height": found.height})
        return mined

    def info(self) -> dict:
        with self.lock:
            return {
                "name": self.name,
                "network_profile": params.ACTIVE_NETWORK_PROFILE,
                "network_magic": params.NETWORK_MAGIC,
                "tip_height": self.chain.tip_height,
                "tip_hash": self.chain.tip_hash,
                "mempool_size": len(self.mempool),
                "utxo_count": len(self.chain.utxo),
                "peers": len(self.p2p.peers),
                "require_hybrid_pq": self.chain.require_hybrid_pq,
            }
