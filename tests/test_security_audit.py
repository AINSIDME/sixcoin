"""Regression tests for findings from the 2026-12-16 security audit
(requested explicitly: "verificá cada afirmación... mediante pruebas
reproducibles" / "agregá pruebas de regresión que demuestren que ningún
cliente acepta emisión indebida").

Finding #1 (CONFIRMED, CRITICAL, fixed): chainstate.py's coinbase-value
check only verified the *sum* of a coinbase's output values against
subsidy+fees. It never checked that each individual output was a
non-negative integer. A coinbase with one absurdly large output and a
second, compensating negative-value output summed to a legitimate subsidy
and was accepted -- and BOTH outputs were added to the UTXO set, including
the large one, fully spendable once mature. This is the same class of bug
as Bitcoin's real August 2010 "value overflow incident" (184 billion BTC
minted via signed 64-bit overflow), adapted to Python's arbitrary-precision
ints via a negative sibling output instead of wraparound.

See rust/core/tests/security_audit_coinbase_overflow.rs for the Rust port's
own version of this bug (there it's a genuine u64 *overflow*, since Rust's
TxOut.value is unsigned and can't hold a negative number directly -- same
root cause, different mechanism, fixed separately in Rust).
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import time
import stat
import sys
from pathlib import Path

import pytest

from sixcoin import crypto, miner, params
from sixcoin.block import Block, genesis_block
from sixcoin.chainstate import Blockchain, ConsensusError
from sixcoin.mempool import Mempool, MempoolRejectError
from sixcoin.node import Node
from sixcoin.p2p import P2PNode
from sixcoin.rpc import run_rpc_server
from sixcoin.transaction import (
    COINBASE_PREV_INDEX,
    COINBASE_PREV_TXID,
    Transaction,
    TxIn,
    TxOut,
    TxValidationError,
    validate_script_shape,
    verify_transaction,
)

from sixcoin.wallet import SpendableUTXO, StoredKey, Wallet, approve_and_sign, migrate_to_encrypted, prepare_send

from .helpers import TEST_DIFFICULTY_BITS, fresh_chain, mature_utxos, mine_n


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _forge_coinbase(height: int, attacker_address: str, legit_subsidy: int, multiplier: int) -> Transaction:
    huge = legit_subsidy * multiplier
    cb_in = TxIn(prev_txid=COINBASE_PREV_TXID, prev_index=COINBASE_PREV_INDEX,
                 witness={"height": height, "extra": "security-audit-poc"})
    return Transaction(
        inputs=[cb_in],
        outputs=[
            TxOut.to_address(huge, attacker_address),
            TxOut.to_address(legit_subsidy - huge, attacker_address),  # negative: cancels the sum back to "legit"
        ],
    )


def _mine_and_accept(chain: Blockchain, txs: list[Transaction], height: int):
    prev_record = chain.blocks[chain.tip_hash]
    from sixcoin.block import Block
    template = Block(
        height=height, prev_hash=chain.tip_hash,
        timestamp=params.GENESIS_TIMESTAMP + 10 * height,
        target=chain.next_target(prev_record), nonce=0, txs=txs,
    )
    mined = miner.mine(template, max_attempts=50_000_000)
    assert mined is not None, "miner exhausted max_attempts; lower difficulty for this test"
    return chain.accept_block(mined)


def test_forged_coinbase_output_with_negative_sibling_is_rejected():
    chain, _genesis_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    attacker = crypto.KeyPair.generate()  # distinct from the genesis recipient, for a clean zero-balance check
    legit_subsidy = params.subsidy_at_height(1)
    forged = _forge_coinbase(1, attacker.address, legit_subsidy, multiplier=1000)

    # Sanity: the forged coinbase's *sum* really does equal the legitimate
    # subsidy -- otherwise this isn't testing the bug, it's testing a
    # trivially-already-rejected block.
    assert forged.total_output_value() == legit_subsidy
    assert forged.outputs[0].value == legit_subsidy * 1000
    assert forged.outputs[1].value < 0

    try:
        _mine_and_accept(chain, [forged], 1)
        accepted = True
    except ConsensusError:
        accepted = False

    assert not accepted, (
        "a coinbase with a negative-value output offsetting an absurdly large "
        "positive one must be rejected, not accepted as if it paid the legitimate subsidy"
    )
    h160 = crypto.address_to_hash160(attacker.address).hex()
    assert chain.utxo.balance_of_address(h160) == 0, "no part of a rejected block's coinbase may land in the UTXO set"


def test_forged_coinbase_cannot_later_be_spent_as_real_money():
    """End-to-end version: even if some future change let the block itself
    through, the forged output must never become spendable money reaching an
    uninvolved address. Mines past maturity and attempts the spend; the
    *block containing the forged coinbase* must already have been rejected
    long before maturity is reached, so there is nothing to mature or spend.
    """
    chain, attacker = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    legit_subsidy = params.subsidy_at_height(1)
    forged = _forge_coinbase(1, attacker.address, legit_subsidy, multiplier=1000)

    rejected = False
    try:
        _mine_and_accept(chain, [forged], 1)
    except ConsensusError:
        rejected = True
    assert rejected
    assert chain.tip_height == 0, "the forged block must never become part of the active chain"


def test_coinbase_output_value_must_be_plain_nonnegative_int_not_bool_or_float():
    """Type-confusion variants of the same bug: a bool is an int subclass in
    Python (True == 1), and a float can represent values no real subsidy
    ever has. Neither should be mistaken for a valid coinbase output value.
    """
    chain, attacker = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    legit_subsidy = params.subsidy_at_height(1)

    for bad_value in (True, False, 1.5, float(legit_subsidy), -1):
        cb_in = TxIn(prev_txid=COINBASE_PREV_TXID, prev_index=COINBASE_PREV_INDEX,
                     witness={"height": 1, "extra": "security-audit-poc-types"})
        bad_coinbase = Transaction(inputs=[cb_in], outputs=[TxOut.to_address(bad_value, attacker.address)])
        rejected = False
        try:
            _mine_and_accept(chain, [bad_coinbase], 1)
        except ConsensusError:
            rejected = True
        assert rejected, f"coinbase output value {bad_value!r} ({type(bad_value).__name__}) must be rejected"
        assert chain.tip_height == 0


def test_finding2_plain_p2pkh_hybrid_pq_accepts_an_unrelated_substituted_pq_key():
    """Finding #2 (CONFIRMED, not yet closeable without a new output type):
    plain "p2pkh" + require_hybrid_pq only checks that *some* valid ML-DSA
    signature is attached, never that it's the address owner's specific PQ
    key -- nothing in the output script commits to one. Anyone holding the
    classical secret (e.g. a quantum attacker who extracted it from an
    exposed ECDSA pubkey, precisely the scenario hybrid PQ exists to stop)
    can mint a brand-new, unrelated ML-DSA keypair on the spot and pass.
    This documents the gap in the EXISTING "p2pkh" script type; see
    test_finding2_hybrid_script_type_closes_the_gap for the fix.
    """
    owner = crypto.KeyPair.generate()
    real_owner_pq_pub, _real_owner_pq_sec = crypto.pq_generate_keypair()  # deliberately unused below
    spent_out = TxOut.to_address(100 * params.COIN, owner.address)

    tx = Transaction(
        inputs=[TxIn(prev_txid="aa" * 32, prev_index=0, witness={})],
        outputs=[TxOut.to_address(99 * params.COIN, owner.address)],
    )
    tx.sign_input_p2pkh(0, owner)

    forged_pq_pub, forged_pq_sec = crypto.pq_generate_keypair()
    digest = tx.sighash()
    tx.inputs[0].witness["pq_pubkey"] = forged_pq_pub.hex()
    tx.inputs[0].witness["pq_sig"] = crypto.pq_sign(forged_pq_sec, digest).hex()

    from sixcoin.transaction import verify_non_coinbase_input

    verify_non_coinbase_input(tx, 0, spent_out, require_hybrid_pq=True)  # must NOT raise: documents the gap
    assert forged_pq_pub != real_owner_pq_pub  # sanity: truly a different key, not an accidental match


def test_finding2_hybrid_script_type_closes_the_gap():
    """The "p2pkh_hybrid" script type added for this finding: a legitimate
    spend with the ORIGINALLY-committed PQ key succeeds, and the exact same
    substitution attack that succeeded above now fails.
    """
    from sixcoin.transaction import TxValidationError, verify_non_coinbase_input

    owner = crypto.KeyPair.generate()
    real_pq_pub, real_pq_sec = crypto.pq_generate_keypair()
    spent_out = TxOut.to_hybrid_address(100 * params.COIN, owner.address, real_pq_pub)

    def _build_spend():
        return Transaction(
            inputs=[TxIn(prev_txid="bb" * 32, prev_index=0, witness={})],
            outputs=[TxOut.to_address(99 * params.COIN, owner.address)],
        )

    # Legitimate spend: signs with the exact key the output committed to.
    legit = _build_spend()
    legit.sign_input_p2pkh(0, owner, pq_keypair=(real_pq_pub, real_pq_sec))
    verify_non_coinbase_input(legit, 0, spent_out, require_hybrid_pq=True)  # must not raise

    # Attack: classical secret is enough to forge the ECDSA half, but a
    # substituted PQ key no longer matches the output's commitment.
    forged = _build_spend()
    forged.sign_input_p2pkh(0, owner)
    forged_pq_pub, forged_pq_sec = crypto.pq_generate_keypair()
    digest = forged.sighash()
    forged.inputs[0].witness["pq_pubkey"] = forged_pq_pub.hex()
    forged.inputs[0].witness["pq_sig"] = crypto.pq_sign(forged_pq_sec, digest).hex()

    try:
        verify_non_coinbase_input(forged, 0, spent_out, require_hybrid_pq=True)
        raised = False
    except TxValidationError:
        raised = True
    assert raised, "a substituted PQ key must be rejected by p2pkh_hybrid, unlike plain p2pkh"


def test_finding3_duplicate_coinbase_txid_cannot_reset_a_live_output_maturity():
    """Finding #3 (CONFIRMED, BIP30-style, fixed): a transaction's txid
    depends only on its own content, not on the real height of the block
    that mines it. Nothing previously stopped a later block from replaying
    the exact same coinbase bytes (same witness-declared height, same
    "extra" nonce, same reward address and value) as its own coinbase --
    and UTXOSet.add() unconditionally overwrote whatever was already at that
    key, silently resetting an existing live, already-mature output's
    recorded height as if it were freshly mined (re-freezing it behind
    COINBASE_MATURITY again) with no action by its owner.

    Each block's own coinbase was, and remains, independently bounded by its
    own real height's subsidy throughout -- this is NOT an unbounded money
    printing bug (an earlier internal draft of this test mischaracterized it
    as one, by testing with the original output already spent, where
    replaying its txid merely gives block N's own ordinary, already-legitimate
    subsidy a coincidentally-reused dict key, which is economically a no-op).
    The real, demonstrated harm is the griefing case tested here: resetting
    the maturity clock of funds someone currently holds and considers spendable.
    """
    chain, kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    mempool_ = Mempool(chain)

    template = chain.build_block_template(1, [], kp.address)
    fixed_cb = Transaction.new_coinbase(1, kp.address, params.subsidy_at_height(1), extra="audit-finding-3")
    template.txs[0] = fixed_cb
    template.nonce = 0
    block1 = miner.mine(template, max_attempts=50_000_000)
    assert block1 is not None
    assert chain.accept_block(block1) == "connected"
    original_txid = fixed_cb.txid()

    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, kp.address)
    entry_before = chain.utxo.get(original_txid, 0)
    assert entry_before is not None and entry_before.height == 1

    real_height = chain.tip_height + 1
    replay_cb = Transaction.new_coinbase(1, kp.address, params.subsidy_at_height(1), extra="audit-finding-3")
    assert replay_cb.txid() == original_txid, "sanity: the replay must reproduce the exact same txid"
    template2 = chain.build_block_template(real_height, [], kp.address)
    template2.txs[0] = replay_cb
    template2.nonce = 0
    block2 = miner.mine(template2, max_attempts=50_000_000)
    assert block2 is not None

    rejected = False
    try:
        chain.accept_block(block2)
    except ConsensusError:
        rejected = True
    assert rejected, "a block replaying an existing live output's exact txid must be rejected"

    entry_after = chain.utxo.get(original_txid, 0)
    assert entry_after == entry_before, "the live entry must be completely untouched by the rejected replay"
    assert chain.tip_height == real_height - 1, "the replaying block must not become part of the active chain"


def test_finding4_plain_multisig_ignores_require_hybrid_pq_entirely():
    """Finding #4 (CONFIRMED): unlike plain "p2pkh" (which at least checks
    *some* ML-DSA signature is attached under require_hybrid_pq), plain
    "p2ms" doesn't reference require_hybrid_pq at all -- a multisig spend
    with zero post-quantum signatures passes even when the node is
    configured to require hybrid PQ everywhere else.
    """
    from sixcoin.transaction import verify_non_coinbase_input

    a, b = crypto.KeyPair.generate(), crypto.KeyPair.generate()
    spent_out = TxOut.to_multisig(100 * params.COIN, 2, [a.pubkey_hex, b.pubkey_hex])
    tx = Transaction(
        inputs=[TxIn(prev_txid="cc" * 32, prev_index=0, witness={})],
        outputs=[TxOut.to_address(99 * params.COIN, a.address)],
    )
    tx.sign_input_multisig(0, a)
    tx.sign_input_multisig(0, b)

    verify_non_coinbase_input(tx, 0, spent_out, require_hybrid_pq=True)  # must NOT raise: documents the gap


def test_finding4_hybrid_multisig_script_type_closes_the_gap():
    """The "p2ms_hybrid" script type added for this finding: a legitimate
    2-of-2 spend with both signers' ORIGINALLY-committed PQ keys succeeds,
    and substituting an unrelated PQ key for either signer is rejected.
    """
    from sixcoin.transaction import TxValidationError, verify_non_coinbase_input

    a, b = crypto.KeyPair.generate(), crypto.KeyPair.generate()
    a_pq_pub, a_pq_sec = crypto.pq_generate_keypair()
    b_pq_pub, b_pq_sec = crypto.pq_generate_keypair()
    spent_out = TxOut.to_hybrid_multisig(
        100 * params.COIN, 2, [(a.pubkey_hex, a_pq_pub), (b.pubkey_hex, b_pq_pub)]
    )

    def _build_spend():
        return Transaction(
            inputs=[TxIn(prev_txid="dd" * 32, prev_index=0, witness={})],
            outputs=[TxOut.to_address(99 * params.COIN, a.address)],
        )

    legit = _build_spend()
    legit.sign_input_multisig_hybrid(0, a, (a_pq_pub, a_pq_sec))
    legit.sign_input_multisig_hybrid(0, b, (b_pq_pub, b_pq_sec))
    verify_non_coinbase_input(legit, 0, spent_out, require_hybrid_pq=True)  # must not raise

    # Attack: both classical secrets are available, but one signer's PQ key
    # is substituted for an unrelated, freshly-minted one.
    forged = _build_spend()
    forged.sign_input_multisig_hybrid(0, a, (a_pq_pub, a_pq_sec))
    forged_pq_pub, forged_pq_sec = crypto.pq_generate_keypair()
    forged.sign_input_multisig_hybrid(0, b, (forged_pq_pub, forged_pq_sec))

    try:
        verify_non_coinbase_input(forged, 0, spent_out, require_hybrid_pq=True)
        raised = False
    except TxValidationError:
        raised = True
    assert raised, "a substituted PQ key for any signer must be rejected by p2ms_hybrid"


def test_finding5_web_wallet_address_cannot_send_against_a_hybrid_enforcing_node():
    """Finding #5 (CONFIRMED): docs/wallet.html generates a wallet.json of
    exactly the shape {"keys": [{"label": ..., "secret_hex": ...}], "pq_keys": {}}
    -- classical key only, empty pq_keys. Every node launched via
    docs/sixcoin-web.py enforces require_hybrid_pq=True by default. Before
    Wallet.add_pq_key existed, there was no way for such an address to EVER
    send funds again once it held any: approve_and_sign produces a
    transaction with no pq_sig/pq_pubkey at all (pq_keypair_for returns None
    for an address with no pq_keys entry), and verify_transaction with
    require_hybrid_pq=True unconditionally rejects that, regardless of the
    sender's own --hybrid-pq flag.

    Later hardening (added while wiring up genuine p2pkh_hybrid sends):
    approve_and_sign itself now refuses to build such a transaction at all
    when a PQ signature is required but the wallet has no PQ key for that
    input's address, instead of silently producing one doomed to be
    rejected on broadcast -- so the first assertion below is now a
    WalletError raised before signing, not a TxValidationError from
    verify_transaction. The underlying gap (and its fix via add_pq_key) is
    unchanged; only how early it's caught improved.
    """
    from sixcoin.wallet import WalletError
    from sixcoin.transaction import TxValidationError, verify_transaction

    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS, require_hybrid_pq=False)
    mempool_ = Mempool(chain)
    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, miner_kp.address)

    # Exactly what docs/wallet.html's JS produces: classical-only, empty pq_keys.
    web_kp = crypto.KeyPair.generate()
    w = Wallet.__new__(Wallet)
    w.path = None  # type: ignore[assignment]
    w.keys = [StoredKey(label="web-generada", secret_hex=web_kp.secret_hex)]
    w.pq_keys = {}
    w._passphrase = None
    w.is_encrypted = False
    w.save = lambda: None  # avoid touching disk for this in-memory wallet

    w_miner = Wallet.__new__(Wallet)
    w_miner.path = None  # type: ignore[assignment]
    w_miner.keys = [StoredKey(label="miner", secret_hex=miner_kp.secret_hex)]
    w_miner.pq_keys = {}
    w_miner._passphrase = None
    w_miner.is_encrypted = False
    w_miner.save = lambda: None

    fund_req = prepare_send(mature_utxos(chain, miner_kp.address), web_kp.address,
                             amount=10 * params.COIN, fee=0, change_address=miner_kp.address)
    fund_tx = approve_and_sign(fund_req, w_miner, use_hybrid_pq=False)
    mempool_.accept(fund_tx)
    mine_n(chain, mempool_, 1, miner_kp.address)

    def _lookup(txid, idx):
        return chain.utxo.get(txid, idx)

    recipient = crypto.KeyPair.generate()
    web_utxos = mature_utxos(chain, web_kp.address)
    assert web_utxos, "the web-wallet address must actually hold spendable funds"
    send_req = prepare_send(web_utxos, recipient.address, amount=5 * params.COIN, fee=0,
                             change_address=web_kp.address)

    # Before the fix: no pq_keys entry exists, so nothing can be signed with.
    # approve_and_sign now catches this itself (see docstring) rather than
    # letting an unsigned-for-PQ transaction reach the network.
    try:
        approve_and_sign(send_req, w, use_hybrid_pq=True)
        rejected_before_fix = False
    except WalletError:
        rejected_before_fix = True
    assert rejected_before_fix, "a web-wallet address with no PQ key must be refused before signing"

    # After calling add_pq_key: the exact same request, re-signed, succeeds.
    w.add_pq_key(web_kp.address, label="retrofit")
    fixed_tx = approve_and_sign(send_req, w, use_hybrid_pq=True)
    verify_transaction(fixed_tx, _lookup, require_hybrid_pq=True)  # must not raise


def test_finding6_non_coinbase_output_value_rejects_bool_and_float_like_rust_already_does():
    """Finding #6 (CONFIRMED, fixed): verify_transaction's non-coinbase
    output-value check used to be just "o.value <= 0", unlike finding #1's
    fix to the COINBASE path, which explicitly excludes bool (a subclass of
    int in Python) and non-int types. Rust's TxOut::from_json already
    rejects a bool/float "value" field at parse time (serde_json's
    as_u64() returns None for anything that isn't a non-negative integer
    literal) -- so this was a genuine Python/Rust acceptance asymmetry: a
    Python node could accept an output whose value is a float, permanently
    breaking the "every amount is a plain integer" invariant the rest of
    the codebase assumes.
    """
    from sixcoin.transaction import TxValidationError, verify_transaction

    owner = crypto.KeyPair.generate()
    hash160_hex = crypto.address_to_hash160(owner.address).hex()
    spent_out = TxOut.to_address(100, owner.address)

    def _lookup(txid, idx):
        return spent_out if (txid, idx) == ("aa" * 32, 0) else None

    for bad_value in (True, 5.5, 0, -1, "10"):
        tx = Transaction(
            inputs=[TxIn(prev_txid="aa" * 32, prev_index=0, witness={})],
            outputs=[TxOut(value=bad_value, script={"type": "p2pkh", "hash160": hash160_hex})],
        )
        tx.sign_input_p2pkh(0, owner)
        try:
            verify_transaction(tx, _lookup, require_hybrid_pq=False)
            raised = False
        except TxValidationError:
            raised = True
        assert raised, f"output value {bad_value!r} ({type(bad_value).__name__}) must be rejected"

    # Sanity: a plain positive int of the same magnitude as True (1) is
    # legitimately accepted -- this isn't banning small amounts.
    legit = Transaction(
        inputs=[TxIn(prev_txid="aa" * 32, prev_index=0, witness={})],
        outputs=[TxOut(value=1, script={"type": "p2pkh", "hash160": hash160_hex})],
    )
    legit.sign_input_p2pkh(0, owner)
    verify_transaction(legit, _lookup, require_hybrid_pq=False)  # must not raise


def test_finding7_persist_chain_holds_the_lock_for_the_full_write_not_just_the_snapshot():
    """Finding #7 (CONFIRMED, fixed): Node._persist_chain() used to snapshot
    the active chain under self.lock, then release the lock BEFORE doing
    the actual write+rename to disk. _persist_chain() is called from
    multiple threads that can legitimately race each other in real
    operation -- a P2P-received block via _try_accept_block, and the local
    miner's own accepted block via mine_blocks. Two concurrent calls both
    write to the exact same fixed ".tmp" path with no lock held during that
    write, so one call's write could be clobbered mid-flight by the other's,
    or -- even without byte-level corruption -- whichever call's
    os.replace() happens to run last wins, with no guarantee that's the
    call holding the newer chain state. Either way, a crash/restart could
    load a chain store that silently regressed to an earlier height than
    what this node had actually already accepted (and likely already
    broadcast to peers).

    Proven structurally rather than by racing real timing: while one call
    is inside its write phase (mocked to pause there), a second thread's
    non-blocking attempt to acquire the SAME node's lock must fail --
    i.e. the full snapshot+write+rename is one atomic critical section now,
    not two separate ones with a gap between them.
    """
    import tempfile
    import threading
    from pathlib import Path as _Path
    from unittest import mock

    from sixcoin.block import genesis_block
    from sixcoin.node import Node

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    g = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    with tempfile.TemporaryDirectory() as d:
        store = str(_Path(d) / "chain.json")
        node = Node("127.0.0.1", 0, g, chain_store=store)  # P2P socket is never bound: start() is never called

        entered_write = threading.Event()
        release_write = threading.Event()
        real_write_text = _Path.write_text

        def slow_write_text(self_path, *a, **kw):
            if self_path.name.endswith(".tmp"):
                entered_write.set()
                release_write.wait(timeout=5)
            return real_write_text(self_path, *a, **kw)

        with mock.patch.object(_Path, "write_text", slow_write_text):
            t = threading.Thread(target=node._persist_chain)
            t.start()
            try:
                assert entered_write.wait(timeout=5), "the write phase must actually start"
                acquired = node.lock.acquire(blocking=False)
                try:
                    assert not acquired, (
                        "the lock must still be held during the write+rename, not just the snapshot -- "
                        "otherwise a second concurrent _persist_chain() call could race this one"
                    )
                finally:
                    if acquired:
                        node.lock.release()
            finally:
                release_write.set()
                t.join(timeout=5)

        assert _Path(store).exists(), "the write must still complete normally once unblocked"


def test_finding8_orphan_block_storage_is_bounded_not_unbounded():
    """Finding #8 (CONFIRMED, fixed): Blockchain.accept_block() raises
    KeyError on an unknown prev_hash BEFORE any proof-of-work or structural
    check runs (self.blocks[block.prev_hash] is the very first thing it
    does) -- so a peer can stash an unbounded number of fake "orphan"
    blocks in Node.orphans at essentially zero cost: no real mining work
    needed, just a plausible-looking "block" message under
    MAX_MESSAGE_BYTES. Node.orphans used to have no size limit at all --
    an unbounded memory-exhaustion DoS from a single misbehaving peer,
    slowed only by the existing per-peer rate limiter, never stopped by it.
    """
    from sixcoin.block import Block, genesis_block
    from sixcoin.node import Node

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    g = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", 0, g)  # P2P socket is never bound: start() is never called

    flood_size = params.MAX_ORPHAN_BLOCKS + 20
    for i in range(flood_size):
        fake_prev = f"{i:064x}"  # never matches any real block hash in this chain
        coinbase = Transaction.new_coinbase(1, kp.address, params.subsidy_at_height(1), extra=f"orphan-{i}")
        block = Block(height=1, prev_hash=fake_prev, timestamp=params.GENESIS_TIMESTAMP, target=target, nonce=i, txs=[coinbase])
        node._try_accept_block(block, None)

    assert flood_size > params.MAX_ORPHAN_BLOCKS, "sanity: the flood must actually exceed the limit to test anything"
    assert len(node.orphans) <= params.MAX_ORPHAN_BLOCKS, (
        f"orphan storage must be bounded to MAX_ORPHAN_BLOCKS ({params.MAX_ORPHAN_BLOCKS}), "
        f"got {len(node.orphans)} after sending {flood_size} zero-cost fake orphans"
    )


def test_finding9_non_hello_messages_are_ignored_before_a_handshake_completes():
    """Finding #9 (CONFIRMED, fixed): Node._on_hello's own comment already
    CLAIMED "no get_blocks, no further sync, nothing" happens before a
    peer's network_magic is checked against this node's -- that was
    aspirational, not actually enforced anywhere. Every other handler
    (get_blocks, blocks, inv_block, get_block, block, inv_tx, get_tx, tx,
    ping) was registered directly on P2PNode, with nothing gating it on
    whether that peer had ever sent "hello" at all -- so a peer skipping
    the handshake entirely still got every one of those processed (and,
    for the read-only request types, answered). Fixed by wrapping every
    handler except "hello" itself with Node._require_handshake.

    Deliberately exercises this at the Node level (not raw P2PNode): the
    generic P2P transport layer has no concept of "hello" or handshake at
    all by design (see tests/test_dos_resilience.py and
    tests/test_fuzz_parsers.py, which drive P2PNode directly without ever
    sending one), so the gate has to live, and be tested, where the
    "hello" convention itself lives -- in Node.
    """
    from sixcoin.block import genesis_block
    from sixcoin.node import Node
    from sixcoin.p2p import Peer

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    g = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", 0, g)  # P2P socket is never bound: start() is never called

    class _RecordingSocket:
        def __init__(self):
            self.sent: list[bytes] = []

        def sendall(self, data):
            self.sent.append(data)

        def close(self):
            pass

    sock = _RecordingSocket()
    peer = Peer(sock, ("203.0.113.1", 12345), node.p2p, outbound=False)
    assert not peer.handshake_ok, "sanity: a freshly-connected peer has not shaken hands yet"

    # _on_get_blocks unconditionally calls peer.send(...) at the end, so a
    # dispatched "get_blocks" that actually ran is directly observable here.
    node.p2p._dispatch(peer, {"t": "get_blocks", "from_height": 0})
    assert sock.sent == [], "a get_blocks before handshake must be dropped, not processed/answered"

    node.p2p._dispatch(peer, {"t": "hello", "network_magic": params.NETWORK_MAGIC,
                               "best_height": 0, "best_hash": node.chain.tip_hash})
    assert peer.handshake_ok, "a hello with a matching network_magic must complete the handshake"

    node.p2p._dispatch(peer, {"t": "get_blocks", "from_height": 0})
    assert sock.sent, "once handshake_ok is set, other message types must be processed and answered normally"


def test_finding10_broadcast_skips_a_peer_we_have_not_said_hello_to_yet():
    """Finding #10 (CONFIRMED, fixed): closes a race finding #9's fix
    exposed. A brand-new peer is appended to self.peers (making it a
    broadcast() target) before on_peer_connected() sends our OWN hello to
    it, so another thread's already-in-flight broadcast (e.g. a block just
    mined, or a tx just received from a different, already-connected peer)
    could reach that socket before our own hello does. Once finding #9
    made the remote side require a completed handshake before processing
    anything else, such a prematurely-delivered message would simply be
    silently dropped there. Fixed by having Peer.our_hello_sent gate
    broadcast()'s target list.
    """
    from sixcoin.p2p import P2PNode, Peer

    node_p2p = P2PNode("127.0.0.1", 0)  # socket is never bound: start() is never called

    class _RecordingSocket:
        def __init__(self):
            self.sent: list[bytes] = []

        def sendall(self, data):
            self.sent.append(data)

        def close(self):
            pass

    sock = _RecordingSocket()
    peer = Peer(sock, ("203.0.113.1", 12345), node_p2p, outbound=False)
    with node_p2p._peers_lock:
        node_p2p.peers.append(peer)
    assert not peer.our_hello_sent, "sanity: our own hello has not been sent to this peer yet"

    node_p2p.broadcast({"t": "inv_block", "hash": "aa" * 32})
    assert sock.sent == [], "a peer we haven't sent our own hello to yet must not be a broadcast target"

    peer.our_hello_sent = True  # simulates what Node._on_peer_connected now does right after sending hello
    node_p2p.broadcast({"t": "inv_block", "hash": "aa" * 32})
    assert sock.sent, "once our_hello_sent is set, broadcast must reach this peer normally"


def test_finding11_our_own_hello_is_sent_before_the_recv_thread_can_react_to_anything():
    """Finding #11 (CONFIRMED, fixed): P2PNode.connect() and _accept_loop()
    used to start this peer's recv thread BEFORE calling on_peer_connected
    (which sends our own hello). If the remote side replies fast enough --
    which it reliably does, since both sides send hello synchronously and
    immediately on connect -- this node's recv thread could process the
    remote's hello and react to it (Node._on_hello sending "get_blocks")
    before this node had sent its OWN hello out, reversing the write order
    on the socket to [get_blocks, hello] instead of [hello, get_blocks].
    The remote then receives "get_blocks" before this node's hello, which
    finding #9's handshake gate silently drops (not yet handshaken at that
    point) -- never retried afterward. This was a real, observed
    intermittent failure in tests/test_p2p_resilience.py's
    reconnect-after-partition tests (roughly 1/3 of runs) once finding #9
    was fixed, closed by sending our hello before starting the recv thread
    in both connect() and _accept_loop().

    Proven structurally: on_peer_connected must run, and complete, before
    the thread that would process a reaction to an inbound message is even
    started -- recorded here via call order, not real socket timing (which
    is exactly what made this intermittent rather than deterministic).
    """
    import threading as _threading
    from unittest import mock

    from sixcoin.block import genesis_block
    from sixcoin.node import Node

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    g = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", 0, g)  # P2P socket is never bound: start() is never called

    call_order: list[str] = []
    real_on_peer_connected = node._on_peer_connected

    def recording_on_peer_connected(peer):
        call_order.append("on_peer_connected")
        # Avoid a real socket write (this peer's socket is fake below).
        peer.our_hello_sent = True

    node.p2p.on_peer_connected = recording_on_peer_connected

    real_thread_init = _threading.Thread.__init__

    def recording_thread_init(self, *args, target=None, **kwargs):
        if target is not None and getattr(target, "__name__", "") == "_recv_loop":
            call_order.append("recv_loop_thread_started")
            target = lambda: None  # never actually run a real recv loop in this test
        real_thread_init(self, *args, target=target, **kwargs)

    class _FakeSocket:
        def settimeout(self, value):
            pass

        def sendall(self, data):
            pass

        def close(self):
            pass

    # Exercises the real connect() code path, against a fake socket (via
    # monkeypatching socket.create_connection), not a re-implementation of it.
    with mock.patch.object(_threading.Thread, "__init__", recording_thread_init):
        with mock.patch("socket.create_connection", return_value=_FakeSocket()):
            node.p2p.connect("127.0.0.1", 1)

    assert call_order == ["on_peer_connected", "recv_loop_thread_started"], (
        f"on_peer_connected (which sends our hello) must run before the recv thread starts, got {call_order}"
    )
    _ = real_on_peer_connected  # unused except to document what was swapped out


def test_finding12_mempool_rejects_a_spend_of_an_immature_coinbase_output():
    """Finding #12 (CONFIRMED, fixed): Mempool._lookup used to return
    whatever chain.utxo.get() gave back with no maturity check at all,
    unlike chainstate._validate_and_apply_txs's own lookup (which rejects
    an immature coinbase output). That let a tx spending a just-mined
    coinbase sit in the mempool as "accepted" -- confirmed via direct
    reproduction before this fix: mempool.accept() returned a fee instead
    of raising. The consequence is worse than a single bad tx: mine_blocks
    builds every candidate block template from select_for_block()'s fixed
    order, so a stuck immature-spend sitting anywhere in the pool makes
    chain.accept_block() reject *every* mined block forever (wasting the
    whole PoW attempt each time) and blocks every other queued tx behind
    it from ever being confirmed -- and since a node relays whatever its
    mempool accepts, the same stuck tx can reach and stall every other
    synced node's mining too, not just the one that first accepted it.
    """
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    mempool = Mempool(chain)
    mine_n(chain, mempool, 1, miner_kp.address)

    cb_entries = [(k, v) for k, v in chain.utxo.snapshot().items() if v.is_coinbase]
    assert cb_entries, "mine_n should have produced a coinbase UTXO"
    (txid, idx), entry = cb_entries[0]
    assert (chain.tip_height - entry.height) < params.COINBASE_MATURITY, "test setup must use a genuinely immature coinbase"

    w = Wallet(path="unused-in-memory-wallet.json")
    w.keys = [StoredKey(label="miner", secret_hex=miner_kp.secret_hex)]
    utxo = SpendableUTXO(txid=txid, index=idx, value=entry.value, address=miner_kp.address)
    req = prepare_send([utxo], miner_kp.address, amount=entry.value - 100, fee=100, change_address=miner_kp.address)
    immature_spend = approve_and_sign(req, w, use_hybrid_pq=False)

    try:
        mempool.accept(immature_spend)
    except MempoolRejectError:
        pass  # expected: rejected for the same reason a block containing it would be
    else:
        raise AssertionError("mempool accepted a spend of an immature coinbase output")


def test_finding13_block_template_selection_respects_the_byte_budget_not_only_the_tx_count():
    """Finding #13 (CONFIRMED, fixed): MAX_BLOCK_TXS * MAX_TX_SIZE_BYTES is
    ~100x MAX_BLOCK_SIZE_BYTES, so Mempool.select_for_block()'s tx-count
    cap alone never actually bounded the byte size of an assembled block,
    and build_block_template() included every tx it was given with no size
    check of its own. As few as ~20 full-size mempool txs together already
    exceed MAX_BLOCK_SIZE_BYTES -- which can happen under ordinary load,
    not just an attack -- and a tx's witness content isn't covered by its
    own signature (see Transaction.sighash_preimage), so a tx's size can be
    inflated *after* signing without invalidating it, making this trivial
    to trigger even with few real spendable outputs. Confirmed via direct
    reproduction before this fix: 25 padded ~80KB spends of real mature
    coinbases, once selected and assembled, produced a template well over
    MAX_BLOCK_SIZE_BYTES; mining it wasted a full PoW attempt, and
    accept_block then rejected the result as "block-too-large" -- forever,
    since nothing ever removed the stuck txs from the pool.
    """
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    mempool = Mempool(chain)
    need = 25
    mine_n(chain, mempool, params.COINBASE_MATURITY + need, miner_kp.address)
    utxos = mature_utxos(chain, miner_kp.address)[:need]
    assert len(utxos) == need, "test setup should produce {need} mature UTXOs"

    w = Wallet(path="unused-in-memory-wallet.json")
    w.keys = [StoredKey(label="miner", secret_hex=miner_kp.secret_hex)]

    padded_txs = []
    for u in utxos:
        req = prepare_send([u], miner_kp.address, amount=u.value - 1000, fee=1000, change_address=miner_kp.address)
        tx = approve_and_sign(req, w, use_hybrid_pq=False)
        tx.inputs[0].witness["padding"] = "ab" * 40_000  # ~80KB; doesn't affect signature validity
        mempool.accept(tx)
        padded_txs.append(tx)

    total_mempool_bytes = sum(t.serialized_size() for t in padded_txs)
    assert total_mempool_bytes > params.MAX_BLOCK_SIZE_BYTES, (
        "test setup should produce more mempool bytes than MAX_BLOCK_SIZE_BYTES -- otherwise this isn't exercising the bug"
    )

    selected = mempool.select_for_block()
    assert len(selected) < len(padded_txs), "selection must leave some txs out once the byte budget is hit"

    template = chain.build_block_template(chain.tip_height + 1, selected, miner_kp.address)
    assert template.serialized_size() <= params.MAX_BLOCK_SIZE_BYTES, (
        f"assembled template ({template.serialized_size()} bytes) must fit within "
        f"MAX_BLOCK_SIZE_BYTES ({params.MAX_BLOCK_SIZE_BYTES})"
    )


def test_finding14_rpc_rejects_requests_with_an_unexpected_host_header():
    """Finding #14 (CONFIRMED, fixed): the RPC server's only CSRF defense
    was rejecting any POST that carries an Origin header, which a browser
    attaches to every genuinely cross-origin request -- but a browser
    sends NO Origin header at all for a request it believes is
    same-origin, and DNS rebinding (repointing an attacker-controlled
    domain's DNS at 127.0.0.1 mid-session, after the browser already
    treats that domain as the page's own origin) is exactly a technique
    for making it believe that. What survives DNS rebinding unspoofed is
    the literal `Host` header value, which still reflects the URL the
    page's script targeted (the attacker's own domain:port) rather than
    wherever that domain's DNS currently resolves. The server previously
    never checked it at all -- and the GET endpoints (/info, /utxos,
    /balance, /log) had no CSRF defense whatsoever, Origin-based or
    otherwise, making them readable the same rebinding way even though
    POST already had *some* defense.
    """
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="finding14-test-node")
    rpc_port = _free_port()
    run_rpc_server(node, "127.0.0.1", rpc_port)

    try:
        # A real client's Host header always matches what it actually
        # connected to -- this must keep working.
        conn = http.client.HTTPConnection("127.0.0.1", rpc_port, timeout=5)
        conn.request("GET", "/info")
        resp = conn.getresponse()
        assert resp.status == 200, "a request with the real Host header must still be served"
        resp.read()
        conn.close()

        # The DNS-rebinding case: the TCP connection still physically
        # reaches 127.0.0.1 (DNS rebinding doesn't change that), but the
        # Host header reflects the attacker's own domain, which is what
        # http.client sends when a caller explicitly overrides it.
        for method, path, body in [("GET", "/info", None), ("POST", "/mine", '{"blocks":1,"address":"x"}')]:
            conn = http.client.HTTPConnection("127.0.0.1", rpc_port, timeout=5)
            headers = {"Host": "attacker-controlled-domain.example:1337"}
            if body is not None:
                headers["Content-Length"] = str(len(body))
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            assert resp.status == 403, f"{method} {path} with a spoofed Host header must be rejected, got {resp.status}"
            resp.read()
            conn.close()
    finally:
        node.p2p.stop()


def test_finding15_wallet_html_no_longer_loads_its_crypto_libraries_from_a_third_party_cdn():
    """Finding #15 (CONFIRMED, fixed): docs/wallet.html -- the page that
    generates or imports a real secp256k1 private key entirely client-side
    ("La clave nunca sale de esta página") -- dynamically imported its
    @noble/curves and @noble/hashes dependencies live from
    https://cdn.jsdelivr.net on every page load. Subresource Integrity
    cannot pin a dynamic `import()` (browsers don't support `integrity` on
    import() at all, only on <script> tags), so there was no way to detect
    if jsdelivr ever served different bytes for that exact URL -- a
    compromise of jsdelivr's edge infrastructure, or of the
    @noble/curves or @noble/hashes npm packages themselves, could have
    tampered with the exact code that handles a visitor's private key.

    The page's own known-answer self-test (a fixed key -> expected address
    comparison before enabling any input) substantially mitigates *wrong*
    output from tampered libraries (it fails safe, disabling the wallet
    with a clear error), but not a subtler attack that keeps output
    correct while exfiltrating the key through a side channel -- and the
    existing strict CSP (connect-src/img-src pinned to a short allowlist)
    already blocks the most obvious exfiltration channels (fetch/XHR/image
    beacons to an attacker origin), but a compromised library could still
    attempt a top-level navigation, a channel CSP has no directive for.

    Fixed by vendoring the exact pinned versions (@noble/curves@1.9.7,
    @noble/hashes@1.8.0) as static files under docs/vendor/, rewriting
    their internal cross-imports to local relative paths, and removing
    https://cdn.jsdelivr.net from the page's CSP script-src entirely (and
    from docs/index.html's CSP too, where it was present but never
    actually used). Verified via a real headless-browser run: the
    known-answer self-test still passes, generating and importing a
    wallet both work, and the resulting address for a fixed test key
    matches the address sixcoin.crypto computes for the same key on the
    mainnet profile -- confirmed independently of the page's own
    self-check, with zero console errors and zero failed network
    requests. This test only re-checks the static, file-based part (no
    browser available in this suite): that the CDN is gone from both
    pages' CSPs and HTML, and that every vendored file's own imports stay
    local -- not a substitute for that browser verification, which isn't
    automated here.
    """
    docs_dir = Path(__file__).resolve().parent.parent / "docs"
    wallet_html = (docs_dir / "wallet.html").read_text(encoding="utf-8")
    index_html = (docs_dir / "index.html").read_text(encoding="utf-8")

    assert "cdn.jsdelivr.net" not in wallet_html, "wallet.html must not reference the CDN anywhere"
    assert "cdn.jsdelivr.net" not in index_html, "index.html must not reference the CDN anywhere (it never used it)"
    assert not re.search(r"import\(['\"]https?://", wallet_html), "wallet.html must not dynamically import from any remote URL"

    vendor_dir = docs_dir / "vendor"
    expected_files = [
        "noble-secp256k1.js",
        "noble-hashes-sha256.js",
        "noble-hashes-ripemd160.js",
        "noble-hashes-sha2.js",
        "noble-hashes-hmac.js",
        "noble-hashes-utils.js",
        "noble-hashes-crypto.js",
    ]
    for name in expected_files:
        path = vendor_dir / name
        assert path.is_file(), f"expected vendored file {name} to exist"
        content = path.read_text(encoding="utf-8")
        # Only the harmless "Original file: /npm/..." comment line may
        # mention the CDN's path layout; no executable import may.
        for line in content.splitlines():
            if line.strip().startswith("*") or line.strip().startswith("/**"):
                continue
            assert "jsdelivr" not in line and "/npm/" not in line, (
                f"{name} must not import from the CDN's path layout outside of comments: {line[:120]!r}"
            )


def _tmp_wallet_path() -> Path:
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="sixcoin-finding16-"))
    return d / "wallet.json"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX permission bits don't apply on Windows")
def test_finding16_wallet_files_are_written_owner_only_not_default_permissions():
    """Finding #16 (CONFIRMED, fixed): Wallet.save() wrote its tmp file
    (then atomically renamed over the real wallet.json) with whatever the
    process's default umask left it at -- commonly 0644 (world-readable)
    on a POSIX system. migrate_to_encrypted()'s cleartext backup had the
    exact same gap, which is worse: it's an *always-cleartext* copy of the
    private keys, written at the exact moment a user is trying to harden
    their wallet's security. On a shared or multi-user host, any other
    local user could read a cleartext wallet's plaintext secret_hex/
    sec_hex values directly, or an encrypted one's ciphertext for offline
    passphrase brute-forcing, with no filesystem-level barrier at all --
    regardless of how strong the scrypt/AES-GCM encryption itself is. This
    is exactly the gap Bitcoin Core and essentially every serious wallet
    explicitly guards against by restricting the wallet file to its owner.
    """
    wallet_path = _tmp_wallet_path()
    w = Wallet(path=str(wallet_path))
    w.new_address(label="owner-only-test")

    mode = stat.S_IMODE(os.stat(wallet_path).st_mode)
    assert mode == 0o600, f"wallet.json must be owner-only (0600), got {oct(mode)}"

    encrypted_path = wallet_path.with_name(wallet_path.name + ".enc")
    w2 = Wallet(path=str(encrypted_path), passphrase="correct horse battery staple")
    w2.new_address(label="owner-only-encrypted-test")
    mode = stat.S_IMODE(os.stat(encrypted_path).st_mode)
    assert mode == 0o600, f"encrypted wallet file must be owner-only (0600), got {oct(mode)}"

    backup = migrate_to_encrypted(str(wallet_path), "another passphrase", keep_cleartext_backup=True)
    assert backup is not None and backup.exists(), "migration should have written a cleartext backup"
    mode = stat.S_IMODE(os.stat(backup).st_mode)
    assert mode == 0o600, f"the cleartext migration backup must be owner-only (0600), got {oct(mode)}"


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows-native ACL mechanism only applies on Windows")
def test_finding16_wallet_files_get_windows_acl_protection_on_windows():
    """Windows-native equivalent of the test above: Windows has no POSIX
    permission model, so `0o600` mode bits are a documented no-op there
    (see `_write_owner_only`'s docstring in sixcoin/wallet.py). Instead,
    `_restrict_to_current_user_windows` strips inherited ACEs and grants
    Full Control to the current user only via `icacls`. This reads back
    `icacls`'s own report on a freshly written wallet file -- not just
    that the call didn't raise -- and checks that no broad built-in group
    (which a parent directory's inherited ACL would otherwise carry onto
    every new file in it) still has access, and that the current user
    explicitly does.
    """
    import getpass
    import subprocess

    wallet_path = _tmp_wallet_path()
    w = Wallet(path=str(wallet_path))
    w.new_address(label="windows-acl-test")

    result = subprocess.run(["icacls", str(wallet_path)], capture_output=True, text=True, check=True, timeout=10)
    output = result.stdout

    for broad_group in ("Everyone", "BUILTIN\\Users", "Authenticated Users", "NT AUTHORITY\\Authenticated Users"):
        assert broad_group not in output, (
            f"wallet.json's ACL still grants access to {broad_group!r}, "
            f"not restricted to the current user: {output!r}"
        )
    user = getpass.getuser()
    assert user in output, f"expected current user {user!r} to have explicit ACL access: {output!r}"


def test_legitimate_zero_value_coinbase_still_accepted():
    """Guards against an overcorrection: a coinbase may always legitimately
    claim less than the maximum allowed, including exactly 0 -- which is
    also what a real block looks like once emission reaches zero toward the
    tail of the schedule (see tests/test_emission.py). Zero must not be
    swept up by the new non-negativity check alongside true negative values.
    """
    chain, attacker = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    cb_in = TxIn(prev_txid=COINBASE_PREV_TXID, prev_index=COINBASE_PREV_INDEX,
                 witness={"height": 1, "extra": "legit-zero-emission"})
    zero_coinbase = Transaction(inputs=[cb_in], outputs=[TxOut.to_address(0, attacker.address)])
    result = _mine_and_accept(chain, [zero_coinbase], 1)
    assert result in ("connected", "reorged")


def test_finding17_validate_script_shape_rejects_extra_and_missing_fields_and_unknown_types():
    """Finding #17 (2026-12-17), discovered by the directed Python/Rust
    differential fuzzing corpus (tests/test_differential_fuzz_corpus.py):
    `validate_script_shape` is the direct unit-level check on the function
    this finding added. See sixcoin/transaction.py's comment above
    COINBASE_PREV_TXID for the full root-cause explanation -- in short, an
    output script with an extra field used to hash differently in Rust
    (which silently dropped it) than in Python (which, before this fix,
    kept it as part of an untyped dict), a genuine cross-client consensus
    fork, not a cosmetic difference."""
    validate_script_shape({"type": "p2pkh", "hash160": "11" * 20})  # must not raise

    with pytest.raises(TxValidationError):
        validate_script_shape({"type": "p2pkh", "hash160": "11" * 20, "unexpected_field": "x"})
    with pytest.raises(TxValidationError):
        validate_script_shape({"type": "p2pkh"})  # missing hash160
    with pytest.raises(TxValidationError):
        validate_script_shape({"type": "p2wpkh_imaginary", "hash160": "11" * 20})
    with pytest.raises(TxValidationError):
        validate_script_shape("not-a-dict")


def test_finding17_non_coinbase_output_script_with_extra_field_is_rejected():
    """End-to-end version of the unit test above: a real, otherwise-valid
    signed transaction whose own output carries an extra script field must
    be rejected by verify_transaction, not silently accepted the way it
    was before this fix."""
    chain, owner = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 2, owner.address)
    utxo = mature_utxos(chain, owner.address)
    assert utxo, "need at least one mature UTXO to spend"
    spendable = utxo[0]

    good_script = TxOut.to_address(1, owner.address).script
    tampered_script = dict(good_script)
    tampered_script["unexpected_field"] = "would have hashed differently in Rust before finding #17"
    tx = Transaction(
        inputs=[TxIn(prev_txid=spendable.txid, prev_index=spendable.index)],
        outputs=[TxOut(value=spendable.value - 100, script=tampered_script)],
    )
    tx.sign_input_p2pkh(0, owner)

    def lookup(txid: str, index: int):
        if (txid, index) == (spendable.txid, spendable.index):
            return TxOut(value=spendable.value, script=good_script)
        return None

    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup, require_hybrid_pq=False)


def test_finding17_coinbase_output_script_with_extra_field_is_rejected():
    """Coinbase outputs never go through verify_transaction (it explicitly
    refuses coinbase transactions), so they need the same check applied
    separately in chainstate.py's coinbase-output loop -- this proves that
    path is covered too, not just the non-coinbase one above."""
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS)
    height = chain.tip_height + 1
    cb_in = TxIn(prev_txid=COINBASE_PREV_TXID, prev_index=COINBASE_PREV_INDEX,
                 witness={"height": height, "extra": "finding17-coinbase"})
    tampered_script = dict(TxOut.to_address(1, miner_kp.address).script)
    tampered_script["unexpected_field"] = "x"
    subsidy = params.subsidy_at_height(height)
    bad_coinbase = Transaction(inputs=[cb_in], outputs=[TxOut(value=subsidy, script=tampered_script)])
    template = chain.build_block_template(height, [], miner_kp.address)
    template.txs[0] = bad_coinbase
    found = miner.mine(template)
    assert found is not None
    with pytest.raises(ConsensusError):
        chain.accept_block(found)


def test_finding18_inbound_flood_cannot_starve_this_nodes_own_outbound_connections():
    """Finding #18 (2026-12-17): before this fix, P2PNode._accept_loop and
    P2PNode.connect shared the exact same "len(self.peers) >=
    MAX_PEER_CONNECTIONS" check -- a cheap flood of inbound connections
    (not even a handshake, just held open) could fill every slot and
    leave a node permanently unable to make ANY outbound connection of its
    own, including to its configured seed node: a textbook eclipse-attack
    precursor. MAX_INBOUND_PEER_CONNECTIONS reserves outbound headroom
    that inbound connections can never consume. See params.py's comment
    on MAX_INBOUND_PEER_CONNECTIONS for the full mechanism."""
    import sixcoin.params as params_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(params_module, "MAX_PEER_CONNECTIONS", 4)
        mp.setattr(params_module, "MAX_INBOUND_PEER_CONNECTIONS", 2)

        port_a = _free_port()
        node_a = P2PNode("127.0.0.1", port_a)
        node_a.start()
        port_b = _free_port()
        node_b = P2PNode("127.0.0.1", port_b)
        node_b.start()
        raw_sockets = []
        try:
            # Fill node_a's inbound sub-cap with connections that never
            # send anything at all -- the cheapest possible flood.
            for _ in range(2):
                raw_sockets.append(socket.create_connection(("127.0.0.1", port_a), timeout=5))
            time.sleep(0.3)
            assert len(node_a.peers) == 2, "inbound sub-cap should be exactly full"

            # A third inbound connection must now be refused -- the
            # stricter sub-cap, not the (still headroom-having) total cap.
            extra = socket.create_connection(("127.0.0.1", port_a), timeout=5)
            raw_sockets.append(extra)
            time.sleep(0.3)
            extra.settimeout(1)
            assert extra.recv(16) == b"", "a 3rd inbound connection must be refused once the inbound sub-cap is full"
            assert len(node_a.peers) == 2

            # But node_a's OWN outbound connection attempt (e.g. to its
            # seed node) must still succeed: total peers (2) is still
            # under MAX_PEER_CONNECTIONS (4), and the inbound flood above
            # must never be able to block this.
            peer = node_a.connect("127.0.0.1", port_b)
            assert peer is not None, "an inbound flood must never starve this node's own outbound connections"
            assert len(node_a.peers) == 3
        finally:
            for s in raw_sockets:
                try:
                    s.close()
                except OSError:
                    pass
            node_a.stop()
            node_b.stop()


def test_finding18_a_silent_connection_is_evicted_after_the_handshake_timeout():
    """Finding #18 (2026-12-17): a connection that is accepted but never
    sends a single byte used to occupy a peer slot forever, for free --
    the cheapest possible way to hold a slot open. PEER_HANDSHAKE_TIMEOUT_SECONDS
    bounds that. Uses a tiny timeout (monkeypatched) so the test runs fast;
    production's default (20s) is generous on purpose, see params.py."""
    import sixcoin.params as params_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(params_module, "PEER_HANDSHAKE_TIMEOUT_SECONDS", 0.3)

        port = _free_port()
        node = P2PNode("127.0.0.1", port)
        node.start()
        try:
            silent = socket.create_connection(("127.0.0.1", port), timeout=5)
            time.sleep(0.1)
            assert len(node.peers) == 1, "the connection should be accepted initially"

            time.sleep(0.6)  # past the 0.3s handshake timeout
            assert len(node.peers) == 0, "a connection that never sent anything must be evicted after the timeout"
            silent.settimeout(1)
            assert silent.recv(16) == b"", "the node should have closed its end"

            # A peer that DOES send something before the timeout must be
            # unaffected by it afterwards, even well past the same window.
            received = []
            node.on("tx", lambda peer, msg: received.append(msg))
            talkative = socket.create_connection(("127.0.0.1", port), timeout=5)
            talkative.sendall((json.dumps({"t": "tx", "payload": "legit"}) + "\n").encode())
            time.sleep(0.1)
            assert len(received) == 1
            time.sleep(0.6)  # well past the handshake timeout -- must not matter now
            assert len(node.peers) == 1, "a peer that already sent data must not be punished by the handshake timeout"
        finally:
            node.stop()


def test_finding19_persist_failure_during_mining_does_not_abort_the_mining_loop(tmp_path):
    """Finding #19 (2026-12-17): Node._persist_chain() used to be called
    unguarded from mine_blocks(). A disk I/O error there (full disk, a
    revoked permission, a flaky mount) propagated straight out of
    mine_blocks(), aborting the whole mining loop -- and whatever called
    it, e.g. an RPC /mine request -- after the block's chain/mempool state
    had already been applied in memory. Every remaining block in `count`,
    plus the log line and the P2P broadcast for the block that DID get
    mined, were silently skipped. Rust's node.rs::mine_blocks already
    caught and logged this instead of propagating it; this test proves
    Python now does the same."""
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    store = str(tmp_path / "chain.json")
    node = Node("127.0.0.1", _free_port(), genesis, chain_store=store)

    def _broken_replace(self, target):
        raise OSError("disk full (simulated)")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "replace", _broken_replace)
        mined = node.mine_blocks(3, kp.address)

    assert len(mined) == 3, "a persist I/O failure must not abort the mining loop"
    assert node.chain.tip_height == 3, "every block must still get mined and accepted despite the persist failure"


def test_finding19_persist_failure_during_p2p_block_receipt_does_not_skip_orphan_resolution(tmp_path):
    """Finding #19 (2026-12-17): the same unguarded _persist_chain() call
    inside _try_accept_block() meant a persist I/O error would skip the
    broadcast() and _resolve_orphans() calls that follow it in that
    method, every single time a block came in over P2P while the error
    persisted -- with no retry. Concretely: an orphan block waiting on
    exactly this block as its parent would never get resolved, because
    nothing else ever calls _resolve_orphans() for that specific hash
    again. Reproduced here without any real network: a block at height 2
    is submitted (and parked as an orphan, since height 1 is unknown to
    this node yet) before the real height-1 block is submitted with
    persist broken."""
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    store = str(tmp_path / "chain.json")
    node = Node("127.0.0.1", _free_port(), genesis, chain_store=store)

    # Build two real, validly-mined blocks (heights 1 and 2) using a
    # throwaway chain/mempool built from the SAME genesis object -- never
    # touching node.chain -- so node can later accept them as its own.
    chain2 = Blockchain(genesis, require_hybrid_pq=False)
    mempool2 = Mempool(chain2)
    block1_hash, block2_hash = mine_n(chain2, mempool2, 2, kp.address)
    block1 = chain2.get_block(block1_hash)
    block2 = chain2.get_block(block2_hash)

    # Submit the height-2 block first: node.chain doesn't know its parent
    # yet, so it is parked as an orphan, not connected.
    node._try_accept_block(block2, None)
    assert node.chain.tip_height == 0
    assert block2_hash in node.orphans

    def _broken_replace(self, target):
        raise OSError("disk full (simulated)")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "replace", _broken_replace)
        node._try_accept_block(block1, None)  # must not raise

    assert node.chain.tip_height == 2, (
        "the orphaned height-2 block must still be resolved onto the tip "
        "even though persisting height 1 failed"
    )
    assert block2_hash not in node.orphans


def test_finding20_validate_script_shape_rejects_out_of_range_multisig_thresholds():
    """Finding #20 (2026-12-17): direct unit test of the new m/pubkeys
    range check. m=0, m negative, m > len(pubkeys), m as bool/float, and
    an empty pubkeys list must all be rejected for both "p2ms" and
    "p2ms_hybrid"; a valid threshold must still be accepted."""
    pk = "02" + "ab" * 32

    for script_type, extra in (("p2ms", {}), ("p2ms_hybrid", {"pq_hashes": {pk: "cd" * 32}})):
        with pytest.raises(TxValidationError):
            validate_script_shape({"type": script_type, "m": 0, "pubkeys": [pk], **extra})
        with pytest.raises(TxValidationError):
            validate_script_shape({"type": script_type, "m": -1, "pubkeys": [pk], **extra})
        with pytest.raises(TxValidationError):
            validate_script_shape({"type": script_type, "m": 2, "pubkeys": [pk], **extra})
        with pytest.raises(TxValidationError):
            validate_script_shape({"type": script_type, "m": True, "pubkeys": [pk], **extra})
        with pytest.raises(TxValidationError):
            validate_script_shape({"type": script_type, "m": 1, "pubkeys": [], **extra})
        validate_script_shape({"type": script_type, "m": 1, "pubkeys": [pk], **extra})  # must not raise


def test_finding20_an_m_equals_zero_multisig_output_can_no_longer_be_spent_with_zero_signatures():
    """Finding #20 (2026-12-17): the critical, fund-impacting reproduction.
    Before this fix: a transaction creating a "p2ms" output with m=0 was
    accepted by verify_transaction (nothing checked m's range on the
    output-creation path -- only the wallet's own _p2ms_script constructor
    did, which a hand-crafted transaction simply bypasses). Once mined,
    verify_transaction's own spend-side check
    (`len(valid_pubkeys_used) < script["m"]`) is "0 < 0" for m=0, so
    ANYONE -- not just some intended signer, with no key at all -- could
    then spend it by attaching an empty sigs list. Reproduced here
    end-to-end: mine a real coinbase to maturity, spend it into a
    hand-crafted m=0 multisig output, confirm that tx is now rejected at
    creation (closing the hole before the UTXO can ever exist)."""
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxo = mature_utxos(chain, kp.address)[0]

    attacker_kp = crypto.KeyPair.generate()
    evil_script = {"type": "p2ms", "m": 0, "pubkeys": [attacker_kp.pubkey_hex]}
    txin = TxIn(prev_txid=utxo.txid, prev_index=utxo.index, witness={})
    txout = TxOut(value=utxo.value - 10, script=evil_script)
    tx = Transaction(inputs=[txin], outputs=[txout])
    tx.sign_input_p2pkh(0, kp)

    with pytest.raises(TxValidationError, match="m=0"):
        verify_transaction(tx, chain.utxo.get, require_hybrid_pq=False)


def test_finding20_mempool_and_block_validation_both_independently_reject_it():
    """Finding #20 follow-up (2026-12-18): the two tests above call
    verify_transaction() directly or in isolation. This one confirms the
    fix is reachable from both real-world entry points a transaction can
    take into a running node: Mempool.accept() (the normal path, for any
    honest or dishonest peer broadcasting a transaction) and
    Blockchain.accept_block() (the path a miner who skips the mempool
    entirely and hand-builds a block would hit instead) -- so there is no
    route into either consensus-visible state (the mempool or the chain)
    that misses this check, not just the single call site exercised above."""
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxo = mature_utxos(chain, kp.address)[0]

    attacker_kp = crypto.KeyPair.generate()
    evil_script = {"type": "p2ms", "m": 0, "pubkeys": [attacker_kp.pubkey_hex]}
    txin = TxIn(prev_txid=utxo.txid, prev_index=utxo.index, witness={})
    txout = TxOut(value=utxo.value - 10, script=evil_script)
    tx = Transaction(inputs=[txin], outputs=[txout])
    tx.sign_input_p2pkh(0, kp)

    with pytest.raises(MempoolRejectError, match="m=0"):
        mempool.accept(tx)

    # A miner bypassing the mempool: hand-build a block containing the
    # malicious tx directly (never calling mempool.accept at all) and feed
    # it straight to accept_block, the same way a received block from a
    # peer would be.
    height = chain.tip_height + 1
    coinbase = Transaction.new_coinbase(height, kp.address, params.subsidy_at_height(height))
    template = Block(
        height=height,
        prev_hash=chain.tip_hash,
        timestamp=int(time.time()),
        target=chain.next_target(chain.blocks[chain.tip_hash]),
        nonce=0,
        txs=[coinbase, tx],
    )
    found = miner.mine(template)
    assert found is not None, "miner exhausted max_attempts; lower difficulty_bits for tests"
    with pytest.raises(ConsensusError, match="m=0"):
        chain.accept_block(found)


def test_finding21_new_coinbase_always_carries_the_local_dev_network_quirk():
    """Finding #21 (2026-12-18): confirmed by direct inspection of the live
    seed node that the committed, launched mainnet genesis -- and every
    coinbase mined since, height 0 through the current tip -- carries
    network="sixcoin-local-testnet-1" in its coinbase transaction, even
    though the node runs under --network-profile mainnet
    (network_magic="sixcoin-mainnet" confirmed live via /info and the P2P
    hello handshake) and correctly rejects a real (non-coinbase) submitted
    transaction stamped with the local-dev magic as "wrong network magic".

    Root cause: Transaction.network's dataclass default
    (`network: str = params.NETWORK_MAGIC`) is evaluated once at module
    import time, not fresh on each construction, and new_coinbase() never
    overrides it. This is harmless in practice -- coinbase transactions
    never go through verify_transaction's network check at all -- and it
    is now permanently baked into the real chain's history, so it must
    NOT be fixed: doing so would change the hash of every future coinbase
    relative to what Rust's own, deliberately-matching new_coinbase
    (rust/core/src/tx.rs, see its own test
    coinbase_txid_matches_network_quirk) and the already-mined chain on
    disk produce, which is a fork, not a fix.

    This test exists so that behavior stays pinned: if someone "fixes" the
    dataclass default or new_coinbase to read the live profile, this test
    fails loudly instead of the change silently shipping as a consensus
    break. See the long comment on Transaction.network and
    docs/ROADMAP_PENDING.md's "known quirks" section."""
    try:
        params.apply_network_profile("mainnet")
        assert params.NETWORK_MAGIC == "sixcoin-mainnet"
        kp = crypto.KeyPair.generate()
        coinbase = Transaction.new_coinbase(0, kp.address, params.subsidy_at_height(0), extra="genesis")
        assert coinbase.network == "sixcoin-local-testnet-1"
    finally:
        params.apply_network_profile("local-dev")


def test_real_mainnet_genesis_hash_matches_published_value():
    """Golden-vector regression test, Python side -- the exact counterpart
    of Rust's real_mainnet_genesis_hash_matches_published_value
    (rust/core/src/block.rs). Loads the real, committed
    network/mainnet_genesis.json (never to be regenerated -- see
    docs/MAINNET_JOIN_GUIDE.md) and confirms this Python implementation
    computes the exact same hash the live seed node itself reports for its
    own height-0 block, confirmed directly against its RPC 2026-12-18:
    b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a.

    This, together with the Rust test above and
    docs/GENESIS_REPRODUCIBILITY_REPORT.md's documented `genesis-init`
    re-run (which reproduces the file byte-for-byte, not just the hash),
    is the three-way, implementation-independent confirmation that finding
    #21's quirk is really what's in the official genesis, not a
    transcription error in this audit's own documentation -- and that an
    auditor never has to trust the live seed node's own self-report to
    verify this."""
    repo_root = Path(__file__).resolve().parent.parent
    raw = json.loads((repo_root / "network" / "mainnet_genesis.json").read_text())
    assert raw["network_profile"] == "mainnet"
    block = Block.from_dict(raw["genesis"])
    assert block.block_hash() == "b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a"
    # And, per finding #21: the quirk really is in this exact file, not
    # just asserted about it elsewhere.
    assert raw["genesis"]["txs"][0]["network"] == "sixcoin-local-testnet-1"


def test_finding22_on_inv_block_falls_back_to_a_batched_request_once_the_gap_is_large():
    """Finding #22 (2026-12-18): reproduced directly by mining 105 blocks
    in quick succession on one node while a second, already-connected peer
    tried to keep up purely via one-inv_block-per-block gossip -- it
    stalled partway through every run (exact stall height varied: 59, 65,
    66, 92, 94, 103 across repeated trials), with no error, no rejected
    block, no orphan -- just a height that silently stopped advancing.
    Root cause: PEER_RATE_LIMIT_BURST/_MSGS_PER_SEC (sixcoin/p2p.py's
    _recv_loop) silently drops inv_block messages once a burst exceeds the
    token bucket, and nothing re-announces a dropped one -- inv_block is
    the ONLY mechanism by which an already-connected, already-caught-up
    peer learns about new blocks (the batched get_blocks catch-up in
    _on_hello only ever fires once, at initial handshake time).

    _on_inv_block's partial mitigation: once the just-announced height is
    more than MAX_ORPHAN_BLOCKS // 2 ahead of the local tip, request a
    batch via get_blocks (the same bounded path _on_hello already uses)
    instead of trusting single-block orphan-chaining to ever catch up.
    This test exercises that branch directly and deterministically --
    real end-to-end bursts are exactly the kind of timing-dependent
    scenario that makes a flaky CI test, and the lifecycle test
    (tests/test_mainnet_lifecycle_isolated.py) already demonstrates, with
    a real two-node P2P burst, that gossip alone can still get a peer
    stuck even with this mitigation in place (it had to add its own
    reconnect-triggered resync on top, via the untouched, pre-existing
    _on_hello catch-up path) -- so this mitigation is a real improvement,
    NOT a complete fix. See docs/SECURITY_AUDIT_2026-12-16.md's #22
    section for the honest severity assessment and what remains open."""
    class _FakePeer:
        def __init__(self):
            self.sent: list[dict] = []

        def send(self, msg: dict) -> None:
            self.sent.append(msg)

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="finding22-test-node")
    mine_n(node.chain, node.mempool, 10, kp.address)
    assert node.chain.tip_height == 10

    # A nearby announcement (gap=5, well under the MAX_ORPHAN_BLOCKS//2
    # threshold) must still use the original, cheap single-block request --
    # the mitigation must not change behavior for the normal, non-bursty case.
    peer_near = _FakePeer()
    node._on_inv_block(peer_near, {"hash": "deadbeef" * 8, "height": 15})
    assert peer_near.sent == [{"t": "get_block", "hash": "deadbeef" * 8}]

    # A far announcement (gap well past MAX_ORPHAN_BLOCKS//2) must trigger
    # the batched fallback instead -- this is the actual fix for finding #22's
    # "stuck permanently with no symptom" failure mode: it gives a stalled
    # peer a real way to notice and recover, as long as at least one
    # inv_block for a sufficiently-far-ahead height gets through.
    assert params.MAX_ORPHAN_BLOCKS >= 10  # sanity: the gap below must exceed half of it
    far_height = node.chain.tip_height + params.MAX_ORPHAN_BLOCKS
    peer_far = _FakePeer()
    node._on_inv_block(peer_far, {"hash": "cafebabe" * 8, "height": far_height})
    assert peer_far.sent == [{"t": "get_blocks", "from_height": node.chain.tip_height}]

    # A block hash the node already has (in chain.blocks) or already has as
    # an orphan must still be a complete no-op either way -- the mitigation
    # must not re-request anything already known.
    known_hash = node.chain.tip_hash
    peer_known = _FakePeer()
    node._on_inv_block(peer_known, {"hash": known_hash, "height": node.chain.tip_height})
    assert peer_known.sent == []


def test_finding22_periodic_reconciliation_recovers_even_with_total_gossip_blackout():
    """Finding #22's REAL fix (2026-12-18, follow-up to the partial
    inv_block-gap mitigation tested above): Node._sync_reconcile_loop is a
    periodic, gossip-INDEPENDENT backstop. This test proves that
    independence directly and deterministically, rather than trying to
    reproduce a real, timing-dependent rate-limiter drop (which the
    now-superseded partial mitigation's own test already covers at the
    unit level, and which is inherently flaky as an end-to-end
    reproduction): node_a's P2P broadcast is patched to drop 100% of
    inv_block messages -- a total gossip blackout, strictly worse than
    anything the real rate limiter would ever actually do -- and node_b
    must still converge, using nothing but the periodic ping/pong height
    refresh and bounded get_blocks requests _sync_reconcile_loop sends on
    its own fixed timer, independent of whether a single block is ever
    announced to it."""
    import sixcoin.params as params_module

    with pytest.MonkeyPatch.context() as mp:
        # Fast timers so this test runs in well under a second of real
        # reconciliation activity, not the production defaults (2s/5s/8s).
        mp.setattr(params_module, "SYNC_RECONCILE_INTERVAL_SECONDS", 0.05)
        mp.setattr(params_module, "PING_INTERVAL_SECONDS", 0.05)
        mp.setattr(params_module, "SYNC_REQUEST_TIMEOUT_SECONDS", 0.3)

        kp = crypto.KeyPair.generate()
        target = params.target_from_bits(TEST_DIFFICULTY_BITS)
        genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

        node_a = Node("127.0.0.1", _free_port(), genesis, name="finding22-blackout-a")
        node_b = Node("127.0.0.1", _free_port(), genesis, name="finding22-blackout-b")
        node_a.start()
        node_b.start()
        peer = node_b.connect_peer(node_a.p2p.host, node_a.p2p.port)
        assert peer is not None and peer.alive

        try:
            # Total blackout: every inv_block broadcast from node_a is
            # silently swallowed, forever -- node_b's recv loop will never
            # see a single one, for any block mined below. Every OTHER
            # message type (hello, ping/pong, get_blocks/blocks) is passed
            # through unmodified -- this isolates the one mechanism under
            # test (periodic reconciliation) from the one being bypassed
            # (gossip), rather than blocking all P2P traffic.
            real_broadcast = node_a.p2p.broadcast

            def broadcast_dropping_inv_block(msg, exclude=None):
                if msg.get("t") == "inv_block":
                    return
                real_broadcast(msg, exclude=exclude)

            node_a.p2p.broadcast = broadcast_dropping_inv_block

            # The real production mining path (the same one RPC's /mine
            # endpoint calls) -- not the test-only mine_n helper, which
            # never touches P2P at all and so wouldn't actually exercise
            # the patched broadcast above.
            mined = node_a.mine_blocks(10, kp.address)
            assert len(mined) == 10

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and node_b.chain.tip_height != node_a.chain.tip_height:
                time.sleep(0.02)

            assert node_b.chain.tip_height == node_a.chain.tip_height, (
                f"node_b never converged via periodic reconciliation alone "
                f"(stuck at {node_b.chain.tip_height}, node_a at {node_a.chain.tip_height}) "
                f"-- sync_status: {node_b.sync_status()}"
            )
            assert node_b.chain.tip_hash == node_a.chain.tip_hash
            # And it really did go through the reconciliation loop's own
            # get_blocks path, not some other mechanism -- confirms this
            # test is actually exercising what it claims to.
            assert node_b.sync_status()["stats"]["get_blocks_sent"] >= 1
        finally:
            node_a.stop()
            node_b.stop()


def test_finding22_sync_requests_to_one_peer_are_deduplicated_not_doubled():
    """Finding #22: Node._reconcile_one_peer must never have two
    get_blocks requests outstanding to the same peer at once -- a second
    reconciliation tick arriving before the first request resolves (or
    times out) must be a no-op for that peer, not a duplicate request.
    This is the request-deduplication property from the finding #22
    follow-up requirements, tested directly and deterministically rather
    than by timing a real double-tick."""
    class _FakePeer:
        def __init__(self):
            self.sent: list[dict] = []
            self.best_height = 999
            self.addr = ("127.0.0.1", 1)

        def send(self, msg: dict) -> None:
            self.sent.append(msg)

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="finding22-dedup-test-node")

    peer = _FakePeer()
    now = time.monotonic()
    node._reconcile_one_peer(peer, now, 0, genesis.block_hash())
    get_blocks_sent = [m for m in peer.sent if m["t"] == "get_blocks"]
    assert len(get_blocks_sent) == 1

    # A second tick, a moment later, well within SYNC_REQUEST_TIMEOUT_SECONDS:
    # the first request is still outstanding -- must not send a second one
    # (a ping may still be sent again once PING_INTERVAL_SECONDS has
    # elapsed, which is fine and unrelated to this dedup property).
    node._reconcile_one_peer(peer, now + 0.01, 0, genesis.block_hash())
    get_blocks_sent = [m for m in peer.sent if m["t"] == "get_blocks"]
    assert len(get_blocks_sent) == 1, "a sync request already in flight must not be duplicated"


def test_finding22_repeated_timeouts_mark_a_peer_stale_with_growing_backoff():
    """Finding #22: a peer that never responds (stale-but-connected) must
    be detected -- marked 'stale' in sync_stats/sync_status after
    SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE consecutive timeouts -- and
    retried with a growing (capped) backoff, never abandoned outright and
    never retried faster and faster. Driven with synthetic, monotonically
    increasing timestamps so this test is instant and exact, not a real
    multi-second wait."""
    class _FakePeer:
        def __init__(self):
            self.sent: list[dict] = []
            self.best_height = 999
            self.addr = ("127.0.0.1", 2)

        def send(self, msg: dict) -> None:
            self.sent.append(msg)

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="finding22-stale-test-node")
    peer = _FakePeer()

    t = time.monotonic()
    state = node._get_sync_state(peer)
    seen_backoffs = []
    for i in range(params.SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE + 1):
        node._reconcile_one_peer(peer, t, 0, genesis.block_hash())  # sends (or finds already-sent) a request
        assert state.sync_in_flight_from is not None
        # Jump past the timeout without any response ever arriving --
        # the next tick must detect and count this as a failure.
        t += params.SYNC_REQUEST_TIMEOUT_SECONDS + 0.01
        node._reconcile_one_peer(peer, t, 0, genesis.block_hash())
        assert state.sync_in_flight_from is None, "a timed-out request must be cleared, not left dangling"
        seen_backoffs.append(state.backoff_until - t)
        t += state.backoff_until - t + 0.01  # advance past this peer's own backoff window before the next attempt

    assert state.stale is True, "repeated timeouts must eventually mark the peer stale"
    assert state.consecutive_failures >= params.SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE
    # Backoff must grow (not stay flat, not shrink) and stay bounded.
    assert seen_backoffs == sorted(seen_backoffs), f"backoff must be non-decreasing across failures: {seen_backoffs}"
    assert max(seen_backoffs) <= params.SYNC_MAX_BACKOFF_SECONDS


def test_finding22_an_implausible_peer_height_is_never_chased():
    """Finding #22's follow-up requirement: "do not trust peer-reported
    height... without validating the corresponding chain" / "protection
    against malicious height announcements." A peer claiming a height far
    beyond anything plausible must not be recorded as this node's picture
    of that peer at all -- so _reconcile_one_peer never spends even one
    bounded sync attempt chasing a lie, and sync_status never reports a
    wildly incorrect 'behind_by' figure for it either."""
    class _FakePeer:
        def __init__(self):
            self.sent: list[dict] = []
            self.best_height = -1
            self.addr = ("127.0.0.1", 3)

        def send(self, msg: dict) -> None:
            self.sent.append(msg)

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="finding22-implausible-test-node")
    peer = _FakePeer()

    with node.lock:
        node._update_peer_height(peer, node.chain.tip_height + params.MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD + 1, "whatever")
    assert peer.best_height == -1, "an implausible height claim must be ignored, not stored"
    assert node.sync_stats["implausible_heights_ignored"] == 1

    # A real peer's genuinely-ahead-but-plausible height must still work normally.
    with node.lock:
        node._update_peer_height(peer, node.chain.tip_height + 5, "a-real-looking-hash")
    assert peer.best_height == node.chain.tip_height + 5
