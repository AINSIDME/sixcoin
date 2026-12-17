//! Security audit finding #13 (2026-12-17, fixed): `max_block_txs *
//! max_tx_size_bytes` is ~100x `max_block_size_bytes`, so
//! `Mempool::select_for_block`'s tx-count cap alone never actually bounded
//! the byte size of an assembled block, and `build_block_template`
//! included every tx it was given with no size check of its own. As few
//! as ~20 full-size mempool txs together already exceed
//! `max_block_size_bytes`, which can happen under ordinary load, not just
//! an attack -- and witness data isn't covered by a transaction's own
//! signature (see `tx.rs`'s `sighash_preimage`), so a tx's size can be
//! inflated after signing without invalidating it, making this trivial to
//! trigger even with few real spendable outputs. Before the fix, the
//! resulting oversized template still got mined (wasting the whole PoW
//! attempt) and was then rejected by `accept_block`'s own
//! block-too-large check, forever, since nothing ever removed the stuck
//! txs from the pool. See `sixcoin/mempool.py`'s identical fix and
//! `tests/test_security_audit.py::test_finding13_...`.

use sixcoin_core::block::genesis_block;
use sixcoin_core::canonical::Canonical;
use sixcoin_core::chainstate::Blockchain;
use sixcoin_core::mempool::{Mempool, COINBASE_RESERVED_BYTES};
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness};
use sixcoin_crypto::KeyPair;

#[test]
fn select_for_block_never_lets_build_block_template_exceed_the_block_size_budget() {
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
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    // Mine enough blocks that ~25 of the earliest coinbases are mature,
    // giving 25 independent, real, spendable UTXOs to build padded txs
    // from -- no need for an attacker; ordinary mining produces these.
    let need = 25u64;
    for _ in 0..(params.coinbase_maturity + need) {
        let mut template = chain
            .build_block_template(chain.tip_height() + 1, vec![], &miner_address)
            .unwrap();
        assert!(sixcoin_core::miner::mine(&mut template, 10_000_000).unwrap());
        chain.accept_block(template).unwrap();
    }

    let mature_coinbases: Vec<(String, u64)> = chain
        .utxo
        .snapshot()
        .iter()
        .filter(|(_, e)| e.is_coinbase && chain.tip_height() - e.height >= params.coinbase_maturity)
        .map(|((txid, _), e)| (txid.clone(), e.value))
        .take(need as usize)
        .collect();
    assert_eq!(mature_coinbases.len(), need as usize, "setup should produce {need} mature coinbases");

    let mut mempool = Mempool::new();
    for (txid, value) in &mature_coinbases {
        let mut tx = Transaction {
            inputs: vec![TxIn { prev_txid: txid.clone(), prev_index: 0, witness: Witness::default() }],
            outputs: vec![TxOut::to_address(value - 1000, &miner_address, params.address_version_byte).unwrap()],
            locktime: 0,
            network: params.network_magic.to_string(),
        };
        tx.sign_input_p2pkh(0, &miner_kp);
        // Witness content isn't covered by the signature, so padding it
        // after signing doesn't invalidate it -- inflates size to ~80KB.
        tx.inputs[0].witness.set("padding", Canonical::Str("ab".repeat(40_000)));
        mempool.accept(&chain, tx).expect("padded spend of a mature coinbase must still be a valid tx");
    }

    let total_tx_bytes: usize = mempool.txs.values().map(|t| t.serialized_size()).sum();
    assert!(
        total_tx_bytes > params.max_block_size_bytes,
        "test setup should produce more mempool bytes ({total_tx_bytes}) than max_block_size_bytes ({}) -- otherwise this isn't exercising the bug",
        params.max_block_size_bytes
    );

    let max_txs = params.max_block_txs - 1;
    let max_bytes = params.max_block_size_bytes - COINBASE_RESERVED_BYTES;
    let selected = mempool.select_for_block(max_txs, max_bytes);
    assert!(selected.len() < mature_coinbases.len(), "selection must leave some txs out once the byte budget is hit");

    let template = chain
        .build_block_template(chain.tip_height() + 1, selected, &miner_address)
        .unwrap();
    assert!(
        template.serialized_size() <= params.max_block_size_bytes,
        "assembled template ({} bytes) must fit within max_block_size_bytes ({})",
        template.serialized_size(),
        params.max_block_size_bytes
    );
}
