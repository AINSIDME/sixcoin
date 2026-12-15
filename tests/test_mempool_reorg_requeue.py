"""Regression test for a real bug found while running continuous_mine.py
against a live local node (2026-12-14/15): two competing blocks at the same
height, mined because two concurrent /mine calls raced each other, could
both be accepted into the chain -- one becoming the active tip, the other
only a recorded side branch. The old code called
Mempool.remove_confirmed()/reject_conflicts_with() for *every* accepted
block unconditionally, including one that only became a side branch (never
applied to the live UTXO set) -- silently dropping that block's
transactions from the mempool even though they were never actually
confirmed. The dropped transaction's inputs were never double-spent (they
remained unspent, since the side branch's effects were never applied), so
nothing was lost from a balance's perspective, but the transaction itself
vanished: it would never confirm unless someone noticed and resubmitted it.

This exercises the real Node-level code path (Node._sync_mempool_after_accept,
called from Node._try_accept_block / Node.mine_blocks), not the lower-level
Blockchain/Mempool objects directly -- the bug lived entirely in how node.py
glued those two together, not in either of them alone.
"""
from __future__ import annotations

import socket

from sixcoin import crypto, miner, params
from sixcoin.block import Block, genesis_block
from sixcoin.node import Node
from sixcoin.transaction import Transaction
from sixcoin.wallet import StoredKey, Wallet, approve_and_sign, prepare_send

from .helpers import TEST_DIFFICULTY_BITS


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _new_node(genesis) -> Node:
    # Deliberately never call .start(): this test drives the node directly
    # (_try_accept_block, mine_blocks, accept_transaction), so no real
    # socket needs to be open.
    return Node("127.0.0.1", _free_port(), genesis, name="n")


def test_losing_side_branch_does_not_drop_its_tx_from_the_mempool(tmp_path):
    params.apply_network_profile("local-dev")
    miner_kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(miner_kp.address, target, params.GENESIS_TIMESTAMP)
    node = _new_node(genesis)

    node.mine_blocks(params.COINBASE_MATURITY + 1, miner_kp.address)

    recipient_kp = crypto.KeyPair.generate()
    h160 = crypto.address_to_hash160(miner_kp.address).hex()
    from sixcoin.wallet import SpendableUTXO
    utxos = [
        SpendableUTXO(txid, idx, entry.value, miner_kp.address)
        for (txid, idx), entry in node.chain.utxo.snapshot().items()
        if entry.script.get("type") == "p2pkh" and entry.script.get("hash160") == h160
        and not (entry.is_coinbase and (node.chain.tip_height - entry.height) < params.COINBASE_MATURITY)
    ]
    w = Wallet(str(tmp_path / "wallet.json"))
    w.keys.append(StoredKey(label="k", secret_hex=miner_kp.secret_hex))
    request = prepare_send(utxos, recipient_kp.address, amount=5 * params.COIN, fee=0,
                            change_address=miner_kp.address)
    tx = approve_and_sign(request, w)
    node.accept_transaction(tx)
    assert tx.txid() in node.mempool.txs

    fork_hash = node.chain.tip_hash
    fork_record = node.chain.blocks[fork_hash]

    # Block A: extends the tip, deliberately WITHOUT the pending tx.
    template_a = node.chain.build_block_template(fork_record.height + 1, [], miner_kp.address)
    block_a = miner.mine(template_a)
    assert block_a is not None
    assert node._try_accept_block(block_a, None) is None or True  # return value is None either way
    assert node.chain.tip_hash == block_a.block_hash()
    assert node.chain.active_chain[-1] == block_a.block_hash()

    # Block B: a sibling of A at the same height and same fork point, WITH
    # the pending tx -- built by hand (not build_block_template, which would
    # now build on top of A) to reproduce two blocks racing for one height.
    other_addr = crypto.KeyPair.generate().address
    target_b = node.chain.next_target(fork_record)
    coinbase_b = Transaction.new_coinbase(fork_record.height + 1, other_addr,
                                           params.subsidy_at_height(fork_record.height + 1))
    block_b = Block(height=fork_record.height + 1, prev_hash=fork_hash,
                     timestamp=fork_record.block.timestamp + 1, target=target_b, nonce=0,
                     txs=[coinbase_b, tx])
    block_b = miner.mine(block_b)
    assert block_b is not None

    node._try_accept_block(block_b, None)

    # B must not have become the active tip (same chainwork as A -> tie ->
    # recorded as a side branch only), and -- the actual bug -- its tx must
    # still be sitting in the mempool, not silently dropped.
    assert node.chain.tip_hash == block_a.block_hash(), "B must not have won the tie"
    assert tx.txid() in node.mempool.txs, (
        "the tx from the losing side-branch block was dropped from the mempool "
        "even though it was never actually confirmed on the active chain"
    )

    # And it must still be mineable for real afterward: nothing about it was
    # corrupted by having briefly sat inside a block that got sidelined.
    mined = node.mine_blocks(1, miner_kp.address)
    assert len(mined) == 1
    assert tx.txid() not in node.mempool.txs, "now actually confirmed, so it should leave the mempool"
    recipient_h160 = crypto.address_to_hash160(recipient_kp.address).hex()
    recipient_balance = sum(
        entry.value for (_, _), entry in node.chain.utxo.snapshot().items()
        if entry.script.get("hash160") == recipient_h160
    )
    assert recipient_balance == 5 * params.COIN
