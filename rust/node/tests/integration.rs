//! Real two-node, real-socket integration tests for the P2P/node layer --
//! the networking analogue of `sixcoin-wallet`'s cross-implementation
//! interop tests: these exercise the actual TCP wire protocol between two
//! independent `Node` instances, not just the in-process chainstate calls
//! `sixcoin-core`'s own integration tests cover.

use std::net::TcpListener;
use std::time::{Duration, Instant};

use sixcoin_core::block::genesis_block;
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Transaction, TxIn, TxOut, Witness};
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;

/// Binds an OS-assigned free port, drops the probe listener immediately so
/// the real `Node` can rebind it, and returns the port number.
fn free_port() -> u16 {
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

fn wait_until(mut condition: impl FnMut() -> bool, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if condition() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    condition()
}

#[test]
fn two_nodes_sync_blocks_mined_by_one_peer_via_p2p() {
    let params = Params::local_dev();
    let miner_kp = KeyPair::generate();
    let miner_address = miner_kp.address(params.address_version_byte);

    let genesis = genesis_block(
        &miner_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();

    let port_a = free_port();
    let port_b = free_port();
    let node_a = Node::new("127.0.0.1", port_a, genesis.clone(), params.clone(), Some("a".to_string()), None).unwrap();
    let node_b = Node::new("127.0.0.1", port_b, genesis, params.clone(), Some("b".to_string()), None).unwrap();
    node_a.start().unwrap();
    node_b.start().unwrap();

    let mined = node_a.mine_blocks(5, &miner_address, 10_000_000);
    assert_eq!(mined.len(), 5, "should mine 5 blocks quickly at local-dev's low initial difficulty");
    assert_eq!(node_a.tip_height(), 5);

    // node_b connects out to node_a: node_a's "hello" (best_height=5) makes
    // node_b request get_blocks, node_a serves them, node_b validates and
    // connects each one through the exact same accept_block() path it would
    // use for a block mined locally -- nothing here is pre-trusted.
    assert!(node_b.connect_peer("127.0.0.1", port_a).is_some());

    let synced = wait_until(|| node_b.tip_height() == 5, Duration::from_secs(10));
    assert!(synced, "node_b should have synced to height 5 within 10s, got {}", node_b.tip_height());
    assert_eq!(node_b.tip_hash(), node_a.tip_hash());

    node_a.stop();
    node_b.stop();
}

#[test]
fn a_transaction_gossips_from_one_node_to_a_synced_peer() {
    let params = Params::local_dev();
    let miner_kp = KeyPair::generate();
    let miner_address = miner_kp.address(params.address_version_byte);

    let genesis = genesis_block(
        &miner_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();
    let genesis_coinbase_txid = genesis.txs[0].txid();

    let port_a = free_port();
    let port_b = free_port();
    let node_a = Node::new("127.0.0.1", port_a, genesis.clone(), params.clone(), Some("a".to_string()), None).unwrap();
    let node_b = Node::new("127.0.0.1", port_b, genesis, params.clone(), Some("b".to_string()), None).unwrap();
    node_a.start().unwrap();
    node_b.start().unwrap();

    // Mine past coinbase maturity on node_a so its genesis coinbase becomes
    // spendable, then bring node_b fully in sync before gossiping a tx.
    let past_maturity = params.coinbase_maturity;
    let mined = node_a.mine_blocks(past_maturity, &miner_address, 10_000_000);
    assert_eq!(mined.len() as u64, past_maturity);

    assert!(node_b.connect_peer("127.0.0.1", port_a).is_some());
    let synced = wait_until(|| node_b.tip_height() == past_maturity, Duration::from_secs(10));
    assert!(synced, "node_b should have synced before the tx gossip test proceeds");

    let recipient_kp = KeyPair::generate();
    let recipient_address = recipient_kp.address(params.address_version_byte);
    let mut tx = Transaction {
        inputs: vec![TxIn { prev_txid: genesis_coinbase_txid, prev_index: 0, witness: Witness::default() }],
        outputs: vec![TxOut::to_address(5 * sixcoin_core::params::COIN, &recipient_address, params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    tx.sign_input_p2pkh(0, &miner_kp);
    let txid = tx.txid();

    // Accepted locally on node_a (as if it arrived via node_a's own RPC),
    // then must reach node_b purely through the P2P inv_tx/get_tx/tx
    // handshake -- not anything node_b already knew about.
    node_a.accept_transaction(tx, None).expect("a spend of a matured, unspent coinbase output should be accepted");

    let gossiped = wait_until(|| node_b.mempool_has(&txid), Duration::from_secs(5));
    assert!(gossiped, "node_b's mempool should have received the exact gossiped transaction");
    assert_eq!(node_b.mempool_len(), 1);

    node_a.stop();
    node_b.stop();
}
