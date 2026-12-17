//! Pending-transaction pool, ported from `sixcoin/mempool.py`.

use std::collections::{HashMap, HashSet};

use thiserror::Error;

use crate::chainstate::Blockchain;
use crate::tx::{SpentOutput, Transaction, TxValidationError};
use crate::utxo::Outpoint;

/// Security audit finding #13 (2026-12-17) / Rust parity: see
/// `sixcoin/params.py::COINBASE_RESERVED_BYTES`'s identical comment. A
/// generous reserve for the one coinbase tx an actual mined block carries
/// (measured ~325 bytes for a typical one) -- not a tight budget, just
/// margin that address/extra-field size variation never eats into.
pub const COINBASE_RESERVED_BYTES: usize = 1024;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum MempoolRejectError {
    #[error("coinbase transactions cannot enter the mempool directly")]
    IsCoinbase,
    #[error("already in mempool")]
    AlreadyPresent,
    #[error("mempool full")]
    Full,
    #[error(transparent)]
    Invalid(#[from] TxValidationError),
    #[error("conflicts with another mempool transaction (double-spend)")]
    Conflict,
}

#[derive(Default)]
pub struct Mempool {
    pub txs: HashMap<String, Transaction>,
    spent_outpoints: HashSet<Outpoint>,
}

impl Mempool {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn len(&self) -> usize {
        self.txs.len()
    }

    pub fn is_empty(&self) -> bool {
        self.txs.is_empty()
    }

    pub fn accept(&mut self, chain: &Blockchain, tx: Transaction) -> Result<u64, MempoolRejectError> {
        if tx.is_coinbase() {
            return Err(MempoolRejectError::IsCoinbase);
        }
        let txid = tx.txid();
        if self.txs.contains_key(&txid) {
            return Err(MempoolRejectError::AlreadyPresent);
        }
        if self.txs.len() >= chain.params.mempool_max_txs {
            return Err(MempoolRejectError::Full);
        }
        let spent_outpoints = &self.spent_outpoints;
        let utxo = &chain.utxo;
        // Security audit finding #12 (2026-12-17) / Rust parity: see
        // `sixcoin/mempool.py::Mempool._lookup`'s identical fix. This
        // closure used to return whatever `utxo.get()` gave back with no
        // maturity check, unlike `chainstate.rs`'s own block-application
        // lookup (which rejects an immature coinbase output), letting a
        // tx spending a just-mined coinbase sit in the mempool as
        // "accepted" and then get selected into every mined block
        // template forever, wasting the PoW each time `accept_block`
        // rejects it for the same maturity reason -- and blocking every
        // other mempool tx queued behind it, since `select_for_block`
        // doesn't skip entries. `tip_height() + 1` matches the height the
        // next block would actually have, exactly mirroring
        // `chainstate.rs`'s own check at block-application time.
        let next_height = chain.tip_height() + 1;
        let maturity = chain.params.coinbase_maturity;
        let fee = tx.verify(
            |t, i| {
                let op = (t.to_string(), i);
                if spent_outpoints.contains(&op) {
                    return None;
                }
                let entry = utxo.get(t, i)?;
                if entry.is_coinbase && next_height.saturating_sub(entry.height) < maturity {
                    return None;
                }
                Some(SpentOutput { value: entry.value, script: entry.script.clone() })
            },
            chain.params.require_hybrid_pq,
            chain.params.network_magic,
            chain.params.max_tx_size_bytes,
        )?;
        for txin in &tx.inputs {
            if self.spent_outpoints.contains(&txin.outpoint()) {
                return Err(MempoolRejectError::Conflict);
            }
        }
        for txin in &tx.inputs {
            self.spent_outpoints.insert(txin.outpoint());
        }
        self.txs.insert(txid, tx);
        Ok(fee)
    }

    pub fn remove(&mut self, txid: &str) {
        if let Some(tx) = self.txs.remove(txid) {
            for txin in &tx.inputs {
                self.spent_outpoints.remove(&txin.outpoint());
            }
        }
    }

    pub fn remove_confirmed(&mut self, confirmed_txs: &[Transaction]) {
        for tx in confirmed_txs {
            self.remove(&tx.txid());
        }
    }

    /// Security audit finding #13 (2026-12-17) / Rust parity: see
    /// `sixcoin/mempool.py::Mempool.select_for_block`'s identical fix and
    /// `params.COINBASE_RESERVED_BYTES`'s comment there for why capping by
    /// count alone (`max_txs`) never actually bounded the assembled
    /// block's byte size -- `max_block_txs * max_tx_size_bytes` is ~100x
    /// `max_block_size_bytes`. Stops (does not skip-and-continue past) the
    /// first tx that would push the running total over `max_bytes`,
    /// keeping this a strict prefix of mempool iteration order, same as
    /// before, just also bounded by bytes.
    pub fn select_for_block(&self, max_txs: usize, max_bytes: usize) -> Vec<Transaction> {
        let mut selected = Vec::new();
        let mut total_bytes = 0usize;
        for tx in self.txs.values() {
            if selected.len() >= max_txs {
                break;
            }
            let tx_bytes = tx.serialized_size();
            if total_bytes + tx_bytes > max_bytes {
                break;
            }
            selected.push(tx.clone());
            total_bytes += tx_bytes;
        }
        selected
    }

    /// After a reorg, a mempool tx that conflicts with a newly-confirmed tx
    /// (same outpoint, different tx) must be dropped.
    pub fn reject_conflicts_with(&mut self, block_txs: &[Transaction]) {
        let mut confirmed_outpoints: HashSet<Outpoint> = HashSet::new();
        for tx in block_txs {
            for txin in &tx.inputs {
                confirmed_outpoints.insert(txin.outpoint());
            }
        }
        let to_remove: Vec<String> = self
            .txs
            .iter()
            .filter(|(_, tx)| tx.inputs.iter().any(|txin| confirmed_outpoints.contains(&txin.outpoint())))
            .map(|(txid, _)| txid.clone())
            .collect();
        for txid in to_remove {
            self.remove(&txid);
        }
    }
}
