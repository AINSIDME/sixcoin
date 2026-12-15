//! Networking, orchestration and RPC for a SixCoin node -- the P2P gossip
//! layer, the `Node` that ties it to `sixcoin-core`'s chainstate/mempool,
//! and the local-only HTTP control-plane API. See `src/main.rs` for the
//! CLI binary built on top of this.

pub mod node;
pub mod p2p;
pub mod rpc;
