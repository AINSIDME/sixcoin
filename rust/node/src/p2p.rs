//! Minimal gossip P2P layer: newline-delimited JSON over TCP, ported from
//! `sixcoin/p2p.py`. Messages are kept as `serde_json::Value` throughout
//! (not a strict per-type enum) -- the wire protocol is a free-form dict
//! keyed by `"t"`, exactly as the Python reference treats it, and handlers
//! pull out only the fields they need, same as `msg["field"]` there.

use std::collections::VecDeque;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

const MAX_MESSAGE_BYTES: usize = 4_000_000;
pub const MAX_PEER_CONNECTIONS: usize = 16;
/// Security audit finding #18 (2026-12-17) / Rust parity with
/// `sixcoin/p2p.py`'s identical constant: a stricter sub-cap on inbound
/// connections alone, so at least `MAX_PEER_CONNECTIONS -
/// MAX_INBOUND_PEER_CONNECTIONS` slots stay reserved for this node's own
/// outbound connections. Before this, `accept_loop` and `connect` shared
/// the exact same `peers.len() >= MAX_PEER_CONNECTIONS` check -- a cheap
/// flood of inbound connections that never even completed a handshake
/// could fill every slot and leave this node permanently unable to make
/// any outbound connection, including to its configured seed node, for as
/// long as the attacker kept those connections open.
pub const MAX_INBOUND_PEER_CONNECTIONS: usize = 10;
/// See `sixcoin/p2p.py`'s `PEER_HANDSHAKE_TIMEOUT_SECONDS`: a connection
/// that never sends a single byte is dropped after this many seconds
/// instead of occupying a peer slot forever for free.
pub const PEER_HANDSHAKE_TIMEOUT_SECONDS: u64 = 20;
const PEER_RATE_LIMIT_MSGS_PER_SEC: f64 = 50.0;
const PEER_RATE_LIMIT_BURST: f64 = 100.0;

pub struct TokenBucket {
    rate: f64,
    capacity: f64,
    tokens: f64,
    last: Instant,
}

impl TokenBucket {
    pub fn new(rate_per_sec: f64, burst: f64) -> Self {
        Self { rate: rate_per_sec, capacity: burst, tokens: burst, last: Instant::now() }
    }

    pub fn take(&mut self, n: f64) -> bool {
        let now = Instant::now();
        let elapsed = now.duration_since(self.last).as_secs_f64();
        self.tokens = (self.tokens + elapsed * self.rate).min(self.capacity);
        self.last = now;
        if self.tokens >= n {
            self.tokens -= n;
            true
        } else {
            false
        }
    }
}

#[derive(Default)]
pub struct PeerStats {
    pub messages_received: u64,
    pub messages_dropped_rate_limit: u64,
    pub bytes_received: u64,
    pub disconnected_reason: Option<String>,
}

/// Security audit finding #22 (2026-12-18) / Rust parity with
/// `sixcoin/node.py`'s `_PeerSyncState`: per-peer bookkeeping for
/// `Node::sync_reconcile_loop`'s periodic, gossip-independent catch-up
/// mechanism. Kept directly on `Peer` (unlike the Python port, which keeps
/// it in `Node` to preserve `sixcoin/p2p.py`'s protocol-agnostic design) to
/// match this crate's own existing convention of keeping `best_height`/
/// `best_hash` on `Peer` itself rather than in a separate `Node`-side map.
#[derive(Default)]
pub struct PeerSyncState {
    pub last_ping_sent: Option<Instant>,
    pub sync_in_flight_from: Option<u64>,
    pub sync_requested_at: Option<Instant>,
    pub consecutive_failures: u32,
    pub backoff_until: Option<Instant>,
    pub stale: bool,
    pub incoming_get_blocks_times: Vec<Instant>,
}

pub struct Peer {
    writer: Mutex<TcpStream>,
    pub addr: String,
    pub outbound: bool,
    alive: AtomicBool,
    bucket: Mutex<TokenBucket>,
    pub stats: Mutex<PeerStats>,
    pub best_height: AtomicI64,
    pub best_hash: Mutex<Option<String>>,
    /// Security audit findings #9/#10 (2026-12-17) / Rust parity: set once
    /// `Node::on_hello` has accepted this peer's handshake (matching
    /// network magic). `P2PNode` itself never reads this -- same as the
    /// Python port's `Peer.handshake_ok`, it's a convention a `Dispatch`
    /// impl (here, `Node`) applies on top of this generic transport, which
    /// stays usable by callers (and tests) that never establish any
    /// handshake at all.
    handshake_ok: AtomicBool,
    /// Security audit finding #10 (2026-12-17) / Rust parity: set once
    /// *our own* hello has actually been sent to this peer (not merely
    /// queued). `broadcast()` below excludes any peer where this is still
    /// false, so a block/tx broadcast from another thread can never
    /// overtake our own hello on the wire -- see finding #11, the ordering
    /// bug that made overtaking possible in the first place.
    our_hello_sent: AtomicBool,
    /// Security audit finding #22 (2026-12-18): see `PeerSyncState`'s
    /// docstring.
    pub sync: Mutex<PeerSyncState>,
}

impl Peer {
    pub fn send(&self, msg: &serde_json::Value) {
        if !self.alive.load(Ordering::SeqCst) {
            return;
        }
        let mut line = serde_json::to_vec(msg).expect("messages always serialize");
        line.push(b'\n');
        let mut writer = self.writer.lock().unwrap();
        if writer.write_all(&line).is_err() {
            drop(writer);
            self.close("send failed");
        }
    }

    pub fn is_alive(&self) -> bool {
        self.alive.load(Ordering::SeqCst)
    }

    pub fn handshake_ok(&self) -> bool {
        self.handshake_ok.load(Ordering::SeqCst)
    }

    pub fn mark_handshake_ok(&self) {
        self.handshake_ok.store(true, Ordering::SeqCst);
    }

    pub fn our_hello_sent(&self) -> bool {
        self.our_hello_sent.load(Ordering::SeqCst)
    }

    pub fn mark_our_hello_sent(&self) {
        self.our_hello_sent.store(true, Ordering::SeqCst);
    }

    pub fn close(&self, reason: &str) {
        if self.alive.swap(false, Ordering::SeqCst) {
            self.stats.lock().unwrap().disconnected_reason = Some(reason.to_string());
            let _ = self.writer.lock().unwrap().shutdown(std::net::Shutdown::Both);
        }
    }
}

pub trait Dispatch: Send + Sync {
    /// Called once a peer's connection is up (before its recv loop starts).
    fn on_peer_connected(&self, peer: &Arc<Peer>);
    /// Called for every well-formed `{"t": ..., ...}` message received.
    fn on_message(&self, peer: &Arc<Peer>, msg: serde_json::Value);
    /// Called once a peer's socket is confirmed closed, so the caller can
    /// drop it from any peer list it keeps outside `P2PNode` itself.
    fn on_peer_closed(&self, peer: &Arc<Peer>);
}

pub struct P2PNode {
    host: String,
    port: u16,
    peers: Mutex<Vec<Arc<Peer>>>,
    stop: Arc<AtomicBool>,
    /// Set once, after construction but before `start()`/`connect()` is
    /// called -- see `set_dispatch`. A `Node` needs an `Arc<P2PNode>` to
    /// hand its own handlers a way to broadcast, so the two can't be built
    /// in one constructor call each holding the other; this lets `P2PNode`
    /// exist first and learn its dispatcher afterwards.
    dispatch: OnceLock<Arc<dyn Dispatch>>,
}

impl P2PNode {
    pub fn new(host: &str, port: u16) -> Self {
        Self {
            host: host.to_string(),
            port,
            peers: Mutex::new(Vec::new()),
            stop: Arc::new(AtomicBool::new(false)),
            dispatch: OnceLock::new(),
        }
    }

    /// Must be called exactly once, before `start()` or `connect()`.
    pub fn set_dispatch(&self, dispatch: Arc<dyn Dispatch>) {
        self.dispatch.set(dispatch).unwrap_or_else(|_| panic!("set_dispatch called twice"));
    }

    fn dispatch(&self) -> &Arc<dyn Dispatch> {
        self.dispatch.get().expect("set_dispatch must be called before start()/connect()")
    }

    pub fn peer_count(&self) -> usize {
        self.peers.lock().unwrap().iter().filter(|p| p.is_alive()).count()
    }

    /// Security audit finding #22 (2026-12-18): lets `Node::sync_reconcile_loop`
    /// iterate every currently-alive, handshaken peer without this module
    /// exposing its internal `Vec` directly -- same encapsulation the
    /// existing `peer_count`/`broadcast` already keep.
    pub fn peers_snapshot(&self) -> Vec<Arc<Peer>> {
        self.peers.lock().unwrap().iter().filter(|p| p.is_alive()).cloned().collect()
    }

    pub fn start(self: &Arc<Self>) -> std::io::Result<()> {
        let listener = TcpListener::bind((self.host.as_str(), self.port))?;
        let this = Arc::clone(self);
        thread::spawn(move || this.accept_loop(listener));
        Ok(())
    }

    fn accept_loop(self: Arc<Self>, listener: TcpListener) {
        for stream in listener.incoming() {
            if self.stop.load(Ordering::SeqCst) {
                return;
            }
            let Ok(stream) = stream else { continue };
            let addr = stream.peer_addr().map(|a| a.to_string()).unwrap_or_default();
            let mut peers = self.peers.lock().unwrap();
            let inbound_count = peers.iter().filter(|p| !p.outbound).count();
            if inbound_count >= MAX_INBOUND_PEER_CONNECTIONS || peers.len() >= MAX_PEER_CONNECTIONS {
                continue;
            }
            if stream.set_read_timeout(Some(Duration::from_secs(PEER_HANDSHAKE_TIMEOUT_SECONDS))).is_err() {
                continue;
            }
            let Ok(writer) = stream.try_clone() else { continue };
            let peer = Arc::new(Peer {
                writer: Mutex::new(writer),
                addr,
                outbound: false,
                alive: AtomicBool::new(true),
                bucket: Mutex::new(TokenBucket::new(PEER_RATE_LIMIT_MSGS_PER_SEC, PEER_RATE_LIMIT_BURST)),
                stats: Mutex::new(PeerStats::default()),
                best_height: AtomicI64::new(-1),
                best_hash: Mutex::new(None),
                handshake_ok: AtomicBool::new(false),
                our_hello_sent: AtomicBool::new(false),
                sync: Mutex::new(PeerSyncState::default()),
            });
            peers.push(Arc::clone(&peer));
            drop(peers);
            // Security audit finding #11 (2026-12-17) / Rust parity: call
            // `on_peer_connected` (which sends our own hello) BEFORE
            // starting the recv loop thread, not after. Starting the recv
            // thread first let a fast-replying remote's hello be processed
            // by *our* recv thread before this thread had actually sent
            // our own hello out, reversing the wire order to
            // [their-reaction-trigger, our hello] from the other side's
            // point of view. See `sixcoin/p2p.py`'s identical fix and
            // `tests/test_security_audit.py::test_finding11_...`.
            self.dispatch().on_peer_connected(&peer);
            self.spawn_recv_loop(Arc::clone(&peer), stream);
        }
    }

    /// See `sixcoin/p2p.py::P2PNode.connect`'s comment: a socket from
    /// `connect_timeout` leaves its read timeout set to the connect-phase
    /// value unless explicitly overridden, which would otherwise make the
    /// recv loop spuriously time out and disconnect an idle-but-healthy
    /// peer -- see the finding #18 comment just below for what it's set to
    /// instead now, and why that's still safe.
    pub fn connect(self: &Arc<Self>, host: &str, port: u16) -> Option<Arc<Peer>> {
        let stream = TcpStream::connect_timeout(
            &format!("{host}:{port}").parse().ok().or_else(|| {
                use std::net::ToSocketAddrs;
                (host, port).to_socket_addrs().ok()?.next()
            })?,
            Duration::from_secs(5),
        )
        .ok()?;
        // Security audit finding #18 (2026-12-17): deliberately NOT `None`
        // here anymore -- a bounded handshake timeout is set instead, and
        // `spawn_recv_loop` clears it back to `None` the moment this
        // socket's first real chunk of data arrives, so the bug the
        // paragraph above describes (an infinite leftover connect-phase
        // timeout) stays exactly as fixed as before, while a peer we
        // outbound-connected to that then never sends anything at all no
        // longer ties up one of our scarce reserved outbound slots forever.
        stream.set_read_timeout(Some(Duration::from_secs(PEER_HANDSHAKE_TIMEOUT_SECONDS))).ok()?;
        let mut peers = self.peers.lock().unwrap();
        if peers.len() >= MAX_PEER_CONNECTIONS {
            return None;
        }
        let writer = stream.try_clone().ok()?;
        let peer = Arc::new(Peer {
            writer: Mutex::new(writer),
            addr: format!("{host}:{port}"),
            outbound: true,
            alive: AtomicBool::new(true),
            bucket: Mutex::new(TokenBucket::new(PEER_RATE_LIMIT_MSGS_PER_SEC, PEER_RATE_LIMIT_BURST)),
            stats: Mutex::new(PeerStats::default()),
            best_height: AtomicI64::new(-1),
            best_hash: Mutex::new(None),
            handshake_ok: AtomicBool::new(false),
            our_hello_sent: AtomicBool::new(false),
            sync: Mutex::new(PeerSyncState::default()),
        });
        peers.push(Arc::clone(&peer));
        drop(peers);
        // Security audit finding #11 (2026-12-17) / Rust parity: see the
        // identical reordering and comment in `accept_loop` above.
        self.dispatch().on_peer_connected(&peer);
        self.spawn_recv_loop(Arc::clone(&peer), stream);
        Some(peer)
    }

    /// Keeps retrying a peer with exponential backoff, and keeps doing so for
    /// the life of the node, not just until the first success: once
    /// connected, this waits for that peer to actually disconnect and then
    /// resumes retrying from the initial delay, instead of returning and
    /// leaving a later drop permanently unhandled (same fix as the Python
    /// port's `connect_with_retry`, after a real outage: a configured peer
    /// dropped once and nothing ever redialed it).
    pub fn connect_with_retry(self: &Arc<Self>, host: &str, port: u16) {
        let this = Arc::clone(self);
        let host = host.to_string();
        thread::spawn(move || {
            let mut delay = Duration::from_secs(1);
            let max_delay = Duration::from_secs(30);
            while !this.stop.load(Ordering::SeqCst) {
                match this.connect(&host, port) {
                    Some(peer) => {
                        delay = Duration::from_secs(1);
                        while peer.is_alive() && !this.stop.load(Ordering::SeqCst) {
                            thread::sleep(Duration::from_secs(1));
                        }
                    }
                    None => {
                        thread::sleep(delay);
                        delay = (delay * 2).min(max_delay);
                    }
                }
            }
        });
    }

    fn spawn_recv_loop(self: &Arc<Self>, peer: Arc<Peer>, mut stream: TcpStream) {
        let this = Arc::clone(self);
        thread::spawn(move || {
            let mut buf: VecDeque<u8> = VecDeque::new();
            let mut chunk = [0u8; 65536];
            'outer: loop {
                let n = match stream.read(&mut chunk) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => n,
                };
                // Security audit finding #18 (2026-12-17): the handshake
                // timeout `accept_loop`/`connect` set only ever needs to
                // bound the wait for the FIRST byte -- once real data has
                // actually arrived, go back to blocking indefinitely, or a
                // slow-but-legitimate peer that simply has nothing new to
                // say for a while would get punished the same way a dead
                // connection is. Matches `sixcoin/p2p.py::Peer._recv_loop`'s
                // identical fix exactly.
                let _ = stream.set_read_timeout(None);
                buf.extend(&chunk[..n]);
                if buf.len() > MAX_MESSAGE_BYTES {
                    peer.close("message too large");
                    break;
                }
                while let Some(pos) = buf.iter().position(|&b| b == b'\n') {
                    let line: Vec<u8> = buf.drain(..=pos).collect();
                    let line = &line[..line.len() - 1]; // drop the trailing '\n'
                    if line.is_empty() {
                        continue;
                    }
                    {
                        let mut stats = peer.stats.lock().unwrap();
                        stats.bytes_received += line.len() as u64;
                        stats.messages_received += 1;
                    }
                    if !peer.bucket.lock().unwrap().take(1.0) {
                        let mut stats = peer.stats.lock().unwrap();
                        stats.messages_dropped_rate_limit += 1;
                        if stats.messages_dropped_rate_limit as f64 > PEER_RATE_LIMIT_BURST * 5.0 {
                            drop(stats);
                            peer.close("sustained rate-limit violation");
                            break 'outer;
                        }
                        continue;
                    }
                    let Ok(msg): Result<serde_json::Value, _> = serde_json::from_slice(line) else {
                        continue; // malformed message: ignored, not fatal
                    };
                    let Some(obj) = msg.as_object() else { continue };
                    if !obj.contains_key("t") {
                        continue;
                    }
                    this.dispatch().on_message(&peer, msg);
                }
            }
            peer.close("connection closed");
            this.peers.lock().unwrap().retain(|p| !Arc::ptr_eq(p, &peer));
            this.dispatch().on_peer_closed(&peer);
        });
    }

    /// Security audit finding #10 (2026-12-17) / Rust parity: a peer we
    /// have just accepted (and whose recv loop is already running) but
    /// haven't yet sent our own hello to must not receive a broadcast from
    /// another thread first -- see finding #9 (`Node::on_message`'s
    /// handshake gate), which would otherwise silently drop whatever
    /// arrived ahead of that hello on the remote end, since it hasn't
    /// handshaken with us either. See `sixcoin/p2p.py`'s identical filter.
    pub fn broadcast(&self, msg: &serde_json::Value, exclude: Option<&Arc<Peer>>) {
        let targets: Vec<Arc<Peer>> = self
            .peers
            .lock()
            .unwrap()
            .iter()
            .filter(|p| {
                p.is_alive()
                    && p.our_hello_sent()
                    && exclude.map(|e| !Arc::ptr_eq(p, e)).unwrap_or(true)
            })
            .cloned()
            .collect();
        for p in targets {
            p.send(msg);
        }
    }

    pub fn stop(&self) {
        self.stop.store(true, Ordering::SeqCst);
        let peers = self.peers.lock().unwrap().clone();
        for p in peers {
            p.close("node stopping");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    struct Recorder {
        tx: Mutex<mpsc::Sender<serde_json::Value>>,
    }

    impl Dispatch for Recorder {
        fn on_peer_connected(&self, peer: &Arc<Peer>) {
            peer.send(&serde_json::json!({"t": "hello", "from": peer.addr}));
            // A real `Dispatch` (`Node`) marks this right after sending its
            // own hello -- see finding #10's `broadcast()` filter above,
            // which this test's `broadcast()` call would otherwise be
            // silently skipped by.
            peer.mark_our_hello_sent();
        }
        fn on_message(&self, _peer: &Arc<Peer>, msg: serde_json::Value) {
            let _ = self.tx.lock().unwrap().send(msg);
        }
        fn on_peer_closed(&self, _peer: &Arc<Peer>) {}
    }

    #[test]
    fn two_nodes_exchange_a_hello_and_a_broadcast() {
        let (tx_a, rx_a) = mpsc::channel();
        let (tx_b, rx_b) = mpsc::channel();

        // Bind to OS-assigned free ports first (dropping the probe listener
        // before P2PNode::start rebinds the same port) so both nodes get a
        // real, free port to listen on.
        let probe_a = TcpListener::bind("127.0.0.1:0").unwrap();
        let port_a = probe_a.local_addr().unwrap().port();
        drop(probe_a);
        let probe_b = TcpListener::bind("127.0.0.1:0").unwrap();
        let port_b = probe_b.local_addr().unwrap().port();
        drop(probe_b);

        let node_a = Arc::new(P2PNode::new("127.0.0.1", port_a));
        node_a.set_dispatch(Arc::new(Recorder { tx: Mutex::new(tx_a) }));
        let node_b = Arc::new(P2PNode::new("127.0.0.1", port_b));
        node_b.set_dispatch(Arc::new(Recorder { tx: Mutex::new(tx_b) }));
        node_a.start().unwrap();
        node_b.start().unwrap();
        thread::sleep(Duration::from_millis(100));

        node_a.connect("127.0.0.1", port_b);
        // `on_peer_connected` fires, and sends a "hello", on both sides of
        // the new connection -- the connecting side (node_a) as soon as
        // `connect()` returns, and the accepting side (node_b) as soon as
        // its accept loop picks up the new socket. Drain both before
        // checking anything broadcast afterward.
        let received_by_b = rx_b.recv_timeout(Duration::from_secs(2)).unwrap();
        assert_eq!(received_by_b["t"], "hello");
        let hello_from_b = rx_a.recv_timeout(Duration::from_secs(2)).unwrap();
        assert_eq!(hello_from_b["t"], "hello");

        node_b.broadcast(&serde_json::json!({"t": "ping"}), None);
        let received_by_a = rx_a.recv_timeout(Duration::from_secs(2)).unwrap();
        assert_eq!(received_by_a["t"], "ping");

        node_a.stop();
        node_b.stop();
    }
}
