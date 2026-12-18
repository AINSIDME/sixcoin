//! Security audit finding #22 (2026-12-18) / Rust parity: a burst of
//! individually gossiped blocks -- one inv_block/get_block round trip each
//! -- that outpaces how fast a peer can request and receive them one at a
//! time can leave that peer stuck below the tip permanently once this
//! node's per-peer rate limiter starts silently dropping excess inv_block
//! messages (the real root cause, in `sixcoin/p2p.py`'s `_recv_loop`, not
//! fixed here). `on_inv_block`'s partial mitigation: once the
//! just-announced height is more than `MAX_ORPHAN_BLOCKS / 2` ahead of the
//! local tip, request a batch via `get_blocks` instead of a single
//! `get_block` -- the same bounded catch-up path a reconnecting or
//! newly-joining peer already uses via `on_hello`.
//!
//! Drives a real `Node` over a real TCP socket, as a raw client standing in
//! for a peer -- `on_inv_block` is private, so this exercises it the same
//! way `security_audit_handshake_gate.rs` exercises `on_hello`. Mirrors
//! `tests/test_security_audit.py::test_finding22_on_inv_block_falls_back_to_a_batched_request_once_the_gap_is_large`.

use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::time::Duration;

use sixcoin_core::block::genesis_block;
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::{Node, MAX_ORPHAN_BLOCKS};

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
        Err(_) => None,
    }
}

#[test]
fn inv_block_falls_back_to_a_batched_request_once_the_gap_is_large() {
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
    let tip_height = node.tip_height();

    let stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    let mut writer = stream.try_clone().unwrap();
    let mut reader = BufReader::new(stream);

    // Drain the node's own hello, then complete our side of the handshake.
    read_line_within(&mut reader, Duration::from_secs(2)).expect("node sends its own hello on accept");
    writer
        .write_all(
            format!(
                "{{\"t\":\"hello\",\"network_magic\":\"{}\",\"best_height\":{tip_height},\"best_hash\":null}}\n",
                params.network_magic
            )
            .as_bytes(),
        )
        .unwrap();
    // best_height == tip_height here, so the node must not reply with its
    // own get_blocks -- confirm the channel is quiet before testing anything.
    let reply = read_line_within(&mut reader, Duration::from_millis(300));
    assert!(reply.is_none(), "handshake with a matching height must not trigger get_blocks, got: {reply:?}");

    // A nearby announcement (gap well under MAX_ORPHAN_BLOCKS/2) must use
    // the original, cheap single-block request.
    let near_hash = format!("{:064x}", 1);
    writer
        .write_all(format!("{{\"t\":\"inv_block\",\"hash\":\"{near_hash}\",\"height\":{}}}\n", tip_height + 5).as_bytes())
        .unwrap();
    let reply = read_line_within(&mut reader, Duration::from_secs(2)).expect("expected a reply to a nearby inv_block");
    assert!(reply.contains("\"get_block\"") && reply.contains(&near_hash), "expected get_block for the nearby announcement, got: {reply}");

    // A far announcement (gap past MAX_ORPHAN_BLOCKS/2) must trigger the
    // batched fallback instead -- the actual fix for finding #22's
    // "stuck permanently" failure mode.
    let far_hash = format!("{:064x}", 2);
    let far_height = tip_height + MAX_ORPHAN_BLOCKS as u64;
    writer
        .write_all(format!("{{\"t\":\"inv_block\",\"hash\":\"{far_hash}\",\"height\":{far_height}}}\n").as_bytes())
        .unwrap();
    let reply = read_line_within(&mut reader, Duration::from_secs(2)).expect("expected a reply to a far inv_block");
    assert!(
        reply.contains("\"get_blocks\"") && reply.contains(&format!("\"from_height\":{tip_height}")),
        "expected a batched get_blocks from the current tip for the far announcement, got: {reply}"
    );

    node.p2p.stop();
}
