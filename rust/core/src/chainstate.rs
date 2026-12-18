//! The consensus engine: block validation, the active chain, and reorgs.
//! Ported from `sixcoin/chainstate.py`.
//!
//! Fork choice follows Bitcoin's rule exactly: the active chain is whichever
//! valid chain has the greatest cumulative proof-of-work ("chainwork"), not
//! whichever chain is longest or arrived first.

use std::collections::{HashMap, HashSet};
use std::time::{SystemTime, UNIX_EPOCH};

use num_bigint::BigUint;
use thiserror::Error;

use crate::block::{Block, BlockError};
use crate::params::Params;
use crate::tx::{SpentOutput, Transaction, TxValidationError};
use crate::utxo::{Outpoint, UtxoEntry, UtxoSet};

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ConsensusError {
    #[error("bad-height")]
    BadHeight,
    #[error("bad-prevhash")]
    BadPrevHash,
    #[error("first-tx-not-coinbase")]
    FirstTxNotCoinbase,
    #[error("multiple-coinbase")]
    MultipleCoinbase,
    #[error("duplicate-txid-in-block")]
    DuplicateTxid,
    #[error("too-many-txs")]
    TooManyTxs,
    #[error("block-too-large")]
    BlockTooLarge,
    #[error("timestamp-too-old")]
    TimestampTooOld,
    #[error("timestamp-too-far-in-future")]
    TimestampTooFarInFuture,
    #[error("bad-diffbits: expected {expected}, got {got}")]
    BadDiffbits { expected: BigUint, got: BigUint },
    #[error("hash-does-not-meet-target")]
    HashDoesNotMeetTarget,
    #[error("tx {0} invalid: {1}")]
    TxInvalid(String, TxValidationError),
    #[error("bad-coinbase-value: claimed {claimed}, max allowed {max_allowed} (subsidy {subsidy} + fees {fees})")]
    BadCoinbaseValue { claimed: u64, max_allowed: u64, subsidy: u64, fees: u64 },
    #[error("fee-ceiling-overflow: an accumulated-fee or subsidy+fees computation would exceed u64::MAX; not reachable by any value legitimately issued under the real emission schedule (total circulating supply is capped far below u64::MAX), so the block is rejected rather than silently saturated -- see tests/security_audit_fee_overflow.rs")]
    FeeCeilingOverflow,
    #[error("duplicate-txid-reuses-live-output: {txid} output {index} already exists as an unspent output from an earlier block")]
    DuplicateTxidReusesLiveOutput { txid: String, index: i64 },
    #[error("block descends from a previously-rejected invalid block")]
    DescendsFromInvalid,
    #[error("orphan: unknown prev_hash")]
    Orphan,
    #[error(transparent)]
    Block(#[from] BlockError),
    #[error(transparent)]
    TxBuild(#[from] crate::tx::TxError),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AcceptResult {
    Connected,
    Reorged,
    AcceptedSideBranch,
    Duplicate,
}

#[derive(Clone)]
struct BlockUndo {
    removed: Vec<(Outpoint, UtxoEntry)>,
    added: Vec<Outpoint>,
}

struct BlockRecord {
    block: Block,
    height: u64,
    chainwork: BigUint,
}

pub struct Blockchain {
    pub params: Params,
    blocks: HashMap<String, BlockRecord>,
    pub active_chain: Vec<String>,
    pub utxo: UtxoSet,
    undo: HashMap<String, BlockUndo>,
    invalid_blocks: HashSet<String>,
}

impl Blockchain {
    pub fn new(genesis: Block, params: Params) -> Result<Self, ConsensusError> {
        let ghash = genesis.block_hash()?;
        let chainwork = genesis.chainwork();
        let mut chain = Self {
            params,
            blocks: HashMap::new(),
            active_chain: vec![ghash.clone()],
            utxo: UtxoSet::new(),
            undo: HashMap::new(),
            invalid_blocks: HashSet::new(),
        };
        let coinbase = &genesis.txs[0];
        let cb_txid = coinbase.txid();
        let mut added = Vec::new();
        for (idx, txout) in coinbase.outputs.iter().enumerate() {
            chain.utxo.add(&cb_txid, idx as i64, txout, 0, true);
            added.push((cb_txid.clone(), idx as i64));
        }
        chain.blocks.insert(
            ghash.clone(),
            BlockRecord { block: genesis, height: 0, chainwork },
        );
        chain.undo.insert(ghash, BlockUndo { removed: Vec::new(), added });
        Ok(chain)
    }

    pub fn tip_hash(&self) -> &str {
        self.active_chain.last().expect("active_chain is never empty")
    }

    pub fn tip_height(&self) -> u64 {
        (self.active_chain.len() - 1) as u64
    }

    pub fn tip_block(&self) -> &Block {
        &self.blocks[self.tip_hash()].block
    }

    pub fn get_block(&self, hash: &str) -> Option<&Block> {
        self.blocks.get(hash).map(|r| &r.block)
    }

    pub fn height_of(&self, hash: &str) -> Option<u64> {
        self.blocks.get(hash).map(|r| r.height)
    }

    pub fn hash_at_height(&self, height: u64) -> Option<&str> {
        self.active_chain.get(height as usize).map(String::as_str)
    }

    fn ancestor_hash(&self, start_hash: &str, target_height: u64) -> Option<String> {
        let mut h = start_hash.to_string();
        loop {
            let rec = self.blocks.get(&h)?;
            if rec.height == target_height {
                return Some(h);
            }
            if rec.height < target_height {
                return None;
            }
            h = rec.block.prev_hash.clone();
        }
    }

    fn next_target(&self, prev_hash: &str) -> BigUint {
        let prev_record = &self.blocks[prev_hash];
        let height = prev_record.height + 1;
        if height % self.params.retarget_interval != 0 {
            return prev_record.block.target.clone();
        }
        let window_start_height = height - self.params.retarget_interval;
        let Some(start_hash) = self.ancestor_hash(prev_hash, window_start_height) else {
            return prev_record.block.target.clone();
        };
        let start_block = &self.blocks[&start_hash].block;
        let actual_timespan_raw = prev_record.block.timestamp as i64 - start_block.timestamp as i64;
        let expected_timespan = (self.params.retarget_interval * self.params.target_block_time_seconds) as i64;
        let factor = self.params.max_retarget_factor as i64;
        // Python: `actual_timespan or 1` -- substitute 1 only when exactly
        // zero, not for (theoretically impossible, given monotonic
        // timestamps are already enforced) negative values.
        let subst = if actual_timespan_raw == 0 { 1 } else { actual_timespan_raw };
        let clamped = (expected_timespan / factor).max((expected_timespan * factor).min(subst));
        let new_target = &prev_record.block.target * (clamped as u64) / (expected_timespan as u64);
        let max_target = self.params.target_from_bits(self.params.min_difficulty_bits);
        let min_target = self.params.target_from_bits(self.params.max_difficulty_bits);
        new_target.clamp(min_target, max_target)
    }

    fn validate_block_structure(&self, block: &Block, prev_hash: &str) -> Result<(), ConsensusError> {
        let prev_record = &self.blocks[prev_hash];
        if block.height != prev_record.height + 1 {
            return Err(ConsensusError::BadHeight);
        }
        if block.prev_hash != prev_hash {
            return Err(ConsensusError::BadPrevHash);
        }
        if block.txs.is_empty() || !block.txs[0].is_coinbase() {
            return Err(ConsensusError::FirstTxNotCoinbase);
        }
        for tx in &block.txs[1..] {
            if tx.is_coinbase() {
                return Err(ConsensusError::MultipleCoinbase);
            }
        }
        let txids: Vec<String> = block.txs.iter().map(Transaction::txid).collect();
        let unique: HashSet<&String> = txids.iter().collect();
        if unique.len() != txids.len() {
            return Err(ConsensusError::DuplicateTxid);
        }
        if block.txs.len() > self.params.max_block_txs {
            return Err(ConsensusError::TooManyTxs);
        }
        if block.serialized_size() > self.params.max_block_size_bytes {
            return Err(ConsensusError::BlockTooLarge);
        }
        if block.timestamp < prev_record.block.timestamp {
            return Err(ConsensusError::TimestampTooOld);
        }
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
        if block.timestamp > now + 7200 {
            return Err(ConsensusError::TimestampTooFarInFuture);
        }
        let expected_target = self.next_target(prev_hash);
        if block.target != expected_target {
            return Err(ConsensusError::BadDiffbits { expected: expected_target, got: block.target.clone() });
        }
        if !block.meets_pow()? {
            return Err(ConsensusError::HashDoesNotMeetTarget);
        }
        Ok(())
    }

    fn validate_and_apply_txs(&mut self, block: &Block) -> Result<BlockUndo, ConsensusError> {
        let height = block.height;
        let mut removed: Vec<(Outpoint, UtxoEntry)> = Vec::new();
        let mut added: Vec<Outpoint> = Vec::new();
        let mut spent_in_block: HashSet<Outpoint> = HashSet::new();
        let maturity = self.params.coinbase_maturity;

        let mut total_fees: u64 = 0;
        for tx in &block.txs[1..] {
            let utxo = &self.utxo;
            let spent_in_block_ref = &spent_in_block;
            let fee = tx
                .verify(
                    |txid, index| {
                        let op = (txid.to_string(), index);
                        if spent_in_block_ref.contains(&op) {
                            return None;
                        }
                        let entry = utxo.get(txid, index)?;
                        if entry.is_coinbase && height.saturating_sub(entry.height) < maturity {
                            return None;
                        }
                        Some(SpentOutput { value: entry.value, script: entry.script.clone() })
                    },
                    self.params.require_hybrid_pq,
                    self.params.network_magic,
                    self.params.max_tx_size_bytes,
                )
                .map_err(|e| ConsensusError::TxInvalid(tx.txid(), e))?;
            // Security audit finding #23 (2026-12-18, corrected): a plain
            // `+=` here wraps silently in a release build if a block's
            // total fees ever approached u64::MAX. Saturating would avoid
            // the wrap but is NOT safe at this specific site: this value
            // feeds a ceiling that `claimed` (coinbase.total_output_value(),
            // itself saturating per finding #1) is checked against below.
            // If BOTH sides of that `claimed > max_allowed` comparison
            // independently saturated to u64::MAX for different true
            // reasons/magnitudes, the comparison would read
            // `u64::MAX > u64::MAX` = false and wrongly ACCEPT a genuine
            // over-claim -- saturation on both sides of an inequality can
            // mask a real violation, since it collapses every true value
            // above u64::MAX to the same representable maximum. This exact
            // overflow is proven unreachable on any chain built only through
            // valid accept_block calls from genesis (total fees in a block
            // are bounded by total circulating supply, itself bounded by
            // max_future_supply ~= 2.1e15 base units -- about 8,800x smaller
            // than u64::MAX ~= 1.8e19), so failing closed here costs zero
            // liveness on the real chain while closing that latent masking
            // gap as defense-in-depth. See
            // tests/security_audit_fee_overflow.rs and
            // docs/MONETARY_INVARIANTS_REPORT.md.
            total_fees = match total_fees.checked_add(fee) {
                Some(v) => v,
                None => {
                    for (op, entry) in removed.into_iter().rev() {
                        self.utxo.restore_entry(op, entry);
                    }
                    for op in added {
                        self.utxo.spend(&op.0, op.1);
                    }
                    return Err(ConsensusError::FeeCeilingOverflow);
                }
            };
            for txin in &tx.inputs {
                let op = txin.outpoint();
                spent_in_block.insert(op.clone());
                let entry = self.utxo.spend(&op.0, op.1).expect("verified spendable above");
                removed.push((op, entry));
            }
            let txid = tx.txid();
            // Security audit finding #3 (2026-12-17, BIP30-style, ported
            // from sixcoin/chainstate.py): a txid depends only on a tx's own
            // content, not on the block's real height, so nothing stopped a
            // miner from replaying an existing live output's exact txid in a
            // later block -- and UtxoSet::add() unconditionally overwrites.
            // See tests/security_audit_duplicate_txid.rs.
            for idx in 0..tx.outputs.len() as i64 {
                if self.utxo.get(&txid, idx).is_some() {
                    for (op, entry) in removed.into_iter().rev() {
                        self.utxo.restore_entry(op, entry);
                    }
                    for op in added {
                        self.utxo.spend(&op.0, op.1);
                    }
                    return Err(ConsensusError::DuplicateTxidReusesLiveOutput { txid, index: idx });
                }
            }
            for (idx, txout) in tx.outputs.iter().enumerate() {
                self.utxo.add(&txid, idx as i64, txout, height, false);
                added.push((txid.clone(), idx as i64));
            }
        }

        let coinbase = &block.txs[0];
        let expected_subsidy = self.params.subsidy_at_height(height);
        let claimed = coinbase.total_output_value();
        // See the comment on the total_fees accumulation above: this
        // ceiling must fail closed on overflow, not saturate, or a
        // genuinely-overflowed `claimed` and a genuinely-overflowed
        // `max_allowed` could both collapse to u64::MAX and wrongly compare
        // equal.
        let max_allowed = match expected_subsidy.checked_add(total_fees) {
            Some(v) => v,
            None => {
                for (op, entry) in removed.into_iter().rev() {
                    self.utxo.restore_entry(op, entry);
                }
                for op in added {
                    self.utxo.spend(&op.0, op.1);
                }
                return Err(ConsensusError::FeeCeilingOverflow);
            }
        };
        if claimed > max_allowed {
            for (op, entry) in removed.into_iter().rev() {
                self.utxo.restore_entry(op, entry);
            }
            for op in added {
                self.utxo.spend(&op.0, op.1);
            }
            return Err(ConsensusError::BadCoinbaseValue {
                claimed,
                max_allowed,
                subsidy: expected_subsidy,
                fees: total_fees,
            });
        }
        let cb_txid = coinbase.txid();
        for idx in 0..coinbase.outputs.len() as i64 {
            if self.utxo.get(&cb_txid, idx).is_some() {
                for (op, entry) in removed.into_iter().rev() {
                    self.utxo.restore_entry(op, entry);
                }
                for op in added {
                    self.utxo.spend(&op.0, op.1);
                }
                return Err(ConsensusError::DuplicateTxidReusesLiveOutput { txid: cb_txid, index: idx });
            }
        }
        for (idx, txout) in coinbase.outputs.iter().enumerate() {
            self.utxo.add(&cb_txid, idx as i64, txout, height, true);
            added.push((cb_txid.clone(), idx as i64));
        }

        Ok(BlockUndo { removed, added })
    }

    fn undo_block(&mut self, undo: BlockUndo) {
        for (txid, idx) in undo.added {
            self.utxo.spend(&txid, idx);
        }
        for (op, entry) in undo.removed {
            self.utxo.restore_entry(op, entry);
        }
    }

    /// Validates `block` and stores it. See `sixcoin/chainstate.py`'s
    /// `accept_block` docstring for the full reorg/rollback discipline this
    /// mirrors exactly: every block, whether it extends the live tip or a
    /// side branch, is validated by rolling the UTXO set back to the fork
    /// point and replaying forward; if the result doesn't beat the current
    /// tip's chainwork, or validation fails partway, the live state is
    /// restored byte-for-byte from a snapshot taken before any of this
    /// began.
    pub fn accept_block(&mut self, block: Block) -> Result<AcceptResult, ConsensusError> {
        let bhash = block.block_hash()?;
        if self.blocks.contains_key(&bhash) {
            return Ok(AcceptResult::Duplicate);
        }
        if self.invalid_blocks.contains(&bhash) || self.invalid_blocks.contains(&block.prev_hash) {
            self.invalid_blocks.insert(bhash);
            return Err(ConsensusError::DescendsFromInvalid);
        }

        if !self.blocks.contains_key(&block.prev_hash) {
            return Err(ConsensusError::Orphan);
        }
        self.validate_block_structure(&block, &block.prev_hash)?;

        let active_set: HashSet<&String> = self.active_chain.iter().collect();
        let mut side_branch_prefix: Vec<String> = Vec::new();
        let mut h = block.prev_hash.clone();
        while !active_set.contains(&h) {
            side_branch_prefix.push(h.clone());
            h = self.blocks[&h].block.prev_hash.clone();
        }
        drop(active_set);
        let fork_hash = h;
        side_branch_prefix.reverse();
        let fork_height = self.blocks[&fork_hash].height;

        let snapshot = self.utxo.snapshot();
        let chain_backup = self.active_chain.clone();
        let old_tip_chainwork = self.blocks[chain_backup.last().unwrap()].chainwork.clone();

        while self.active_chain.len() as u64 - 1 > fork_height {
            let old_hash = self.active_chain.pop().unwrap();
            // Read, don't remove: a reorg attempt that doesn't end up winning
            // restores `active_chain` to `chain_backup` below, putting this
            // block back on the active chain -- its undo data must still be
            // there for a future reorg to find.
            let undo = self.undo.get(&old_hash).cloned().expect("every active block has undo data");
            self.undo_block(undo);
        }

        let prev_record_height = self.blocks[&block.prev_hash].height;
        let new_chainwork = &self.blocks[&block.prev_hash].chainwork + block.chainwork();
        self.blocks.insert(
            bhash.clone(),
            BlockRecord { block, height: prev_record_height + 1, chainwork: new_chainwork },
        );

        let mut seq: Vec<String> = side_branch_prefix;
        seq.push(bhash.clone());
        let mut failed = None;
        for seq_hash in &seq {
            let block_ref = self.blocks[seq_hash].block.clone();
            match self.validate_and_apply_txs(&block_ref) {
                Ok(undo) => {
                    self.undo.insert(seq_hash.clone(), undo);
                    self.active_chain.push(seq_hash.clone());
                }
                Err(e) => {
                    failed = Some(e);
                    break;
                }
            }
        }

        if let Some(err) = failed {
            self.utxo.restore(snapshot);
            self.active_chain = chain_backup;
            self.invalid_blocks.insert(bhash.clone());
            self.blocks.remove(&bhash);
            return Err(err);
        }

        let new_tip_chainwork = self.blocks[self.active_chain.last().unwrap()].chainwork.clone();
        if new_tip_chainwork <= old_tip_chainwork {
            self.utxo.restore(snapshot);
            self.active_chain = chain_backup;
            return Ok(AcceptResult::AcceptedSideBranch);
        }

        if fork_height == chain_backup.len() as u64 - 1 {
            Ok(AcceptResult::Connected)
        } else {
            Ok(AcceptResult::Reorged)
        }
    }

    pub fn build_block_template(&self, height: u64, mempool_txs: Vec<Transaction>, reward_address: &str) -> Result<Block, ConsensusError> {
        let tip = self.tip_hash().to_string();
        let mut total_fees: u64 = 0;
        for tx in &mempool_txs {
            let utxo = &self.utxo;
            let fee = tx
                .verify(
                    |txid, index| {
                        let entry = utxo.get(txid, index)?;
                        Some(SpentOutput { value: entry.value, script: entry.script.clone() })
                    },
                    self.params.require_hybrid_pq,
                    self.params.network_magic,
                    self.params.max_tx_size_bytes,
                )
                .map_err(|e| ConsensusError::TxInvalid(tx.txid(), e))?;
            // Security audit finding #23 (2026-12-18, corrected): fail
            // closed on overflow here too, for the same reason as the
            // matching site in _apply_block above. This mempool_txs set is
            // whatever the local node chooses to include in its own
            // candidate block, so checked_add here just means "refuse to
            // build a block whose fee total doesn't fit," which cannot
            // happen with a real wallet-spendable fee total bounded by the
            // real circulating supply.
            total_fees = total_fees.checked_add(fee).ok_or(ConsensusError::FeeCeilingOverflow)?;
        }
        let subsidy = self
            .params
            .subsidy_at_height(height)
            .checked_add(total_fees)
            .ok_or(ConsensusError::FeeCeilingOverflow)?;
        let coinbase = Transaction::new_coinbase(height, reward_address, subsidy, "", self.params.address_version_byte)?;
        let mut txs = vec![coinbase];
        txs.extend(mempool_txs);
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
        Ok(Block {
            height,
            prev_hash: tip.clone(),
            timestamp: now,
            target: self.next_target(&tip),
            nonce: 0,
            txs,
        })
    }
}
