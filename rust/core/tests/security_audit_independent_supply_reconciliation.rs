//! Independent Rust-side supply reconciliation, the Rust half of the
//! monetary invariants work requested explicitly: "independent Python and
//! Rust supply reconciliation" against the real historical chain, not a
//! reconciliation computed in one language and merely assumed to hold in
//! the other. See `scripts/reconcile_supply.py` for the Python half and
//! `docs/MONETARY_INVARIANTS_REPORT.md` for the combined result.
//!
//! This loads the REAL `network/mainnet_genesis.json` and replays a
//! chain-store JSON file (the same format `Node::persist_chain` writes
//! and `Node::load_chain_store` reads -- e.g. a copy of the live mainnet
//! seed node's `seed_data/chain.json`) through the real consensus path
//! (`Blockchain::accept_block`), then sums coinbase issuance and UTXO
//! value independently and compares (issuance - fees) to it: a fee only
//! moves already-existing value from a spender's output into the next
//! coinbase, it never creates new supply, so it must be excluded before
//! comparing issuance to the UTXO set. (Fixed 2026-12-19: an earlier
//! version compared raw issuance to UTXO value directly, which silently
//! assumed the chain would never carry a single fee-paying transaction;
//! the first real non-coinbase transaction on a chain this was run
//! against produced a false "supply mismatch" instead of recognizing
//! ordinary fee flow -- see scripts/reconcile_supply.py's identical fix
//! and docs/MONETARY_INVARIANTS_REPORT.md.)
//!
//! `#[ignore]`d by default: it needs an external chain-store file this
//! repo does not (and should not) commit -- a 3+ MiB real chain snapshot
//! fetched read-only from the live seed node. Run explicitly with:
//!   SIXCOIN_RECONCILE_CHAIN_STORE=/path/to/chain.json \
//!     cargo test -p sixcoin-core --test security_audit_independent_supply_reconciliation -- --ignored --nocapture

use std::env;
use std::fs;
use std::path::PathBuf;

use sixcoin_core::block::Block;
use sixcoin_core::chainstate::Blockchain;
use sixcoin_core::params::Params;

#[test]
#[ignore]
fn independent_rust_reconciliation_matches_coinbase_issuance_to_utxo_value() {
    let chain_store_path = env::var("SIXCOIN_RECONCILE_CHAIN_STORE")
        .expect("set SIXCOIN_RECONCILE_CHAIN_STORE to a real chain-store JSON path to run this test");

    let params = Params::mainnet();

    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo_root = manifest_dir
        .parent() // rust/core -> rust
        .and_then(|p| p.parent()) // rust -> repo root
        .expect("rust/core is two levels under the repo root");
    let genesis_doc_text = fs::read_to_string(repo_root.join("network/mainnet_genesis.json"))
        .expect("network/mainnet_genesis.json must exist at the repo root");
    let genesis_doc: serde_json::Value =
        serde_json::from_str(&genesis_doc_text).expect("mainnet_genesis.json must be valid JSON");
    let genesis = Block::from_json(&genesis_doc["genesis"]).expect("real mainnet genesis must parse");

    let mut chain = Blockchain::new(genesis.clone(), params.clone()).expect("genesis must be valid on its own");

    let store_text = fs::read_to_string(&chain_store_path).expect("chain store file must be readable");
    let store_doc: serde_json::Value = serde_json::from_str(&store_text).expect("chain store must be valid JSON");
    let stored_blocks = store_doc["blocks"].as_array().expect("chain store must have a `blocks` array");

    let stored_genesis = Block::from_json(&stored_blocks[0]).expect("stored genesis must parse");
    assert_eq!(
        stored_genesis.block_hash().unwrap(),
        genesis.block_hash().unwrap(),
        "chain store's genesis does not match network/mainnet_genesis.json -- wrong file"
    );

    let mut total_coinbase_issuance: u64 = 0;
    let mut total_fees: i128 = 0;
    for bd in stored_blocks {
        let block = Block::from_json(bd).expect("every stored block must parse");
        let height = bd["height"].as_u64().expect("block must have a height");
        if height > 0 {
            // Fees must be read from the UTXO set as it stood *before* this
            // block is accepted (accept_block removes the spent entries).
            for tx in &block.txs[1..] {
                let total_in: i128 = tx
                    .inputs
                    .iter()
                    .map(|ti| chain.utxo.get(&ti.prev_txid, ti.prev_index).expect("input must be a real unspent UTXO at this point").value as i128)
                    .sum();
                let total_out: i128 = tx.outputs.iter().map(|o| o.value as i128).sum();
                total_fees += total_in - total_out;
            }
            let result = chain.accept_block(block.clone());
            assert!(
                result.is_ok(),
                "block at height {height} failed real consensus validation: {result:?}"
            );
        }
        total_coinbase_issuance = total_coinbase_issuance.saturating_add(block.txs[0].total_output_value());
    }

    let total_utxo_value: u64 = chain
        .utxo
        .snapshot()
        .values()
        .map(|entry| entry.value)
        .fold(0u64, |acc, v| acc.saturating_add(v));
    let pure_emission = (total_coinbase_issuance as i128) - total_fees;

    println!(
        "{{\"tip_height\": {}, \"tip_hash\": \"{}\", \"total_coinbase_issuance_base_units\": {}, \"total_fees_collected_base_units\": {}, \"pure_emission_base_units\": {}, \"total_utxo_value_base_units\": {}, \"pure_emission_equals_utxo_value\": {}}}",
        chain.tip_height(),
        chain.tip_hash(),
        total_coinbase_issuance,
        total_fees,
        pure_emission,
        total_utxo_value,
        pure_emission == total_utxo_value as i128,
    );

    assert_eq!(
        pure_emission, total_utxo_value as i128,
        "independent Rust reconciliation found a supply mismatch: (issuance - fees) != UTXO value"
    );
}
