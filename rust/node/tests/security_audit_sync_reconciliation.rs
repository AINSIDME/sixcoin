//! Security audit finding #22 (2026-12-18), full fix / Rust parity: proves
//! `Node::sync_reconcile_loop` (not just the earlier partial inv_block-gap
//! mitigation, covered by `security_audit_inv_block_resync.rs`) actually
//! recovers a peer whose first catch-up attempt is lost, with nothing
//! after that ever being announced via inv_block -- the exact failure
//! mode finding #22 describes, reproduced deterministically rather than by
//! timing a real rate-limiter drop.
//!
//! A real `Node` (the one under test, playing the role of a peer that
//! fell behind) connects to a raw TCP stand-in server that: completes the
//! handshake claiming a real, far-ahead height; silently drops the FIRST
//! `get_blocks` request it receives (as if that response were lost, same
//! observable effect as finding #22's dropped inv_block/timed-out
//! request); and answers the SECOND one -- sent only by the periodic
//! reconciliation loop's retry, not by anything event-driven -- with the
//! real, validly-mined blocks. If the real `Node` converges on the exact
//! right tip despite this, the retry mechanism is what did it.
//!
//! Mirrors `tests/test_security_audit.py::test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout`.

use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::time::{Duration, Instant};

use sixcoin_core::block::{genesis_block, Block};
use sixcoin_core::chainstate::Blockchain;
use sixcoin_core::miner;
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;

fn free_port() -> u16 {
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

fn block_to_json(block: &Block) -> serde_json::Value {
    serde_json::from_slice(&block.to_canonical().to_bytes()).unwrap()
}

fn read_line_within(reader: &mut BufReader<TcpStream>, timeout: Duration) -> Option<serde_json::Value> {
    reader.get_ref().set_read_timeout(Some(timeout)).unwrap();
    let mut line = String::new();
    match reader.read_line(&mut line) {
        Ok(0) => None,
        Ok(_) => serde_json::from_str(&line).ok(),
        Err(_) => None,
    }
}

fn wait_until(mut condition: impl FnMut() -> bool, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if condition() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    condition()
}

#[test]
fn periodic_reconciliation_retries_and_recovers_after_a_lost_first_sync_response() {
    let params = Params::local_dev();
    let kp = KeyPair::generate();
    let address = kp.address(params.address_version_byte);
    let target = params.target_from_bits(params.initial_difficulty_bits);
    let genesis = genesis_block(&address, target.clone(), params.genesis_timestamp, params.address_version_byte, params.subsidy_at_height(0)).unwrap();

    // Independently mine 5 real, validly-chained blocks -- no Node, no
    // P2P, just the same chainstate/miner core the real network uses.
    let mut chain = Blockchain::new(genesis.clone(), params.clone()).unwrap();
    let mut mined_blocks = Vec::new();
    for _ in 0..5 {
        let mut template = chain.build_block_template(chain.tip_height() + 1, Vec::new(), &address).unwrap();
        assert!(miner::mine(&mut template, 10_000_000).unwrap());
        chain.accept_block(template.clone()).unwrap();
        mined_blocks.push(template);
    }
    let real_tip_height = chain.tip_height();
    let real_tip_hash = chain.tip_hash().to_string();

    let stub_port = free_port();
    let stub_listener = TcpListener::bind(("127.0.0.1", stub_port)).unwrap();

    let hello_hash = real_tip_hash.clone();
    let stub_thread = std::thread::spawn(move || {
        let real_tip_hash = hello_hash;
        let (stream, _) = stub_listener.accept().unwrap();
        let mut writer = stream.try_clone().unwrap();
        let mut reader = BufReader::new(stream);

        // Real Node sends its own hello first (finding #11's ordering) --
        // drain it, then reply with ours claiming the real mined height.
        read_line_within(&mut reader, Duration::from_secs(2)).expect("expected the real node's hello");
        writer
            .write_all(
                format!(
                    "{{\"t\":\"hello\",\"network_magic\":\"{}\",\"best_height\":{real_tip_height},\"best_hash\":\"{real_tip_hash}\"}}\n",
                    params.network_magic
                )
                .as_bytes(),
            )
            .unwrap();

        let mut get_blocks_seen = 0;
        loop {
            let Some(msg) = read_line_within(&mut reader, Duration::from_secs(15)) else { break };
            match msg.get("t").and_then(|v| v.as_str()) {
                Some("get_blocks") => {
                    get_blocks_seen += 1;
                    if get_blocks_seen == 1 {
                        continue; // drop the first request entirely -- simulates a lost response
                    }
                    let from_height = msg.get("from_height").and_then(|v| v.as_u64()).unwrap_or(0);
                    let blocks: Vec<serde_json::Value> =
                        mined_blocks.iter().filter(|b| b.height > from_height).map(block_to_json).collect();
                    let payload = serde_json::json!({"t": "blocks", "blocks": blocks});
                    writer.write_all((payload.to_string() + "\n").as_bytes()).unwrap();
                }
                Some("ping") => {
                    writer.write_all(b"{\"t\":\"pong\"}\n").unwrap();
                }
                _ => {}
            }
        }
        get_blocks_seen
    });

    let real_node = Node::new("127.0.0.1", free_port(), genesis, params, Some("real".to_string()), None).unwrap();
    real_node.start().unwrap();
    real_node.connect_peer("127.0.0.1", stub_port).expect("real node must connect to the stub");

    let converged = wait_until(
        || real_node.tip_height() == real_tip_height,
        Duration::from_secs(20), // comfortably past SYNC_REQUEST_TIMEOUT + SYNC_INITIAL_BACKOFF
    );
    real_node.stop();
    let get_blocks_seen = stub_thread.join().unwrap();

    assert!(
        converged,
        "real node never converged after its first sync response was lost (stuck at {}, wanted {real_tip_height})",
        real_node.tip_height()
    );
    assert_eq!(real_node.tip_hash(), real_tip_hash);
    assert!(get_blocks_seen >= 2, "the periodic reconciliation loop must have retried with a second get_blocks request");
}
