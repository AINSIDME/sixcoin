//! Security audit finding #9 (2026-12-17) / Rust parity: a peer must not
//! get anything but "hello" processed before it has completed a handshake
//! (matching network_magic) with this node. Drives a real `Node` over a
//! real TCP socket, as a raw client that deliberately never behaves like
//! `P2PNode`'s own `connect()` -- this is exactly the gap a misbehaving or
//! pre-handshake peer could exploit.
//!
//! Mirrors `sixcoin/p2p.py`'s fix and
//! `tests/test_security_audit.py::test_finding9_...`.

use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::time::Duration;

use sixcoin_core::block::genesis_block;
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;

fn free_port() -> u16 {
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

fn read_line_within(reader: &mut BufReader<TcpStream>, timeout: Duration) -> Option<String> {
    reader.get_ref().set_read_timeout(Some(timeout)).unwrap();
    let mut line = String::new();
    match reader.read_line(&mut line) {
        Ok(0) => None,
        Ok(_) => Some(line),
        Err(_) => None, // timed out (WouldBlock/TimedOut) or otherwise unreadable
    }
}

#[test]
fn non_hello_messages_are_ignored_before_a_handshake_completes() {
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
    let node = Node::new("127.0.0.1", port, genesis, params.clone(), Some("n".to_string()), None).unwrap();
    node.start().unwrap();
    std::thread::sleep(Duration::from_millis(100));

    let stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    let mut writer = stream.try_clone().unwrap();
    let mut reader = BufReader::new(stream);

    // The node's own accept_loop sends its hello to us immediately on
    // accept (finding #11's fix: before the recv loop even starts) --
    // drain that first, unconditionally, before testing anything else.
    let their_hello = read_line_within(&mut reader, Duration::from_secs(2)).expect("node sends its own hello on accept");
    assert!(their_hello.contains("\"hello\""), "expected the node's own hello, got: {their_hello:?}");

    // We never send our own hello. A "ping" sent now must be silently
    // ignored -- no "pong" back -- because this peer hasn't handshaken.
    writer.write_all(b"{\"t\":\"ping\"}\n").unwrap();
    let reply = read_line_within(&mut reader, Duration::from_millis(500));
    assert!(reply.is_none(), "ping before handshake must be ignored, got: {reply:?}");

    // Now send a valid hello (matching network_magic, a best_height that
    // won't trigger a get_blocks reply) -- this completes the handshake.
    writer
        .write_all(
            format!(
                "{{\"t\":\"hello\",\"network_magic\":\"{}\",\"best_height\":-1,\"best_hash\":null}}\n",
                params.network_magic
            )
            .as_bytes(),
        )
        .unwrap();

    // The same "ping" must now be answered with "pong".
    writer.write_all(b"{\"t\":\"ping\"}\n").unwrap();
    let reply = read_line_within(&mut reader, Duration::from_secs(2)).expect("ping after handshake must be answered");
    assert!(reply.contains("\"pong\""), "expected pong after handshake, got: {reply:?}");

    node.p2p.stop();
}
