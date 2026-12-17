//! Security audit finding #18 (2026-12-17): before this fix,
//! `P2PNode::accept_loop` and `P2PNode::connect` shared the exact same
//! `peers.len() >= MAX_PEER_CONNECTIONS` check -- a cheap flood of
//! inbound connections (not even a handshake, just held open) could fill
//! every slot and leave this node permanently unable to make ANY
//! outbound connection of its own, including to its configured seed
//! node: a textbook eclipse-attack precursor. And a connection that was
//! accepted but never sent a single byte occupied its slot forever, for
//! free. Mirrors `sixcoin/p2p.py`'s identical fix and
//! `tests/test_security_audit.py::test_finding18_...`.

use std::io::{BufRead, BufReader, Read};
use std::net::{TcpListener, TcpStream};
use std::sync::Arc;
use std::time::Duration;

use sixcoin_core::block::genesis_block;
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;
use sixcoin_node::p2p::{MAX_INBOUND_PEER_CONNECTIONS, MAX_PEER_CONNECTIONS, PEER_HANDSHAKE_TIMEOUT_SECONDS};

fn free_port() -> u16 {
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

fn start_node(name: &str) -> (Arc<Node>, u16) {
    let params = Params::local_dev();
    let miner_kp = KeyPair::generate();
    let miner_address = miner_kp.address(params.address_version_byte);
    let genesis = genesis_block(
        &miner_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();
    let port = free_port();
    let node = Node::new("127.0.0.1", port, genesis, params, Some(name.to_string()), None).unwrap();
    node.start().unwrap();
    (node, port)
}

#[test]
fn inbound_flood_cannot_starve_this_nodes_own_outbound_connections() {
    assert!(
        MAX_INBOUND_PEER_CONNECTIONS < MAX_PEER_CONNECTIONS,
        "the whole point of finding #18 is that outbound headroom must exist"
    );

    let (node_a, port_a) = start_node("a");
    let (node_b, port_b) = start_node("b");
    std::thread::sleep(Duration::from_millis(100));

    // Fill node_a's inbound sub-cap with connections that never send
    // anything at all -- the cheapest possible flood.
    let mut raw_sockets = Vec::new();
    for _ in 0..MAX_INBOUND_PEER_CONNECTIONS {
        raw_sockets.push(TcpStream::connect(("127.0.0.1", port_a)).unwrap());
    }
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(node_a.p2p.peer_count(), MAX_INBOUND_PEER_CONNECTIONS, "inbound sub-cap should be exactly full");

    // One more inbound connection must now be refused -- the node closes
    // its end immediately rather than ever sending its own hello.
    let mut extra = TcpStream::connect(("127.0.0.1", port_a)).unwrap();
    extra.set_read_timeout(Some(Duration::from_millis(500))).ok();
    let mut buf = [0u8; 16];
    // Either a clean EOF (Ok(0), the node closed its end) or a read
    // timeout (Err, nothing arrived within 500ms) both mean "no bytes
    // received" here -- only Ok(n > 0) would mean the node wrongly sent
    // its hello to a connection beyond the inbound sub-cap.
    let n = match extra.read(&mut buf) {
        Ok(n) => n,
        Err(_) => 0,
    };
    assert_eq!(n, 0, "a connection beyond the inbound sub-cap must be refused, not given this node's hello");
    assert_eq!(node_a.p2p.peer_count(), MAX_INBOUND_PEER_CONNECTIONS);

    // But node_a's OWN outbound connection attempt (e.g. to its seed
    // node) must still succeed: total peers is still well under
    // MAX_PEER_CONNECTIONS, and the inbound flood above must never be
    // able to block this.
    let peer = node_a.p2p.connect("127.0.0.1", port_b);
    assert!(peer.is_some(), "an inbound flood must never starve this node's own outbound connections");
    assert_eq!(node_a.p2p.peer_count(), MAX_INBOUND_PEER_CONNECTIONS + 1);

    drop(raw_sockets);
    node_a.p2p.stop();
    node_b.p2p.stop();
}

/// Waits for the real production handshake timeout (20s) to actually
/// fire -- deliberately not shortened, since PEER_HANDSHAKE_TIMEOUT_SECONDS
/// is a `const`, not a runtime-overridable parameter in Rust the way
/// Python's equivalent test can monkeypatch it. Slow but faithful to the
/// real deployed value; this codebase already accepts comparably slow
/// tests elsewhere (e.g. the ~108s reorg-fuzz test in sixcoin-core).
#[test]
fn a_silent_connection_is_evicted_after_the_handshake_timeout() {
    let (node, port) = start_node("solo");
    std::thread::sleep(Duration::from_millis(100));

    let silent = TcpStream::connect(("127.0.0.1", port)).unwrap();
    let mut reader = BufReader::new(silent.try_clone().unwrap());
    // The node sends ITS OWN hello immediately on accept (finding #11),
    // regardless of whether we, the client, ever say anything back --
    // "silent" here describes our side of the connection, not the
    // node's. Drain that first line before testing anything about
    // eviction, or we'd just be reading an already-buffered message
    // instead of observing a post-timeout close.
    reader.get_ref().set_read_timeout(Some(Duration::from_secs(2))).unwrap();
    let mut their_hello = String::new();
    reader.read_line(&mut their_hello).expect("node sends its own hello on accept");
    assert!(their_hello.contains("\"hello\""), "expected the node's own hello, got: {their_hello:?}");

    assert_eq!(node.p2p.peer_count(), 1, "the connection should still be accepted at this point");

    std::thread::sleep(Duration::from_secs(PEER_HANDSHAKE_TIMEOUT_SECONDS + 3));
    assert_eq!(node.p2p.peer_count(), 0, "a connection that never sent anything back must be evicted after the handshake timeout");
    reader.get_ref().set_read_timeout(Some(Duration::from_secs(1))).unwrap();
    let mut buf = [0u8; 16];
    let n = match reader.get_mut().read(&mut buf) {
        Ok(n) => n,
        Err(_) => 0,
    };
    assert_eq!(n, 0, "the node should have closed its end after the handshake timeout");

    node.p2p.stop();
}
