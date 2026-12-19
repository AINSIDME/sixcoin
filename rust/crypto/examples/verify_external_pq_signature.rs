//! Throwaway helper, not part of the public surface or automated suite:
//! verifies an externally-generated (pubkey, message, signature) hex triple
//! against this crate's fips204-backed pq_verify. Used once, manually, to
//! confirm @noble/post-quantum's ml_dsa44 (vendored for SIXC Vault /
//! wallet.html's browser-side PQ signing) produces keys and signatures this
//! crate's Rust node accepts -- the third leg of the JS/Python/Rust
//! interop triangle (Python<->Rust already covered by tests/pq_interop.rs
//! and examples/make_pq_signature.rs; JS<->Python covered separately).
//!
//! Usage: `cargo run --example verify_external_pq_signature -- <pk_hex_file> <msg_utf8> <sig_hex_file>`

use std::env;
use std::fs;

fn main() {
    let args: Vec<String> = env::args().collect();
    let pk_path = &args[1];
    let msg = args[2].as_bytes().to_vec();
    let sig_path = &args[3];

    let pk_hex = fs::read_to_string(pk_path).expect("read pk").trim().to_string();
    let sig_hex = fs::read_to_string(sig_path).expect("read sig").trim().to_string();
    let pk = hex::decode(pk_hex).expect("pk hex");
    let sig = hex::decode(sig_hex).expect("sig hex");

    let ok = sixcoin_crypto::pq_verify(&pk, &msg, &sig);
    println!("RUST verifying externally-generated keypair+signature: {}", ok);
    if !ok {
        std::process::exit(1);
    }
}
