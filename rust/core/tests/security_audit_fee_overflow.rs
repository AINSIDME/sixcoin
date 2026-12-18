//! Security audit finding #23 (2026-12-18, corrected 2026-12-18):
//! `Blockchain::_apply_block` and `Blockchain::build_block_template`
//! (core/src/chainstate.rs) used to accumulate `total_fees` with a plain
//! `+=`, and compute `expected_subsidy + total_fees` with a plain `+` --
//! both of which wrap silently on overflow in a release build (no
//! overflow-checks profile is configured anywhere in this workspace).
//!
//! **First design (superseded): `saturating_add` at both sites.** That
//! matched finding #1's own pattern and was believed safe on the
//! reasoning that saturating a *ceiling* can only make it smaller, never
//! larger, so it can only make the check more conservative. That
//! reasoning has a hole: `claimed` (`coinbase.total_output_value()`, see
//! security_audit_coinbase_overflow.rs) is *also* computed with
//! `saturating_add`. If BOTH `claimed` and `max_allowed` independently
//! overflow u64 -- for different true reasons and magnitudes -- they both
//! saturate to the identical representable maximum, and
//! `claimed > max_allowed` reads `u64::MAX > u64::MAX` = false: a genuine
//! over-claim would be wrongly ACCEPTED. Saturating both sides of an
//! inequality can mask a real violation, because saturation collapses
//! every true value above u64::MAX down to the same number, destroying
//! the information needed to tell which true value was actually larger.
//! `legitimate_coinbase_with_a_small_real_fee_is_still_accepted` below
//! guards the ordinary, non-overflowing path this rewrite must not
//! disturb; `a_forged_overflowing_coinbase_can_no_longer_be_masked_by_an_
//! also_overflowing_fee_ceiling` reproduces the masking gap directly
//! against the superseded design's own logic and proves the corrected
//! design closes it.
//!
//! **Is the masking gap actually reachable on a real chain?** No.
//! `total_fees` in a block is bounded by the total value spendable at
//! that height, itself bounded by total circulating supply, itself
//! bounded by `max_future_supply` (~2.1e15 base units -- see
//! docs/MONETARY_INVARIANTS_REPORT.md and
//! scripts/reconcile_supply.py) -- about 8,800x smaller than u64::MAX
//! (~1.8e19). No sequence of valid `accept_block` calls from genesis can
//! ever produce a `total_fees` anywhere near large enough to make
//! `expected_subsidy + total_fees` overflow; reaching that state (as the
//! tests below do) requires directly seeding a UTXO via `UtxoSet::add`,
//! bypassing consensus entirely, exactly as finding #1's own forged-
//! coinbase test does for the `claimed` side.
//!
//! **Corrected design: `checked_add` with explicit rejection
//! (`ConsensusError::FeeCeilingOverflow`) at both ceiling sites.** Since
//! the overflow branch is provably unreachable on any valid chain, this
//! costs zero liveness there -- it can never actually trigger on a real
//! block -- while closing the masking gap outright: the ceiling can no
//! longer silently become u64::MAX, so `claimed`'s own saturation (left
//! unchanged, and still correct per finding #1's original reasoning) is
//! now the only lossy side of the comparison, which is safe on its own:
//! saturating a claimed amount can only make an over-claim look bigger,
//! never smaller, and so can only make the check reject more eagerly,
//! never less.

use sixcoin_core::block::genesis_block;
use sixcoin_core::canonical::Canonical;
use sixcoin_core::chainstate::{AcceptResult, Blockchain, ConsensusError};
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness, COINBASE_PREV_INDEX, COINBASE_PREV_TXID};
use sixcoin_crypto::KeyPair;

fn fresh_chain() -> (Blockchain, Params, KeyPair, String) {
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
    let chain = Blockchain::new(genesis, params.clone()).unwrap();
    (chain, params, attacker_kp, attacker_address)
}

fn forged_coinbase(attacker_address: &str, version_byte: u8, big_a: u64, big_b: u64) -> Transaction {
    let mut witness = Witness::default();
    witness.set("height", Canonical::Int(1));
    witness.set("extra", Canonical::Str("security-audit-finding-23-poc".to_string()));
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

/// Seeds a UTXO worth `huge_value` directly (test setup only, bypassing
/// consensus -- see module doc) and returns a signed transaction that
/// spends almost all of it, leaving `fee = huge_value - 1`.
fn huge_fee_tx(attacker_kp: &KeyPair, attacker_address: &str, params: &Params, chain: &mut Blockchain, huge_value: u64) -> Transaction {
    let huge_out = TxOut::to_address(huge_value, attacker_address, params.address_version_byte).unwrap();
    let seed_txid = "ab".repeat(32);
    chain.utxo.add(&seed_txid, 0, &huge_out, 0, false);
    let mut fee_tx = Transaction {
        inputs: vec![TxIn { prev_txid: seed_txid, prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOut::to_address(1, attacker_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    fee_tx.sign_input_p2pkh(0, attacker_kp);
    fee_tx
}

#[test]
fn subsidy_plus_fee_overflow_is_rejected_by_build_block_template_rather_than_silently_saturated() {
    let (mut chain, params, attacker_kp, attacker_address) = fresh_chain();

    let huge_value = u64::MAX - 1;
    let fee_tx = huge_fee_tx(&attacker_kp, &attacker_address, &params, &mut chain, huge_value);

    let expected_subsidy = params.subsidy_at_height(chain.tip_height() + 1);
    let real_fee = huge_value - 1; // input value minus the one output
    assert!(
        expected_subsidy.checked_add(real_fee).is_none(),
        "PoC setup check: subsidy + fee must genuinely exceed u64::MAX for this test to mean anything"
    );

    let result = chain.build_block_template(chain.tip_height() + 1, vec![fee_tx], &attacker_address);
    assert_eq!(
        result,
        Err(ConsensusError::FeeCeilingOverflow),
        "a fee total that would make subsidy + fees overflow u64 must be rejected outright, not \
         silently saturated into a template that claims u64::MAX"
    );
}

#[test]
fn legitimate_coinbase_with_a_small_real_fee_is_still_accepted() {
    // Guards against an overcorrection: checked_add must behave exactly
    // like normal addition for any realistic (non-overflowing) fee total,
    // and the resulting block must still be mined and accepted normally.
    let (mut chain, params, attacker_kp, attacker_address) = fresh_chain();

    let seed_value: u64 = 10_000;
    let seed_out = TxOut::to_address(seed_value, &attacker_address, params.address_version_byte).unwrap();
    let seed_txid = "cd".repeat(32);
    chain.utxo.add(&seed_txid, 0, &seed_out, 0, false);
    let mut fee_tx = Transaction {
        inputs: vec![TxIn { prev_txid: seed_txid, prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOut::to_address(9_000, &attacker_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    fee_tx.sign_input_p2pkh(0, &attacker_kp);

    let mut template = chain
        .build_block_template(chain.tip_height() + 1, vec![fee_tx], &attacker_address)
        .expect("a small, legitimate fee must not be rejected");
    let expected_total = params.subsidy_at_height(chain.tip_height() + 1) + 1_000; // real fee = 10_000 - 9_000
    assert_eq!(template.txs[0].total_output_value(), expected_total);

    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found, "should find a valid nonce quickly at local-dev's low initial difficulty");
    assert_eq!(chain.accept_block(template), Ok(AcceptResult::Connected));
}

#[test]
fn a_forged_overflowing_coinbase_can_no_longer_be_masked_by_an_also_overflowing_fee_ceiling() {
    // Reproduces the masking gap the corrected design closes: a forged
    // coinbase whose two outputs genuinely overflow u64 (same construction
    // as security_audit_coinbase_overflow.rs's finding #1 PoC), submitted
    // alongside a genuinely-overflowing total_fees (via a directly-seeded,
    // consensus-bypassing huge UTXO spent entirely as fee). Under the
    // superseded saturating_add design, both `claimed` and `max_allowed`
    // would independently saturate to u64::MAX, and
    // `claimed > max_allowed` would read `u64::MAX > u64::MAX` = false --
    // wrongly ACCEPTING the forged block. The corrected design must reject
    // it, because the fee-ceiling computation now fails closed on overflow
    // before the (still-saturating) `claimed` value is even compared.
    let (mut chain, params, attacker_kp, attacker_address) = fresh_chain();

    let mut template = chain
        .build_block_template(chain.tip_height() + 1, vec![], &attacker_address)
        .expect("template builds");

    // Forged coinbase: two outputs that, under a plain-wrapping sum, would
    // sum back down to something small; under saturating_add, sums to
    // u64::MAX instead (still "wrong", just not deceptively small).
    let big_a: u64 = u64::MAX - 1_000;
    let big_b: u64 = 5_000;
    let forged = forged_coinbase(&attacker_address, params.address_version_byte, big_a, big_b);
    assert_eq!(forged.total_output_value(), u64::MAX, "PoC setup check: the forged coinbase's claim must saturate");
    template.txs[0] = forged;

    // Genuinely-overflowing fee: seed a huge UTXO directly (bypassing
    // consensus, test setup only) and spend nearly all of it as a fee in
    // the same block.
    let huge_value = u64::MAX - 1;
    let huge_out = TxOut::to_address(huge_value, &attacker_address, params.address_version_byte).unwrap();
    let seed_txid = "ef".repeat(32);
    chain.utxo.add(&seed_txid, 0, &huge_out, 0, false);
    let mut fee_tx = Transaction {
        inputs: vec![TxIn { prev_txid: seed_txid, prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOut::to_address(1, &attacker_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    fee_tx.sign_input_p2pkh(0, &attacker_kp);
    template.txs.push(fee_tx);

    let found = sixcoin_core::miner::mine(&mut template, 50_000_000).expect("mining doesn't error");
    assert!(found, "should find a valid nonce quickly at local-dev's low initial difficulty");

    let result = chain.accept_block(template);
    assert_eq!(
        result,
        Err(ConsensusError::FeeCeilingOverflow),
        "a block whose fee ceiling computation overflows must be rejected outright -- it must NOT fall \
         through to the claimed>max_allowed comparison, where an also-overflowing (saturated) claim could \
         wrongly compare equal to an also-saturated ceiling"
    );
    assert_eq!(chain.tip_height(), 0, "the forged block must never become part of the active chain");
}
