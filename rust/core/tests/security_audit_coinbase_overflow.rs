//! Security audit finding #1 (2026-12-16, fixed): `total_output_value()`
//! used to sum `u64`s with a plain `Iterator::sum`, which wraps silently in
//! a release build (no overflow-checks profile is configured anywhere in
//! this workspace, so `cargo build --release` -- what is actually deployed
//! -- truly wrapped instead of panicking; only a `cargo test` *debug* build
//! would panic and hide this). Two outputs near `u64::MAX` could sum back
//! down to the real subsidy, so the check `claimed > expected_subsidy +
//! total_fees` passed, and BOTH outputs were then added to the UTXO set --
//! including the astronomically large one, fully spendable once mature.
//! Same class of bug as Bitcoin's real August 2010 value-overflow incident.
//!
//! Fixed in `Transaction::total_output_value()` (core/src/tx.rs) by
//! switching to `saturating_add`: an attempted overflow now clamps to
//! `u64::MAX`, which can never be mistaken for a small, legitimate sum.
//!
//! MUST be run with `cargo test --release` -- a debug build's built-in
//! overflow checks would mask the original bug by panicking instead of
//! wrapping, making this test meaningless as a regression guard there.

use sixcoin_core::block::genesis_block;
use sixcoin_core::chainstate::{AcceptResult, Blockchain, ConsensusError};
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness, COINBASE_PREV_INDEX, COINBASE_PREV_TXID};
use sixcoin_crypto::KeyPair;

fn forged_coinbase(attacker_address: &str, version_byte: u8, big_a: u64, big_b: u64) -> Transaction {
    let mut witness = Witness::default();
    witness.set("height", sixcoin_core::canonical::Canonical::Int(1));
    witness.set("extra", sixcoin_core::canonical::Canonical::Str("security-audit-poc".to_string()));
    Transaction {
        inputs: vec![TxIn {
            prev_txid: COINBASE_PREV_TXID.to_string(),
            prev_index: COINBASE_PREV_INDEX,
            witness,
        }],
        outputs: vec![
            TxOut::to_address(big_a, attacker_address, version_byte).unwrap(),
            TxOut::to_address(big_b, attacker_address, version_byte).unwrap(),
        ],
        locktime: 0,
        network: "sixcoin-local-testnet-1".to_string(),
    }
}

#[test]
fn forged_coinbase_designed_to_overflow_u64_sum_is_rejected() {
    let params = Params::local_dev();
    let attacker_kp = KeyPair::generate();
    let attacker_address = attacker_kp.address(params.address_version_byte);

    let genesis = genesis_block(
        &attacker_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    let mut template = chain
        .build_block_template(chain.tip_height() + 1, vec![], &attacker_address)
        .expect("template builds");
    let expected_subsidy = params.subsidy_at_height(1);

    // Two outputs that, under the OLD wrapping-sum bug, summed back down to
    // exactly the legitimate subsidy via u64 wraparound.
    let big_a: u64 = u64::MAX - 1_000;
    let big_b: u64 = expected_subsidy.wrapping_sub(big_a);
    assert!(big_a > expected_subsidy * 1000, "PoC setup check: the individual forged output must dwarf any real subsidy");

    let forged = forged_coinbase(&attacker_address, params.address_version_byte, big_a, big_b);

    // The fix (saturating_add) must now report this sum as u64::MAX, not
    // the deceptive "looks legitimate" wrapped value -- that's what makes
    // the subsidy check below actually catch it.
    assert_eq!(
        forged.total_output_value(),
        u64::MAX,
        "total_output_value() must saturate, not wrap, on an overflowing sum"
    );

    template.txs[0] = forged;
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found, "should find a valid nonce quickly at local-dev's low initial difficulty");

    let result = chain.accept_block(template);
    assert_eq!(
        result,
        Err(ConsensusError::BadCoinbaseValue {
            claimed: u64::MAX,
            max_allowed: expected_subsidy,
            subsidy: expected_subsidy,
            fees: 0,
        }),
        "a coinbase engineered to overflow u64's sum must be rejected, not accepted as if it paid the legitimate subsidy"
    );
    assert_eq!(chain.tip_height(), 0, "the forged block must never become part of the active chain");
}

#[test]
fn legitimate_coinbase_well_under_subsidy_is_unaffected_by_the_fix() {
    // Guards against an overcorrection: saturating_add must behave exactly
    // like normal addition for any realistic (non-overflowing) set of values.
    let params = Params::local_dev();
    let attacker_kp = KeyPair::generate();
    let attacker_address = attacker_kp.address(params.address_version_byte);
    let genesis = genesis_block(
        &attacker_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();
    let mut template = chain
        .build_block_template(chain.tip_height() + 1, vec![], &attacker_address)
        .expect("template builds");
    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found);
    assert_eq!(chain.accept_block(template), Ok(AcceptResult::Connected));
}
