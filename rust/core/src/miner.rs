//! A proof-of-work miner, ported from `sixcoin/miner.py` -- but caches the
//! merkle root across nonce attempts instead of recomputing it every time
//! (safe: merkle root never depends on `nonce`), which is where almost all
//! of the real speed gain over the Python miner comes from.

use num_bigint::BigUint;

use crate::block::{Block, BlockError};

pub fn mine(template: &mut Block, max_attempts: u64) -> Result<bool, BlockError> {
    let merkle = template.merkle_root()?;
    for nonce in 0..max_attempts {
        template.nonce = nonce;
        let hash_hex = template.block_hash_with_merkle(&merkle);
        let hash_int = BigUint::parse_bytes(hash_hex.as_bytes(), 16).ok_or(BlockError::Malformed)?;
        if hash_int <= template.target {
            return Ok(true);
        }
    }
    Ok(false)
}
