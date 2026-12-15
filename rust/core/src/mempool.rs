//! Pending-transaction pool, ported from `sixcoin/mempool.py`.

use std::collections::{HashMap, HashSet};

use thiserror::Error;

use crate::chainstate::Blockchain;
use crate::tx::{SpentOutput, Transaction, TxValidationError};
use crate::utxo::Outpoint;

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
        let fee = tx.verify(
            |t, i| {
                let op = (t.to_string(), i);
                if spent_outpoints.contains(&op) {
                    return None;
                }
                let entry = utxo.get(t, i)?;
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

    pub fn select_for_block(&self, max_txs: usize) -> Vec<Transaction> {
        self.txs.values().take(max_txs).cloned().collect()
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
