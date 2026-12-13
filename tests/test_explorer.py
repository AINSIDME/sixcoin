"""The read-only explorer (scripts/explorer.py): structurally read-only
(no POST handler exists at all), and renders real data read from a real
running node's RPC -- tip height, a mined block's contents, and an
address's balance.
"""
from __future__ import annotations

import importlib.util
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.mempool import Mempool
from sixcoin.node import Node
from sixcoin.rpc import run_rpc_server
from sixcoin.wallet import StoredKey, Wallet, approve_and_sign, prepare_send

from .helpers import TEST_DIFFICULTY_BITS, mature_utxos, mine_n

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("sixcoin_explorer", SCRIPTS / "explorer.py")
explorer = importlib.util.module_from_spec(spec)
sys.modules["sixcoin_explorer"] = explorer
spec.loader.exec_module(explorer)


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_explorer_handler_has_no_write_endpoint():
    handler_cls = explorer.make_handler("http://127.0.0.1:1")  # port unused for this structural check
    assert not hasattr(handler_cls, "do_POST")
    assert not hasattr(handler_cls, "do_PUT")
    assert not hasattr(handler_cls, "do_DELETE")


@pytest.fixture
def running_node_and_explorer(tmp_path):
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="explorer-test-node")
    rpc_port = _free_port()
    rpc_server = run_rpc_server(node, "127.0.0.1", rpc_port)
    rpc_base = f"http://127.0.0.1:{rpc_port}"

    mempool = Mempool(node.chain)
    node.mempool = mempool
    mine_n(node.chain, node.mempool, params.COINBASE_MATURITY + 1, kp.address)

    recipient = crypto.KeyPair.generate()
    utxos = mature_utxos(node.chain, kp.address)
    w = Wallet(str(tmp_path / "wallet.json"))
    w.keys.append(StoredKey(label="k", secret_hex=kp.secret_hex))
    request = prepare_send(utxos, recipient.address, amount=3 * params.COIN, fee=0, change_address=kp.address)
    tx = approve_and_sign(request, w)
    node.mempool.accept(tx)
    mine_n(node.chain, node.mempool, 1, kp.address)

    explorer_port = _free_port()
    explorer_server = explorer.run_explorer(rpc_base, "127.0.0.1", explorer_port)
    try:
        yield f"http://127.0.0.1:{explorer_port}", recipient.address, node
    finally:
        explorer_server.shutdown()
        rpc_server.shutdown()


def test_explorer_index_shows_tip_and_network_profile(running_node_and_explorer):
    explorer_base, _, node = running_node_and_explorer
    with urllib.request.urlopen(f"{explorer_base}/") as r:
        body = r.read().decode()
    assert f"tip height: <b>{node.chain.tip_height}</b>" in body
    assert params.ACTIVE_NETWORK_PROFILE in body


def test_explorer_block_page_shows_coinbase_and_tx(running_node_and_explorer):
    explorer_base, _, node = running_node_and_explorer
    with urllib.request.urlopen(f"{explorer_base}/block?height={node.chain.tip_height}") as r:
        body = r.read().decode()
    assert f"height {node.chain.tip_height}" in body
    assert "2 output(s)" in body or "1 output(s)" in body  # the deposit tx (plus change) or coinbase alone


def test_explorer_address_page_shows_correct_balance(running_node_and_explorer):
    explorer_base, recipient_address, node = running_node_and_explorer
    hash160 = crypto.address_to_hash160(recipient_address).hex()
    with urllib.request.urlopen(f"{explorer_base}/address?hash160={hash160}") as r:
        body = r.read().decode()
    expected_balance = node.chain.utxo.balance_of_address(hash160)
    assert f"{expected_balance / params.COIN:.8f} coins" in body
    assert expected_balance == 3 * params.COIN
