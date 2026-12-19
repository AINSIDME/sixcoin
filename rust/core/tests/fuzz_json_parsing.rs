//! Property-based fuzzing of the untrusted-input parsers: `Block::from_json`
//! and `Transaction::from_json` (and everything they call into: `TxIn`,
//! `TxOut`, `Script`, `Witness`). These are the exact functions that turn
//! bytes received from a P2P peer or an RPC caller into domain structs --
//! the one piece of this codebase that must never panic on adversarial
//! input, only ever return a clean `Err`. A panic here, reached by a peer
//! sending one malformed message, takes down the thread handling it (see
//! the real "every active block has undo data" incident this same change
//! also fixes, which was a different bug but the same class of risk: an
//! `.expect()`/`.unwrap()` deep in code a remote peer can reach).
//!
//! Two strategies: fully-arbitrary JSON (catches "wrong type/shape
//! entirely"), and a "right shape, garbage values" strategy that reaches
//! much deeper into the real parsing logic (catches "almost valid, one
//! field is a lie").

use proptest::prelude::*;
use proptest::test_runner::Config;
use serde_json::{json, Value};

use sixcoin_core::block::Block;
use sixcoin_core::tx::Transaction;

fn arb_json() -> impl Strategy<Value = Value> {
    let leaf = prop_oneof![
        Just(Value::Null),
        any::<bool>().prop_map(Value::Bool),
        any::<i64>().prop_map(|n| json!(n)),
        any::<u64>().prop_map(|n| json!(n)),
        (any::<f64>()).prop_filter("finite", |f| f.is_finite()).prop_map(|f| json!(f)),
        "[a-zA-Z0-9_\\-]{0,24}".prop_map(Value::String),
    ];
    leaf.prop_recursive(4, 64, 8, |inner| {
        prop_oneof![
            proptest::collection::vec(inner.clone(), 0..6).prop_map(Value::Array),
            proptest::collection::vec(("[a-z_]{1,10}", inner), 0..6)
                .prop_map(|entries| Value::Object(entries.into_iter().collect())),
        ]
    })
}

/// A field that is sometimes a plausible value, sometimes any old garbage --
/// the combination that actually reaches validation logic deep inside
/// `from_json` instead of bailing out at the very first missing/wrong-type
/// field.
fn maybe_garbage(plausible: impl Strategy<Value = Value> + 'static) -> impl Strategy<Value = Value> {
    prop_oneof![3 => plausible, 1 => arb_json()]
}

fn arb_script() -> impl Strategy<Value = Value> {
    let p2pkh = "[0-9a-f]{0,80}".prop_map(|h| json!({"type": "p2pkh", "hash160": h}));
    let p2ms = (1u32..6, proptest::collection::vec("[0-9a-f]{0,10}", 0..5))
        .prop_map(|(m, pubkeys)| json!({"type": "p2ms", "m": m, "pubkeys": pubkeys}));
    maybe_garbage(prop_oneof![p2pkh, p2ms])
}

fn arb_witness() -> impl Strategy<Value = Value> {
    let plausible = ("[a-z]{0,10}", "[0-9a-f]{0,10}", "[0-9a-f]{0,10}")
        .prop_map(|(pk, sig, extra)| json!({"pubkey": pk, "sig": sig, "pq_sig": extra}));
    maybe_garbage(prop_oneof![Just(json!({})), plausible])
}

fn arb_txin() -> impl Strategy<Value = Value> {
    ("[0-9a-f]{0,64}", any::<i64>(), arb_witness())
        .prop_map(|(txid, idx, w)| json!({"prev_txid": txid, "prev_index": idx, "witness": w}))
}

fn arb_txout() -> impl Strategy<Value = Value> {
    (any::<u64>(), arb_script()).prop_map(|(v, s)| json!({"value": v, "script": s}))
}

fn arb_tx() -> impl Strategy<Value = Value> {
    (
        proptest::collection::vec(arb_txin(), 0..4),
        proptest::collection::vec(arb_txout(), 0..4),
        any::<i64>(),
        "[a-z\\-]{0,20}",
    )
        .prop_map(|(inputs, outputs, locktime, network)| {
            json!({"inputs": inputs, "outputs": outputs, "locktime": locktime, "network": network})
        })
}

fn arb_target() -> impl Strategy<Value = Value> {
    prop_oneof![
        any::<u64>().prop_map(|n| json!(n)),
        any::<i64>().prop_map(|n| json!(n)),
        "[0-9]{0,90}".prop_map(Value::String),
    ]
}

fn arb_block() -> impl Strategy<Value = Value> {
    (
        any::<u64>(),
        "[0-9a-f]{0,64}",
        any::<u64>(),
        arb_target(),
        any::<u64>(),
        proptest::collection::vec(arb_tx(), 0..4),
    )
        .prop_map(|(height, prev_hash, timestamp, target, nonce, txs)| {
            json!({
                "height": height,
                "prev_hash": prev_hash,
                "timestamp": timestamp,
                "target": target,
                "nonce": nonce,
                "txs": txs,
            })
        })
}

proptest! {
    // See fuzz_chainstate.rs's identical config comment: bounds each case's
    // wall-clock time so a genuine future hang fails fast with a clear
    // diagnostic rather than blocking indefinitely. Same case count and
    // assertions as before -- this only bounds pathological non-termination.
    #![proptest_config(Config { timeout: 180_000, ..Config::default() })]

    #[test]
    fn fully_arbitrary_json_never_panics_block_from_json(v in arb_json()) {
        let _ = Block::from_json(&v);
    }

    #[test]
    fn fully_arbitrary_json_never_panics_tx_from_json(v in arb_json()) {
        let _ = Transaction::from_json(&v);
    }

    #[test]
    fn structurally_plausible_but_corrupted_block_never_panics(v in arb_block()) {
        let _ = Block::from_json(&v);
    }

    #[test]
    fn structurally_plausible_but_corrupted_tx_never_panics(v in arb_tx()) {
        let _ = Transaction::from_json(&v);
    }
}
