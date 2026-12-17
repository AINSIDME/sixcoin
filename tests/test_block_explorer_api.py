"""New read-only block-explorer routes added so a public explorer page can
exist: sixcoin/rpc.py's "/tx" and "/blocks", and scripts/public_api.py's
"/api/blocks", "/api/block" and "/api/tx" (which just proxy the former,
with their own input validation, to the node's private RPC). All of this
is structurally read-only, the same way scripts/explorer.py already is:
no POST handler exists on either server.
"""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node
from sixcoin.rpc import run_rpc_server

from .helpers import TEST_DIFFICULTY_BITS

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("sixcoin_public_api", SCRIPTS / "public_api.py")
public_api = importlib.util.module_from_spec(spec)
sys.modules["sixcoin_public_api"] = public_api
spec.loader.exec_module(public_api)


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _get(base: str, path: str):
    with urllib.request.urlopen(f"{base}{path}", timeout=5) as r:
        return r.status, json.loads(r.read())


def _get_error(base: str, path: str):
    try:
        urllib.request.urlopen(f"{base}{path}", timeout=5)
        raise AssertionError(f"expected an HTTP error for {path}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


@pytest.fixture
def running_node_and_apis():
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="explorer-api-test-node")
    rpc_port = _free_port()
    rpc_server = run_rpc_server(node, "127.0.0.1", rpc_port)
    rpc_base = f"http://127.0.0.1:{rpc_port}"
    node.mine_blocks(5, kp.address)

    api_port = _free_port()
    api_server = public_api.ThreadingHTTPServer(("127.0.0.1", api_port), public_api.make_handler(rpc_base))
    import threading
    threading.Thread(target=api_server.serve_forever, daemon=True).start()
    api_base = f"http://127.0.0.1:{api_port}"
    try:
        yield rpc_base, api_base, node, kp
    finally:
        api_server.shutdown()
        rpc_server.shutdown()


def test_public_api_handler_has_no_write_endpoint():
    handler_cls = public_api.make_handler("http://127.0.0.1:1")
    assert not hasattr(handler_cls, "do_POST")
    assert not hasattr(handler_cls, "do_PUT")
    assert not hasattr(handler_cls, "do_DELETE")


# --- rpc.py: /tx -----------------------------------------------------
def test_rpc_tx_finds_a_real_coinbase_by_txid(running_node_and_apis):
    rpc_base, _, node, _ = running_node_and_apis
    block1 = node.chain.get_block(node.chain.hash_at_height(1))
    txid = block1.txs[0].txid()
    status, body = _get(rpc_base, f"/tx?txid={txid}")
    assert status == 200
    assert body["height"] == 1
    assert body["block_hash"] == node.chain.hash_at_height(1)
    assert body["tx"]["outputs"][0]["value"] == block1.txs[0].outputs[0].value


def test_rpc_tx_404s_for_an_unknown_txid(running_node_and_apis):
    rpc_base, _, _, _ = running_node_and_apis
    code, body = _get_error(rpc_base, "/tx?txid=" + "ff" * 32)
    assert code == 404


def test_rpc_tx_index_catches_up_after_more_mining(running_node_and_apis):
    rpc_base, _, node, kp = running_node_and_apis
    node.mine_blocks(3, kp.address)  # grows past the first lookup above would have indexed
    block4 = node.chain.get_block(node.chain.hash_at_height(4))
    txid = block4.txs[0].txid()
    status, body = _get(rpc_base, f"/tx?txid={txid}")
    assert status == 200
    assert body["height"] == 4


# --- rpc.py: /blocks ---------------------------------------------------
def test_rpc_blocks_returns_a_bounded_recent_summary(running_node_and_apis):
    rpc_base, _, node, _ = running_node_and_apis
    status, body = _get(rpc_base, "/blocks?count=3")
    assert status == 200
    assert body["tip_height"] == node.chain.tip_height
    heights = [b["height"] for b in body["blocks"]]
    assert heights == [5, 4, 3]  # newest first
    for b in body["blocks"]:
        assert b["n_txs"] == 1
        assert b["reward"] == params.subsidy_at_height(b["height"])


def test_rpc_blocks_rejects_non_numeric_input_cleanly(running_node_and_apis):
    rpc_base, _, _, _ = running_node_and_apis
    code, body = _get_error(rpc_base, "/blocks?from_height=notanumber")
    assert code == 400


def test_rpc_blocks_clamps_an_absurdly_negative_from_height_instead_of_hanging(running_node_and_apis):
    """Regression guard: an early draft computed range(start, start - count, -1)
    without clamping `start`, so from_height=-10**12 would have made the
    server iterate roughly a trillion times on a single request -- a
    denial-of-service via one crafted query string. Must come back fast,
    with an empty list, not hang."""
    rpc_base, _, _, _ = running_node_and_apis
    status, body = _get(rpc_base, "/blocks?from_height=-999999999999&count=5")
    assert status == 200
    assert body["blocks"] == []


# --- public_api.py: /api/blocks, /api/block, /api/tx -------------------
def test_public_api_blocks_proxies_the_rpc_route(running_node_and_apis):
    _, api_base, node, _ = running_node_and_apis
    status, body = _get(api_base, "/api/blocks?limit=2")
    assert status == 200
    assert [b["height"] for b in body["blocks"]] == [5, 4]


def test_public_api_blocks_rejects_bad_limit(running_node_and_apis):
    _, api_base, _, _ = running_node_and_apis
    code, _ = _get_error(api_base, "/api/blocks?limit=0")
    assert code == 400
    code, _ = _get_error(api_base, "/api/blocks?limit=101")
    assert code == 400
    code, _ = _get_error(api_base, "/api/blocks?limit=abc")
    assert code == 400


def test_public_api_block_by_height_and_by_hash(running_node_and_apis):
    _, api_base, node, _ = running_node_and_apis
    tip_hash = node.chain.hash_at_height(node.chain.tip_height)
    status, body = _get(api_base, f"/api/block?height={node.chain.tip_height}")
    assert status == 200 and body["hash"] == tip_hash
    status, body = _get(api_base, f"/api/block?hash={tip_hash}")
    assert status == 200 and body["block"]["height"] == node.chain.tip_height


def test_public_api_block_rejects_malformed_hash_and_height(running_node_and_apis):
    _, api_base, _, _ = running_node_and_apis
    code, _ = _get_error(api_base, "/api/block?height=notanumber")
    assert code == 400
    code, _ = _get_error(api_base, "/api/block?hash=not-hex")
    assert code == 400
    code, _ = _get_error(api_base, "/api/block")
    assert code == 400


def test_public_api_block_404s_for_a_height_past_the_tip(running_node_and_apis):
    _, api_base, node, _ = running_node_and_apis
    code, _ = _get_error(api_base, f"/api/block?height={node.chain.tip_height + 1000}")
    assert code == 404


def test_public_api_tx_finds_a_real_tx_by_txid(running_node_and_apis):
    _, api_base, node, _ = running_node_and_apis
    block1 = node.chain.get_block(node.chain.hash_at_height(1))
    txid = block1.txs[0].txid()
    status, body = _get(api_base, f"/api/tx?txid={txid}")
    assert status == 200
    assert body["height"] == 1


def test_public_api_tx_404s_for_an_unknown_txid(running_node_and_apis):
    _, api_base, _, _ = running_node_and_apis
    code, _ = _get_error(api_base, "/api/tx?txid=" + "aa" * 32)
    assert code == 404


def test_public_api_tx_rejects_malformed_txid(running_node_and_apis):
    _, api_base, _, _ = running_node_and_apis
    code, _ = _get_error(api_base, "/api/tx?txid=not-hex")
    assert code == 400
    code, _ = _get_error(api_base, "/api/tx")
    assert code == 400


def test_public_api_status_still_works_unchanged(running_node_and_apis):
    """The pre-existing /api/status route (and its ?address= extension)
    must be unaffected by do_GET's new dispatch structure."""
    _, api_base, node, kp = running_node_and_apis
    status, body = _get(api_base, "/api/status")
    assert status == 200
    assert body["tip_height"] == node.chain.tip_height

    status, body = _get(api_base, f"/api/status?address={kp.address}")
    assert status == 200
    assert "balance" in body and "spendable" in body and "utxos" in body
