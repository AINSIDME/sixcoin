//! Audit item B (2026-12-18), crash-recovery / restart-consistency half:
//! confirms that a rejected block has zero effect on what ends up on
//! disk, by actually restarting. A node mines two real blocks (persisted,
//! since `persist_chain()` is only ever called after `accept_block`
//! returns success -- see `try_accept_block` and `mine_blocks` above),
//! is then fed one structurally-invalid block directly via
//! `try_accept_block` (the exact call a P2P-received block goes through),
//! and finally a brand-new `Node` is built pointed at the same
//! `chain_store` file and told to `load_chain_store()` -- simulating a
//! process restart reading back whatever was actually written. Its tip
//! must match a reference node that mined the same two blocks and was
//! never shown the rejected one at all.

use std::sync::Mutex;

use sixcoin_core::block::{genesis_block, Block};
use sixcoin_core::params::Params;
use sixcoin_core::tx::Transaction;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;

// free_port() below binds a throwaway listener per call; serialize test
// bodies in this file so port probing / node construction never races.
static LOCK: Mutex<()> = Mutex::new(());

fn free_port() -> u16 {
    let probe = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

#[test]
fn a_rejected_block_is_absent_after_a_simulated_restart() {
    let _guard = LOCK.lock().unwrap();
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

    let mut store_path = std::env::temp_dir();
    store_path.push(format!("sixcoin-audit-restart-{}.json", std::process::id()));
    let _ = std::fs::remove_file(&store_path);

    let node = Node::new(
        "127.0.0.1",
        free_port(),
        genesis.clone(),
        params.clone(),
        Some("restart-test-node".to_string()),
        Some(store_path.clone()),
    )
    .unwrap();
    let mined = node.mine_blocks(2, &miner_address, 50_000_000);
    assert_eq!(mined.len(), 2, "both blocks must mine and be accepted at local-dev difficulty");
    assert_eq!(node.tip_height(), 2);

    // Feed one structurally-invalid block straight through the same path
    // a P2P-received block takes. It fails the BadHeight check -- the
    // very first thing `accept_block` validates, before PoW/diffbits --
    // so its coinbase amount, target and nonce don't need to be
    // consensus-correct for this to exercise the rejection path.
    let bad_block = Block {
        height: node.tip_height() + 2, // should be tip_height() + 1
        prev_hash: node.tip_hash(),
        timestamp: 0,
        target: params.target_from_bits(params.initial_difficulty_bits),
        nonce: 0,
        txs: vec![Transaction::new_coinbase(1, &miner_address, 0, "bad-height-poc", params.address_version_byte).unwrap()],
    };
    node.try_accept_block(bad_block, None);
    assert_eq!(node.tip_height(), 2, "the structurally-invalid block must not become the tip");

    let on_disk = std::fs::read_to_string(&store_path).expect("two real blocks must have been persisted");
    let parsed: serde_json::Value = serde_json::from_str(&on_disk).unwrap();
    let stored_blocks = parsed["blocks"].as_array().expect("blocks array");
    assert_eq!(stored_blocks.len(), 3, "genesis + 2 real blocks, and nothing from the rejected one");

    // Simulate a restart: a brand-new Node, from the same genesis, loading
    // the same on-disk store.
    let restarted = Node::new(
        "127.0.0.1",
        free_port(),
        genesis,
        params,
        Some("restarted-node".to_string()),
        Some(store_path.clone()),
    )
    .unwrap();
    let loaded = restarted.load_chain_store().expect("the store written above must replay cleanly");
    assert_eq!(loaded, 2, "exactly the 2 real blocks, replayed and re-validated from disk");
    assert_eq!(restarted.tip_height(), node.tip_height());
    assert_eq!(restarted.tip_hash(), node.tip_hash());

    let _ = std::fs::remove_file(&store_path);
}
