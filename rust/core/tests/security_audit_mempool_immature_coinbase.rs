//! Security audit finding #12 (2026-12-17, fixed): `Mempool::accept`'s
//! lookup closure used to return whatever `utxo.get()` gave back with no
//! maturity check at all, unlike `chainstate.rs`'s own block-application
//! lookup (which rejects an immature coinbase output). That let a tx
//! spending a just-mined coinbase sit in the mempool as "accepted," even
//! though `select_for_block` would then hand it to every mined block
//! template and `accept_block` would reject every such block forever for
//! the exact same maturity reason -- wasting the whole PoW attempt each
//! time and blocking every other queued tx behind it, since
//! `select_for_block` doesn't skip entries. See `sixcoin/mempool.py`'s
//! identical fix and `tests/test_security_audit.py::test_finding12_...`.

use sixcoin_core::block::genesis_block;
use sixcoin_core::chainstate::Blockchain;
use sixcoin_core::mempool::Mempool;
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness};
use sixcoin_crypto::KeyPair;

#[test]
fn mempool_rejects_a_spend_of_an_immature_coinbase_output() {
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
    let genesis_coinbase_txid = genesis.txs[0].txid();
    let genesis_value = genesis.txs[0].outputs[0].value;
    let chain = Blockchain::new(genesis, params.clone()).unwrap();
    assert_eq!(chain.tip_height(), 0, "genesis's own coinbase must still be immature at height 0");

    let recipient_kp = KeyPair::generate();
    let recipient_address = recipient_kp.address(params.address_version_byte);
    let mut tx = Transaction {
        inputs: vec![TxIn { prev_txid: genesis_coinbase_txid, prev_index: 0, witness: Witness::default() }],
        outputs: vec![
            TxOut::to_address(genesis_value - 100, &recipient_address, params.address_version_byte).unwrap(),
        ],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    tx.sign_input_p2pkh(0, &miner_kp);

    let mut mempool = Mempool::new();
    let result = mempool.accept(&chain, tx);
    assert!(
        result.is_err(),
        "mempool accepted a spend of an immature coinbase output: {result:?}"
    );
}
