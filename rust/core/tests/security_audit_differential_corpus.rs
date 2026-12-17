//! Security audit, 2026-12-17: directed Python<->Rust differential fuzzing.
//!
//! This is the Rust half of a two-file pair; the Python half is
//! `tests/test_differential_fuzz_corpus.py`, which builds a directed
//! battery of transaction-shaped edge cases (some deliberately valid, most
//! deliberately malformed in one specific way each), runs every one
//! through the real Python validation path (`Transaction.from_dict` ->
//! `verify_transaction`, exactly what `sixcoin/node.py::_on_tx` does with
//! a transaction from an untrusted peer), and writes the case plus its
//! accept/reject verdict as one line of JSON to
//! `tests/fixtures/differential_corpus.jsonl` (committed to the repo, so
//! this file does not need the Python suite to have just run).
//!
//! This file reads that same corpus, runs every case through the real
//! Rust validation path (`Transaction::from_json` -> `Transaction::verify`,
//! exactly what `rust/node/src/node.rs::on_tx` does), and asserts its
//! accept/reject verdict matches Python's recorded one. A mismatch here
//! would be an actual Python/Rust consensus fork -- a transaction one
//! client's mempool/block validation would accept and the other would
//! reject (or vice versa) -- not a cosmetic difference.
//!
//! Deliberately NOT compared: exact error messages/types. Those
//! legitimately differ between the two languages (see the Python file's
//! module docstring for the "missing_required_script_field" case, where
//! Python raises a bare KeyError and Rust rejects cleanly at parse time --
//! both end up rejecting, which is the only fact that is consensus-
//! relevant, and both are caught generically upstream so neither crashes
//! a node).
//!
//! This is corpus-based, directed differential testing (each case targets
//! one specific rule), not coverage-guided fuzzing -- see the Python
//! file's docstring for why a true mutation-based differential fuzzer
//! does not exist yet for this project.

use sixcoin_core::tx::{SpentOutput, Transaction, TxOut};
use std::collections::HashMap;

fn corpus_path() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/differential_corpus.jsonl")
}

/// Focused unit-level proof that finding #17's Rust-side fix
/// (`check_exact_keys` in `Script::from_json`) is what actually does the
/// rejecting, isolated from the corpus test above: a script with an extra
/// field, signed over by a real transaction, happens to *also* get
/// rejected pre-fix via a coincidental ECDSA signature mismatch (the
/// dropped field changes the recomputed sighash digest), which could mask
/// whether this specific check is doing anything at all. This test calls
/// the parser directly, with no signature involved, so it isolates
/// exactly one thing: does `Script::from_json` (via the public
/// `TxOut::from_json`) still accept a p2pkh script carrying one field
/// beyond "type"/"hash160"? Confirmed to return `Ok` (wrongly) against the
/// pre-fix `rust/core/src/tx.rs` via `git stash push -- rust/core/src/tx.rs`.
#[test]
fn txout_from_json_rejects_a_p2pkh_script_with_an_extra_unrecognized_field() {
    let good = serde_json::json!({
        "value": 100,
        "script": {"type": "p2pkh", "hash160": "11".repeat(20)}
    });
    assert!(TxOut::from_json(&good).is_ok(), "a well-formed p2pkh script must still parse");

    let with_extra_field = serde_json::json!({
        "value": 100,
        "script": {"type": "p2pkh", "hash160": "11".repeat(20), "unexpected_field": "x"}
    });
    assert!(
        TxOut::from_json(&with_extra_field).is_err(),
        "finding #17: an extra field must be rejected at parse time, not silently dropped"
    );

    let missing_field = serde_json::json!({
        "value": 100,
        "script": {"type": "p2pkh"}
    });
    assert!(TxOut::from_json(&missing_field).is_err(), "a missing required field must still be rejected");
}

/// Security audit finding #20 (2026-12-17): `Script::p2ms`/`Script::p2ms_hybrid`
/// (the constructors ordinary code calls to BUILD a fresh output) already
/// enforced `1 <= m <= pubkeys.len()` -- but `Script::from_json`, the path
/// every output takes when parsing an incoming transaction, did not. An
/// "m": 0 output parsed straight through, and `verify()`'s own spend-side
/// check (`(valid_used.len() as u32) < *m`) is "0 < 0" for m=0: false, so
/// a spend with zero signatures from zero keys was accepted. Confirmed
/// failing (returns `Ok`) against the pre-fix `rust/core/src/tx.rs` via
/// `git stash push -- rust/core/src/tx.rs`.
#[test]
fn txout_from_json_rejects_a_multisig_script_with_an_out_of_range_threshold() {
    let pk = "02".to_string() + &"ab".repeat(32);

    for script_type in ["p2ms", "p2ms_hybrid"] {
        let mut script = serde_json::json!({"type": script_type, "m": 1, "pubkeys": [pk]});
        if script_type == "p2ms_hybrid" {
            script["pq_hashes"] = serde_json::json!({pk.clone(): "cd".repeat(32)});
        }
        let good = serde_json::json!({"value": 100, "script": script});
        assert!(TxOut::from_json(&good).is_ok(), "{script_type}: a valid m=1-of-1 must still parse");

        let mut zero_m = script.clone();
        zero_m["m"] = serde_json::json!(0);
        let evil = serde_json::json!({"value": 100, "script": zero_m});
        assert!(
            TxOut::from_json(&evil).is_err(),
            "{script_type}: m=0 must be rejected at parse time, not accepted as \"anyone can spend\""
        );

        let mut too_big_m = script.clone();
        too_big_m["m"] = serde_json::json!(2);
        let too_big = serde_json::json!({"value": 100, "script": too_big_m});
        assert!(
            TxOut::from_json(&too_big).is_err(),
            "{script_type}: m greater than the number of pubkeys must be rejected"
        );
    }
}

#[test]
fn every_corpus_case_gets_the_same_accept_reject_verdict_as_python() {
    let path = corpus_path();
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| {
        panic!(
            "could not read differential corpus at {path:?}: {e}. \
             Run `python -m pytest tests/test_differential_fuzz_corpus.py` \
             at least once to generate it (it is also committed to the repo)."
        )
    });

    let mut checked = 0usize;
    let mut mismatches: Vec<String> = Vec::new();

    for (lineno, line) in text.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let case: serde_json::Value = serde_json::from_str(line)
            .unwrap_or_else(|e| panic!("corpus line {}: invalid JSON: {e}", lineno + 1));

        let id = case["id"].as_str().unwrap_or("<missing id>").to_string();
        let python_accepts = case["python_accepts"]
            .as_bool()
            .unwrap_or_else(|| panic!("case {id}: missing python_accepts"));
        let require_hybrid_pq = case["require_hybrid_pq"].as_bool().unwrap_or(false);
        let network_magic = case["network_magic"].as_str().unwrap_or("");
        let max_tx_size_bytes = case["max_tx_size_bytes"].as_u64().unwrap_or(100_000) as usize;

        // Mirrors `rust/node/src/node.rs::on_tx`'s own
        // `let Ok(tx) = Transaction::from_json(td) else { return };` --
        // a parse failure IS a reject, not a test-harness error.
        let rust_accepts = match Transaction::from_json(&case["tx"]) {
            Err(_) => false,
            Ok(tx) => {
                let mut table: HashMap<(String, i64), SpentOutput> = HashMap::new();
                for s in case["spent_outputs"].as_array().cloned().unwrap_or_default() {
                    let prev_txid = s["prev_txid"].as_str().unwrap_or_default().to_string();
                    let prev_index = s["prev_index"].as_i64().unwrap_or(0);
                    // A malformed spent-output script (e.g. an unknown
                    // script type, or one missing a required field) simply
                    // never makes it into the lookup table -- `verify`
                    // then sees that outpoint as unspent-unknown, which is
                    // exactly the reject Python's KeyError/TxValidationError
                    // path also produces for the same corpus cases.
                    if let Ok(spent_txout) = TxOut::from_json(&s) {
                        table.insert(
                            (prev_txid, prev_index),
                            SpentOutput { value: spent_txout.value, script: spent_txout.script },
                        );
                    }
                }
                let lookup = |txid: &str, index: i64| table.get(&(txid.to_string(), index)).map(|s| SpentOutput {
                    value: s.value,
                    script: s.script.clone(),
                });
                tx.verify(lookup, require_hybrid_pq, network_magic, max_tx_size_bytes).is_ok()
            }
        };

        checked += 1;
        if rust_accepts != python_accepts {
            let note = case["note"].as_str().unwrap_or("");
            mismatches.push(format!(
                "case {id:?}: python_accepts={python_accepts} rust_accepts={rust_accepts} -- {note}"
            ));
        }
    }

    assert!(checked >= 25, "expected at least 25 corpus cases, found {checked} -- did the Python generator shrink?");
    assert!(
        mismatches.is_empty(),
        "Python/Rust consensus-relevant verdict mismatch(es):\n{}",
        mismatches.join("\n")
    );
}
