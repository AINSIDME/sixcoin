//! The UTXO set, ported from `sixcoin/utxo.py`.

use std::collections::HashMap;

use crate::tx::{Script, TxOut};

pub type Outpoint = (String, i64);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UtxoEntry {
    pub value: u64,
    pub script: Script,
    pub height: u64,
    pub is_coinbase: bool,
}

#[derive(Debug, Clone, Default)]
pub struct UtxoSet {
    entries: HashMap<Outpoint, UtxoEntry>,
}

impl UtxoSet {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn get(&self, txid: &str, index: i64) -> Option<&UtxoEntry> {
        self.entries.get(&(txid.to_string(), index))
    }

    pub fn add(&mut self, txid: &str, index: i64, txout: &TxOut, height: u64, is_coinbase: bool) {
        self.entries.insert(
            (txid.to_string(), index),
            UtxoEntry {
                value: txout.value,
                script: txout.script.clone(),
                height,
                is_coinbase,
            },
        );
    }

    /// Re-inserts an entry exactly as it was (used only to undo a spend on
    /// reorg) -- mirrors Python's direct `self.utxo._entries[op] = entry`.
    pub fn restore_entry(&mut self, op: Outpoint, entry: UtxoEntry) {
        self.entries.insert(op, entry);
    }

    pub fn spend(&mut self, txid: &str, index: i64) -> Option<UtxoEntry> {
        self.entries.remove(&(txid.to_string(), index))
    }

    pub fn snapshot(&self) -> HashMap<Outpoint, UtxoEntry> {
        self.entries.clone()
    }

    pub fn restore(&mut self, snapshot: HashMap<Outpoint, UtxoEntry>) {
        self.entries = snapshot;
    }

    // "P2pkhHybrid" shares "P2pkh"'s hash160 field (see tx.rs's
    // Script::P2pkhHybrid and _p2pkh_hybrid_script's Python counterpart), so
    // it belongs to the same address for balance purposes. Without this,
    // funds sent to a genuinely PQ-bound address would confirm on-chain but
    // be invisible here -- see sixcoin/utxo.py's matching Python fix.
    pub fn balance_of_hash160(&self, hash160_hex: &str) -> u64 {
        self.entries
            .values()
            .filter_map(|e| match &e.script {
                Script::P2pkh { hash160 } if hash160 == hash160_hex => Some(e.value),
                Script::P2pkhHybrid { hash160, .. } if hash160 == hash160_hex => Some(e.value),
                _ => None,
            })
            .sum()
    }

    pub fn iter(&self) -> impl Iterator<Item = (&Outpoint, &UtxoEntry)> {
        self.entries.iter()
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}
