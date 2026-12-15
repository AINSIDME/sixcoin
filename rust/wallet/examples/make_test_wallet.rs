//! One-off helper used to produce a Rust-encrypted wallet fixture for the
//! reverse interop check (Python decrypting what Rust encrypted). Not part
//! of the library's public surface or the automated test suite.
use sixcoin_crypto::KeyPair;
use sixcoin_wallet::{StoredKey, Wallet};

fn main() {
    let path = std::env::args().nth(1).expect("usage: make_test_wallet <path> <passphrase>");
    let passphrase = std::env::args().nth(2).expect("usage: make_test_wallet <path> <passphrase>");
    let secret = [0x01u8; 32];
    let kp = KeyPair::from_secret(&secret).unwrap();
    let mut wallet = Wallet::open(&path, Some(passphrase)).unwrap();
    wallet.keys.push(StoredKey { label: "interop-test".to_string(), secret_hex: kp.secret_hex() });
    wallet.save().unwrap();
    println!("wrote {path}");
}
