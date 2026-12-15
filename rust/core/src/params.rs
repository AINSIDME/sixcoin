//! Consensus parameters, ported from `sixcoin/params.py`.
//!
//! Python mutates module globals via `apply_network_profile`; Rust has no
//! equivalent ambient mutable state (and consensus code shouldn't want one),
//! so every profile here is an explicit, immutable [`Params`] value passed
//! to whatever needs it -- `Blockchain::new(genesis, Params::mainnet())`
//! instead of a prior call to switch a global.

use num_bigint::BigUint;
use num_traits::One;

pub const COIN: u64 = 100_000_000;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Params {
    pub network_magic: &'static str,
    pub genesis_timestamp: u64,
    pub initial_subsidy: u64,
    pub halving_interval: u64,
    pub target_block_time_seconds: u64,
    pub retarget_interval: u64,
    pub max_retarget_factor: u64,
    pub initial_difficulty_bits: u32,
    pub min_difficulty_bits: u32,
    pub max_difficulty_bits: u32,
    pub coinbase_maturity: u64,
    pub address_version_byte: u8,
    pub max_block_txs: usize,
    pub max_tx_size_bytes: usize,
    pub max_block_size_bytes: usize,
    pub mempool_max_txs: usize,
    pub require_hybrid_pq: bool,
}

impl Params {
    pub fn local_dev() -> Self {
        Self {
            network_magic: "sixcoin-local-testnet-1",
            genesis_timestamp: 1_700_000_000,
            initial_subsidy: 50 * COIN,
            halving_interval: 150,
            target_block_time_seconds: 2,
            retarget_interval: 10,
            max_retarget_factor: 4,
            initial_difficulty_bits: 16,
            min_difficulty_bits: 8,
            max_difficulty_bits: 256,
            coinbase_maturity: 10,
            address_version_byte: 0x3F,
            max_block_txs: 2000,
            max_tx_size_bytes: 100_000,
            max_block_size_bytes: 2_000_000,
            mempool_max_txs: 10_000,
            require_hybrid_pq: false,
        }
    }

    pub fn testnet_v1() -> Self {
        Self {
            network_magic: "sixcoin-testnet-v1",
            genesis_timestamp: 1_797_120_000,
            initial_subsidy: 50 * COIN,
            halving_interval: 1000,
            target_block_time_seconds: 20,
            retarget_interval: 10,
            initial_difficulty_bits: 21,
            coinbase_maturity: 10,
            address_version_byte: 0x7A,
            ..Self::local_dev()
        }
    }

    pub fn mainnet() -> Self {
        Self {
            network_magic: "sixcoin-mainnet",
            genesis_timestamp: 1_797_120_000,
            initial_subsidy: 50 * COIN,
            halving_interval: 210_000,
            target_block_time_seconds: 600,
            retarget_interval: 2016,
            initial_difficulty_bits: 21,
            coinbase_maturity: 100,
            address_version_byte: 0x1E,
            ..Self::local_dev()
        }
    }

    pub fn by_name(name: &str) -> Option<Self> {
        match name {
            "local-dev" => Some(Self::local_dev()),
            "testnet-v1" => Some(Self::testnet_v1()),
            "mainnet" => Some(Self::mainnet()),
            _ => None,
        }
    }

    pub fn target_from_bits(&self, bits: u32) -> BigUint {
        let bits = bits.clamp(self.min_difficulty_bits, self.max_difficulty_bits);
        if bits >= 256 {
            return BigUint::from(0u32);
        }
        (BigUint::one() << ((256 - bits) as usize)) - BigUint::one()
    }

    pub fn subsidy_at_height(&self, height: u64) -> u64 {
        let halvings = height / self.halving_interval;
        if halvings >= 64 {
            return 0;
        }
        self.initial_subsidy >> halvings
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn target_from_bits_matches_python_formula() {
        // target_from_bits(bits) = 2**(256-bits) - 1, clamped to [MIN,MAX] bits first.
        let p = Params::mainnet();
        let t21 = p.target_from_bits(21);
        let expected: BigUint = (BigUint::one() << 235usize) - BigUint::one();
        assert_eq!(t21, expected);
    }

    #[test]
    fn subsidy_halves_on_schedule() {
        let p = Params::mainnet();
        assert_eq!(p.subsidy_at_height(0), 50 * COIN);
        assert_eq!(p.subsidy_at_height(210_000), 25 * COIN);
        assert_eq!(p.subsidy_at_height(420_000), 12 * COIN + 50_000_000);
    }
}
