//! Not part of the library's public surface or test suite -- a throwaway
//! benchmark comparing raw hashes/sec against Python's `sixcoin/miner.py`
//! on an identical block template, run manually to answer a direct
//! question rather than assumed from "compiled vs interpreted".
use num_bigint::BigUint;
use sixcoin_core::block::Block;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness, Script, COINBASE_PREV_TXID, COINBASE_PREV_INDEX};
use sixcoin_core::canonical::Canonical;
use std::time::Instant;

fn main() {
    let mut witness = Witness::default();
    witness.set("height", Canonical::Int(1));
    witness.set("extra", Canonical::str("bench"));
    let coinbase = Transaction {
        inputs: vec![TxIn { prev_txid: COINBASE_PREV_TXID.to_string(), prev_index: COINBASE_PREV_INDEX, witness }],
        outputs: vec![TxOut { value: 50_00000000, script: Script::P2pkh { hash160: "4e64607682a77cd04e20a9e096cfd81dc0dab1c5".to_string() } }],
        locktime: 0,
        network: "sixcoin-mainnet".to_string(),
    };
    let mut template = Block {
        height: 1,
        prev_hash: "0".repeat(64),
        timestamp: 1_700_000_100,
        target: BigUint::from(0u32),
        nonce: 0,
        txs: vec![coinbase],
    };

    let n: u64 = 300_000;
    let t0 = Instant::now();
    let found = sixcoin_core::miner::mine(&mut template, n).unwrap();
    let dt = t0.elapsed().as_secs_f64();
    println!("rust: {n} attempts in {dt:.4}s -> {:.0} H/s (found={found})", n as f64 / dt);
}
