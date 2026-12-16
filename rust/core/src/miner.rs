//! A proof-of-work miner, ported from `sixcoin/miner.py` -- but caches the
//! merkle root across nonce attempts instead of recomputing it every time
//! (safe: merkle root never depends on `nonce`), which is where almost all
//! of the real speed gain over the Python miner comes from.

use std::sync::atomic::{AtomicU64, Ordering};

use num_bigint::BigUint;

use crate::block::{Block, BlockError};

pub fn mine(template: &mut Block, max_attempts: u64) -> Result<bool, BlockError> {
    mine_with_progress(template, max_attempts, &AtomicU64::new(0))
}

/// Same as `mine`, but stores the nonce reached so far into `progress`
/// every so often (not every iteration, to keep the atomic store off the
/// hot path), so a caller on another thread can read approximate
/// hashes-tried-so-far for a live status display while this runs.
pub fn mine_with_progress(
    template: &mut Block,
    max_attempts: u64,
    progress: &AtomicU64,
) -> Result<bool, BlockError> {
    let merkle = template.merkle_root()?;
    for nonce in 0..max_attempts {
        template.nonce = nonce;
        let hash_hex = template.block_hash_with_merkle(&merkle);
        let hash_int = BigUint::parse_bytes(hash_hex.as_bytes(), 16).ok_or(BlockError::Malformed)?;
        if hash_int <= template.target {
            progress.store(nonce + 1, Ordering::Relaxed);
            return Ok(true);
        }
        if nonce & 0xFFF == 0 {
            progress.store(nonce, Ordering::Relaxed);
        }
    }
    progress.store(max_attempts, Ordering::Relaxed);
    Ok(false)
}
