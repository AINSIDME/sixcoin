//! Security audit finding #3 (2026-12-17, BIP30-style, fixed): a tx's txid
//! depends only on its own content, not on the real height of the block that
//! mines it, and `UtxoSet::add` unconditionally overwrote whatever was
//! already at a given (txid, index) key. Nothing stopped a later block from
//! replaying an existing live output's exact coinbase bytes (same
//! witness-declared height, same "extra", same reward address and value) as
//! its own coinbase, silently resetting that output's recorded height --
//! re-freezing an already-mature balance behind coinbase_maturity again with
//! no action by its owner.
//!
//! This is a griefing/DoS bug (an existing live, already-matured balance can
//! be forced back into "pending" by anyone willing to mine a block paying
//! that reward to the victim's address), NOT a money-printing bug: each
//! block's own coinbase remains independently bounded by its own real
//! height's subsidy throughout. Fixed by rejecting any tx (coinbase
//! included) whose txid still has a live entry in the UTXO set, matching
//! how Bitcoin Core generalized its real BIP30 fix.

use sixcoin_core::block::genesis_block;
use sixcoin_core::chainstate::{Blockchain, ConsensusError};
use sixcoin_core::params::Params;
use sixcoin_core::tx::Transaction;
use sixcoin_crypto::KeyPair;

#[test]
fn replaying_a_live_coinbase_txid_at_a_later_height_is_rejected() {
    let params = Params::local_dev();
    let kp = KeyPair::generate();
    let address = kp.address(params.address_version_byte);

    let genesis = genesis_block(
        &address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    // Height 1: a coinbase with a fixed, reproducible "extra" nonce.
    let mut template = chain.build_block_template(1, vec![], &address).unwrap();
    let fixed_cb = Transaction::new_coinbase(
        1,
        &address,
        params.subsidy_at_height(1),
        "audit-finding-3",
        params.address_version_byte,
    )
    .unwrap();
    let original_txid = fixed_cb.txid();
    template.txs[0] = fixed_cb;
    assert!(sixcoin_core::miner::mine(&mut template, 50_000_000).unwrap());
    chain.accept_block(template).expect("height 1 must be accepted");

    // Mature it past coinbase_maturity, filling with ordinary blocks.
    for _ in 0..(params.coinbase_maturity + 1) {
        let mut t = chain
            .build_block_template(chain.tip_height() + 1, vec![], &address)
            .unwrap();
        assert!(sixcoin_core::miner::mine(&mut t, 50_000_000).unwrap());
        chain.accept_block(t).expect("filler block must be accepted");
    }
    let entry_before = chain.utxo.get(&original_txid, 0).cloned();
    assert!(entry_before.is_some(), "the original output must still be live and now mature");
    assert_eq!(entry_before.as_ref().unwrap().height, 1);

    // A much later block replays the exact same coinbase bytes as its own.
    let real_height = chain.tip_height() + 1;
    let replay_cb = Transaction::new_coinbase(
        1,
        &address,
        params.subsidy_at_height(1),
        "audit-finding-3",
        params.address_version_byte,
    )
    .unwrap();
    assert_eq!(replay_cb.txid(), original_txid, "sanity: must reproduce the exact same txid");

    let mut template2 = chain.build_block_template(real_height, vec![], &address).unwrap();
    template2.txs[0] = replay_cb;
    assert!(sixcoin_core::miner::mine(&mut template2, 50_000_000).unwrap());

    let result = chain.accept_block(template2);
    assert_eq!(
        result,
        Err(ConsensusError::DuplicateTxidReusesLiveOutput { txid: original_txid.clone(), index: 0 }),
        "a block replaying an existing live output's exact txid must be rejected"
    );

    let entry_after = chain.utxo.get(&original_txid, 0).cloned();
    assert_eq!(entry_after, entry_before, "the live entry must be completely untouched by the rejected replay");
    assert_eq!(chain.tip_height(), real_height - 1, "the replaying block must not become part of the active chain");
}
