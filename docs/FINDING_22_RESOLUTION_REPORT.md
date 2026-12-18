# Finding #22 resolution report

Status 2026-12-18. Written per the master-audit follow-up's explicit
instruction: "Do not accept the current partial mitigation as the final
solution... design and implement a robust, bounded P2P synchronization and
reconciliation mechanism." This report states, for each required
property, what was actually built and tested, what evidence supports it,
and — honestly, not hidden — what was not covered. See
`docs/P2P_SYNCHRONIZATION_SPEC.md` for the mechanism's design in full;
this report is about evidence, that one is about design.

**Status: substantially resolved, not claimed as exhaustively covered.**
The mechanism is implemented in both languages, deployed nowhere yet
(local, unmerged — see `docs/DEPLOYMENT_VERSION_MATRIX.md`), and proven
against the core failure mode (a permanently-dropped/lost gossip message,
with nothing event-driven able to save the peer) with real, deterministic
tests in both languages plus one live cross-language test. Several of the
requested scenario categories (large-scale network partition, dedicated
adversarial-peer harness, sustained-load resource measurement) are
explicitly **not** covered here and are routed to
`docs/NETWORK_STRESS_TEST_REPORT.md` or flagged as not done, per this
project's own rule against declaring something resolved without evidence.

## 1. Required property → what was built → evidence

| Property | Built | Evidence |
|---|---|---|
| Periodic peer chain-tip reconciliation | `_sync_reconcile_loop`/`sync_reconcile_loop`, fixed timer, both languages | Runs for the life of the node; see all tests below, all of which depend on it actually ticking |
| Detection of stale but connected peers | `consecutive_failures`/`stale` per-peer state | `test_finding22_repeated_timeouts_mark_a_peer_stale_with_growing_backoff` (Python) |
| Automatic recovery of missing blocks | bounded `get_blocks` request issued whenever behind | `test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout` (Python); `periodic_reconciliation_retries_and_recovers_after_a_lost_first_sync_response` (Rust) |
| Bounded batch synchronization | unchanged 50-block cap per `get_blocks` response (pre-existing) | Both tests above converge via repeated bounded batches, not one unbounded pull |
| Request deduplication | `sync_in_flight_from` per-peer, checked before sending | `test_finding22_sync_requests_to_one_peer_are_deduplicated_not_doubled` (Python) |
| Retry with exponential backoff | `SYNC_INITIAL_BACKOFF_SECONDS` doubling to `SYNC_MAX_BACKOFF_SECONDS` | `test_finding22_repeated_timeouts_mark_a_peer_stale_with_growing_backoff` asserts backoff is non-decreasing and capped |
| Synchronization timeouts | `SYNC_REQUEST_TIMEOUT_SECONDS`, both languages | Same test; also directly exercised by the Rust lost-response test (real 8s timeout elapsing for real) |
| Protection against request amplification | per-peer incoming-`get_blocks` rate cap, independent of the generic message limiter | Implemented (`_on_get_blocks`/`on_get_blocks`); not separately load-tested against a dedicated flooding peer this session (see §3) |
| Protection against malicious height announcements | `MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD` cap in `_update_peer_height`/`update_peer_height` | `test_finding22_an_implausible_peer_height_is_never_chased` (Python) |
| Validation of cumulative chainwork | unchanged, pre-existing `Blockchain.accept_block`'s chainwork-based chain selection | Pre-existing coverage (`tests/test_mempool_reorg_requeue.py` and others); not re-derived here, confirmed still the active mechanism by code read |
| Recovery after rate-limited block announcements | the periodic loop never depends on `inv_block` arriving at all | `test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout` |
| Recovery even when no further blocks are mined | loop runs on a fixed timer regardless of mining activity | Same test: no further block is ever mined after the initial 10, and recovery still happens |
| Synchronization monitoring | `sync_status()`/`sync_status()` snapshot method, both languages | Directly asserted on in the blackout test (`get_blocks_sent >= 1`); not yet wired to an RPC route (see §3) |
| Cross-language compatibility | identical design in Rust (`PeerSyncState` on `Peer`, mirroring Python's `_PeerSyncState` on `Node`) | Confirmed by direct code comparison; see §2 for the live test |

## 2. Cross-language: a real, live test, not just parallel code review

`tests/test_cross_language_sync_reconciliation.py` launches the actual
compiled `sixcoin-node` Rust binary as a subprocess, connects it to a real
Python `Node` over real TCP, and confirms:

- Blocks mined on the **Python** side reach the **Rust** side with an
  identical resulting tip hash ("Python-to-Rust synchronization").
- Blocks mined on the **Rust** side reach the **Python** side with an
  identical resulting tip hash ("Rust-to-Python synchronization").

Run 4 times in a row with zero flakiness. This is the one test this
session that puts both language implementations on the same wire at once
— every other finding #22 test (in either language) uses a same-language
real peer or a hand-rolled TCP stand-in, each chosen specifically to make
a particular property deterministic and fast rather than timing-dependent.

## 3. What this report does NOT claim

- **No dedicated adversarial-peer load test.** A peer that completes a
  valid handshake and then deliberately floods `get_blocks` requests, or
  repeatedly claims a *plausible* (not implausible) but false height to
  waste retry budget, was not built and run against this mechanism
  specifically. The request-amplification cap and the implausible-height
  guard are implemented and unit-tested in isolation, not stress-tested
  together against a dedicated hostile harness.
- **No multi-node network-partition simulation.** The two tests covering
  "recovery despite nothing event-driven" use exactly two peers each. A
  partition splitting a larger mesh into sub-groups that later
  reconverge is explicitly in `docs/NETWORK_STRESS_TEST_REPORT.md`'s
  scope, not this one.
- **No sustained-load CPU/RAM/bandwidth measurement** for the periodic
  ping/reconciliation traffic itself at any real peer count — see
  `docs/NETWORK_STRESS_TEST_REPORT.md` for what scale was actually run
  and measured this session (and what wasn't).
- **No `/sync_status` RPC route** in either language yet — the
  underlying method exists and is directly tested, but isn't reachable
  over HTTP without a small, not-yet-done follow-up change to
  `sixcoin/rpc.py`/`rust/node/src/rpc.rs`.
- **Not deployed anywhere.** Entirely local to the
  `security-audit-2026-12-16` branch (commit `648c47e` plus the
  cross-language test's commit), unmerged to `master`, not on the live
  public seed node. The live seed node still runs the old,
  non-reconciling `_on_inv_block` logic today.

## 4. Regression safety

Full Python suite (553 tests) run 4 times across this work with zero
failures and zero flakiness. `cargo test -p sixcoin-node` (every test in
the Rust node crate, including the new ones) passed cleanly. A full
`cargo test --workspace` run (covering `sixcoin-core`/`sixcoin-crypto`/
`sixcoin-wallet` too, unmodified by this work) was run twice: once before
these changes, and once after, confirmed complete with exit code 0 —
every crate's tests passed, including both new finding #22 Rust tests
(`security_audit_sync_reconciliation.rs`'s
`periodic_reconciliation_retries_and_recovers_after_a_lost_first_sync_response`
and the pre-existing `security_audit_inv_block_resync.rs`), the Rust↔Python
wallet interop tests, and zero doctests/zero failures anywhere in the
workspace. No cross-crate regression from this work.
