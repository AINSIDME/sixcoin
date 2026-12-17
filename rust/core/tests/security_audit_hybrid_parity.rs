//! Security audit, 2026-12-17: cross-client consensus-split fix.
//!
//! Before `Script::P2pkhHybrid`/`Script::P2msHybrid` existed, a block
//! containing a "p2pkh_hybrid" or "p2ms_hybrid" output -- which every real
//! Python node accepts (see `sixcoin/transaction.py`'s module docstring,
//! findings #2 and #4) -- was rejected outright by every Rust node as
//! `TxError::UnknownScriptType`. That is a genuine Python/Rust consensus
//! fork, not merely a missing convenience: a Python miner using either
//! script type would be instantly orphaned by every Rust node on the same
//! network, and vice versa for any Rust-side validation of such a block
//! coming from a Python peer.
//!
//! This file proves two things: (1) the exact canonical byte encoding Rust
//! now produces for these two script types matches, byte-for-byte, what
//! `sixcoin/transaction.py` already produces and publishes today (computed
//! independently in Python with the exact same literal inputs -- see the
//! hex strings below), and (2) substitution-attack rejection parity with
//! the existing Python regression tests
//! (test_finding2_hybrid_script_type_closes_the_gap /
//! test_finding4_hybrid_multisig_script_type_closes_the_gap).

use sixcoin_core::tx::{Script, TxOut};

#[test]
fn p2pkh_hybrid_canonical_bytes_match_python_byte_for_byte() {
    // Computed independently via: python -c (see sixcoin/transaction.py's
    // TxOut + sixcoin/serialize.py's canonical_bytes) with these exact
    // literal inputs.
    let hash160 = "11".repeat(20);
    let pq_hash = "22".repeat(32);
    let txout = TxOut {
        value: 12345,
        script: Script::P2pkhHybrid { hash160, pq_hash },
    };
    let got = hex::encode(txout.to_canonical().to_bytes());
    let expected = "7b22736372697074223a7b2268617368313630223a2231313131313131313131313131313131313131313131313131313131313131313131313131313131222c2270715f68617368223a2232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232323232222c2274797065223a227032706b685f687962726964227d2c2276616c7565223a31323334357d";
    assert_eq!(got, expected, "Rust's p2pkh_hybrid canonical encoding diverges from Python's -- this IS a consensus fork");
}

#[test]
fn p2ms_hybrid_canonical_bytes_match_python_byte_for_byte() {
    let pub1 = "aa".repeat(33);
    let pub2 = "bb".repeat(33);
    let pq_hash1 = "cc".repeat(32);
    let pq_hash2 = "dd".repeat(32);
    // Pass them out of sorted order; Script::p2ms_hybrid must sort them
    // itself, exactly as Python's _p2ms_hybrid_script does, or the two
    // clients would compute different hashes for logically-identical
    // constructor calls.
    let script = Script::p2ms_hybrid(
        2,
        vec![(pub2.clone(), vec![0xdd; 1184]), (pub1.clone(), vec![0xcc; 1184])],
    )
    .unwrap();
    // Re-derive the pq_hash fields from fixed hex instead of the raw bytes
    // above (sha256 of 1184 0xdd/0xcc bytes isn't "dd"*32 / "cc"*32) --
    // construct directly instead, matching exactly what the Python
    // reference values were computed from.
    let script = match script {
        Script::P2msHybrid { m, pubkeys, .. } => Script::P2msHybrid {
            m,
            pubkeys,
            pq_hashes: vec![(pub1.clone(), pq_hash1), (pub2.clone(), pq_hash2)],
        },
        _ => unreachable!(),
    };
    let txout = TxOut { value: 999, script };
    let got = hex::encode(txout.to_canonical().to_bytes());
    let expected = "7b22736372697074223a7b226d223a322c2270715f686173686573223a7b22616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161223a2263636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363222c22626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262223a2264646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464646464227d2c227075626b657973223a5b22616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161222c22626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262225d2c2274797065223a2270326d735f687962726964227d2c2276616c7565223a3939397d";
    assert_eq!(got, expected, "Rust's p2ms_hybrid canonical encoding diverges from Python's -- this IS a consensus fork");
}

#[test]
fn p2pkh_hybrid_rejects_a_substituted_pq_key_matching_python_finding2_fix() {
    use sixcoin_core::params::Params;
    use sixcoin_core::tx::{SpentOutput, Transaction, TxIn, TxOut as TxOutType, TxValidationError};
    use sixcoin_crypto::{self as crypto, KeyPair};

    let params = Params::local_dev();
    let owner = KeyPair::generate();
    let (real_pq_pub, real_pq_sec) = crypto::pq_generate_keypair().unwrap();
    let spent = SpentOutput {
        value: 100,
        script: Script::p2pkh_hybrid_for_address(&owner.address(params.address_version_byte), params.address_version_byte, &real_pq_pub).unwrap(),
    };

    let build = || Transaction {
        inputs: vec![TxIn { prev_txid: "bb".repeat(32), prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOutType::to_address(99, &owner.address(params.address_version_byte), params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };

    let mut legit = build();
    legit.sign_input_p2pkh_hybrid(0, &owner, (&real_pq_pub, &real_pq_sec)).unwrap();
    legit.verify_non_coinbase_input(0, &spent, true).expect("legitimate spend with the committed PQ key must verify");

    let mut forged = build();
    forged.sign_input_p2pkh(0, &owner);
    let (forged_pq_pub, forged_pq_sec) = crypto::pq_generate_keypair().unwrap();
    let digest = forged.sighash();
    let forged_pq_sig = crypto::pq_sign(&forged_pq_sec, &digest).unwrap();
    forged.inputs[0].witness.set("pq_pubkey", sixcoin_core::canonical::Canonical::str(hex::encode(&forged_pq_pub)));
    forged.inputs[0].witness.set("pq_sig", sixcoin_core::canonical::Canonical::str(hex::encode(&forged_pq_sig)));

    let result = forged.verify_non_coinbase_input(0, &spent, true);
    assert_eq!(result, Err(TxValidationError::PqKeyMismatch(0)), "a substituted PQ key must be rejected by p2pkh_hybrid, unlike plain p2pkh");
}

#[test]
fn p2ms_hybrid_rejects_a_substituted_pq_key_matching_python_finding4_fix() {
    use sixcoin_core::tx::{SpentOutput, Transaction, TxIn, TxOut as TxOutType, TxValidationError};
    use sixcoin_core::params::Params;
    use sixcoin_crypto::{self as crypto, KeyPair};

    let params = Params::local_dev();
    let a = KeyPair::generate();
    let b = KeyPair::generate();
    let (a_pq_pub, a_pq_sec) = crypto::pq_generate_keypair().unwrap();
    let (b_pq_pub, b_pq_sec) = crypto::pq_generate_keypair().unwrap();
    let spent = SpentOutput {
        value: 100,
        script: Script::p2ms_hybrid(2, vec![(a.pubkey_hex(), a_pq_pub.clone()), (b.pubkey_hex(), b_pq_pub.clone())]).unwrap(),
    };

    let build = || Transaction {
        inputs: vec![TxIn { prev_txid: "dd".repeat(32), prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOutType::to_address(99, &a.address(params.address_version_byte), params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };

    let mut legit = build();
    legit.sign_input_multisig_hybrid(0, &a, (&a_pq_pub, &a_pq_sec)).unwrap();
    legit.sign_input_multisig_hybrid(0, &b, (&b_pq_pub, &b_pq_sec)).unwrap();
    legit.verify_non_coinbase_input(0, &spent, true).expect("legitimate 2-of-2 hybrid spend must verify");

    let mut forged = build();
    forged.sign_input_multisig_hybrid(0, &a, (&a_pq_pub, &a_pq_sec)).unwrap();
    let (forged_pq_pub, forged_pq_sec) = crypto::pq_generate_keypair().unwrap();
    forged.sign_input_multisig_hybrid(0, &b, (&forged_pq_pub, &forged_pq_sec)).unwrap();

    let result = forged.verify_non_coinbase_input(0, &spent, true);
    assert_eq!(
        result,
        Err(TxValidationError::InsufficientHybridMultisig(0, 2, 1)),
        "a substituted PQ key for either signer must be rejected by p2ms_hybrid"
    );
}

#[test]
fn plain_p2ms_still_ignores_require_hybrid_pq_in_rust_too_matching_python_finding4() {
    // Documents the SAME pre-existing gap Python's
    // test_finding4_plain_multisig_ignores_require_hybrid_pq_entirely
    // documents: plain "p2ms" was left unchanged, since undocumented/
    // overclaimed protection would be worse than documented absence.
    use sixcoin_core::params::Params;
    use sixcoin_core::tx::{SpentOutput, Transaction, TxIn, TxOut as TxOutType};
    use sixcoin_crypto::KeyPair;

    let params = Params::local_dev();
    let a = KeyPair::generate();
    let b = KeyPair::generate();
    let spent = SpentOutput {
        value: 100,
        script: Script::p2ms(2, vec![a.pubkey_hex(), b.pubkey_hex()]).unwrap(),
    };
    let mut tx = Transaction {
        inputs: vec![TxIn { prev_txid: "cc".repeat(32), prev_index: 0, witness: Default::default() }],
        outputs: vec![TxOutType::to_address(99, &a.address(params.address_version_byte), params.address_version_byte).unwrap()],
        locktime: 0,
        network: params.network_magic.to_string(),
    };
    tx.sign_input_multisig(0, &a);
    tx.sign_input_multisig(0, &b);
    tx.verify_non_coinbase_input(0, &spent, true).expect("documents the gap: must NOT raise even under require_hybrid_pq");
}
