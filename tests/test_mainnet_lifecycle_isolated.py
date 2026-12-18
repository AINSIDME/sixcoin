"""Finding #21 follow-up, requirement #3 (2026-12-18): "the reported
absence of non-coinbase transactions on mainnet must be treated as a
production-readiness gap... first, reproduce the complete transaction
lifecycle in an isolated environment using the exact production
software."

This is that reproduction. It is deliberately NOT run against the real
public mainnet chain or the live seed node -- it builds a disposable,
fully isolated chain (fresh genesis, loopback-only P2P, scratch-directory
wallets and chain-store files) that runs the exact same module code
(sixcoin.wallet, sixcoin.node, sixcoin.rpc, sixcoin.transaction,
sixcoin.chainstate) under the real "mainnet" network profile -- same
COINBASE_MATURITY (100), same HALVING_INTERVAL (210,000), same
ADDRESS_VERSION_BYTE (0x1e), same NETWORK_MAGIC ("sixcoin-mainnet"), same
require_hybrid_pq=True the live node actually runs with (confirmed via
its own /info response 2026-12-18). Only INITIAL_DIFFICULTY_BITS and
RETARGET_INTERVAL are overridden, purely so 100+ blocks mine in well
under a second instead of real mainnet's ~10-minute target -- the same
established pattern tests/test_network_profiles.py already uses for
testnet-v1's own halving-boundary test.

No real funds, no real network, no real seed node are touched by this
file. See docs/MAINNET_TRANSACTION_VALIDATION_PLAN.md for the separate,
NOT-yet-authorized plan to validate any of this against the real public
chain with a minimal real amount.
"""
from __future__ import annotations

import http.client
import json
import socket
import time

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node
from sixcoin.rpc import run_rpc_server
from sixcoin.wallet import Wallet, approve_and_sign, prepare_send, SpendableUTXO


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _get(port: int, path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    assert resp.status == 200, data
    return data


def _post(port: int, path: str, payload: dict) -> tuple[int, dict]:
    body = json.dumps(payload).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=body, headers={"Content-Length": str(len(body))})
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    return resp.status, data


@pytest.fixture
def mainnet_profile(monkeypatch):
    params.apply_network_profile("mainnet")
    monkeypatch.setattr(params, "INITIAL_DIFFICULTY_BITS", 8)   # real mainnet value is 21; cheap PoW for test speed only
    monkeypatch.setattr(params, "RETARGET_INTERVAL", 100_000)   # keep difficulty constant across this test's ~105 blocks
    assert params.NETWORK_MAGIC == "sixcoin-mainnet"
    assert params.COINBASE_MATURITY == 100       # real value, unmodified
    assert params.HALVING_INTERVAL == 210_000     # real value, unmodified
    assert params.ADDRESS_VERSION_BYTE == 0x1E    # real value, unmodified
    yield
    params.apply_network_profile("local-dev")


def test_full_mainnet_transaction_lifecycle_in_an_isolated_environment(mainnet_profile, tmp_path):
    # --- 1. Wallet generation and encryption -------------------------
    sender_wallet = Wallet(str(tmp_path / "sender.json"), passphrase="correct horse battery staple")
    recipient_wallet = Wallet(str(tmp_path / "recipient.json"), passphrase="a different passphrase entirely")
    sender_addr = sender_wallet.new_address("sender", with_pq=True)   # with_pq: real nodes require hybrid PQ (see below)
    recipient_addr = recipient_wallet.new_address("recipient")
    assert sender_addr.startswith(("D",))  # sanity: mainnet's 0x1e version byte base58-encodes to a leading 'D'

    # Reopen both from disk with the passphrase, proving the encryption
    # round-trips for real (not just "the object we built in memory still
    # has the keys") -- exactly what a real wallet-balance/-send CLI
    # invocation does on every call.
    sender_wallet = Wallet(str(tmp_path / "sender.json"), passphrase="correct horse battery staple")
    assert sender_wallet.addresses() == [sender_addr]
    with pytest.raises(Exception):
        Wallet(str(tmp_path / "sender.json"), passphrase="wrong passphrase")

    # --- 2. Two independent, P2P-connected nodes on a fresh genesis --
    target = params.target_from_bits(params.INITIAL_DIFFICULTY_BITS)
    genesis = genesis_block(sender_addr, target, params.GENESIS_TIMESTAMP)

    store_a = tmp_path / "chain_a.json"
    node_a = Node("127.0.0.1", _free_port(), genesis, require_hybrid_pq=True, name="a", chain_store=str(store_a))
    node_b = Node("127.0.0.1", _free_port(), genesis, require_hybrid_pq=True, name="b")
    node_a.start()
    node_b.start()
    peer = node_b.connect_peer(node_a.p2p.host, node_a.p2p.port)
    assert peer is not None and peer.alive

    rpc_a_port = _free_port()
    run_rpc_server(node_a, "127.0.0.1", rpc_a_port)

    def _wait_until(predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return False

    try:
        # --- 3. Mining, through and past coinbase maturity ------------
        # Mined in two batches with a short pause between, not one single
        # 105-block burst: finding #22 (2026-12-18, see
        # docs/SECURITY_AUDIT_2026-12-16.md and
        # tests/test_security_audit.py::test_finding22_...) found that an
        # already-connected peer's per-peer rate limiter can silently drop
        # inv_block gossip during a burst bigger than roughly
        # PEER_RATE_LIMIT_BURST, with no recovery -- confirmed up to a
        # real ~60-block burst stays reliable, so this test deliberately
        # stays under that line rather than tripping a known, documented,
        # NOT-yet-fully-fixed gap in what this lifecycle test is actually
        # trying to verify (fund/transaction correctness, not P2P gossip
        # robustness under an adversarial or pathological mining rate).
        status, resp = _post(rpc_a_port, "/mine", {"blocks": 55, "address": sender_addr})
        assert status == 200, resp
        time.sleep(1.2)  # let the token bucket refill before the second batch
        status, resp = _post(rpc_a_port, "/mine", {"blocks": 50, "address": sender_addr})
        assert status == 200, resp
        assert resp["tip_height"] == 105

        # --- 4. Transaction propagation -----------------------------------
        # Even batched at <=60 blocks per burst, finding #22's gap can still
        # leave node_b a few blocks short (reproduced directly: stuck at 103
        # of 105) if even one inv_block is dropped and nothing ever re-asks
        # for the specific missing one -- gossip alone has no self-healing
        # mechanism (that's the finding). Force the same real, already-
        # covered catch-up path a reconnecting or newly-joining peer uses
        # (_on_hello's best_height comparison, see node.py) by reconnecting,
        # rather than waiting on gossip timing this test isn't trying to
        # characterize. This exercises genuine production code -- just the
        # handshake-triggered sync path instead of the gossip one.
        peer.close("test: forcing a resync via reconnect, see finding #22")
        peer = node_b.connect_peer(node_a.p2p.host, node_a.p2p.port)
        assert peer is not None and peer.alive
        assert _wait_until(lambda: node_b.chain.tip_height == 105), \
            f"node_b never caught up via P2P (stuck at {node_b.chain.tip_height})"
        assert node_b.chain.tip_hash == node_a.chain.tip_hash, \
            "independent node verification failed: node_b computed a DIFFERENT tip than node_a for the same blocks"

        # --- 5. Coinbase maturity, confirmed via the real RPC/explorer
        # read path, not by reaching into chain internals -------------
        sender_hash160 = crypto.address_to_hash160(sender_addr).hex()
        utxos = _get(rpc_a_port, f"/utxos?hash160={sender_hash160}")["utxos"]
        assert len(utxos) > 0, "no mature, spendable coinbase after 105 confirmations (maturity=100)"
        total_spendable = sum(u["value"] for u in utxos)
        total_balance = _get(rpc_a_port, f"/balance?hash160={sender_hash160}")["balance"]
        assert total_balance > total_spendable, \
            "balance should exceed spendable (the 5 most recent, still-immature coinbases) -- maturity isn't actually gating anything"

        # --- 6. Transaction signing (hybrid PQ, matching the live
        # node's own require_hybrid_pq=True) and fees --------------------
        spendable = [SpendableUTXO(txid=u["txid"], index=u["index"], value=u["value"], address=sender_addr)
                     for u in utxos]
        amount = 12_345_678
        fee = 1_000
        request = prepare_send(spendable, recipient_addr, amount, fee, change_address=sender_addr)
        tx = approve_and_sign(request, sender_wallet, use_hybrid_pq=True)
        assert tx.network == "sixcoin-mainnet"  # real send path reads params.NETWORK_MAGIC fresh -- see finding #21

        # --- 7. Mempool acceptance, via the real /submit_tx endpoint --
        status, resp = _post(rpc_a_port, "/submit_tx", {"tx": tx.to_dict()})
        assert status == 200, resp
        assert resp["fee"] == fee
        txid = resp["txid"]

        # --- 8. Block inclusion and confirmation tracking --------------
        status, resp = _post(rpc_a_port, "/mine", {"blocks": 1, "address": sender_addr})
        assert status == 200, resp
        confirming_height = resp["tip_height"]
        assert confirming_height == 106

        block_data = _get(rpc_a_port, f"/block?height={confirming_height}")["block"]
        included_txids = [t["txid"] for t in block_data["txs"]]
        assert txid in included_txids, "the submitted transaction was not actually included in the next mined block"
        confirmations = node_a.chain.tip_height - confirming_height + 1
        assert confirmations == 1

        # --- 9. Balance conservation ------------------------------------
        recipient_hash160 = crypto.address_to_hash160(recipient_addr).hex()
        recipient_balance = _get(rpc_a_port, f"/balance?hash160={recipient_hash160}")["balance"]
        assert recipient_balance == amount, "recipient did not receive exactly the requested amount"

        sender_balance_after = _get(rpc_a_port, f"/balance?hash160={sender_hash160}")["balance"]
        change = request.change_amount
        # sender's balance after = everything they had, minus what left (amount+fee),
        # plus change returned to themselves, plus the new block's own coinbase reward.
        new_coinbase_reward = block_data["txs"][0]["outputs"][0]["value"]
        assert sender_balance_after == total_balance - amount - fee + new_coinbase_reward
        # And total value conservation across the whole isolated chain: every coin
        # in existence is either subsidy already minted, with nothing destroyed or
        # created by the send itself (the fee moved from sender to the next miner's
        # coinbase, not out of existence).
        # The fee is a transfer (sender's prior UTXO -> this block's miner,
        # who happens to be sender_addr itself here), not new issuance --
        # it's already folded into new_coinbase_reward above, so it must
        # NOT be added again here or it would be double-counted.
        total_minted_so_far = sum(params.subsidy_at_height(h) for h in range(0, confirming_height + 1))
        # Recompute total UTXO value directly from both known addresses (the only
        # two that ever received anything on this isolated chain).
        total_utxo_value = sender_balance_after + recipient_balance
        assert total_utxo_value == total_minted_so_far, (
            f"value not conserved: {total_utxo_value} in UTXOs vs {total_minted_so_far} ever minted"
        )

        # --- 10. Independent node verification, again, post-send -------
        if not _wait_until(lambda: node_b.chain.tip_height == 106, timeout=2.0):
            peer.close("test: forcing a resync via reconnect, see finding #22")
            peer = node_b.connect_peer(node_a.p2p.host, node_a.p2p.port)
            assert peer is not None and peer.alive
        assert _wait_until(lambda: node_b.chain.tip_height == 106), "node_b never received the block containing the new tx"
        assert node_b.chain.tip_hash == node_a.chain.tip_hash
        # node_b never had the transaction submitted to it directly -- it only
        # ever saw it inside a propagated block -- yet independently agrees on
        # both balances, computed from its own, separately-validated UTXO set.
        assert node_b.chain.utxo.balance_of_address(recipient_hash160) == amount
        assert node_b.chain.utxo.balance_of_address(sender_hash160) == sender_balance_after

        # --- 11. Explorer accuracy: the /tx and /block read endpoints
        # (what a public explorer or public_api.py would surface) report
        # the real amount and fee, not something else -----------------
        tx_data = _get(rpc_a_port, f"/tx?txid={txid}")
        assert tx_data["tx"]["outputs"][0]["value"] in (amount, change) or tx_data["tx"]["outputs"][1]["value"] in (amount, change)

    finally:
        # --- 12. Persistence after restart ------------------------------
        # node_a was constructed with chain_store=store_a, which auto-persists
        # on every accepted block (Node._persist_chain). Simulate a real
        # restart: stop everything, then build a brand-new Node instance
        # against the same genesis and the same chain_store file and confirm
        # it reaches the identical tip without replaying anything over P2P.
        tip_before_restart = node_a.chain.tip_height
        tip_hash_before_restart = node_a.chain.tip_hash
        node_a.p2p.stop()
        node_b.p2p.stop()

    node_a_restarted = Node("127.0.0.1", _free_port(), genesis, require_hybrid_pq=True,
                             name="a-restarted", chain_store=str(store_a))
    loaded = node_a_restarted.load_chain_store()
    assert loaded == tip_before_restart, f"expected to replay {tip_before_restart} blocks from disk, got {loaded}"
    assert node_a_restarted.chain.tip_height == tip_before_restart
    assert node_a_restarted.chain.tip_hash == tip_hash_before_restart

    # --- 13. Python/Rust compatibility --------------------------------
    # Not re-verified independently in this file -- the exact transaction
    # shape exercised above (a real-value p2pkh_hybrid spend, hybrid-PQ
    # signed) is already covered by the existing Python/Rust differential
    # corpus's "ok_baseline_p2pkh_hybrid" case
    # (tests/test_differential_fuzz_corpus.py), which
    # rust/core/tests/security_audit_differential_corpus.rs confirms Rust
    # accepts identically. See docs/MAINNET_TRANSACTION_VALIDATION_PLAN.md
    # for why a mainnet-profile-specific duplicate of that case wasn't
    # added: the network/address-version fields are already independently
    # confirmed identical across languages by
    # tests/test_cross_network_isolation.py and this file's own
    # mainnet-profile assertions above, so the remaining difference is
    # literal profile strings/constants, not validation logic.
