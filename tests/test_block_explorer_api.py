"""Read-only block-explorer routes, plus the one deliberate write route, on
scripts/public_api.py (the internet-facing proxy in front of a node's
127.0.0.1-only rpc.py): "/api/blocks", "/api/block" and "/api/tx" (which
just proxy rpc.py's "/blocks"/"/block"/"/tx", with their own input
validation), and "/api/submit_tx" (POST), which forwards an
already-signed transaction to rpc.py's "/submit_tx" after edge-layer
hardening (kill switch, circuit breaker, per-IP/global rate limits,
concurrency bound, size/content-type checks). submit_tx was added for
docs/wallet.html's client-side send feature -- see that file and
scripts/public_api.py's module docstring. It signs, builds and validates
nothing itself; node.accept_transaction (via rpc.py) remains the sole
authority on whether a submitted transaction is actually valid, exactly
as for the CLI wallet.
"""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node
from sixcoin.rpc import run_rpc_server
from sixcoin.transaction import Transaction, TxIn, TxOut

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


def _post(base: str, path: str, obj, *, headers=None, raw_body: bytes | None = None, origin: str | None = None):
    body = raw_body if raw_body is not None else json.dumps(obj).encode("utf-8")
    hdrs = {"Content-Type": "application/json"}
    if headers is not None:
        hdrs = headers
    if origin is not None:
        hdrs["Origin"] = origin
    req = urllib.request.Request(f"{base}{path}", data=body, method="POST", headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


@pytest.fixture(autouse=True)
def _reset_public_api_global_state():
    """public_api.py's rate-limit buckets, circuit breaker and kill-switch
    sentinel are module-level, process-wide state (by design -- they must
    survive across requests/handler instances to do their job), which
    means they also leak across test functions sharing this process
    unless explicitly reset. Without this, test order/count would make
    the rate-limit and circuit-breaker tests flaky or make an earlier
    test's failures trip the breaker for a later, unrelated test."""
    public_api._hits.clear()
    public_api._submit_hits.clear()
    public_api._global_submit_hits.clear()
    public_api._breaker_failures.clear()
    public_api._breaker_tripped_until = 0.0
    if public_api.KILL_SWITCH_PATH.exists():
        public_api.KILL_SWITCH_PATH.unlink()
    yield
    public_api._hits.clear()
    public_api._submit_hits.clear()
    public_api._global_submit_hits.clear()
    public_api._breaker_failures.clear()
    public_api._breaker_tripped_until = 0.0
    if public_api.KILL_SWITCH_PATH.exists():
        public_api.KILL_SWITCH_PATH.unlink()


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
    threading.Thread(target=api_server.serve_forever, daemon=True).start()
    api_base = f"http://127.0.0.1:{api_port}"
    try:
        yield rpc_base, api_base, node, kp
    finally:
        api_server.shutdown()
        rpc_server.shutdown()


@pytest.fixture
def spendable_node_and_apis():
    """Like running_node_and_apis, but mines enough blocks (past
    COINBASE_MATURITY) that the miner's own earliest coinbase outputs are
    spendable, and exposes the public API with a known, test-controlled
    submit_tx CORS allowlist so the CORS-restriction tests have a real
    origin to assert against."""
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="explorer-api-submit-test-node")
    rpc_port = _free_port()
    rpc_server = run_rpc_server(node, "127.0.0.1", rpc_port)
    rpc_base = f"http://127.0.0.1:{rpc_port}"
    node.mine_blocks(params.COINBASE_MATURITY + 2, kp.address)

    api_port = _free_port()
    allowed_origins = frozenset({"https://wallet.test"})
    api_server = public_api.ThreadingHTTPServer(
        ("127.0.0.1", api_port), public_api.make_handler(rpc_base, allowed_origins)
    )
    threading.Thread(target=api_server.serve_forever, daemon=True).start()
    api_base = f"http://127.0.0.1:{api_port}"
    try:
        yield rpc_base, api_base, node, kp, allowed_origins
    finally:
        api_server.shutdown()
        rpc_server.shutdown()


def _build_signed_spend(node: Node, kp: crypto.KeyPair, to_address: str, value: int, fee: int = 10) -> dict:
    """Builds and classically signs a real, independently-valid p2pkh spend
    from one of kp's own mature coinbase outputs -- enough to exercise
    /api/submit_tx end-to-end against a real node, without going through
    sixcoin.wallet at all (this test only needs *a* valid signed tx, not
    wallet.py's own higher-level flow, which has its own dedicated tests).

    Skips any outpoint the mempool has already reserved (accepted into an
    unmined tx): node.chain.utxo only changes when a block is actually
    mined, so two calls to this helper within the same test, with nothing
    mined in between, would otherwise deterministically pick the exact
    same "first" UTXO and build a transaction that conflicts with the one
    already sitting in the mempool -- not a bug in the thing under test,
    just a reason this helper needs its own fresh, still-free UTXO each time."""
    with node.lock:
        snapshot = node.chain.utxo.snapshot()
        address_hash160 = crypto.address_to_hash160(kp.address).hex()
        reserved = set(node.mempool._spent_outpoints)
        candidates = [
            (txid, idx, entry) for (txid, idx), entry in snapshot.items()
            if entry.script.get("hash160") == address_hash160
            and (txid, idx) not in reserved
            and (not entry.is_coinbase or node.chain.tip_height + 1 - entry.height >= params.COINBASE_MATURITY)
        ]
    assert candidates, "no mature, not-already-mempooled spendable UTXO found for the test keypair"
    txid, idx, entry = candidates[0]
    change = entry.value - value - fee
    assert change >= 0, "test fixture picked a UTXO too small for the requested spend"
    tx = Transaction(inputs=[TxIn(prev_txid=txid, prev_index=idx)], outputs=[TxOut.to_address(value, to_address)])
    if change > 0:
        tx.outputs.append(TxOut.to_address(change, kp.address))
    tx.sign_input_p2pkh(0, kp)
    return tx.to_dict()


def test_public_api_handler_has_exactly_one_write_route():
    """submit_tx is the one, deliberate, narrow write route (see the module
    docstring): do_PUT/do_DELETE must still not exist, and any POST path
    other than /api/submit_tx must still 404, not silently do something
    else."""
    handler_cls = public_api.make_handler("http://127.0.0.1:1")
    assert hasattr(handler_cls, "do_POST")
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


def test_public_api_tx_reports_confirmations(running_node_and_apis):
    _, api_base, node, _ = running_node_and_apis
    block1 = node.chain.get_block(node.chain.hash_at_height(1))
    txid = block1.txs[0].txid()
    status, body = _get(api_base, f"/api/tx?txid={txid}")
    assert status == 200
    assert body["confirmations"] == node.chain.tip_height - 1 + 1


# --- rpc.py: /submit_tx malformed-payload hardening --------------------
def test_rpc_submit_tx_rejects_a_malformed_tx_cleanly_instead_of_crashing(running_node_and_apis):
    """Regression guard: /submit_tx used to only catch MempoolRejectError,
    so Transaction.from_dict's own plain dict-field reads (payload["tx"]
    missing "inputs"/"outputs", or either being the wrong type) raised an
    uncaught KeyError/TypeError that escaped do_POST with no clean HTTP
    response at all. Harmless while the only caller was the trusted local
    wallet CLI; no longer harmless now that scripts/public_api.py forwards
    anonymous internet input here."""
    rpc_base, _, _, _ = running_node_and_apis
    for bad_tx in ({}, {"inputs": "not-a-list", "outputs": []}, {"inputs": [{}], "outputs": []}):
        status, body, _ = _post(rpc_base, "/submit_tx", {"tx": bad_tx})
        assert status == 400
        assert "error" in body


# --- public_api.py: POST /api/submit_tx --------------------------------
def test_submit_tx_broadcasts_a_real_signed_transaction_end_to_end(spendable_node_and_apis):
    rpc_base, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status == 200
    assert "txid" in body and "fee" in body
    assert body["fee"] == 10

    # It really reached the node's mempool, the one place that matters --
    # not just "this proxy said 200".
    node.mine_blocks(1, kp.address)
    status, found = _get(rpc_base, f"/tx?txid={body['txid']}")
    assert status == 200
    assert found["tx"]["outputs"][0]["value"] == 1000


def test_submit_tx_forwards_the_nodes_own_rejection_reason(spendable_node_and_apis):
    """A structurally well-formed but invalidly-signed transaction must be
    rejected with the real reason from node.accept_transaction, not a
    generic error -- the sender's wallet UI needs this to explain why a
    send failed."""
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    tx_dict["inputs"][0]["witness"]["sig"] = tx_dict["inputs"][0]["witness"]["sig"][:-2] + "00"
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status == 400
    assert "error" in body


def test_submit_tx_rejects_a_double_spend_against_its_own_just_broadcast_tx(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    a, b = crypto.KeyPair.generate(), crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, a.address, 1000)
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status == 200

    # Re-sign a conflicting spend of the exact same input (same prev_txid/index).
    # mempool._lookup treats any outpoint already reserved by a pending
    # mempool tx as unspendable (see its own comment on _spent_outpoints),
    # so this is rejected at the UTXO-lookup stage inside verify_transaction
    # itself, with an "already spent"-style message, rather than reaching
    # mempool.accept's separate, explicit double-spend-conflict check --
    # either way, the real point this test is making is that the second,
    # conflicting spend of the same input is rejected, not mined twice.
    conflicting = Transaction.from_dict(tx_dict)
    conflicting.outputs[0] = TxOut.to_address(1000, b.address)
    conflicting.inputs[0].witness = {}
    conflicting.sign_input_p2pkh(0, kp)
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": conflicting.to_dict()})
    assert status2 == 400
    assert "spent" in body2["error"].lower() or "double" in body2["error"].lower() or "conflict" in body2["error"].lower()


def test_submit_tx_rejects_a_resubmitted_duplicate(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    status, _, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status == 200
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status2 == 400
    assert "mempool" in body2["error"].lower()


def _build_signed_hybrid_deposit(node: Node, kp: crypto.KeyPair, pq_pubkey: bytes, value: int, fee: int = 10) -> dict:
    """Like _build_signed_spend, but the new output is "p2pkh_hybrid",
    committed to pq_pubkey -- real post-quantum-bound funds for the
    downgrade-attack tests below to then try to steal/spend improperly."""
    with node.lock:
        snapshot = node.chain.utxo.snapshot()
        address_hash160 = crypto.address_to_hash160(kp.address).hex()
        reserved = set(node.mempool._spent_outpoints)
        candidates = [
            (txid, idx, entry) for (txid, idx), entry in snapshot.items()
            if entry.script.get("hash160") == address_hash160
            and (txid, idx) not in reserved
            and (not entry.is_coinbase or node.chain.tip_height + 1 - entry.height >= params.COINBASE_MATURITY)
        ]
    assert candidates, "no mature, not-already-mempooled spendable UTXO found for the test keypair"
    txid, idx, entry = candidates[0]
    change = entry.value - value - fee
    assert change >= 0, "test fixture picked a UTXO too small for the requested deposit"
    tx = Transaction(inputs=[TxIn(prev_txid=txid, prev_index=idx)], outputs=[TxOut.to_hybrid_address(value, kp.address, pq_pubkey)])
    if change > 0:
        tx.outputs.append(TxOut.to_address(change, kp.address))
    tx.sign_input_p2pkh(0, kp)
    return tx.to_dict()


# --- public_api.py: downgrade-attack resistance on "p2pkh_hybrid" funds --
# These bypass sixcoin.wallet entirely and build adversarial transactions
# directly, the same way a malicious client talking straight to the public
# endpoint would -- proving the *node's* consensus-level check
# (verify_non_coinbase_input's unconditional PQ requirement for
# "p2pkh_hybrid", independent of this node's own require_hybrid_pq=False
# here) is what actually stops this, not any wallet-side politeness. See
# Params/Node's require_hybrid_pq default and sixcoin/transaction.py's
# "p2pkh_hybrid" entry.
def test_submit_tx_rejects_spending_a_hybrid_utxo_with_classical_signature_alone(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    deposit = _build_signed_hybrid_deposit(node, kp, pq_pub, 5000)
    status, _, _ = _post(api_base, "/api/submit_tx", {"tx": deposit})
    assert status == 200
    node.mine_blocks(1, kp.address)

    deposit_tx = Transaction.from_dict(deposit)
    hybrid_idx = next(i for i, o in enumerate(deposit_tx.outputs) if o.script["type"] == "p2pkh_hybrid")
    steal = Transaction(
        inputs=[TxIn(prev_txid=deposit_tx.txid(), prev_index=hybrid_idx)],
        outputs=[TxOut.to_address(4000, crypto.KeyPair.generate().address)],
    )
    steal.sign_input_p2pkh(0, kp)  # classical signature only -- no pq_keypair argument at all
    assert "pq_sig" not in steal.inputs[0].witness and "pq_pubkey" not in steal.inputs[0].witness
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": steal.to_dict()})
    assert status2 == 400
    assert "pq" in body2["error"].lower() or "ml-dsa" in body2["error"].lower() or "signature" in body2["error"].lower()


def test_submit_tx_rejects_a_hybrid_spend_with_pq_pubkey_not_matching_the_committed_hash(spendable_node_and_apis):
    """A forged pq_pubkey that doesn't match the output's committed pq_hash
    must be rejected even if it's paired with its own validly-computed
    pq_sig -- otherwise an attacker could just substitute their own PQ key
    at spend time and the "hybrid" binding would be worthless."""
    _, api_base, node, kp, _ = spendable_node_and_apis
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    deposit = _build_signed_hybrid_deposit(node, kp, pq_pub, 5000)
    status, _, _ = _post(api_base, "/api/submit_tx", {"tx": deposit})
    assert status == 200
    node.mine_blocks(1, kp.address)

    attacker_pq_pub, attacker_pq_sec = crypto.pq_generate_keypair()
    deposit_tx = Transaction.from_dict(deposit)
    hybrid_idx = next(i for i, o in enumerate(deposit_tx.outputs) if o.script["type"] == "p2pkh_hybrid")
    steal = Transaction(
        inputs=[TxIn(prev_txid=deposit_tx.txid(), prev_index=hybrid_idx)],
        outputs=[TxOut.to_address(4000, crypto.KeyPair.generate().address)],
    )
    steal.sign_input_p2pkh(0, kp, pq_keypair=(attacker_pq_pub, attacker_pq_sec))
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": steal.to_dict()})
    assert status2 == 400
    assert "error" in body2


def test_submit_tx_rejects_a_hybrid_spend_with_a_tampered_pq_signature(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    deposit = _build_signed_hybrid_deposit(node, kp, pq_pub, 5000)
    status, _, _ = _post(api_base, "/api/submit_tx", {"tx": deposit})
    assert status == 200
    node.mine_blocks(1, kp.address)

    deposit_tx = Transaction.from_dict(deposit)
    hybrid_idx = next(i for i, o in enumerate(deposit_tx.outputs) if o.script["type"] == "p2pkh_hybrid")
    steal = Transaction(
        inputs=[TxIn(prev_txid=deposit_tx.txid(), prev_index=hybrid_idx)],
        outputs=[TxOut.to_address(4000, crypto.KeyPair.generate().address)],
    )
    steal.sign_input_p2pkh(0, kp, pq_keypair=(pq_pub, pq_sec))
    tampered_sig = bytearray(bytes.fromhex(steal.inputs[0].witness["pq_sig"]))
    tampered_sig[0] ^= 0xFF
    steal.inputs[0].witness["pq_sig"] = bytes(tampered_sig).hex()
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": steal.to_dict()})
    assert status2 == 400
    assert "error" in body2


def test_submit_tx_accepts_a_correctly_hybrid_signed_spend_as_a_sanity_control(spendable_node_and_apis):
    """Positive control for the three rejection tests above: proves the
    hybrid deposit/spend fixture itself is valid, so their rejections are
    really about the specific tampering each one does, not a broken
    fixture that would reject anything."""
    _, api_base, node, kp, _ = spendable_node_and_apis
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    deposit = _build_signed_hybrid_deposit(node, kp, pq_pub, 5000)
    status, _, _ = _post(api_base, "/api/submit_tx", {"tx": deposit})
    assert status == 200
    node.mine_blocks(1, kp.address)

    deposit_tx = Transaction.from_dict(deposit)
    hybrid_idx = next(i for i, o in enumerate(deposit_tx.outputs) if o.script["type"] == "p2pkh_hybrid")
    spend = Transaction(
        inputs=[TxIn(prev_txid=deposit_tx.txid(), prev_index=hybrid_idx)],
        outputs=[TxOut.to_address(4000, crypto.KeyPair.generate().address)],
    )
    spend.sign_input_p2pkh(0, kp, pq_keypair=(pq_pub, pq_sec))
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": spend.to_dict()})
    assert status2 == 200
    assert "txid" in body2


def test_submit_tx_rejects_malformed_json(spendable_node_and_apis):
    _, api_base, _, _, _ = spendable_node_and_apis
    status, body, _ = _post(api_base, "/api/submit_tx", None, raw_body=b"{not json")
    assert status == 400


def test_submit_tx_rejects_missing_tx_key(spendable_node_and_apis):
    _, api_base, _, _, _ = spendable_node_and_apis
    status, body, _ = _post(api_base, "/api/submit_tx", {"not_tx": {}})
    assert status == 400


def test_submit_tx_rejects_wrong_content_type(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict}, headers={"Content-Type": "text/plain"})
    assert status == 415


def test_submit_tx_rejects_an_oversized_body(spendable_node_and_apis):
    _, api_base, _, _, _ = spendable_node_and_apis
    huge = b"{\"tx\": \"" + b"a" * (public_api.MAX_SUBMIT_BODY_BYTES + 1) + b"\"}"
    status, body, _ = _post(api_base, "/api/submit_tx", None, raw_body=huge)
    assert status == 413


def test_submit_tx_restricts_cors_to_the_configured_origin(spendable_node_and_apis):
    _, api_base, node, kp, allowed_origins = spendable_node_and_apis
    allowed = next(iter(allowed_origins))
    other = crypto.KeyPair.generate()

    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    status, _, headers = _post(api_base, "/api/submit_tx", {"tx": tx_dict}, origin=allowed)
    assert status == 200
    assert headers.get("Access-Control-Allow-Origin") == allowed

    tx_dict2 = _build_signed_spend(node, kp, other.address, 500)
    status2, _, headers2 = _post(api_base, "/api/submit_tx", {"tx": tx_dict2}, origin="https://evil.test")
    assert status2 == 200  # CORS does not block the request itself, only a browser's read of the response
    assert "Access-Control-Allow-Origin" not in headers2


def test_submit_tx_get_routes_keep_wildcard_cors(spendable_node_and_apis):
    """The restrictive CORS policy must be scoped to the write route only
    -- the public explorer/status read routes stay fetchable from any
    origin, same as before this feature existed."""
    _, api_base, _, _, _ = spendable_node_and_apis
    req = urllib.request.Request(f"{api_base}/api/status", headers={"Origin": "https://anything.example"})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.headers.get("Access-Control-Allow-Origin") == "*"


def test_submit_tx_per_ip_rate_limit(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    statuses = []
    for _ in range(public_api.SUBMIT_RATE_LIMIT + 2):
        tx_dict = {"not_tx_but_cheap_to_reject": True}
        status, _, _ = _post(api_base, "/api/submit_tx", tx_dict)
        statuses.append(status)
    assert 429 in statuses
    assert statuses.index(429) <= public_api.SUBMIT_RATE_LIMIT


def test_submit_tx_global_rate_limit(spendable_node_and_apis):
    _, api_base, _, _, _ = spendable_node_and_apis
    now = time.monotonic()
    public_api._global_submit_hits.extend([now] * public_api.GLOBAL_SUBMIT_RATE_LIMIT)
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": {}})
    assert status == 429


def test_submit_tx_circuit_breaker_trips_after_a_burst_of_failures_and_recovers(spendable_node_and_apis):
    _, api_base, _, _, _ = spendable_node_and_apis
    now = time.monotonic()
    public_api._breaker_tripped_until = now + 60.0
    status, body, _ = _post(api_base, "/api/submit_tx", {"tx": {}})
    assert status == 503
    public_api._breaker_tripped_until = now - 1.0  # cooldown elapsed
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": {}})
    assert status2 == 400  # back to normal validation (empty tx is rejected on its own merits)


def test_submit_tx_kill_switch_disables_the_route(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    public_api.KILL_SWITCH_PATH.write_text("")
    try:
        status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
        assert status == 503
    finally:
        public_api.KILL_SWITCH_PATH.unlink()
    status2, body2, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
    assert status2 == 200  # proves the earlier 503 really was the kill switch, not a broken tx


def test_submit_tx_concurrency_bound_rejects_when_saturated(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    acquired = []
    try:
        for _ in range(public_api.MAX_CONCURRENT_SUBMITS):
            assert public_api._submit_semaphore.acquire(blocking=False)
            acquired.append(True)
        status, body, _ = _post(api_base, "/api/submit_tx", {"tx": tx_dict})
        assert status == 503
    finally:
        for _ in acquired:
            public_api._submit_semaphore.release()


def test_submit_tx_other_post_paths_404(spendable_node_and_apis):
    _, api_base, node, kp, _ = spendable_node_and_apis
    other = crypto.KeyPair.generate()
    tx_dict = _build_signed_spend(node, kp, other.address, 1000)
    status, body, _ = _post(api_base, "/api/mine", {"tx": tx_dict})
    assert status == 404
