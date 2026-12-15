//! Cross-implementation interoperability: a wallet file either side
//! encrypts must be openable by the other. Without this, "the wallet file
//! format" would really be two incompatible formats that happen to look
//! alike, which is worse than not porting the wallet at all.

use sixcoin_wallet::{approve_and_sign, prepare_send, SpendableUtxo, Wallet};

const TEST_PASSPHRASE: &str = "interop-test-passphrase-not-real";

/// `rust/wallet/tests/fixtures/python_encrypted_wallet.json` was produced by
/// running the real Python CLI:
/// `python -m sixcoin.cli wallet-encrypt --wallet wallet.json
///  --passphrase-env SIXCOIN_INTEROP_TEST_PASS --no-backup`
/// against a cleartext wallet holding a single known key (`secret_hex` =
/// 32 bytes of 0x01 -- the same vector used throughout this port). This
/// Rust implementation must decrypt it and recover that exact key.
#[test]
fn decrypts_a_wallet_the_python_cli_encrypted() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/python_encrypted_wallet.json");
    let wallet = Wallet::open(path, Some(TEST_PASSPHRASE.to_string())).expect("Rust must decrypt a Python-encrypted wallet");
    assert!(wallet.is_encrypted);
    assert_eq!(wallet.keys.len(), 1);
    assert_eq!(wallet.keys[0].secret_hex, "01".repeat(32));
}

/// `rust/wallet/tests/fixtures/python_pq_wallet.json` was produced by the
/// real Python CLI: `python -m sixcoin.cli wallet-newaddress --pq
/// --network-profile local-dev`. Confirms the on-disk `pq_keys` shape
/// (an address-keyed map of {label, pub_hex, sec_hex}) matches exactly,
/// and that the stored ML-DSA-44 key actually produces a signature this
/// implementation's own `verify` accepts -- not just that the JSON parses.
#[test]
fn opens_a_python_made_hybrid_pq_wallet_and_signs_with_its_pq_key() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/python_pq_wallet.json");
    let wallet = Wallet::open(path, None).expect("Rust must open a Python-made cleartext hybrid-PQ wallet");
    assert_eq!(wallet.keys.len(), 1);
    let address = wallet.addresses(0x3F).unwrap()[0].clone(); // local-dev's address version byte
    assert!(wallet.pq_keypair_for(&address).unwrap().is_some(), "the --pq address should have a stored ML-DSA-44 key");

    let utxos = vec![SpendableUtxo { txid: "a".repeat(64), index: 0, value: 1000, address: address.clone() }];
    let request = prepare_send(&utxos, &address, 400, 10, &address, "sixcoin-local-testnet-1").unwrap();
    let tx = approve_and_sign(&request, &wallet, 0x3F, true).unwrap();
    assert!(tx.inputs[0].witness.get_str("pq_sig").is_some());

    let spent_script = sixcoin_core::tx::Script::p2pkh_for_address(&address, 0x3F).unwrap();
    let fee = tx
        .verify(
            |_, _| Some(sixcoin_core::tx::SpentOutput { value: 1000, script: spent_script.clone() }),
            true,
            "sixcoin-local-testnet-1",
            100_000,
        )
        .expect("a hybrid-PQ signature made from a Python-generated ML-DSA-44 key must verify in Rust");
    assert_eq!(fee, 10);
}
