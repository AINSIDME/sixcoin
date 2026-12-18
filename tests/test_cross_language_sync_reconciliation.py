"""Finding #22 follow-up requirements: "cross-language compatibility,"
and the two explicitly-named scenarios "Python-to-Rust synchronization"
and "Rust-to-Python synchronization." Every other finding-#22 test this
session added (tests/test_security_audit.py,
rust/node/tests/security_audit_sync_reconciliation.rs) proves the
mechanism works within one language, against either a real peer of the
same language or a hand-rolled stand-in. This is the one test that
actually puts a real Python sixcoin.node.Node and a real, independently
compiled Rust sixcoin-node binary on the same TCP wire, in both
directions, and confirms mined blocks on either side reach the other
through this session's new sync_reconcile_loop (or the pre-existing
hello/inv_block paths it sits alongside -- this test does not try to
isolate which path carried any given block; see
test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout
and the Rust security_audit_sync_reconciliation.rs test for that
isolation, each done within a single language).

Skipped if the Rust node binary hasn't been built -- this is the first
Python test with that dependency; run `cargo build -p sixcoin-node`
(release or debug; this test accepts either) before expecting it to run.
"""
from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node

REPO_ROOT = Path(__file__).resolve().parent.parent


def _find_rust_binary() -> Path | None:
    for profile in ("release", "debug"):
        candidate = REPO_ROOT / "rust" / "target" / profile / ("sixcoin-node.exe" if sys.platform == "win32" else "sixcoin-node")
        if candidate.exists():
            return candidate
    return None


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _rpc_get(port: int, path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    assert resp.status == 200, data
    return data


def _rpc_post(port: int, path: str, payload: dict) -> dict:
    body = json.dumps(payload).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=body, headers={"Content-Length": str(len(body))})
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    assert resp.status == 200, data
    return data


def _wait_until(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def rust_binary():
    binary = _find_rust_binary()
    if binary is None:
        pytest.skip("Rust node binary not built -- run `cargo build -p sixcoin-node` first")
    return binary


def test_python_and_rust_nodes_converge_on_blocks_mined_by_either_side(rust_binary, tmp_path):
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(10)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    genesis_path = tmp_path / "genesis.json"
    genesis_path.write_text(json.dumps({"genesis": genesis.to_dict(), "network_profile": "local-dev"}))

    py_port = _free_port()
    py_node = Node("127.0.0.1", py_port, genesis, name="py")
    py_node.start()

    rust_p2p_port = _free_port()
    rust_rpc_port = _free_port()
    rust_proc = subprocess.Popen(
        [str(rust_binary), "node",
         "--host", "127.0.0.1", "--port", str(rust_p2p_port),
         "--rpc-host", "127.0.0.1", "--rpc-port", str(rust_rpc_port),
         "--genesis", str(genesis_path),
         "--peers", f"127.0.0.1:{py_port}",
         "--name", "rust", "--network-profile", "local-dev"],
        cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        assert _wait_until(lambda: any(p.alive for p in py_node.p2p.peers) or _rust_connected(rust_rpc_port), timeout=10.0), \
            "Rust node never connected to the Python node"

        # --- Python-to-Rust: Python mines, Rust must converge -----------
        mined = py_node.mine_blocks(5, kp.address)
        assert len(mined) == 5
        assert _wait_until(lambda: _rust_tip_height(rust_rpc_port) == py_node.chain.tip_height), \
            f"Rust node never caught up to Python's tip (py={py_node.chain.tip_height}, rust={_rust_tip_height(rust_rpc_port)})"
        assert _rust_tip_hash(rust_rpc_port) == py_node.chain.tip_hash, \
            "Python and Rust computed DIFFERENT tip hashes for the same blocks"

        # --- Rust-to-Python: Rust mines, Python must converge -----------
        resp = _rpc_post(rust_rpc_port, "/mine", {"blocks": 5, "address": kp.address})
        assert resp["tip_height"] == 10
        assert _wait_until(lambda: py_node.chain.tip_height == 10), \
            f"Python node never caught up to Rust's tip (py={py_node.chain.tip_height})"
        assert py_node.chain.tip_hash == _rust_tip_hash(rust_rpc_port), \
            "Python and Rust computed DIFFERENT tip hashes for the same blocks"
    finally:
        rust_proc.terminate()
        try:
            rust_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            rust_proc.kill()
        py_node.stop()


def _rust_connected(rust_rpc_port: int) -> bool:
    try:
        return _rpc_get(rust_rpc_port, "/info")["peers"] >= 1
    except (OSError, ConnectionError):
        return False


def _rust_tip_height(rust_rpc_port: int) -> int:
    return _rpc_get(rust_rpc_port, "/info")["tip_height"]


def _rust_tip_hash(rust_rpc_port: int) -> str:
    return _rpc_get(rust_rpc_port, "/info")["tip_hash"]
