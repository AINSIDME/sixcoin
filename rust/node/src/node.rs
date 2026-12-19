//! Ties chainstate, mempool and the P2P layer into a running node, ported
//! from `sixcoin/node.py`.
//!
//! All chain/mempool mutation happens under a single lock (`state`): P2P
//! message handlers, the mining loop and the RPC server all call in from
//! different threads, and the chainstate's snapshot/rollback reorg logic
//! is not safe to interleave with itself. The diagnostic log has its own,
//! separate lock, since it never needs to be consistent with chain state.

use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, Weak};
use std::thread;
use std::time::{Duration, Instant};

use sixcoin_core::block::{Block, BlockError};
use sixcoin_core::chainstate::{AcceptResult, Blockchain, ConsensusError};
use sixcoin_core::mempool::{Mempool, MempoolRejectError};
use sixcoin_core::miner;
use sixcoin_core::params::Params;
use sixcoin_core::tx::Transaction;

use crate::p2p::{Dispatch, P2PNode, Peer};

/// Security audit finding #8 (2026-12-17) / Rust parity: `accept_block()`
/// returns `ConsensusError::Orphan` for an unknown `prev_hash` BEFORE any
/// proof-of-work or structural check runs, so a peer can stash an
/// unbounded number of fake "orphan" blocks in `NodeState::orphans` at
/// essentially zero cost -- no real mining work needed, just a
/// plausible-looking message under the P2P layer's own message-size limit.
/// `orphans` used to have no size limit at all. A plain `HashMap` has no
/// defined iteration/insertion order, so eviction here is arbitrary-entry,
/// not strict FIFO like the Python port's -- the security property that
/// matters (a hard upper bound on memory) holds either way, and adding a
/// dependency (e.g. an ordered map) just to get FIFO ordering isn't worth
/// it for a purely defensive limit. See `sixcoin/node.py`'s
/// `MAX_ORPHAN_BLOCKS` and `tests/test_security_audit.py`'s
/// `test_finding8_...` for the Python regression test this mirrors.
pub const MAX_ORPHAN_BLOCKS: usize = 50;

// Security audit finding #22 (2026-12-18) / Rust parity with
// sixcoin/params.py's identical constants, added for the same reason:
// inv_block gossip alone has no self-healing mechanism, and this node's
// own per-peer rate limiter can silently drop it during a burst, leaving
// a peer stuck below the tip with nothing ever re-announcing the dropped
// block. See Node::sync_reconcile_loop for the periodic, gossip-
// independent fix these constants bound.
pub const SYNC_RECONCILE_INTERVAL: Duration = Duration::from_secs(2);
pub const PING_INTERVAL: Duration = Duration::from_secs(5);
pub const SYNC_REQUEST_TIMEOUT: Duration = Duration::from_secs(8);
pub const SYNC_INITIAL_BACKOFF_SECS: u64 = 1;
pub const SYNC_MAX_BACKOFF_SECS: u64 = 30;
pub const SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE: u32 = 5;
pub const MAX_GET_BLOCKS_REQUESTS_PER_PEER_PER_MINUTE: usize = 60;
pub const MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD: i64 = 1_000_000;

#[derive(Debug, thiserror::Error)]
pub enum NodeError {
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error(transparent)]
    Consensus(#[from] ConsensusError),
    #[error(transparent)]
    Block(#[from] BlockError),
    #[error(
        "chain store genesis does not match this node's genesis.json"
    )]
    GenesisMismatch,
}

/// Converts any of this crate's canonically-hashable types (whose
/// `to_canonical().to_bytes()` is itself valid, compact JSON text) into a
/// `serde_json::Value` for the wire/RPC/persistence -- reusing the single
/// already-verified canonical encoder instead of writing a second,
/// separately-faithful JSON serializer.
fn block_to_json(block: &Block) -> serde_json::Value {
    serde_json::from_slice(&block.to_canonical().to_bytes()).expect("canonical bytes are always valid JSON")
}

fn tx_to_json(tx: &Transaction) -> serde_json::Value {
    serde_json::from_slice(&tx.to_canonical().to_bytes()).expect("canonical bytes are always valid JSON")
}

fn short(hash: &str) -> &str {
    &hash[..hash.len().min(12)]
}

struct NodeState {
    chain: Blockchain,
    mempool: Mempool,
    orphans: HashMap<String, Block>,
}

pub struct Node {
    pub name: String,
    state: Mutex<NodeState>,
    pub p2p: Arc<P2PNode>,
    log: Mutex<Vec<String>>,
    chain_store: Option<PathBuf>,
    // Held only for the duration of a mining attempt, so two concurrent
    // /mine RPC callers (e.g. a standalone script and the web panel) don't
    // each spin up a full hashing attempt at once and starve each other's
    // CPU. try_mine_blocks below rejects the second caller instead.
    mining_lock: Mutex<()>,
    // Readable without taking mining_lock, so a status poll on another
    // thread never blocks behind an in-progress hashing attempt: just the
    // approximate nonce reached so far, and when the current attempt (if
    // any) began.
    mining_hashes: std::sync::atomic::AtomicU64,
    mining_started_at: Mutex<Option<std::time::Instant>>,
    // Security audit finding #22 (2026-12-18): see sync_reconcile_loop.
    sync_stop: AtomicBool,
    sync_stats: Mutex<SyncStats>,
}

/// Synchronization monitoring (finding #22's follow-up requirements, §6):
/// a running count of what `Node::sync_reconcile_loop` has done over this
/// node's lifetime, for RPC/operator visibility -- see `Node::sync_status`.
#[derive(Default, Clone)]
pub struct SyncStats {
    pub reconcile_ticks: u64,
    pub get_blocks_sent: u64,
    pub get_blocks_timed_out: u64,
    pub retries: u64,
    pub stale_peers_detected: u64,
    pub implausible_heights_ignored: u64,
}

struct NodeDispatch(Weak<Node>);

impl Dispatch for NodeDispatch {
    fn on_peer_connected(&self, peer: &Arc<Peer>) {
        if let Some(node) = self.0.upgrade() {
            node.on_peer_connected(peer);
        }
    }
    fn on_message(&self, peer: &Arc<Peer>, msg: serde_json::Value) {
        if let Some(node) = self.0.upgrade() {
            node.on_message(peer, &msg);
        }
    }
    fn on_peer_closed(&self, _peer: &Arc<Peer>) {}
}

/// After `accept_block` has just produced `result` against `old_chain` (the
/// active chain exactly as it stood before that call), reconciles the
/// mempool with whatever happened. See `sixcoin/node.py`'s
/// `_sync_mempool_after_accept` docstring for the bug this replicates the
/// fix for: 'duplicate' and 'accepted-side-branch' never change the active
/// chain, so they are a no-op here; a real reorg can disconnect more than
/// one block, and each disconnected block's non-coinbase transactions are
/// re-queued into the mempool (silently dropped if no longer valid) unless
/// the winning branch re-confirmed them too.
fn sync_mempool_after_accept(chain: &Blockchain, mempool: &mut Mempool, old_chain: &[String], result: AcceptResult) {
    if matches!(result, AcceptResult::Duplicate | AcceptResult::AcceptedSideBranch) {
        return;
    }
    let new_chain = &chain.active_chain;
    let mut fork_idx = 0usize;
    let limit = old_chain.len().min(new_chain.len());
    while fork_idx < limit && old_chain[fork_idx] == new_chain[fork_idx] {
        fork_idx += 1;
    }
    let disconnected = &old_chain[fork_idx..];
    let connected = &new_chain[fork_idx..];

    let mut connected_txs: Vec<Transaction> = Vec::new();
    let mut connected_txids: std::collections::HashSet<String> = std::collections::HashSet::new();
    for h in connected {
        if let Some(block) = chain.get_block(h) {
            for tx in &block.txs {
                connected_txs.push(tx.clone());
                connected_txids.insert(tx.txid());
            }
        }
    }

    mempool.reject_conflicts_with(&connected_txs);
    mempool.remove_confirmed(&connected_txs);

    for h in disconnected {
        if let Some(block) = chain.get_block(h) {
            for tx in &block.txs[1..] {
                // skip coinbase: never mempool-eligible
                if connected_txids.contains(&tx.txid()) {
                    continue; // re-confirmed by the winning branch already
                }
                let _ = mempool.accept(chain, tx.clone()); // no longer valid against the new chain state: drop silently
            }
        }
    }
}

impl Node {
    pub fn new(
        host: &str,
        port: u16,
        genesis: Block,
        params: Params,
        name: Option<String>,
        chain_store: Option<PathBuf>,
    ) -> Result<Arc<Self>, ConsensusError> {
        let chain = Blockchain::new(genesis, params)?;
        let name = name.unwrap_or_else(|| format!("{host}:{port}"));
        let node = Arc::new(Self {
            name,
            state: Mutex::new(NodeState { chain, mempool: Mempool::new(), orphans: HashMap::new() }),
            p2p: Arc::new(P2PNode::new(host, port)),
            log: Mutex::new(Vec::new()),
            chain_store,
            mining_lock: Mutex::new(()),
            mining_hashes: std::sync::atomic::AtomicU64::new(0),
            mining_started_at: Mutex::new(None),
            sync_stop: AtomicBool::new(false),
            sync_stats: Mutex::new(SyncStats::default()),
        });
        node.p2p.set_dispatch(Arc::new(NodeDispatch(Arc::downgrade(&node))));
        Ok(node)
    }

    fn logmsg(&self, msg: String) {
        let mut log = self.log.lock().unwrap();
        log.push(msg);
        let len = log.len();
        if len > 2000 {
            let drain_to = len - 2000;
            log.drain(0..drain_to);
        }
    }

    pub fn log_tail(&self, n: usize) -> Vec<String> {
        let log = self.log.lock().unwrap();
        let len = log.len();
        log[len.saturating_sub(n)..].to_vec()
    }

    // -- lifecycle --------------------------------------------------------
    pub fn start(self: &Arc<Self>) -> std::io::Result<()> {
        self.p2p.start()?;
        let this = Arc::clone(self);
        thread::spawn(move || this.sync_reconcile_loop());
        Ok(())
    }

    pub fn stop(&self) {
        self.sync_stop.store(true, Ordering::SeqCst);
        self.p2p.stop();
    }

    pub fn connect_peer(&self, host: &str, port: u16) -> Option<Arc<Peer>> {
        self.p2p.connect(host, port)
    }

    pub fn connect_peer_with_retry(&self, host: &str, port: u16) {
        self.p2p.connect_with_retry(host, port);
    }

    // -- synchronization reconciliation (security audit finding #22) --------
    /// Rust parity with `sixcoin/node.py`'s identical method -- see its
    /// docstring for the full mechanism and why it's the real fix (not
    /// just a better guess at how big an inv_block-announced gap to
    /// tolerate, which is what on_inv_block's own, still-present
    /// mitigation below is). Runs until `Node::stop()` sets `sync_stop`.
    /// Never lets an error handling one peer stop reconciliation for
    /// every other peer, or for future ticks.
    fn sync_reconcile_loop(self: Arc<Self>) {
        let mut last_tick = Instant::now()
            .checked_sub(SYNC_RECONCILE_INTERVAL)
            .unwrap_or_else(Instant::now); // run the first tick immediately
        while !self.sync_stop.load(Ordering::SeqCst) {
            thread::sleep(Duration::from_millis(100));
            if self.sync_stop.load(Ordering::SeqCst) {
                return;
            }
            let now = Instant::now();
            if now.duration_since(last_tick) < SYNC_RECONCILE_INTERVAL {
                continue;
            }
            last_tick = now;
            let tip_height = self.state.lock().unwrap().chain.tip_height();
            self.sync_stats.lock().unwrap().reconcile_ticks += 1;
            for peer in self.p2p.peers_snapshot() {
                if !peer.handshake_ok() {
                    continue;
                }
                self.reconcile_one_peer(&peer, tip_height);
            }
        }
    }

    fn reconcile_one_peer(&self, peer: &Arc<Peer>, tip_height: u64) {
        let now = Instant::now();
        let mut sync = peer.sync.lock().unwrap();

        let should_ping = sync.last_ping_sent.map_or(true, |t| now.duration_since(t) >= PING_INTERVAL);
        if should_ping {
            sync.last_ping_sent = Some(now);
            let tip_hash = self.state.lock().unwrap().chain.tip_hash().to_string();
            drop(sync);
            peer.send(&serde_json::json!({"t": "ping", "height": tip_height, "hash": tip_hash}));
            sync = peer.sync.lock().unwrap();
        }

        if let Some(requested_at) = sync.sync_requested_at {
            if now.duration_since(requested_at) <= SYNC_REQUEST_TIMEOUT {
                return; // still within its timeout -- let it resolve or expire naturally
            }
            // Timed out: no "blocks" response arrived in time. Back off and
            // count the failure.
            sync.sync_in_flight_from = None;
            sync.sync_requested_at = None;
            sync.consecutive_failures += 1;
            let backoff_secs =
                (SYNC_INITIAL_BACKOFF_SECS.saturating_mul(1 << (sync.consecutive_failures - 1).min(10))).min(SYNC_MAX_BACKOFF_SECS);
            sync.backoff_until = Some(now + Duration::from_secs(backoff_secs));
            self.sync_stats.lock().unwrap().get_blocks_timed_out += 1;
            if sync.consecutive_failures >= SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE && !sync.stale {
                sync.stale = true;
                self.sync_stats.lock().unwrap().stale_peers_detected += 1;
                self.logmsg(format!(
                    "peer {} marked stale: {} consecutive sync timeouts", peer.addr, sync.consecutive_failures
                ));
            }
        }

        let best_height = peer.best_height.load(Ordering::SeqCst);
        if best_height <= tip_height as i64 {
            return; // not behind this peer (or no plausible height for them at all)
        }
        if let Some(until) = sync.backoff_until {
            if now < until {
                return; // still in this peer's backoff window since the last failure
            }
        }
        if sync.sync_in_flight_from.is_some() {
            return; // a fresh request was just sent above this tick; never double up
        }

        sync.sync_in_flight_from = Some(tip_height);
        sync.sync_requested_at = Some(now);
        let was_retry = sync.consecutive_failures > 0;
        drop(sync);
        peer.send(&serde_json::json!({"t": "get_blocks", "from_height": tip_height}));
        let mut stats = self.sync_stats.lock().unwrap();
        stats.get_blocks_sent += 1;
        if was_retry {
            stats.retries += 1;
        }
    }

    /// Synchronization monitoring (finding #22's follow-up requirements,
    /// §6): a point-in-time snapshot of what sync_reconcile_loop currently
    /// knows, for RPC/operator visibility.
    pub fn sync_status(&self) -> serde_json::Value {
        let tip_height = self.state.lock().unwrap().chain.tip_height();
        let peers: Vec<serde_json::Value> = self
            .p2p
            .peers_snapshot()
            .into_iter()
            .map(|peer| {
                let best_height = peer.best_height.load(Ordering::SeqCst);
                let sync = peer.sync.lock().unwrap();
                serde_json::json!({
                    "addr": peer.addr,
                    "handshake_ok": peer.handshake_ok(),
                    "best_height": best_height,
                    "behind_by": if best_height >= 0 { (best_height - tip_height as i64).max(0) } else { 0 },
                    "sync_in_flight": sync.sync_in_flight_from,
                    "consecutive_failures": sync.consecutive_failures,
                    "stale": sync.stale,
                })
            })
            .collect();
        let stats = self.sync_stats.lock().unwrap();
        serde_json::json!({
            "tip_height": tip_height,
            "peers": peers,
            "stats": {
                "reconcile_ticks": stats.reconcile_ticks,
                "get_blocks_sent": stats.get_blocks_sent,
                "get_blocks_timed_out": stats.get_blocks_timed_out,
                "retries": stats.retries,
                "stale_peers_detected": stats.stale_peers_detected,
                "implausible_heights_ignored": stats.implausible_heights_ignored,
            }
        })
    }

    // -- persistence --------------------------------------------------------
    // Deliberately simple and auditable: the whole active chain is stored as
    // a list of block dicts, the same wire format used by P2P and RPC. On
    // load, every block (except genesis, already built from genesis.json) is
    // replayed through the normal accept_block() consensus path -- loading
    // from disk re-validates everything exactly as receiving it from a peer
    // would; it is never trusted blindly.
    pub fn load_chain_store(&self) -> Result<u64, NodeError> {
        let Some(path) = &self.chain_store else { return Ok(0) };
        if !path.exists() {
            return Ok(0);
        }
        let data = fs::read_to_string(path)?;
        let parsed: serde_json::Value = serde_json::from_str(&data)?;
        let stored_blocks: Vec<serde_json::Value> = parsed.get("blocks").and_then(|b| b.as_array()).cloned().unwrap_or_default();
        if stored_blocks.is_empty() {
            return Ok(0);
        }
        let stored_genesis_hash = Block::from_json(&stored_blocks[0])?.block_hash()?;

        let mut state = self.state.lock().unwrap();
        if stored_genesis_hash != state.chain.tip_hash() && state.chain.tip_height() == 0 {
            return Err(NodeError::GenesisMismatch);
        }
        let mut loaded = 0u64;
        for bd in &stored_blocks[1..] {
            let block = Block::from_json(bd)?;
            state.chain.accept_block(block)?;
            loaded += 1;
        }
        Ok(loaded)
    }

    /// Security audit finding #7 (2026-12-17) / Rust parity: this used to
    /// take the snapshot under `self.state`'s lock, then drop the guard
    /// BEFORE doing the actual write+rename to disk. `persist_chain` is
    /// called from multiple threads that can legitimately race each other
    /// (a P2P-received block via `try_accept_block`, and the local miner's
    /// own accepted block via `mine_blocks`). Two concurrent calls both
    /// write to the exact same fixed ".tmp" path with no lock held during
    /// that write, so one call's write could be clobbered mid-flight by the
    /// other's, or an older snapshot's `fs::rename` could simply run after
    /// a newer one's, silently regressing the on-disk chain store. Fixed by
    /// holding the lock across the full snapshot+write+rename -- both call
    /// sites already release `state`'s guard before calling this, so
    /// there's no re-entrant-deadlock risk (`std::sync::Mutex` isn't
    /// reentrant). See `sixcoin/node.py`'s identical fix and
    /// `tests/test_security_audit.py::test_finding7_...` for the Python
    /// regression test this mirrors.
    fn persist_chain(&self) -> std::io::Result<()> {
        let Some(path) = &self.chain_store else { return Ok(()) };
        let state = self.state.lock().unwrap();
        let blocks_json: Vec<serde_json::Value> = state
            .chain
            .active_chain
            .iter()
            .map(|h| block_to_json(state.chain.get_block(h).expect("active chain hash always resolves")))
            .collect();
        let payload = serde_json::json!({ "blocks": blocks_json });
        let mut tmp_name = path.file_name().unwrap_or_default().to_os_string();
        tmp_name.push(".tmp");
        let tmp = path.with_file_name(tmp_name);
        fs::write(&tmp, serde_json::to_vec(&payload).expect("always serializable"))?;
        fs::rename(&tmp, path)?;
        Ok(())
    }

    // -- P2P handlers -------------------------------------------------------
    fn on_peer_connected(&self, peer: &Arc<Peer>) {
        let state = self.state.lock().unwrap();
        peer.send(&serde_json::json!({
            "t": "hello",
            "network_magic": state.chain.params.network_magic,
            "best_height": state.chain.tip_height(),
            "best_hash": state.chain.tip_hash(),
        }));
        drop(state);
        // Security audit finding #10 (2026-12-17): see `Peer::our_hello_sent`
        // and `P2PNode::broadcast`'s filter on it.
        peer.mark_our_hello_sent();
    }

    /// Security audit finding #9 (2026-12-17): every message type except
    /// "hello" itself used to be handled regardless of whether this peer
    /// had ever completed a handshake, despite `on_hello`'s own comment
    /// below claiming otherwise -- that comment was aspirational, not
    /// enforced. A peer that never sends "hello" (or omits/mismatches
    /// network_magic, which `on_hello` closes the connection for) could
    /// still get every other message type processed and, for read-only
    /// requests, answered. See `sixcoin/node.py`'s identical
    /// `_require_handshake` gate and `tests/test_security_audit.py`'s
    /// `test_finding9_...` for the Python regression test this mirrors.
    fn on_message(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(t) = msg.get("t").and_then(|v| v.as_str()) else { return };
        if t != "hello" && !peer.handshake_ok() {
            return;
        }
        match t {
            "hello" => self.on_hello(peer, msg),
            "get_blocks" => self.on_get_blocks(peer, msg),
            "blocks" => self.on_blocks(peer, msg),
            "inv_block" => self.on_inv_block(peer, msg),
            "get_block" => self.on_get_block(peer, msg),
            "block" => self.on_block(peer, msg),
            "inv_tx" => self.on_inv_tx(peer, msg),
            "get_tx" => self.on_get_tx(peer, msg),
            "tx" => self.on_tx(peer, msg),
            "ping" => self.on_ping(peer, msg),
            "pong" => self.on_pong(peer, msg),
            _ => {}
        }
    }

    /// Rejects a peer on a different network before doing anything else
    /// with it -- no get_blocks, no further sync, nothing. A peer that
    /// omits network_magic entirely (an old or malformed client) is
    /// treated the same as a mismatch, not given a free pass. Enforced (not
    /// just claimed) by `on_message`'s handshake gate above as of finding #9.
    fn on_hello(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let peer_magic = msg.get("network_magic").and_then(|v| v.as_str());
        let our_magic = self.state.lock().unwrap().chain.params.network_magic;
        if peer_magic != Some(our_magic) {
            peer.close(&format!(
                "network magic mismatch (peer sent {peer_magic:?}, this node is {our_magic:?})"
            ));
            return;
        }
        peer.mark_handshake_ok();
        let best_height = msg.get("best_height").and_then(|v| v.as_i64());
        let best_hash = msg.get("best_hash").and_then(|v| v.as_str()).map(str::to_string);
        let tip_height = self.update_peer_height(peer, best_height, best_hash);
        if let Some(h) = best_height {
            if h > tip_height as i64 {
                peer.send(&serde_json::json!({"t": "get_blocks", "from_height": tip_height}));
            }
        }
    }

    /// Security audit finding #22 (2026-12-18) / Rust parity with
    /// `sixcoin/node.py`'s `_update_peer_height`: a peer's self-reported
    /// height is never trusted for consensus (every block is
    /// independently validated and chain selection is by cumulative
    /// chainwork, not announced height -- see `Blockchain::accept_block`)
    /// -- but it IS used to decide whether this node should bother asking
    /// that peer for more blocks at all (see `sync_reconcile_loop`). An
    /// implausible claim is ignored for that purpose rather than trusted,
    /// so a peer that simply lies about being far ahead can waste at most
    /// one bounded, timed-out sync attempt, never an unbounded one.
    /// Returns this node's own current tip height, read under the same
    /// lock, so callers never need a second lock acquisition just to get it.
    fn update_peer_height(&self, peer: &Arc<Peer>, height: Option<i64>, hash: Option<String>) -> u64 {
        let tip_height = self.state.lock().unwrap().chain.tip_height();
        let Some(h) = height else { return tip_height };
        if h - tip_height as i64 > MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD {
            self.sync_stats.lock().unwrap().implausible_heights_ignored += 1;
            self.logmsg(format!("ignoring implausible height {h} claimed by {} (own tip is {tip_height})", peer.addr));
            return tip_height;
        }
        peer.best_height.store(h, Ordering::SeqCst);
        *peer.best_hash.lock().unwrap() = hash;
        tip_height
    }

    fn on_ping(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let height = msg.get("height").and_then(|v| v.as_i64());
        let hash = msg.get("hash").and_then(|v| v.as_str()).map(str::to_string);
        let tip_height = self.update_peer_height(peer, height, hash);
        let tip_hash = self.state.lock().unwrap().chain.tip_hash().to_string();
        peer.send(&serde_json::json!({"t": "pong", "height": tip_height, "hash": tip_hash}));
    }

    fn on_pong(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let height = msg.get("height").and_then(|v| v.as_i64());
        let hash = msg.get("hash").and_then(|v| v.as_str()).map(str::to_string);
        self.update_peer_height(peer, height, hash);
    }

    fn on_get_blocks(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        // Security audit finding #22 (2026-12-18): bound how many of these
        // requests this node will *answer* from a single peer, independent
        // of the generic per-message token bucket (which counts every
        // message type together). See sixcoin/node.py's identical guard.
        {
            let now = Instant::now();
            let mut sync = peer.sync.lock().unwrap();
            sync.incoming_get_blocks_times.retain(|t| now.duration_since(*t) < Duration::from_secs(60));
            if sync.incoming_get_blocks_times.len() >= MAX_GET_BLOCKS_REQUESTS_PER_PEER_PER_MINUTE {
                return;
            }
            sync.incoming_get_blocks_times.push(now);
        }
        let from_height = msg.get("from_height").and_then(|v| v.as_u64()).unwrap_or(0);
        let out = {
            let state = self.state.lock().unwrap();
            let mut h = from_height + 1;
            let mut out = Vec::new();
            while h <= state.chain.tip_height() && out.len() < 50 {
                if let Some(bh) = state.chain.hash_at_height(h) {
                    if let Some(block) = state.chain.get_block(bh) {
                        out.push(block_to_json(block));
                    }
                }
                h += 1;
            }
            out
        };
        peer.send(&serde_json::json!({"t": "blocks", "blocks": out}));
    }

    fn on_blocks(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        if let Some(arr) = msg.get("blocks").and_then(|v| v.as_array()) {
            for bd in arr {
                if let Ok(block) = Block::from_json(bd) {
                    self.try_accept_block(block, Some(peer));
                }
            }
        }
        let tip_height = self.state.lock().unwrap().chain.tip_height();
        let best_height = peer.best_height.load(Ordering::SeqCst);
        // Security audit finding #22: this response (however partial --
        // even zero accepted blocks, e.g. all duplicates) is real progress
        // on an outstanding sync request to this peer: clear it so
        // sync_reconcile_loop can issue the next bounded batch immediately
        // instead of waiting out a timeout that already didn't happen.
        {
            let mut sync = peer.sync.lock().unwrap();
            sync.sync_in_flight_from = None;
            sync.consecutive_failures = 0;
            sync.backoff_until = None;
        }
        if (tip_height as i64) < best_height {
            peer.send(&serde_json::json!({"t": "get_blocks", "from_height": tip_height}));
        }
    }

    /// Security audit finding #22 (2026-12-18, Python side; ported here for
    /// parity): a burst of individually gossiped blocks -- one
    /// inv_block/get_block round trip each -- that outpaces how fast a peer
    /// can request and receive them one at a time builds up orphans faster
    /// than they can be resolved, and once this node's per-peer rate
    /// limiter starts silently dropping excess inv_block messages (the real
    /// root cause, not fixed here -- see sixcoin/p2p.py's _recv_loop and
    /// docs/SECURITY_AUDIT_2026-12-16.md's #22 section), nothing ever
    /// re-requests the one that got dropped: this peer is then stuck below
    /// the tip permanently, with no symptom beyond a height that stops
    /// advancing. If the gap to the just-announced height is already large,
    /// request a batch via get_blocks instead -- the same bounded catch-up
    /// path a reconnecting or newly-joining peer already uses in on_hello --
    /// rather than trusting single-block orphan-chaining to ever catch up on
    /// its own. A real, partial improvement, not a complete fix: this only
    /// helps for an inv_block that actually arrives and announces a
    /// sufficiently-far height; it does nothing for the still-open gap of a
    /// single dropped message near an otherwise-caught-up tip.
    fn on_inv_block(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(hash) = msg.get("hash").and_then(|v| v.as_str()) else { return };
        let (known, tip_height) = {
            let state = self.state.lock().unwrap();
            (
                state.chain.get_block(hash).is_some() || state.orphans.contains_key(hash),
                state.chain.tip_height(),
            )
        };
        if known {
            return;
        }
        let announced_height = msg.get("height").and_then(|v| v.as_u64());
        match announced_height {
            Some(h) if h > tip_height && (h - tip_height) as usize > MAX_ORPHAN_BLOCKS / 2 => {
                peer.send(&serde_json::json!({"t": "get_blocks", "from_height": tip_height}));
            }
            _ => {
                peer.send(&serde_json::json!({"t": "get_block", "hash": hash}));
            }
        }
    }

    fn on_get_block(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(hash) = msg.get("hash").and_then(|v| v.as_str()) else { return };
        let block_json = {
            let state = self.state.lock().unwrap();
            state.chain.get_block(hash).map(block_to_json)
        };
        if let Some(bj) = block_json {
            peer.send(&serde_json::json!({"t": "block", "block": bj}));
        }
    }

    fn on_block(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(bd) = msg.get("block") else { return };
        if let Ok(block) = Block::from_json(bd) {
            self.try_accept_block(block, Some(peer));
        }
    }

    fn on_inv_tx(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(txid) = msg.get("txid").and_then(|v| v.as_str()) else { return };
        let known = self.state.lock().unwrap().mempool.txs.contains_key(txid);
        if !known {
            peer.send(&serde_json::json!({"t": "get_tx", "txid": txid}));
        }
    }

    fn on_get_tx(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(txid) = msg.get("txid").and_then(|v| v.as_str()) else { return };
        let tx_json = {
            let state = self.state.lock().unwrap();
            state.mempool.txs.get(txid).map(tx_to_json)
        };
        if let Some(tj) = tx_json {
            peer.send(&serde_json::json!({"t": "tx", "tx": tj}));
        }
    }

    fn on_tx(&self, peer: &Arc<Peer>, msg: &serde_json::Value) {
        let Some(td) = msg.get("tx") else { return };
        let Ok(tx) = Transaction::from_json(td) else { return };
        let txid = tx.txid();
        if let Err(e) = self.accept_transaction(tx, Some(peer)) {
            self.logmsg(format!("rejected tx {} from {}: {e}", short(&txid), peer.addr));
        }
    }

    // -- core operations, callable directly (same-process) or from RPC -----
    pub fn accept_transaction(&self, tx: Transaction, from_peer: Option<&Arc<Peer>>) -> Result<u64, MempoolRejectError> {
        let txid = tx.txid();
        let fee = {
            let mut state = self.state.lock().unwrap();
            let NodeState { chain, mempool, .. } = &mut *state;
            mempool.accept(chain, tx)?
        };
        self.p2p.broadcast(&serde_json::json!({"t": "inv_tx", "txid": txid}), from_peer);
        self.logmsg(format!("accepted tx {} fee={fee}", short(&txid)));
        Ok(fee)
    }

    /// Entry point for a block learned about from a peer, from disk, or
    /// (via `submit_block`) from the local RPC API -- validates it,
    /// reconciles the mempool, persists, gossips and resolves any orphans
    /// that were waiting on it.
    /// Exposed for the security-audit regression test proving orphan
    /// storage is bounded (`MAX_ORPHAN_BLOCKS`), not for production use.
    pub fn orphan_count(&self) -> usize {
        self.state.lock().unwrap().orphans.len()
    }

    pub fn try_accept_block(&self, block: Block, from_peer: Option<&Arc<Peer>>) {
        let Ok(bhash) = block.block_hash() else { return };
        let prev_hash = block.prev_hash.clone();
        let height = block.height;

        enum Outcome {
            AlreadyKnown,
            Orphan,
            Rejected,
            Accepted(AcceptResult),
        }

        let outcome = {
            let mut state = self.state.lock().unwrap();
            if state.chain.get_block(&bhash).is_some() {
                Outcome::AlreadyKnown
            } else {
                let old_chain = state.chain.active_chain.clone();
                let attempt = block.clone();
                match state.chain.accept_block(attempt) {
                    Ok(result) => {
                        let NodeState { chain, mempool, .. } = &mut *state;
                        sync_mempool_after_accept(chain, mempool, &old_chain, result);
                        Outcome::Accepted(result)
                    }
                    Err(ConsensusError::Orphan) => {
                        if !state.orphans.contains_key(&bhash) && state.orphans.len() >= MAX_ORPHAN_BLOCKS {
                            if let Some(evict) = state.orphans.keys().next().cloned() {
                                state.orphans.remove(&evict);
                            }
                        }
                        state.orphans.insert(bhash.clone(), block);
                        Outcome::Orphan
                    }
                    Err(e) => {
                        self.logmsg(format!("rejected block {}: {e}", short(&bhash)));
                        Outcome::Rejected
                    }
                }
            }
        };

        match outcome {
            Outcome::AlreadyKnown | Outcome::Rejected => {}
            Outcome::Orphan => {
                // ask whoever sent it for the missing parent
                if let Some(peer) = from_peer {
                    peer.send(&serde_json::json!({"t": "get_block", "hash": prev_hash}));
                }
            }
            Outcome::Accepted(result) => {
                // Security audit finding #22: any real block accepted from
                // a peer -- even a single one via the old inv_block/
                // get_block path, not just a batched "blocks" response --
                // is evidence that peer is actually responsive. Reset its
                // failure count so a brief, resolved hiccup doesn't count
                // toward "stale" (see sync_reconcile_loop).
                if let Some(peer) = from_peer {
                    let mut sync = peer.sync.lock().unwrap();
                    sync.consecutive_failures = 0;
                    sync.stale = false;
                }
                if let Err(e) = self.persist_chain() {
                    self.logmsg(format!("failed to persist chain: {e}"));
                }
                self.logmsg(format!("{result:?} block {} height={height}", short(&bhash)));
                self.p2p.broadcast(&serde_json::json!({"t": "inv_block", "hash": bhash, "height": height}), from_peer);
                self.resolve_orphans(&bhash);
            }
        }
    }

    fn resolve_orphans(&self, parent_hash: &str) {
        let ready: Vec<Block> = {
            let mut state = self.state.lock().unwrap();
            let ready_hashes: Vec<String> =
                state.orphans.iter().filter(|(_, b)| b.prev_hash == parent_hash).map(|(h, _)| h.clone()).collect();
            ready_hashes.into_iter().filter_map(|h| state.orphans.remove(&h)).collect()
        };
        for block in ready {
            self.try_accept_block(block, None);
        }
    }

    /// Like `mine_blocks`, but returns `None` instead of actually mining if
    /// another mining attempt is already in progress (on any thread/caller),
    /// so two concurrent miners against this node never both spend CPU
    /// hashing at once. Used by the RPC `/mine` endpoint; `mine_blocks`
    /// itself stays unguarded for direct/test callers that already run
    /// sequentially.
    pub fn try_mine_blocks(
        &self,
        count: u64,
        reward_address: &str,
        max_attempts_per_block: u64,
    ) -> Option<Vec<String>> {
        let _guard = self.mining_lock.try_lock().ok()?;
        self.mining_hashes.store(0, Ordering::Relaxed);
        *self.mining_started_at.lock().unwrap() = Some(std::time::Instant::now());
        let result = self.mine_blocks(count, reward_address, max_attempts_per_block);
        *self.mining_started_at.lock().unwrap() = None;
        Some(result)
    }

    pub fn mine_blocks(&self, count: u64, reward_address: &str, max_attempts_per_block: u64) -> Vec<String> {
        let mut mined = Vec::new();
        for _ in 0..count {
            let mut template = {
                let state = self.state.lock().unwrap();
                let max_txs = state.chain.params.max_block_txs.saturating_sub(1);
                let max_bytes = state
                    .chain
                    .params
                    .max_block_size_bytes
                    .saturating_sub(sixcoin_core::mempool::COINBASE_RESERVED_BYTES);
                let txs = state.mempool.select_for_block(max_txs, max_bytes);
                match state.chain.build_block_template(state.chain.tip_height() + 1, txs, reward_address) {
                    Ok(t) => t,
                    Err(_) => break,
                }
            };
            match miner::mine_with_progress(&mut template, max_attempts_per_block, &self.mining_hashes) {
                Ok(true) => {}
                Ok(false) | Err(_) => break,
            }
            let Ok(bhash) = template.block_hash() else { break };
            let height = template.height;
            let accepted = {
                let mut state = self.state.lock().unwrap();
                let old_chain = state.chain.active_chain.clone();
                match state.chain.accept_block(template) {
                    Ok(result) => {
                        let NodeState { chain, mempool, .. } = &mut *state;
                        sync_mempool_after_accept(chain, mempool, &old_chain, result);
                        true
                    }
                    // chain moved under us (another node/thread beat us); just retry next iteration
                    Err(_) => false,
                }
            };
            if !accepted {
                continue;
            }
            if let Err(e) = self.persist_chain() {
                self.logmsg(format!("failed to persist chain: {e}"));
            }
            self.logmsg(format!("mined block {} height={height}", short(&bhash)));
            mined.push(bhash.clone());
            self.p2p.broadcast(&serde_json::json!({"t": "inv_block", "hash": bhash, "height": height}), None);
        }
        mined
    }

    /// Whether a /mine call is in progress right now, from any caller
    /// (a standalone script, this node's own CLI, or an RPC client) --
    /// not just this node's own book-keeping, so any status poller can
    /// show real mining activity even when it didn't start it itself.
    pub fn is_mining(&self) -> bool {
        self.mining_lock.try_lock().is_err()
    }

    pub fn info(&self) -> serde_json::Value {
        let state = self.state.lock().unwrap();
        let mining = self.is_mining();
        let mining_elapsed_ms = self.mining_started_at.lock().unwrap()
            .map(|started| started.elapsed().as_millis() as u64);
        serde_json::json!({
            "name": self.name,
            "network_magic": state.chain.params.network_magic,
            "tip_height": state.chain.tip_height(),
            "tip_hash": state.chain.tip_hash(),
            "mempool_size": state.mempool.len(),
            "utxo_count": state.chain.utxo.len(),
            "peers": self.p2p.peer_count(),
            "require_hybrid_pq": state.chain.params.require_hybrid_pq,
            "mining": mining,
            "mining_hashes": if mining { Some(self.mining_hashes.load(Ordering::Relaxed)) } else { None },
            "mining_elapsed_ms": if mining { mining_elapsed_ms } else { None },
        })
    }

    pub fn tip_height(&self) -> u64 {
        self.state.lock().unwrap().chain.tip_height()
    }

    pub fn tip_hash(&self) -> String {
        self.state.lock().unwrap().chain.tip_hash().to_string()
    }

    pub fn mempool_len(&self) -> usize {
        self.state.lock().unwrap().mempool.len()
    }

    pub fn mempool_has(&self, txid: &str) -> bool {
        self.state.lock().unwrap().mempool.txs.contains_key(txid)
    }

    pub fn block_json_by_hash(&self, hash: &str) -> Option<serde_json::Value> {
        let state = self.state.lock().unwrap();
        state.chain.get_block(hash).map(block_to_json)
    }

    pub fn block_json_by_height(&self, height: u64) -> Option<(String, serde_json::Value)> {
        let state = self.state.lock().unwrap();
        let hash = state.chain.hash_at_height(height)?;
        let json = block_to_json(state.chain.get_block(hash)?);
        Some((hash.to_string(), json))
    }

    pub fn balance_of_hash160(&self, hash160_hex: &str) -> u64 {
        self.state.lock().unwrap().chain.utxo.balance_of_hash160(hash160_hex)
    }

    /// Mirrors `sixcoin/rpc.py`'s `spendable_utxos_for`: every p2pkh (and
    /// p2pkh_hybrid -- see UTXOSet::balance_of_hash160's comment) UTXO for
    /// this hash160, excluding an immature coinbase output. Each entry's
    /// "type" field lets a caller (wallet-send) tell a genuinely PQ-bound
    /// input apart from a plain one, since spending the former requires a
    /// matching ML-DSA signature unconditionally.
    pub fn spendable_utxos_for(&self, hash160_hex: &str) -> Vec<serde_json::Value> {
        let state = self.state.lock().unwrap();
        let next_height = state.chain.tip_height() + 1;
        let maturity = state.chain.params.coinbase_maturity;
        let mut out = Vec::new();
        for ((txid, idx), entry) in state.chain.utxo.iter() {
            let script_type = match &entry.script {
                sixcoin_core::tx::Script::P2pkh { hash160 } if hash160 == hash160_hex => Some("p2pkh"),
                sixcoin_core::tx::Script::P2pkhHybrid { hash160, .. } if hash160 == hash160_hex => Some("p2pkh_hybrid"),
                _ => None,
            };
            let Some(script_type) = script_type else { continue };
            if entry.is_coinbase && next_height.saturating_sub(entry.height) < maturity {
                continue;
            }
            out.push(serde_json::json!({"txid": txid, "index": idx, "value": entry.value, "type": script_type}));
        }
        out
    }
}
