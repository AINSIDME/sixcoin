//! Throwaway helper for manually verifying that Python's `pqcrypto` library
//! can check a signature this crate's `fips204`-backed `pq_sign` made --
//! the reverse direction of `tests/pq_interop.rs`. Not part of the
//! library's public surface or the automated test suite; mirrors
//! `sixcoin-wallet/examples/make_test_wallet.rs`.
//!
//! Usage: `cargo run --example make_pq_signature -- <out.json>`
//! Then, from the repo root, with the real venv:
//! ```text
//! .venv/Scripts/python.exe -c "
//! import json
//! from pqcrypto.sign import ml_dsa_44 as m
//! d = json.load(open('<out.json>'))
//! pk, msg, sig = bytes.fromhex(d['pk']), bytes.fromhex(d['msg']), bytes.fromhex(d['sig'])
//! m.verify(pk, msg, sig)
//! print('OK: Python verified a Rust-made ML-DSA-44 signature')
//! "
//! ```

use std::env;

fn main() {
    let out_path = env::args().nth(1).expect("usage: make_pq_signature <out.json>");
    let (pk, sk) = sixcoin_crypto::pq_generate_keypair().expect("keygen");
    let msg = b"sixcoin hybrid-pq interop test (rust to python)".to_vec();
    let sig = sixcoin_crypto::pq_sign(&sk, &msg).expect("sign");

    let doc = serde_json::json!({
        "pk": hex::encode(&pk),
        "msg": hex::encode(&msg),
        "sig": hex::encode(&sig),
    });
    std::fs::write(&out_path, serde_json::to_string_pretty(&doc).unwrap()).expect("write");
    println!("wrote {out_path}");
}
