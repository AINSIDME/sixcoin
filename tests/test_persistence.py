"""Chain persistence: a node must recover its full state -- including
balances -- after being stopped and restarted, by replaying the stored
blocks through ordinary consensus validation (never trusting the file
blindly)."""
from __future__ import annotations

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node

from .helpers import TEST_DIFFICULTY_BITS


def _free_port() -> int:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_restarted_node_recovers_balance_from_chain_store(tmp_path):
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    store = str(tmp_path / "chain.json")
    hash160 = crypto.address_to_hash160(kp.address).hex()

    node1 = Node("127.0.0.1", _free_port(), genesis, chain_store=store)
    node1.mine_blocks(5, kp.address)
    balance_before = node1.chain.utxo.balance_of_address(hash160)
    tip_before = node1.chain.tip_height
    assert balance_before > 0

    # Simulate a restart: a brand-new Node built from the same genesis,
    # pointed at the same chain_store, with no in-memory state shared.
    node2 = Node("127.0.0.1", _free_port(), genesis, chain_store=store)
    loaded = node2.load_chain_store()

    assert loaded == tip_before  # every non-genesis block was replayed
    assert node2.chain.tip_height == tip_before
    assert node2.chain.utxo.balance_of_address(hash160) == balance_before


def test_chain_store_survives_further_mining_after_reload(tmp_path):
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    store = str(tmp_path / "chain.json")
    hash160 = crypto.address_to_hash160(kp.address).hex()

    node1 = Node("127.0.0.1", _free_port(), genesis, chain_store=store)
    node1.mine_blocks(3, kp.address)

    node2 = Node("127.0.0.1", _free_port(), genesis, chain_store=store)
    node2.load_chain_store()
    node2.mine_blocks(2, kp.address)  # continues past where node1 left off

    node3 = Node("127.0.0.1", _free_port(), genesis, chain_store=store)
    loaded = node3.load_chain_store()

    assert loaded == 5
    assert node3.chain.tip_height == 5
    assert node3.chain.utxo.balance_of_address(hash160) == node2.chain.utxo.balance_of_address(hash160)
