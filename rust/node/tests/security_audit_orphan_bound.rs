//! Security audit finding #8 (2026-12-17) / Rust parity.
//!
//! `Blockchain::accept_block()` returns `ConsensusError::Orphan` for an
//! unknown `prev_hash` BEFORE any proof-of-work or structural check runs,
//! so a peer can stash an unbounded number of fake "orphan" blocks in
//! `Node`'s orphan storage at essentially zero cost -- no real mining work
//! needed, just a plausible-looking block. This mirrors
//! `tests/test_security_audit.py::test_finding8_orphan_block_storage_is_bounded_not_unbounded`.

use sixcoin_core::block::{genesis_block, Block};
use sixcoin_core::params::Params;
use sixcoin_core::tx::Transaction;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::{Node, MAX_ORPHAN_BLOCKS};

#[test]
fn orphan_block_storage_is_bounded_not_unbounded() {
    let params = Params::local_dev();
    let kp = KeyPair::generate();
    let address = kp.address(params.address_version_byte);
    let target = params.target_from_bits(params.initial_difficulty_bits);
    let genesis = genesis_block(&address, target.clone(), params.genesis_timestamp, params.address_version_byte, params.subsidy_at_height(0)).unwrap();
    let node = Node::new("127.0.0.1", 0, genesis, params.clone(), None, None).unwrap(); // P2P socket is never bound: start() is never called

    let flood_size = MAX_ORPHAN_BLOCKS + 20;
    for i in 0..flood_size {
        let fake_prev = format!("{:064x}", i); // never matches any real block hash in this chain
        let coinbase = Transaction::new_coinbase(1, &address, params.subsidy_at_height(1), &format!("orphan-{i}"), params.address_version_byte).unwrap();
        let block = Block { height: 1, prev_hash: fake_prev, timestamp: params.genesis_timestamp, target: target.clone(), nonce: i as u64, txs: vec![coinbase] };
        node.try_accept_block(block, None);
    }

    assert!(flood_size > MAX_ORPHAN_BLOCKS, "sanity: the flood must actually exceed the limit to test anything");
    assert!(
        node.orphan_count() <= MAX_ORPHAN_BLOCKS,
        "orphan storage must be bounded to MAX_ORPHAN_BLOCKS ({MAX_ORPHAN_BLOCKS}), got {} after sending {flood_size} zero-cost fake orphans",
        node.orphan_count()
    );
}
