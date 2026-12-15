//! Cross-implementation interop for the optional post-quantum (ML-DSA-44 /
//! FIPS 204) hybrid signature: Python's `pqcrypto` (PQClean bindings) and
//! this crate's `fips204` must agree on the same keys and signatures, since
//! a real hybrid-PQ chain could have transactions signed by either node
//! implementation that the other must still be able to verify. Mirrors how
//! `sixcoin-wallet/tests/interop.rs` proves wallet-format compatibility.

use serde_json::Value;
use sixcoin_crypto::pq_verify;

#[test]
fn verifies_a_signature_the_python_pqcrypto_library_made() {
    let data = std::fs::read_to_string(format!("{}/tests/fixtures/pq_python_to_rust.json", env!("CARGO_MANIFEST_DIR")))
        .expect("fixture should exist");
    let parsed: Value = serde_json::from_str(&data).unwrap();
    let pk = hex::decode(parsed["pk"].as_str().unwrap()).unwrap();
    let msg = hex::decode(parsed["msg"].as_str().unwrap()).unwrap();
    let sig = hex::decode(parsed["sig"].as_str().unwrap()).unwrap();

    assert!(pq_verify(&pk, &msg, &sig), "Rust's fips204 should verify a signature Python's pqcrypto made");

    let mut tampered = msg.clone();
    tampered[0] ^= 0xFF;
    assert!(!pq_verify(&pk, &tampered, &sig), "a tampered message must not verify");
}

#[test]
fn python_pqcrypto_sign_matches_declared_sizes() {
    // Sanity check that both implementations agree on ML-DSA-44's fixed
    // sizes before anything consensus-critical is built on them.
    let data = std::fs::read_to_string(format!("{}/tests/fixtures/pq_python_to_rust.json", env!("CARGO_MANIFEST_DIR")))
        .expect("fixture should exist");
    let parsed: Value = serde_json::from_str(&data).unwrap();
    assert_eq!(hex::decode(parsed["pk"].as_str().unwrap()).unwrap().len(), sixcoin_crypto::PQ_PUBLIC_KEY_LEN);
    assert_eq!(hex::decode(parsed["sk"].as_str().unwrap()).unwrap().len(), sixcoin_crypto::PQ_SECRET_KEY_LEN);
    assert_eq!(hex::decode(parsed["sig"].as_str().unwrap()).unwrap().len(), sixcoin_crypto::PQ_SIGNATURE_LEN);
}

// The reverse direction (Python verifying a Rust-made signature) is proven
// manually via `examples/make_pq_signature.rs` + a one-off Python check --
// see that example's doc comment -- the same pattern
// `sixcoin-wallet/examples/make_test_wallet.rs` uses for the wallet format.
