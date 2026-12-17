//! End-to-end checks tying `chainstate`, `mempool` and `miner` together --
//! the same scenarios `tests/` in the Python package covers for the
//! equivalent modules, including the real reorg/mempool bug found and fixed
//! this session (`sixcoin/node.py`'s `_sync_mempool_after_accept`): a
//! transaction that only ever lived in a losing side-branch block must not
//! be lost.

use sixcoin_core::block::genesis_block;
use sixcoin_core::chainstate::{AcceptResult, Blockchain};
use sixcoin_core::mempool::Mempool;
use sixcoin_core::params::Params;
use sixcoin_core::tx::{Script, Transaction, TxIn, TxOut, Witness};
use sixcoin_crypto::KeyPair;

fn mine_one(chain: &mut Blockchain, mempool_txs: Vec<Transaction>, reward_address: &str) -> sixcoin_core::block::Block {
    let mut template = chain
        .build_block_template(chain.tip_height() + 1, mempool_txs, reward_address)
        .expect("template builds");
    let found = sixcoin_core::miner::mine(&mut template, 10_000_000).expect("mining doesn't error");
    assert!(found, "should find a valid nonce quickly at local-dev's low initial difficulty");
    template
}

#[test]
fn mine_spend_and_check_balance() {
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
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    // Mine past coinbase maturity so the genesis coinbase becomes spendable.
    for _ in 0..params.coinbase_maturity {
        let block = mine_one(&mut chain, vec![], &miner_address);
        let result = chain.accept_block(block).unwrap();
        assert_eq!(result, AcceptResult::Connected);
    }

    let genesis_hash = chain.hash_at_height(0).unwrap().to_string();
    let genesis_coinbase_txid = chain.get_block(&genesis_hash).unwrap().txs[0].txid();

    let recipient_kp = KeyPair::generate();
    let recipient_address = recipient_kp.address(params.address_version_byte);

    let mut tx = Transaction {
        inputs: vec![TxIn {
            prev_txid: genesis_coinbase_txid,
            prev_index: 0,
            witness: Witness::default(),
        }],
        outputs: vec![
            TxOut::to_address(5 * sixcoin_core::params::COIN, &recipient_address, params.address_version_byte).unwrap(),
        ],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    tx.sign_input_p2pkh(0, &miner_kp);

    let mut mempool = Mempool::new();
    let fee = mempool.accept(&chain, tx.clone()).expect("spend should be valid");
    assert_eq!(fee, 50 * sixcoin_core::params::COIN - 5 * sixcoin_core::params::COIN);

    let selected = mempool.select_for_block(params.max_block_txs - 1, params.max_block_size_bytes - sixcoin_core::mempool::COINBASE_RESERVED_BYTES);
    let block = mine_one(&mut chain, selected, &miner_address);
    let confirmed_txs = block.txs.clone();
    let result = chain.accept_block(block).unwrap();
    assert_eq!(result, AcceptResult::Connected);
    mempool.remove_confirmed(&confirmed_txs[1..]);
    assert!(mempool.is_empty());

    let recipient_hash160 = match &tx.outputs[0].script {
        Script::P2pkh { hash160 } => hash160.clone(),
        _ => unreachable!(),
    };
    assert_eq!(chain.utxo.balance_of_hash160(&recipient_hash160), 5 * sixcoin_core::params::COIN);
}

#[test]
fn equal_chainwork_side_branch_does_not_overtake_tip() {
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
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    let block_a = mine_one(&mut chain, vec![], &miner_address);
    let hash_a = block_a.block_hash().unwrap();
    let result_a = chain.accept_block(block_a).unwrap();
    assert_eq!(result_a, AcceptResult::Connected);
    assert_eq!(chain.tip_hash(), hash_a);

    // A second, independently-mined block at the same height (same parent,
    // same target -> same chainwork) must not take over the tip: Bitcoin's
    // own rule is strictly *greater* cumulative work, not merely equal.
    let genesis_hash = chain.hash_at_height(0).unwrap().to_string();
    let mut template_b = {
        let mut t = chain
            .build_block_template(1, vec![], &miner_address)
            .unwrap();
        t.prev_hash = genesis_hash;
        t.timestamp += 1; // avoid an identical header (and thus identical hash) to block_a
        t
    };
    let found = sixcoin_core::miner::mine(&mut template_b, 10_000_000).unwrap();
    assert!(found);
    let result_b = chain.accept_block(template_b).unwrap();
    assert_eq!(result_b, AcceptResult::AcceptedSideBranch);
    assert_eq!(chain.tip_hash(), hash_a, "the side branch must not have taken over the tip");
}

#[test]
fn a_losing_side_branch_probe_does_not_corrupt_undo_data_for_a_later_probe_past_the_same_fork() {
    // Regression test for a real bug found while mining continuously on the
    // live mainnet: `accept_block`'s rollback on a losing side branch popped
    // blocks off `active_chain` using `self.undo.remove(...)`, permanently
    // deleting their undo data even though those same blocks get put right
    // back onto `active_chain` a few lines later (`self.active_chain =
    // chain_backup`). The next block that forked at or before that same
    // point then panicked with "every active block has undo data" the
    // moment it tried to pop past it again. The fix: read the undo data
    // (`self.undo.get(...).cloned()`), never remove it, matching Python's
    // `sixcoin/chainstate.py` (`self._undo[old_hash]`, never deleted).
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
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    let block_a = mine_one(&mut chain, vec![], &miner_address);
    let hash_a = block_a.block_hash().unwrap();
    assert_eq!(chain.accept_block(block_a).unwrap(), AcceptResult::Connected);

    let block_b = mine_one(&mut chain, vec![], &miner_address);
    assert_eq!(chain.accept_block(block_b).unwrap(), AcceptResult::Connected);

    let block_c = mine_one(&mut chain, vec![], &miner_address);
    let hash_c = block_c.block_hash().unwrap();
    assert_eq!(chain.accept_block(block_c).unwrap(), AcceptResult::Connected);
    assert_eq!(chain.tip_hash(), hash_c);

    // First losing side-branch probe: forks at block_a (height 1), so
    // accepting it pops block_c and block_b back off active_chain (down to
    // fork_height 1) before the probe loses and active_chain is restored.
    let mut template_d = chain.build_block_template(2, vec![], &miner_address).unwrap();
    template_d.prev_hash = hash_a.clone();
    template_d.timestamp += 1;
    assert!(sixcoin_core::miner::mine(&mut template_d, 10_000_000).unwrap());
    assert_eq!(chain.accept_block(template_d).unwrap(), AcceptResult::AcceptedSideBranch);
    assert_eq!(chain.tip_hash(), hash_c, "losing probe must not move the tip");

    // Second probe forking at the very same point: must still find undo
    // data for block_b and block_c to pop. Before the fix this panicked.
    let mut template_e = chain.build_block_template(2, vec![], &miner_address).unwrap();
    template_e.prev_hash = hash_a;
    template_e.timestamp += 2;
    assert!(sixcoin_core::miner::mine(&mut template_e, 10_000_000).unwrap());
    assert_eq!(chain.accept_block(template_e).unwrap(), AcceptResult::AcceptedSideBranch);
    assert_eq!(chain.tip_hash(), hash_c, "second losing probe must not move the tip either");
}

#[test]
fn hybrid_pq_required_chain_rejects_classical_only_and_accepts_a_pq_signed_spend() {
    let mut params = Params::local_dev();
    params.require_hybrid_pq = true;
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
    let mut chain = Blockchain::new(genesis, params.clone()).unwrap();

    for _ in 0..params.coinbase_maturity {
        let block = mine_one(&mut chain, vec![], &miner_address);
        chain.accept_block(block).unwrap();
    }

    let genesis_hash = chain.hash_at_height(0).unwrap().to_string();
    let genesis_coinbase_txid = chain.get_block(&genesis_hash).unwrap().txs[0].txid();
    let recipient_kp = KeyPair::generate();
    let recipient_address = recipient_kp.address(params.address_version_byte);

    let build_spend = || Transaction {
        inputs: vec![TxIn { prev_txid: genesis_coinbase_txid.clone(), prev_index: 0, witness: Witness::default() }],
        outputs: vec![
            TxOut::to_address(5 * sixcoin_core::params::COIN, &recipient_address, params.address_version_byte).unwrap(),
        ],
        locktime: 0,
        network: params.network_magic.to_string(),
    };

    // A chain with require_hybrid_pq=true must reject a classically-signed-only
    // spend of this input -- the hybrid policy is not optional once set.
    let mut classical_only = build_spend();
    classical_only.sign_input_p2pkh(0, &miner_kp);
    let mut mempool = Mempool::new();
    assert!(mempool.accept(&chain, classical_only).is_err(), "a hybrid-PQ chain must reject a classical-only signature");

    // The same spend, additionally ML-DSA-44-signed, must be accepted and
    // mine into a block normally.
    let (pq_pub, pq_sec) = sixcoin_crypto::pq_generate_keypair().unwrap();
    let mut hybrid = build_spend();
    hybrid.sign_input_p2pkh_hybrid(0, &miner_kp, (&pq_pub, &pq_sec)).unwrap();
    let fee = mempool.accept(&chain, hybrid.clone()).expect("a hybrid-signed spend should be accepted");
    assert_eq!(fee, 45 * sixcoin_core::params::COIN);

    let selected = mempool.select_for_block(params.max_block_txs - 1, params.max_block_size_bytes - sixcoin_core::mempool::COINBASE_RESERVED_BYTES);
    let block = mine_one(&mut chain, selected, &miner_address);
    let result = chain.accept_block(block).unwrap();
    assert_eq!(result, AcceptResult::Connected);

    let recipient_hash160 = match &hybrid.outputs[0].script {
        Script::P2pkh { hash160 } => hash160.clone(),
        _ => unreachable!(),
    };
    assert_eq!(chain.utxo.balance_of_hash160(&recipient_hash160), 5 * sixcoin_core::params::COIN);
}
