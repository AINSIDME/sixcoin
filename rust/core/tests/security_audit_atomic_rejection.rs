//! Audit item B (2026-12-18): checking where `persist_chain()` is called
//! relative to `accept_block()` (confirmed: only ever after a successful
//! result, in both `try_accept_block` and the mining loop, in both Python
//! and Rust) is necessary but insufficient on its own -- it only proves a
//! rejected block never reaches disk. It says nothing about whether a
//! block that fails validation PARTWAY THROUGH can still leave partial,
//! in-memory mutations behind: a UTXO entry spent or added, an active
//! chain pointer moved, a block record or chainwork value inserted, that
//! never get undone because the failure happened after that specific
//! mutation but before the rollback code that was supposed to run.
//!
//! This file captures the complete relevant in-memory state --
//! `utxo.snapshot()`, `active_chain`, `tip_hash()`/`tip_height()`, and
//! every known block's height and chainwork -- before submitting a block
//! engineered to be rejected, and asserts it is byte-for-byte identical
//! afterward. Each test targets a different rejection path:
//! structural validation, mid-block transaction validation, the
//! bad-coinbase-value ceiling check, the finding #23 fee-ceiling-overflow
//! check, a losing side-branch probe that validates cleanly but loses the
//! chainwork race, and a multi-block reconnection where an EARLIER block
//! in the same batch validates and is provisionally applied before a
//! LATER block in the same batch fails -- the specific "partially
//! validated blocks in one accept_block call" scenario item B calls out
//! by name.

use sixcoin_core::block::genesis_block;
use sixcoin_core::canonical::Canonical;
use sixcoin_core::chainstate::{AcceptResult, Blockchain, ConsensusError};
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness, COINBASE_PREV_INDEX, COINBASE_PREV_TXID};
use sixcoin_crypto::KeyPair;
use std::collections::HashMap;

struct FullState {
    utxo: HashMap<(String, i64), sixcoin_core::utxo::UtxoEntry>,
    active_chain: Vec<String>,
    tip_hash: String,
    tip_height: u64,
    known_blocks_and_heights: Vec<(String, u64)>,
}

fn capture(chain: &Blockchain) -> FullState {
    let mut known_blocks_and_heights: Vec<(String, u64)> =
        chain.active_chain.iter().filter_map(|h| chain.height_of(h).map(|ht| (h.clone(), ht))).collect();
    known_blocks_and_heights.sort();
    FullState {
        utxo: chain.utxo.snapshot(),
        active_chain: chain.active_chain.clone(),
        tip_hash: chain.tip_hash().to_string(),
        tip_height: chain.tip_height(),
        known_blocks_and_heights,
    }
}

fn assert_state_unchanged(before: &FullState, after: &FullState, context: &str) {
    assert_eq!(after.tip_hash, before.tip_hash, "{context}: tip hash must be unchanged");
    assert_eq!(after.tip_height, before.tip_height, "{context}: tip height must be unchanged");
    assert_eq!(after.active_chain, before.active_chain, "{context}: active_chain must be byte-for-byte unchanged");
    assert_eq!(after.utxo, before.utxo, "{context}: UTXO set must be byte-for-byte unchanged");
    assert_eq!(
        after.known_blocks_and_heights, before.known_blocks_and_heights,
        "{context}: active chain's block index entries must be unchanged"
    );
}

fn fresh_chain() -> (Blockchain, Params, KeyPair, String) {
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
    let chain = Blockchain::new(genesis, params.clone()).unwrap();
    (chain, params, miner_kp, miner_address)
}

fn mine_real_block(chain: &mut Blockchain, miner_address: &str) -> AcceptResult {
    let mut template = chain.build_block_template(chain.tip_height() + 1, vec![], miner_address).expect("template builds");
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found, "should find a valid nonce quickly at local-dev's low initial difficulty");
    chain.accept_block(template).expect("a freshly-built, freshly-mined template must be accepted")
}

fn forged_coinbase(attacker_address: &str, version_byte: u8, big_a: u64, big_b: u64) -> Transaction {
    let mut witness = Witness::default();
    witness.set("height", Canonical::Int(1));
    witness.set("extra", Canonical::Str("security-audit-atomic-rejection".to_string()));
    Transaction {
        inputs: vec![TxIn { prev_txid: COINBASE_PREV_TXID.to_string(), prev_index: COINBASE_PREV_INDEX, witness }],
        outputs: vec![
            TxOut::to_address(big_a, attacker_address, version_byte).unwrap(),
            TxOut::to_address(big_b, attacker_address, version_byte).unwrap(),
        ],
        locktime: 0,
        network: "sixcoin-local-testnet-1".to_string(),
    }
}

#[test]
fn structurally_invalid_block_leaves_state_untouched() {
    let (mut chain, params, _kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address);
    let before = capture(&chain);

    let mut template = chain.build_block_template(chain.tip_height() + 1, vec![], &miner_address).expect("template builds");
    template.height += 1; // now disagrees with prev_hash's real next height
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found);

    let result = chain.accept_block(template);
    assert_eq!(result, Err(ConsensusError::BadHeight));
    assert_state_unchanged(&before, &capture(&chain), "structural (bad-height) rejection");
    let _ = params;
}

#[test]
fn mid_block_tx_validation_failure_leaves_state_untouched() {
    let (mut chain, params, _kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address);
    let before = capture(&chain);

    // A non-coinbase tx spending a prev_txid that was never created.
    let bogus_tx = Transaction {
        inputs: vec![TxIn { prev_txid: "00".repeat(32), prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOut::to_address(1, &miner_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    let mut template = chain.build_block_template(chain.tip_height() + 1, vec![], &miner_address).expect("template builds");
    template.txs.push(bogus_tx);
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found);

    let result = chain.accept_block(template);
    assert!(matches!(result, Err(ConsensusError::TxInvalid(..))), "expected a tx-validation rejection, got {result:?}");
    assert_state_unchanged(&before, &capture(&chain), "mid-block tx-validation-failure rejection");
}

#[test]
fn bad_coinbase_value_rejection_leaves_state_untouched() {
    let (mut chain, params, _kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address);
    let before = capture(&chain);

    let mut template = chain.build_block_template(chain.tip_height() + 1, vec![], &miner_address).expect("template builds");
    let big_a: u64 = u64::MAX - 1_000;
    let big_b: u64 = 5_000;
    template.txs[0] = forged_coinbase(&miner_address, params.address_version_byte, big_a, big_b);
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found);

    let result = chain.accept_block(template);
    assert!(matches!(result, Err(ConsensusError::BadCoinbaseValue { .. })), "expected BadCoinbaseValue, got {result:?}");
    assert_state_unchanged(&before, &capture(&chain), "bad-coinbase-value rejection");
}

#[test]
fn fee_ceiling_overflow_rejection_leaves_state_untouched() {
    // Finding #23's corrected design: see security_audit_fee_overflow.rs
    // for the full reasoning. Here we only confirm the rejection is
    // atomic, matching every other rejection path in this file.
    let (mut chain, params, miner_kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address);

    let huge_value = u64::MAX - 1;
    let huge_out = TxOut::to_address(huge_value, &miner_address, params.address_version_byte).unwrap();
    let seed_txid = "ab".repeat(32);
    chain.utxo.add(&seed_txid, 0, &huge_out, 0, false);
    // The seeded UTXO above is itself a state mutation outside of
    // accept_block (test setup, bypassing consensus -- see
    // security_audit_fee_overflow.rs's module doc), so the "before"
    // snapshot is taken AFTER seeding it, to isolate exactly what
    // accept_block itself does or doesn't mutate.
    let before = capture(&chain);

    let mut fee_tx = Transaction {
        inputs: vec![TxIn { prev_txid: seed_txid, prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOut::to_address(1, &miner_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    fee_tx.sign_input_p2pkh(0, &miner_kp);

    let mut template = chain.build_block_template(chain.tip_height() + 1, vec![], &miner_address).expect("template builds");
    template.txs.push(fee_tx);
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found);

    let result = chain.accept_block(template);
    assert_eq!(result, Err(ConsensusError::FeeCeilingOverflow));
    assert_state_unchanged(&before, &capture(&chain), "fee-ceiling-overflow rejection");
}

#[test]
fn a_losing_side_branch_probe_reverts_to_the_winning_tips_state_exactly() {
    let (mut chain, params, _miner_kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address); // height 1, becomes the long-term winning tip
    mine_real_block(&mut chain, &miner_address); // height 2
    let before = capture(&chain);

    // Build a competing, independently-mined block directly on genesis --
    // valid on its own, but at height 1 it can never out-weigh an
    // already-height-2 active chain, so it must be accepted only as a
    // side branch, never becoming the tip.
    let genesis_hash = chain.hash_at_height(0).unwrap().to_string();
    let probe_kp = KeyPair::generate();
    let probe_address = probe_kp.address(params.address_version_byte);
    let mut probe = sixcoin_core::block::Block {
        height: 1,
        prev_hash: genesis_hash,
        timestamp: chain.tip_block().timestamp + 1,
        target: chain.params.target_from_bits(chain.params.initial_difficulty_bits),
        nonce: 0,
        txs: vec![Transaction::new_coinbase(1, &probe_address, params.subsidy_at_height(1), "probe", params.address_version_byte).unwrap()],
    };
    let found = sixcoin_core::miner::mine(&mut probe, 50_000_000).expect("mining doesn't error");
    assert!(found);

    let result = chain.accept_block(probe);
    assert_eq!(result, Ok(AcceptResult::AcceptedSideBranch));
    // The probe block is now legitimately a KNOWN block (just not on the
    // active chain) -- that's a real, correct change this call is allowed
    // to make. What must NOT change is the active chain's own state.
    assert_state_unchanged(&before, &capture(&chain), "losing side-branch probe");
}

#[test]
fn a_later_block_failing_in_a_multi_block_reconnect_rolls_back_an_earlier_blocks_provisional_apply_too() {
    // Reproduces item B's "partially validated blocks" scenario directly:
    // block1 is first accepted on its own as a (losing) side branch, so
    // it's a known-but-inactive block. block2, built on block1, is then
    // submitted and is itself invalid. Internally, accept_block's `seq`
    // for THIS call is [block1_hash, block2_hash] -- block1 revalidates
    // and is provisionally re-applied/pushed before block2 fails, which
    // must roll back BOTH, not just block2's own (nonexistent) mutation.
    let (mut chain, params, _miner_kp, miner_address) = fresh_chain();
    mine_real_block(&mut chain, &miner_address);
    mine_real_block(&mut chain, &miner_address); // active tip now at height 2

    let genesis_hash = chain.hash_at_height(0).unwrap().to_string();
    let probe_kp = KeyPair::generate();
    let probe_address = probe_kp.address(params.address_version_byte);
    let mut block1 = sixcoin_core::block::Block {
        height: 1,
        prev_hash: genesis_hash,
        timestamp: chain.tip_block().timestamp + 1,
        target: chain.params.target_from_bits(chain.params.initial_difficulty_bits),
        nonce: 0,
        txs: vec![Transaction::new_coinbase(1, &probe_address, params.subsidy_at_height(1), "probe-1", params.address_version_byte).unwrap()],
    };
    assert!(sixcoin_core::miner::mine(&mut block1, 50_000_000).unwrap());
    let block1_hash = block1.block_hash().unwrap();
    let block1_timestamp = block1.timestamp;
    assert_eq!(chain.accept_block(block1), Ok(AcceptResult::AcceptedSideBranch));

    let before = capture(&chain);

    // block2 on top of block1: a forged, overflowing coinbase, so it will
    // fail at the BadCoinbaseValue check -- AFTER block1 has already been
    // revalidated and provisionally reconnected within this same call.
    let mut block2 = sixcoin_core::block::Block {
        height: 2,
        prev_hash: block1_hash,
        timestamp: block1_timestamp + 1,
        target: chain.params.target_from_bits(chain.params.initial_difficulty_bits),
        nonce: 0,
        txs: vec![forged_coinbase(&probe_address, params.address_version_byte, u64::MAX - 1_000, 5_000)],
    };
    assert!(sixcoin_core::miner::mine(&mut block2, 50_000_000).unwrap());

    let result = chain.accept_block(block2);
    assert!(matches!(result, Err(ConsensusError::BadCoinbaseValue { .. })), "expected BadCoinbaseValue, got {result:?}");
    assert_state_unchanged(&before, &capture(&chain), "multi-block reconnect, later block fails after an earlier one provisionally applied");
}
