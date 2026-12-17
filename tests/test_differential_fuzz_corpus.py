"""Security audit, 2026-12-17: directed Python<->Rust differential fuzzing.

The audit prompt explicitly asked for "pruebas diferenciales Python/Rust,
fuzzing dirigido" and flagged that no systematic battery existed yet,
beyond the hand-picked parity tests in
rust/core/tests/security_audit_hybrid_parity.rs (which only check that a
FEW specific, already-known-good cases encode/verify the same way in both
languages).

This file builds a directed battery of transaction-shaped edge cases --
some deliberately valid, most deliberately malformed in one specific way
each -- runs every one through the real Python validation path
(`Transaction.from_dict` -> `verify_transaction`/`verify_non_coinbase_input`,
exactly what `sixcoin/node.py::_on_tx` does with a transaction received
from an untrusted peer), and records the accept/reject verdict alongside
the raw case data as one line of JSON in
tests/fixtures/differential_corpus.jsonl.

rust/core/tests/security_audit_differential_corpus.rs reads that same
file, runs every case through the real Rust validation path
(`Transaction::from_json` -> `Transaction::verify`, exactly what
rust/node/src/node.rs::on_tx does), and asserts its accept/reject verdict
matches Python's. A mismatch there would be an actual Python/Rust
consensus fork: a transaction one client's mempool/block validation would
accept and the other would reject, or vice versa.

This is corpus-based differential testing, not coverage-guided fuzzing
(no cargo-fuzz/AFL corpus-mutation loop exists for either language here) --
it directly answers "fuzzing dirigido" (each case targets one specific
rule) rather than "fuzzing" in the random/coverage-guided sense. Building
a true coverage-guided differential fuzzer would require either a
long-running mutation campaign or FFI bindings between the two language
runtimes; neither exists yet, and this file documents that limitation
rather than silently claiming to be exhaustive.

IMPORTANT: this file intentionally does NOT compare exact error messages
or exception types between languages -- those legitimately differ (e.g. a
p2pkh script missing its required "hash160" key raises Python's bare
KeyError, not TxValidationError, while Rust's Script::from_json rejects
the same shape cleanly as TxError::Malformed at parse time; both are
caught generically upstream -- sixcoin/p2p.py's `_recv_loop`'s
`except Exception` and Rust's `on_tx`'s Result-based, panic-free design --
so neither crashes a node, but the *shape* of the failure differs). What
must match is the one fact that is actually consensus-relevant: does this
transaction end up accepted or rejected.
"""
from __future__ import annotations

import json
from pathlib import Path

from sixcoin import crypto, params
from sixcoin.transaction import (
    Transaction,
    TxIn,
    TxOut,
    TxValidationError,
    verify_transaction,
)

CORPUS_PATH = Path(__file__).parent / "fixtures" / "differential_corpus.jsonl"


def _lookup_from(spent_outputs: list[dict]):
    table = {(s["prev_txid"], s["prev_index"]): TxOut(value=s["value"], script=s["script"]) for s in spent_outputs}

    def lookup(txid: str, index: int):
        return table.get((txid, index))

    return lookup


def _run_case(tx: Transaction, spent_outputs: list[dict], require_hybrid_pq: bool) -> tuple[bool, str, str | None]:
    """Returns (accepts, outcome, detail) where outcome is one of
    "ok" / "rejected_cleanly" / "rejected_via_unexpected_exception"."""
    try:
        verify_transaction(tx, _lookup_from(spent_outputs), require_hybrid_pq=require_hybrid_pq)
        return True, "ok", None
    except TxValidationError as e:
        return False, "rejected_cleanly", str(e)
    except Exception as e:  # noqa: BLE001 -- deliberately broad: see module docstring
        return False, "rejected_via_unexpected_exception", f"{type(e).__name__}: {e}"


def _spent(prev_txid: str, prev_index: int, txout: TxOut) -> dict:
    return {"prev_txid": prev_txid, "prev_index": prev_index, "value": txout.value, "script": txout.script}


def _build_corpus() -> list[dict]:
    params.apply_network_profile("local-dev")  # pin global state regardless of test execution order
    cases: list[dict] = []

    owner = crypto.KeyPair.generate()
    stranger = crypto.KeyPair.generate()
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    pq_pub2, pq_sec2 = crypto.pq_generate_keypair()

    a, b, c = (crypto.KeyPair.generate() for _ in range(3))
    pqa, pqa_sec = crypto.pq_generate_keypair()
    pqb, pqb_sec = crypto.pq_generate_keypair()
    pqc, pqc_sec = crypto.pq_generate_keypair()

    def add(case_id: str, note: str, tx: Transaction, spent: list[dict], require_hybrid_pq: bool = False):
        accepts, outcome, detail = _run_case(tx, spent, require_hybrid_pq)
        cases.append(
            {
                "id": case_id,
                "note": note,
                "require_hybrid_pq": require_hybrid_pq,
                "network_magic": params.NETWORK_MAGIC,
                "max_tx_size_bytes": params.MAX_TX_SIZE_BYTES,
                "tx": tx.to_dict(),
                "spent_outputs": spent,
                "python_accepts": accepts,
                "python_outcome": outcome,
                "python_detail": detail,
            }
        )

    # --- baseline accepts: one per script type -----------------------
    spent_out = TxOut.to_address(100, owner.address)
    tx = Transaction(inputs=[TxIn(prev_txid="aa" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    add("ok_baseline_p2pkh", "a vanilla valid p2pkh spend", tx, [_spent("aa" * 32, 0, spent_out)])

    spent_hyb = TxOut.to_hybrid_address(100, owner.address, pq_pub)
    tx = Transaction(inputs=[TxIn(prev_txid="bb" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub, pq_sec))
    add("ok_baseline_p2pkh_hybrid", "a vanilla valid p2pkh_hybrid spend with the committed PQ key", tx, [_spent("bb" * 32, 0, spent_hyb)])

    spent_ms = TxOut.to_multisig(100, 2, [a.pubkey_hex, b.pubkey_hex, c.pubkey_hex])
    tx = Transaction(inputs=[TxIn(prev_txid="cc" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_multisig(0, a)
    tx.sign_input_multisig(0, b)
    add("ok_baseline_p2ms", "a valid 2-of-3 multisig spend", tx, [_spent("cc" * 32, 0, spent_ms)])

    spent_msh = TxOut.to_hybrid_multisig(100, 2, [(a.pubkey_hex, pqa), (b.pubkey_hex, pqb), (c.pubkey_hex, pqc)])
    tx = Transaction(inputs=[TxIn(prev_txid="dd" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_multisig_hybrid(0, a, (pqa, pqa_sec))
    tx.sign_input_multisig_hybrid(0, b, (pqb, pqb_sec))
    add("ok_baseline_p2ms_hybrid", "a valid 2-of-3 hybrid multisig spend, each signer revealing their own committed PQ key", tx, [_spent("dd" * 32, 0, spent_msh)])

    # --- structural / transaction-level rejections --------------------
    tx = Transaction(inputs=[TxIn(prev_txid="ee" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)], network="attacker-network")
    tx.sign_input_p2pkh(0, owner)
    add("wrong_network", "network magic doesn't match this chain's -- must be rejected regardless of a valid signature", tx, [_spent("ee" * 32, 0, TxOut.to_address(100, owner.address))])

    tx = Transaction(inputs=[TxIn(prev_txid="ff" * 32, prev_index=0), TxIn(prev_txid="ff" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    tx.sign_input_p2pkh(1, owner)
    add("duplicate_input", "both inputs reference the identical outpoint -- must be rejected before any signature work", tx, [_spent("ff" * 32, 0, TxOut.to_address(100, owner.address))])

    tx = Transaction(inputs=[TxIn(prev_txid="11" * 32, prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    tx.inputs[0].witness["padding"] = "ab" * 60_000  # pushes serialized_size() over MAX_TX_SIZE_BYTES (100_000)
    add("tx_too_large", "witness padding (not covered by the signature) pushes the tx over MAX_TX_SIZE_BYTES", tx, [_spent("11" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- output value type confusion (finding #6's exact class) -------
    def value_case(case_id: str, bad_value, note: str):
        txin = TxIn(prev_txid="22" * 32, prev_index=0)
        out = TxOut(value=bad_value, script=TxOut.to_address(1, stranger.address).script)
        tx = Transaction(inputs=[txin], outputs=[out])
        tx.sign_input_p2pkh(0, owner)
        add(case_id, note, tx, [_spent("22" * 32, 0, TxOut.to_address(10_000, owner.address))])

    value_case("output_value_zero", 0, "a zero-value output must be rejected")
    value_case("output_value_negative", -5, "a negative-value output must be rejected")
    value_case("output_value_bool_true", True, "a bool True must not be silently accepted as integer 1 (finding #6)")
    value_case("output_value_bool_false", False, "a bool False must not be silently accepted as integer 0 (finding #6)")
    value_case("output_value_float_integral", 100.0, "an integral-looking float must still be rejected (finding #6)")
    value_case("output_value_float_fractional", 100.5, "a fractional float must be rejected")
    value_case("output_value_string_numeric", "100", "a numeric string is not an integer and must be rejected")
    value_case("output_value_null", None, "a null value must be rejected")

    # u64::MAX itself: both languages must be able to represent and accept this.
    txin = TxIn(prev_txid="33" * 32, prev_index=0)
    big = 2**64 - 1
    out = TxOut(value=big, script=TxOut.to_address(1, stranger.address).script)
    tx = Transaction(inputs=[txin], outputs=[out])
    tx.sign_input_p2pkh(0, owner)
    add("output_value_at_u64_max", "u64::MAX itself is a legal amount in both languages (fee=0 against an equal spent value)", tx, [_spent("33" * 32, 0, TxOut(value=big, script=TxOut.to_address(1, owner.address).script))])

    # one more than u64::MAX: Rust's parser can never even represent this as
    # a value (serde_json's as_u64() overflows -> Malformed at parse time);
    # Python's plain int has no such ceiling, but the fee check still
    # rejects it here since no realistic spent output can cover it --
    # both reject, via genuinely different mechanisms, which is exactly
    # what this corpus is for recording.
    txin = TxIn(prev_txid="44" * 32, prev_index=0)
    too_big = 2**64 + 7
    out = TxOut(value=too_big, script=TxOut.to_address(1, stranger.address).script)
    tx = Transaction(inputs=[txin], outputs=[out])
    tx.sign_input_p2pkh(0, owner)
    add("output_value_overflows_u64", "a value one more than u64::MAX cannot be represented by Rust's parser at all; Python rejects it on insufficient funds instead", tx, [_spent("44" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- negative fee ---------------------------------------------------
    txin = TxIn(prev_txid="55" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(1000, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    add("negative_fee", "outputs (1000) exceed the single input (100) -- would create money", tx, [_spent("55" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- forward-compatible ignoring of unknown fields -------------------
    txin = TxIn(prev_txid="66" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    tx_dict = tx.to_dict()
    tx_dict["unexpected_top_level_field"] = "should be silently ignored by both parsers"
    tx2 = Transaction.from_dict(tx_dict)
    add("extra_unexpected_top_level_field", "an unknown top-level field must not change the verdict in either language", tx2, [_spent("66" * 32, 0, TxOut.to_address(100, owner.address))])

    # Finding #17 (2026-12-17), discovered BY this corpus: an extra field
    # inside an output's script used to be silently accepted by Python
    # (kept as part of the raw dict) while Rust's Script enum has no field
    # to hold it and drops it at parse time -- meaning the two languages
    # computed different sighash/txid bytes for the identical transaction.
    # Both must now reject this identically, not silently agree to differ.
    txin = TxIn(prev_txid="77" * 32, prev_index=0)
    out_script = dict(TxOut.to_address(90, stranger.address).script)
    out_script["unexpected_field"] = "would have hashed differently in Rust than in Python before finding #17's fix"
    tx = Transaction(inputs=[txin], outputs=[TxOut(value=90, script=out_script)])
    tx.sign_input_p2pkh(0, owner)
    add("extra_unexpected_script_field_rejected", "finding #17: an unknown field inside a known script type must be rejected, not silently hashed differently per language", tx, [_spent("77" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- malformed spent-output script (what the chain already has) ------
    txin = TxIn(prev_txid="88" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    broken_script = {"type": "p2pkh"}  # missing required "hash160"
    add("missing_required_script_field", "a p2pkh script missing its required hash160 key -- Python raises a bare KeyError here (caught generically upstream, not TxValidationError); Rust's Script::from_json rejects this shape cleanly at parse time. Both must still end up rejecting.", tx, [{"prev_txid": "88" * 32, "prev_index": 0, "value": 100, "script": broken_script}])

    txin = TxIn(prev_txid="99" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    add("unknown_script_type", "the spent output claims an imaginary script type", tx, [{"prev_txid": "99" * 32, "prev_index": 0, "value": 100, "script": {"type": "p2wpkh_imaginary"}}])

    # --- signature-level rejections --------------------------------------
    txin = TxIn(prev_txid="aa" * 31 + "bb", prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, stranger)  # signed by the WRONG key for this output's hash160
    add("pubkey_mismatch", "the revealed pubkey does not hash to the output's committed hash160", tx, [_spent("aa" * 31 + "bb", 0, TxOut.to_address(100, owner.address))])

    txin = TxIn(prev_txid="cc" * 31 + "dd", prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    tx.inputs[0].witness["sig"] = ("00" * 70)  # corrupt the signature after signing
    add("bad_ecdsa_signature", "the attached ECDSA signature is garbage", tx, [_spent("cc" * 31 + "dd", 0, TxOut.to_address(100, owner.address))])

    tx = Transaction(inputs=[TxIn(prev_txid="ee" * 31 + "ff", prev_index=0)], outputs=[TxOut.to_address(90, stranger.address)])
    tx.inputs[0].witness["pubkey"] = owner.pubkey_hex  # pubkey present, signature missing entirely
    add("missing_witness_fields", "pubkey attached but no signature at all", tx, [_spent("ee" * 31 + "ff", 0, TxOut.to_address(100, owner.address))])

    # --- hybrid PQ policy ---------------------------------------------
    txin = TxIn(prev_txid="12" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)  # no PQ signature attached at all
    add("hybrid_require_but_missing_pq_sig", "require_hybrid_pq=true and a plain p2pkh spend with no PQ signature attached", tx, [_spent("12" * 32, 0, TxOut.to_address(100, owner.address))], require_hybrid_pq=True)

    # Documents the KNOWN, pre-existing gap (finding #2): plain "p2pkh" +
    # require_hybrid_pq only checks that *some* valid ML-DSA signature is
    # attached, never that it is the address owner's specific key -- so an
    # unrelated, freshly-minted PQ keypair passes. Both languages share
    # this gap identically (it's the documented reason p2pkh_hybrid exists
    # as a *separate* output type instead of patching p2pkh in place) --
    # this case exists to confirm Python and Rust agree on the gap's
    # boundary, not to flag it as newly found.
    txin = TxIn(prev_txid="34" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub2, pq_sec2))
    add("hybrid_require_plain_p2pkh_accepts_unrelated_pq_key_documented_gap", "documents finding #2's pre-existing, deliberately-unfixed gap in plain p2pkh -- both languages must agree it is ACCEPTED, not newly rejected", tx, [_spent("34" * 32, 0, TxOut.to_address(100, owner.address))], require_hybrid_pq=True)

    txin = TxIn(prev_txid="56" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub2, pq_sec2))  # substituted, unrelated PQ key
    add("p2pkh_hybrid_rejects_substituted_pq_key", "p2pkh_hybrid closes finding #2's gap: the committed PQ key must be the exact one revealed", tx, [_spent("56" * 32, 0, TxOut.to_hybrid_address(100, owner.address, pq_pub))])

    # --- multisig edge cases -------------------------------------------
    txin = TxIn(prev_txid="78" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_multisig(0, a)  # only 1 of the required 2 signers
    add("p2ms_insufficient_signatures", "only one of the required two multisig signatures is present", tx, [_spent("78" * 32, 0, TxOut.to_multisig(100, 2, [a.pubkey_hex, b.pubkey_hex, c.pubkey_hex]))])

    txin = TxIn(prev_txid="9a" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_multisig_hybrid(0, a, (pqa, pqa_sec))
    tx.sign_input_multisig_hybrid(0, b, (pq_pub2, pq_sec2))  # wrong PQ key for signer b's slot
    add("p2ms_hybrid_substituted_pq_key_for_one_signer", "signer b reveals an unrelated PQ key instead of the one their slot committed to -- must drop below the m=2 threshold", tx, [_spent("9a" * 32, 0, TxOut.to_hybrid_multisig(100, 2, [(a.pubkey_hex, pqa), (b.pubkey_hex, pqb), (c.pubkey_hex, pqc)]))])

    # --- finding #20: an out-of-range multisig threshold must never be creatable ---
    txin = TxIn(prev_txid="f0" * 32, prev_index=0)
    evil_script = {"type": "p2ms", "m": 0, "pubkeys": [stranger.pubkey_hex]}
    tx = Transaction(inputs=[txin], outputs=[TxOut(value=90, script=evil_script)])
    tx.sign_input_p2pkh(0, owner)
    add("p2ms_output_with_m_zero_must_be_rejected_at_creation", "finding #20: m=0 used to let ANYONE spend the output later with zero signatures -- must be rejected when the output is created", tx, [_spent("f0" * 32, 0, TxOut.to_address(100, owner.address))])

    txin = TxIn(prev_txid="f1" * 32, prev_index=0)
    evil_script = {"type": "p2ms", "m": 5, "pubkeys": [stranger.pubkey_hex]}
    tx = Transaction(inputs=[txin], outputs=[TxOut(value=90, script=evil_script)])
    tx.sign_input_p2pkh(0, owner)
    add("p2ms_output_with_m_greater_than_pubkeys_must_be_rejected", "finding #20: m greater than the number of pubkeys makes the output permanently unspendable -- must be rejected at creation", tx, [_spent("f1" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- witness padding that stays under the size cap must NOT change the verdict (finding #13's mechanism, confirmed harmless on its own) ---
    txin = TxIn(prev_txid="bc" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)])
    tx.sign_input_p2pkh(0, owner)
    tx.inputs[0].witness["padding"] = "ab" * 1000  # well under MAX_TX_SIZE_BYTES
    add("witness_padding_within_limit_does_not_change_verdict", "unsigned-content padding, kept under the size cap, must not itself cause rejection", tx, [_spent("bc" * 32, 0, TxOut.to_address(100, owner.address))])

    # --- locktime is a carried-but-inert field (see docs/ROADMAP_PENDING.md) ---
    txin = TxIn(prev_txid="de" * 32, prev_index=0)
    tx = Transaction(inputs=[txin], outputs=[TxOut.to_address(90, stranger.address)], locktime=-99999)
    tx.sign_input_p2pkh(0, owner)
    add("locktime_arbitrary_value_has_no_effect", "locktime is hashed but never compared against anything in either language -- an extreme value must not itself cause rejection", tx, [_spent("de" * 32, 0, TxOut.to_address(100, owner.address))])

    return cases


def test_generate_differential_corpus_and_check_self_consistency():
    """Regenerates tests/fixtures/differential_corpus.jsonl and sanity-checks
    it against itself. This is the Python half of the differential test;
    rust/core/tests/security_audit_differential_corpus.rs is the Rust half,
    and reads the file this test writes."""
    cases = _build_corpus()
    assert len(cases) >= 25, "the directed battery shrank -- did a case get removed?"

    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case id"

    # Self-consistency: re-running each case through the same code path
    # must reproduce the exact verdict just recorded (catches a mistake in
    # the generator itself, not a Python/Rust divergence).
    for case in cases:
        tx = Transaction.from_dict(case["tx"])
        accepts, outcome, _ = _run_case(tx, case["spent_outputs"], case["require_hybrid_pq"])
        assert accepts == case["python_accepts"], f"{case['id']}: not reproducible"
        assert outcome == case["python_outcome"], f"{case['id']}: outcome not reproducible"

    CORPUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CORPUS_PATH.open("w", encoding="utf-8") as f:
        for case in cases:
            f.write(json.dumps(case, sort_keys=True))
            f.write("\n")

    # A spot check of the known, documented-gap case -- it must be an
    # ACCEPT, not a reject, or finding #2's documented boundary moved.
    by_id = {c["id"]: c for c in cases}
    assert by_id["hybrid_require_plain_p2pkh_accepts_unrelated_pq_key_documented_gap"]["python_accepts"] is True
    assert by_id["p2pkh_hybrid_rejects_substituted_pq_key"]["python_accepts"] is False
