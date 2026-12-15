//! Cross-implementation interoperability: a wallet file either side
//! encrypts must be openable by the other. Without this, "the wallet file
//! format" would really be two incompatible formats that happen to look
//! alike, which is worse than not porting the wallet at all.

use sixcoin_wallet::Wallet;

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
