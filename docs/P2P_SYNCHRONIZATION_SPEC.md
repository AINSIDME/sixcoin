# P2P synchronization specification

Written 2026-12-18 as the design specification for finding #22's complete
fix (`docs/FINDING_22_RESOLUTION_REPORT.md` covers evidence that this
works; this document covers what it is and why). Describes the real,
implemented mechanism in both `sixcoin/node.py` (Python) and
`rust/node/src/node.rs` / `rust/node/src/p2p.rs` (Rust) — not a proposal.

## 1. The problem this replaces

Before this fix, an already-connected, already-handshaken peer's *only*
way to learn about a new block was `inv_block` gossip: node A mines or
receives a block, broadcasts one `inv_block` message per block, and node
B's `_on_inv_block`/`on_inv_block` handler reacts to it. The one-time
`get_blocks` catch-up in the `hello` handshake only ever runs once, at
connection time, based on whatever height the peer announced then —
never re-checked again. If a single `inv_block` is lost (this node's own
per-peer rate limiter can silently drop one during a burst — see finding
#22's root cause in `docs/SECURITY_AUDIT_2026-12-16.md` §3), nothing
re-announces it, and the receiving peer has no way to notice it fell
behind. It just stops advancing, forever, with no symptom.

The partial mitigation that preceded this (commit `be75a4b`) only helped
when the dropped `inv_block` announced a height more than
`MAX_ORPHAN_BLOCKS // 2` ahead of the local tip — a small gap (even two
blocks, reproduced directly in `tests/test_mainnet_lifecycle_isolated.py`)
still stalled permanently, because nothing was watching for that case at
all.

## 2. The mechanism

A per-node background thread (`Node._sync_reconcile_loop` /
`Node::sync_reconcile_loop`) runs on a fixed timer
(`SYNC_RECONCILE_INTERVAL_SECONDS`, default 2s) for the entire lifetime of
the node — started in `Node.start()`/`Node::start()`, stopped in
`Node.stop()`/`Node::stop()`. Each tick, for every currently-connected,
handshake-completed peer:

1. **Periodic peer chain-tip reconciliation.** If it has been at least
   `PING_INTERVAL_SECONDS` (default 5s) since this peer was last pinged,
   send `{"t": "ping", "height": <own tip>, "hash": <own tip hash>}`.
   Both `ping` and its `pong` reply now carry the sender's own height/hash
   (previously bare messages with no payload) — whichever side receives
   either message refreshes its picture of the other peer
   (`Node._update_peer_height`/`Node::update_peer_height`), independent
   of `inv_block` entirely. This is what makes a **stale but connected**
   peer detectable: its last-known height is never more than one ping
   interval out of date, whether or not it has announced anything itself.
2. **Compare and chase.** If that peer's last-known height is greater
   than this node's own tip, and no sync request is already outstanding
   to it (see dedup below), and any backoff window has elapsed, send
   exactly one `{"t": "get_blocks", "from_height": <own tip>}` request —
   the same bounded (max 50 blocks per response), already-existing
   `get_blocks`/`blocks` exchange a reconnecting peer already used, just
   triggered proactively and repeatedly instead of once.
3. **Request deduplication.** Each peer has at most one outstanding sync
   request at a time (`sync_in_flight_from` / `sync_in_flight_from`,
   tracked per-peer). A tick that finds one already outstanding does
   nothing for that peer — no second request is ever sent until the first
   resolves (any `blocks` response, even an empty or all-duplicate one)
   or times out.
4. **Timeout and retry with exponential backoff.** If a request has been
   outstanding longer than `SYNC_REQUEST_TIMEOUT_SECONDS` (default 8s)
   with no response, it's treated as failed: cleared, counted, and this
   peer's backoff window is set to
   `min(SYNC_INITIAL_BACKOFF_SECONDS * 2^(failures-1), SYNC_MAX_BACKOFF_SECONDS)`
   (default 1s doubling up to a 30s cap) before the next attempt. A
   **real, resolved response at any point resets both the failure count
   and the backoff** — a peer that recovers is treated as fully healthy
   again immediately, not penalized for a past, since-resolved hiccup.
5. **Stale-peer detection.** `SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE`
   (default 5) consecutive timeouts marks a peer `stale` (logged once,
   and visible in `sync_status()`). A stale peer is **never disconnected
   or given up on** by this mechanism — it keeps being retried, just
   slowly (capped backoff), since a genuinely struggling-but-honest peer
   recovering later should not have been abandoned.
6. **Recovery with no further blocks mined, and after a rate-limited
   drop.** Because this loop runs on its own fixed timer rather than in
   reaction to any particular message, it keeps retrying indefinitely
   even if the network goes completely quiet afterward — there is no
   scenario where "no more blocks were ever mined" leaves a stalled peer
   permanently behind, and no scenario where "the one inv_block that
   mattered got rate-limited away" matters, because this loop was never
   depending on that message in the first place. Proven directly (not
   just reasoned about) by
   `tests/test_security_audit.py::test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout`
   (Python, a **permanent, total** `inv_block` blackout — strictly worse
   than anything the real rate limiter does) and
   `rust/node/tests/security_audit_sync_reconciliation.rs`'s
   `periodic_reconciliation_retries_and_recovers_after_a_lost_first_sync_response`
   (Rust, a lost first response with nothing event-driven to save it).
7. **Protection against request amplification.** Independent of the
   generic per-message rate limiter (which counts every message type
   together), `_on_get_blocks`/`on_get_blocks` bounds how many such
   requests this node will *answer* from a single peer per minute
   (`MAX_GET_BLOCKS_REQUESTS_PER_PEER_PER_MINUTE`, default 60) — well
   above anything this mechanism's own backoff schedule would ever
   produce for a legitimate, honest peer, but a real bound on a peer that
   sends far more than that.
8. **Protection against malicious height announcements; never trusting
   peer-reported height without validating the chain.** A peer's claimed
   height is used **only** to decide whether to bother asking it for more
   blocks — never to accept anything without validation. Every requested
   block still goes through the full, unmodified `accept_block`/
   `try_accept_block` consensus path (signature, PoW, structure, and
   cumulative-chainwork checks) before it affects this node's state at
   all. A claim more than `MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD` (default
   1,000,000) beyond this node's own tip is ignored outright
   (`_update_peer_height`/`update_peer_height`) — it is never even stored
   as this peer's `best_height`, so the reconciliation loop never spends
   a bounded sync attempt chasing it, bounding a lying peer's cost to
   zero wasted requests rather than one.
9. **Validation of cumulative chainwork.** Already present, unmodified,
   in `Blockchain.accept_block`/`Blockchain::accept_block`: chain
   selection between any two competing valid branches is by cumulative
   proof-of-work (`chainwork`), not by height, announcement order, or
   which peer sent it first. This specification's mechanism never second-
   guesses that — it only ever decides *whether to ask*, never *whether to
   accept*.
10. **Synchronization monitoring.** `Node.sync_status()` /
    `Node::sync_status()` returns a point-in-time snapshot: this node's
    own tip, every peer's last-known height/behind-by/in-flight-request/
    consecutive-failures/stale flag, and lifetime counters
    (`reconcile_ticks`, `get_blocks_sent`, `get_blocks_timed_out`,
    `retries`, `stale_peers_detected`, `implausible_heights_ignored`).
    Not yet wired into `sixcoin/rpc.py`'s or `rust/node/src/rpc.rs`'s
    actual HTTP routes as a named endpoint this session (e.g. `/sync_status`)
    — the method exists and is tested directly, but an operator-facing RPC
    route for it is a small, safe follow-up not done here (see Known
    Limitations).

## 3. What stays unchanged, deliberately

- **Consensus validation itself.** Nothing about what block is accepted,
  what counts as the winning chain, or how reorgs are applied changed.
  This is entirely a decision-of-what-to-request mechanism layered above
  already-correct validation.
- **The existing `hello`-triggered one-time catch-up.** Still there,
  unchanged — this mechanism is an additional, ongoing backstop, not a
  replacement.
- **The existing partial inv_block-gap mitigation** (requesting a batch
  instead of a single block when an announced height is far ahead). Still
  there, as a faster-reacting fast path for the common case where the
  relevant `inv_block` *did* arrive; the periodic loop is what catches
  the case where it didn't.

## 4. Known limitations (stated honestly, not hidden)

- **No RPC-exposed `/sync_status` endpoint yet** in either language — the
  underlying method is implemented and tested, wiring it into the HTTP
  routes is a small follow-up, not done this session.
- **No live reconciliation-vs-reorg interaction test.** A reorg happening
  *during* an in-flight sync request was not specifically exercised —
  `_on_blocks`/`on_blocks` still re-validates every received block
  through the real, unmodified consensus path regardless, so an invalid
  or losing-branch block is still rejected the same way it always was;
  what wasn't separately tested is the sync-state bookkeeping's behavior
  across a concurrent reorg specifically.
- **No live network-partition simulation** (a peer that's reachable but
  whose responses never arrive at all, versus one that's simply slow) —
  the "total gossip blackout" and "lost first response" tests above are
  the closest approximations exercised; a true network-partition/split-
  brain scenario with more than two nodes is deferred to
  `docs/NETWORK_STRESS_TEST_REPORT.md`'s multi-node scope.
- **No adversarial-peer test beyond implausible height.** A peer that
  completes a valid handshake and then behaves maliciously in other ways
  (e.g., claims a plausible-but-false height repeatedly to waste this
  node's bounded retry budget, or answers `get_blocks` with a
  well-formed-but-invalid response crafted to pass JSON parsing but fail
  deeper validation) was not separately constructed and tested this
  session — the existing consensus-layer validation (full
  `accept_block`/`try_accept_block` re-validation of anything received)
  is the real defense against the second case; the first is bounded by
  the per-peer backoff and request-amplification caps already described,
  but not independently load-tested against a dedicated adversarial-peer
  harness.
- **No measured CPU/RAM/bandwidth overhead under sustained load** for
  this mechanism specifically (periodic pings + reconciliation ticks for
  N peers) — see `docs/NETWORK_STRESS_TEST_REPORT.md` for what scale was
  and wasn't actually measured this session.
- **Node-restart interaction with in-flight sync state was not
  separately tested** — `_peer_sync_state`/per-`Peer` `sync` fields are
  in-memory only and never persisted, so a restart trivially clears them
  (a fresh node starts with no sync state at all, which is correct
  behavior, just not something a dedicated test asserts).
