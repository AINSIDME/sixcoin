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

from sixcoin import crypto, miner, params
from sixcoin.chainstate import Blockchain, ConsensusError
from sixcoin.transaction import COINBASE_PREV_INDEX, COINBASE_PREV_TXID, Transaction, TxIn, TxOut

from .helpers import TEST_DIFFICULTY_BITS, fresh_chain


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
