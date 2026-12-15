//! SixCoin's consensus-critical core, ported from the `sixcoin` Python
//! package: canonical hashing, transactions, blocks, the UTXO set, the
//! chainstate/reorg engine, the mempool and a miner. Every hash-affecting
//! piece here must match the Python reference byte-for-byte -- see each
//! module's tests, several of which check against real, already-published
//! values from the live mainnet chain rather than only against each other.

pub mod block;
pub mod canonical;
pub mod chainstate;
pub mod mempool;
pub mod miner;
pub mod params;
pub mod tx;
pub mod utxo;
