//! Wallet: key storage plus the "isolated signer" transaction flow, ported
//! from `sixcoin/wallet.py`.
//!
//! The encrypted file format (AES-256-GCM, scrypt-derived key) must be
//! byte-for-byte interoperable with the Python reference -- a wallet a
//! Python node encrypted must open here, and vice versa -- since an
//! operator's real wallet file is exactly this JSON on disk, not something
//! private to one implementation. `tests/interop.rs` proves this both
//! directions using the real Python CLI.

use std::fs;
use std::path::{Path, PathBuf};

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Key, Nonce};
use rand::RngCore;
use serde::{Deserialize, Serialize};
use thiserror::Error;

use sixcoin_core::tx::{Script, Transaction, TxIn, TxOut, Witness};

/// Security audit finding #16 (2026-12-17) / Rust parity: `Wallet::save`'s
/// tmp file (then renamed over the real wallet file) and
/// `migrate_to_encrypted`'s cleartext backup both used to be written with
/// whatever the process's default umask left them at -- commonly 0644
/// (world-readable) on a POSIX system. On a shared or multi-user host,
/// any other local user could then read a cleartext wallet's plaintext
/// keys directly, or an encrypted one's ciphertext for offline passphrase
/// brute-forcing, with no filesystem-level barrier at all. See
/// `sixcoin/wallet.py`'s identical fix and
/// `tests/test_security_audit.py::test_finding16_...`. Opens with an
/// explicit mode via `OpenOptionsExt` on Unix, so the file is created
/// already owner-only -- no window where a default-permission file
/// briefly exists before being tightened. A no-op restriction on Windows
/// (no POSIX permission model there), same caveat as the Python port.
#[cfg(unix)]
fn write_owner_only(path: &Path, contents: &str) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut f = fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(path)?;
    f.write_all(contents.as_bytes())
}
#[cfg(not(unix))]
fn write_owner_only(path: &Path, contents: &str) -> std::io::Result<()> {
    fs::write(path, contents)
}
use sixcoin_crypto::KeyPair;

const WALLET_FORMAT_VERSION: u32 = 2;

pub const HYBRID_DESCRIPTOR_PREFIX: &str = "sixc-hybrid:1:";

/// Inverse of `Wallet::hybrid_receive_descriptor` / `sixcoin/wallet.py`'s
/// `parse_hybrid_descriptor`. Parses attacker-reachable input (whatever a
/// sender pastes into wallet-send), so every field is validated.
pub fn parse_hybrid_descriptor(descriptor: &str, version_byte: u8) -> Result<(String, Vec<u8>), WalletError> {
    let rest = descriptor.strip_prefix(HYBRID_DESCRIPTOR_PREFIX).ok_or_else(|| {
        WalletError::MalformedHybridDescriptor(format!("expected prefix {HYBRID_DESCRIPTOR_PREFIX:?}"))
    })?;
    let parts: Vec<&str> = rest.split(':').collect();
    if parts.len() != 2 {
        return Err(WalletError::MalformedHybridDescriptor("expected exactly two ':'-separated fields".to_string()));
    }
    let (address, pq_pub_hex) = (parts[0], parts[1]);
    if address.is_empty() {
        return Err(WalletError::MalformedHybridDescriptor("empty address".to_string()));
    }
    let pq_pubkey = hex::decode(pq_pub_hex)
        .map_err(|_| WalletError::MalformedHybridDescriptor("PQ public key is not valid hex".to_string()))?;
    if pq_pubkey.len() != 1312 {
        return Err(WalletError::MalformedHybridDescriptor(format!(
            "PQ public key is {} bytes, expected 1312",
            pq_pubkey.len()
        )));
    }
    sixcoin_crypto::address_to_hash160(address, version_byte)
        .map_err(|_| WalletError::MalformedHybridDescriptor(format!("invalid address {address:?}")))?;
    Ok((address.to_string(), pq_pubkey))
}
// RFC 7914's "interactive login" strength: N=2**14, r=8, p=1. Matches
// sixcoin/wallet.py's _SCRYPT_N/_R/_P exactly -- these parameters are part
// of the file format, not just an implementation detail.
const SCRYPT_LOG_N: u8 = 14;
const SCRYPT_R: u32 = 8;
const SCRYPT_P: u32 = 1;
const AEAD_ASSOCIATED_DATA: &[u8] = b"sixcoin-wallet-v2";

#[derive(Debug, Error)]
pub enum WalletError {
    #[error("{0} is passphrase-encrypted; a passphrase is required to open it")]
    PassphraseRequired(String),
    #[error("wrong passphrase, or the wallet file is corrupted/tampered")]
    WrongPassphraseOrTampered,
    #[error("no wallet file at {0} to migrate")]
    NoFileToMigrate(String),
    #[error("{0} is already encrypted")]
    AlreadyEncrypted(String),
    #[error("no key for address {0} in this wallet")]
    NoKeyForAddress(String),
    #[error("amount must be positive")]
    NonPositiveAmount,
    #[error("insufficient funds: have {have}, need {need}")]
    InsufficientFunds { have: u64, need: u64 },
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error(transparent)]
    Tx(#[from] sixcoin_core::tx::TxError),
    #[error("post-quantum key error: {0}")]
    Pq(#[from] sixcoin_crypto::PqError),
    #[error("stored post-quantum key for {0} is not valid hex")]
    BadStoredPqKey(String),
    #[error("{0} already has a PQ key attached; pass force=true only after confirming no p2pkh_hybrid funds depend on the old one")]
    PqKeyAlreadyExists(String),
    #[error("{0} has no PQ key attached yet -- run wallet-addpq for it first")]
    NoPqKeyForAddress(String),
    #[error("malformed hybrid receive descriptor: {0}")]
    MalformedHybridDescriptor(String),
    #[error("input {index} ({address}) needs a PQ signature but this wallet has no PQ key for it -- run wallet-addpq for that address first")]
    MissingRequiredPqKey { index: usize, address: String },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoredKey {
    pub label: String,
    pub secret_hex: String,
}

impl StoredKey {
    pub fn keypair(&self) -> Result<KeyPair, WalletError> {
        let secret = hex::decode(&self.secret_hex).map_err(|_| WalletError::WrongPassphraseOrTampered)?;
        KeyPair::from_secret(&secret).map_err(|_| WalletError::WrongPassphraseOrTampered)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoredPqKey {
    pub label: String,
    pub pub_hex: String,
    pub sec_hex: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct WalletData {
    keys: Vec<StoredKey>,
    /// Keyed by the classical address this ML-DSA-44 key is paired with --
    /// a hybrid-PQ key is an *additional* authorization factor on that
    /// address's spends, never a standalone address of its own.
    #[serde(default)]
    pq_keys: std::collections::HashMap<String, StoredPqKey>,
}

#[derive(Debug, Serialize, Deserialize)]
struct KdfParams {
    algorithm: String,
    n: u32,
    r: u32,
    p: u32,
    salt: String,
}

#[derive(Debug, Serialize, Deserialize)]
struct EncryptedPayload {
    version: u32,
    encrypted: bool,
    kdf: KdfParams,
    nonce: String,
    ciphertext: String,
}

fn derive_key(passphrase: &str, salt: &[u8], log_n: u8, r: u32, p: u32) -> [u8; 32] {
    let params = scrypt::Params::new(log_n, r, p, 32).expect("valid scrypt params");
    let mut out = [0u8; 32];
    scrypt::scrypt(passphrase.as_bytes(), salt, &params, &mut out).expect("scrypt derivation");
    out
}

fn encrypt_payload(data: &WalletData, passphrase: &str) -> EncryptedPayload {
    let mut salt = [0u8; 16];
    rand::thread_rng().fill_bytes(&mut salt);
    let mut nonce_bytes = [0u8; 12];
    rand::thread_rng().fill_bytes(&mut nonce_bytes);
    let key_bytes = derive_key(passphrase, &salt, SCRYPT_LOG_N, SCRYPT_R, SCRYPT_P);
    let cipher = Aes256Gcm::new(Key::<Aes256Gcm>::from_slice(&key_bytes));
    let plaintext = serde_json::to_vec(data).expect("wallet data always serializes");
    let ciphertext = cipher
        .encrypt(Nonce::from_slice(&nonce_bytes), Payload { msg: &plaintext, aad: AEAD_ASSOCIATED_DATA })
        .expect("encryption with a fresh key/nonce cannot fail");
    EncryptedPayload {
        version: WALLET_FORMAT_VERSION,
        encrypted: true,
        kdf: KdfParams {
            algorithm: "scrypt".to_string(),
            n: 1u32 << SCRYPT_LOG_N,
            r: SCRYPT_R,
            p: SCRYPT_P,
            salt: hex::encode(salt),
        },
        nonce: hex::encode(nonce_bytes),
        ciphertext: hex::encode(ciphertext),
    }
}

fn decrypt_payload(raw: &EncryptedPayload, passphrase: &str) -> Result<WalletData, WalletError> {
    let salt = hex::decode(&raw.kdf.salt).map_err(|_| WalletError::WrongPassphraseOrTampered)?;
    let log_n = (raw.kdf.n as f64).log2().round() as u8;
    let key_bytes = derive_key(passphrase, &salt, log_n, raw.kdf.r, raw.kdf.p);
    let cipher = Aes256Gcm::new(Key::<Aes256Gcm>::from_slice(&key_bytes));
    let nonce = hex::decode(&raw.nonce).map_err(|_| WalletError::WrongPassphraseOrTampered)?;
    let ciphertext = hex::decode(&raw.ciphertext).map_err(|_| WalletError::WrongPassphraseOrTampered)?;
    let plaintext = cipher
        .decrypt(Nonce::from_slice(&nonce), Payload { msg: &ciphertext, aad: AEAD_ASSOCIATED_DATA })
        .map_err(|_| WalletError::WrongPassphraseOrTampered)?;
    serde_json::from_slice(&plaintext).map_err(|_| WalletError::WrongPassphraseOrTampered)
}

pub struct Wallet {
    pub path: PathBuf,
    pub keys: Vec<StoredKey>,
    /// Keyed by the classical address each ML-DSA-44 key is paired with.
    pub pq_keys: std::collections::HashMap<String, StoredPqKey>,
    pub is_encrypted: bool,
    passphrase: Option<String>,
}

impl Wallet {
    pub fn open(path: impl AsRef<Path>, passphrase: Option<String>) -> Result<Self, WalletError> {
        let path = path.as_ref().to_path_buf();
        let mut wallet = Self { path: path.clone(), keys: Vec::new(), pq_keys: Default::default(), is_encrypted: false, passphrase };
        if path.exists() {
            wallet.load()?;
        }
        Ok(wallet)
    }

    fn load(&mut self) -> Result<(), WalletError> {
        let text = fs::read_to_string(&self.path)?;
        let raw: serde_json::Value = serde_json::from_str(&text)?;
        let data = if raw.get("encrypted").and_then(|v| v.as_bool()).unwrap_or(false) {
            let passphrase = self
                .passphrase
                .as_ref()
                .ok_or_else(|| WalletError::PassphraseRequired(self.path.display().to_string()))?;
            let encrypted: EncryptedPayload = serde_json::from_value(raw)?;
            let data = decrypt_payload(&encrypted, passphrase)?;
            self.is_encrypted = true;
            data
        } else {
            self.is_encrypted = false;
            serde_json::from_value(raw)?
        };
        self.keys = data.keys;
        self.pq_keys = data.pq_keys;
        Ok(())
    }

    pub fn save(&mut self) -> Result<(), WalletError> {
        let data = WalletData { keys: self.keys.clone(), pq_keys: self.pq_keys.clone() };
        let text = if let Some(passphrase) = &self.passphrase {
            self.is_encrypted = true;
            serde_json::to_string_pretty(&encrypt_payload(&data, passphrase))?
        } else {
            self.is_encrypted = false;
            serde_json::to_string_pretty(&data)?
        };
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)?;
        }
        let tmp = self.path.with_extension("tmp");
        write_owner_only(&tmp, &text)?;
        fs::rename(&tmp, &self.path)?;
        Ok(())
    }

    pub fn new_address(&mut self, label: &str, version_byte: u8, with_pq: bool) -> Result<String, WalletError> {
        let kp = KeyPair::generate();
        let address = kp.address(version_byte);
        self.keys.push(StoredKey { label: label.to_string(), secret_hex: kp.secret_hex() });
        if with_pq {
            let (pub_bytes, sec_bytes) = sixcoin_crypto::pq_generate_keypair()?;
            self.pq_keys.insert(
                address.clone(),
                StoredPqKey { label: label.to_string(), pub_hex: hex::encode(pub_bytes), sec_hex: hex::encode(sec_bytes) },
            );
        }
        self.save()?;
        Ok(address)
    }

    /// `None` if this address has no paired ML-DSA-44 key -- matches
    /// `sixcoin/wallet.py`'s `pq_keypair_for`, which the caller treats the
    /// same way: fall back to a classical-only signature, not an error.
    pub fn pq_keypair_for(&self, address: &str) -> Result<Option<(Vec<u8>, Vec<u8>)>, WalletError> {
        let Some(stored) = self.pq_keys.get(address) else { return Ok(None) };
        let pub_bytes = hex::decode(&stored.pub_hex).map_err(|_| WalletError::BadStoredPqKey(address.to_string()))?;
        let sec_bytes = hex::decode(&stored.sec_hex).map_err(|_| WalletError::BadStoredPqKey(address.to_string()))?;
        Ok(Some((pub_bytes, sec_bytes)))
    }

    /// Port of `sixcoin/wallet.py`'s `Wallet.add_pq_key`: generates and
    /// attaches a fresh ML-DSA keypair to an address this wallet already
    /// holds the classical key for. Refuses to overwrite an existing PQ key
    /// unless `force` is true, for the same reason as the Python side: doing
    /// so would permanently break spending any `p2pkh_hybrid` UTXO already
    /// committed to the old key, which this wallet cannot check for itself.
    pub fn add_pq_key(&mut self, address: &str, label: &str, force: bool, version_byte: u8) -> Result<(), WalletError> {
        if !self.addresses(version_byte)?.iter().any(|a| a == address) {
            return Err(WalletError::NoKeyForAddress(address.to_string()));
        }
        if self.pq_keys.contains_key(address) && !force {
            return Err(WalletError::PqKeyAlreadyExists(address.to_string()));
        }
        let (pub_bytes, sec_bytes) = sixcoin_crypto::pq_generate_keypair()?;
        self.pq_keys.insert(
            address.to_string(),
            StoredPqKey { label: label.to_string(), pub_hex: hex::encode(pub_bytes), sec_hex: hex::encode(sec_bytes) },
        );
        self.save()?;
        Ok(())
    }

    /// Port of `sixcoin/wallet.py`'s `Wallet.hybrid_receive_descriptor`:
    /// "sixc-hybrid:1:<address>:<pq_pubkey_hex>", shared with a sender so
    /// they can build a genuinely post-quantum-bound `p2pkh_hybrid` output
    /// (see `sixcoin_core::tx::TxOut::to_hybrid_address`) instead of a
    /// plain one. Parsed back by `parse_hybrid_descriptor`.
    pub fn hybrid_receive_descriptor(&self, address: &str) -> Result<String, WalletError> {
        let (pub_bytes, _sec_bytes) = self
            .pq_keypair_for(address)?
            .ok_or_else(|| WalletError::NoPqKeyForAddress(address.to_string()))?;
        Ok(format!("{HYBRID_DESCRIPTOR_PREFIX}{address}:{}", hex::encode(pub_bytes)))
    }

    pub fn addresses(&self, version_byte: u8) -> Result<Vec<String>, WalletError> {
        self.keys.iter().map(|k| Ok(k.keypair()?.address(version_byte))).collect()
    }

    pub fn keypair_for(&self, address: &str, version_byte: u8) -> Result<KeyPair, WalletError> {
        for k in &self.keys {
            let kp = k.keypair()?;
            if kp.address(version_byte) == address {
                return Ok(kp);
            }
        }
        Err(WalletError::NoKeyForAddress(address.to_string()))
    }
}

/// Migrates an existing cleartext wallet.json to the passphrase-encrypted
/// format in place, writing a `.cleartext.bak` backup first by default so a
/// mistake here can never destroy the original keys.
pub fn migrate_to_encrypted(
    path: impl AsRef<Path>,
    passphrase: &str,
    keep_cleartext_backup: bool,
) -> Result<Option<PathBuf>, WalletError> {
    let path = path.as_ref();
    if !path.exists() {
        return Err(WalletError::NoFileToMigrate(path.display().to_string()));
    }
    let raw_text = fs::read_to_string(path)?;
    let raw: serde_json::Value = serde_json::from_str(&raw_text)?;
    if raw.get("encrypted").and_then(|v| v.as_bool()).unwrap_or(false) {
        return Err(WalletError::AlreadyEncrypted(path.display().to_string()));
    }

    let backup_path = if keep_cleartext_backup {
        let mut name = path.file_name().unwrap().to_os_string();
        name.push(".cleartext.bak");
        let backup = path.with_file_name(name);
        // write_owner_only, not fs::copy: copy would carry over whatever
        // (possibly wide) permissions the source file already had.
        write_owner_only(&backup, &raw_text)?;
        Some(backup)
    } else {
        None
    };

    let mut wallet = Wallet::open(path, Some(passphrase.to_string()))?;
    wallet.save()?;
    Ok(backup_path)
}

#[derive(Debug, Clone)]
pub struct SpendableUtxo {
    pub txid: String,
    pub index: i64,
    pub value: u64,
    pub address: String,
    /// "p2pkh" or "p2pkh_hybrid" -- see /utxos' "type" field (node.rs's
    /// spendable_utxos_for). Defaults to "p2pkh" for any existing caller
    /// that builds one without naming a type.
    pub script_type: String,
}

impl SpendableUtxo {
    pub fn new(txid: String, index: i64, value: u64, address: String) -> Self {
        Self { txid, index, value, address, script_type: "p2pkh".to_string() }
    }
}

#[derive(Debug, Clone)]
pub struct SigningRequest {
    pub to_address: String,
    pub amount: u64,
    pub fee: u64,
    pub network: String,
    pub inputs: Vec<SpendableUtxo>,
    pub change_address: Option<String>,
    pub change_amount: u64,
    /// Set => the output is a genuinely PQ-bound "p2pkh_hybrid" one.
    pub to_pq_pubkey: Option<Vec<u8>>,
}

impl SigningRequest {
    /// True if ANY input being spent is itself a "p2pkh_hybrid" UTXO --
    /// verify_non_coinbase_input (and its Rust port) requires a matching PQ
    /// signature for those unconditionally, regardless of use_hybrid_pq.
    pub fn requires_hybrid_pq_signing(&self) -> bool {
        self.inputs.iter().any(|u| u.script_type == "p2pkh_hybrid")
    }

    pub fn human_summary(&self) -> String {
        let dest_note = if self.to_pq_pubkey.is_some() { " (p2pkh_hybrid -- genuine post-quantum binding)" } else { "" };
        let mut lines = vec![
            format!("Network:     {}", self.network),
            format!("Destination: {}{dest_note}", self.to_address),
            format!(
                "Amount:      {} ({:.8} coins)",
                self.amount,
                self.amount as f64 / sixcoin_core::params::COIN as f64
            ),
            format!(
                "Fee:         {} ({:.8} coins)",
                self.fee,
                self.fee as f64 / sixcoin_core::params::COIN as f64
            ),
            format!(
                "Inputs:      {} UTXO(s) totalling {}",
                self.inputs.len(),
                self.inputs.iter().fold(0u64, |acc, u| acc.saturating_add(u.value))
            ),
        ];
        if self.requires_hybrid_pq_signing() {
            lines.push(
                "Note:        at least one input is a p2pkh_hybrid UTXO -- a matching ML-DSA \
                 signature will be attached automatically, it is not optional."
                    .to_string(),
            );
        }
        if let Some(change_address) = &self.change_address {
            lines.push(format!("Change:      {} back to {}", self.change_amount, change_address));
        }
        lines.join("\n")
    }
}

pub fn prepare_send(
    available_utxos: &[SpendableUtxo],
    to_address: &str,
    amount: u64,
    fee: u64,
    change_address: &str,
    network_magic: &str,
    to_pq_pubkey: Option<Vec<u8>>,
) -> Result<SigningRequest, WalletError> {
    if let Some(pk) = &to_pq_pubkey {
        if pk.len() != 1312 {
            return Err(WalletError::MalformedHybridDescriptor(format!(
                "to_pq_pubkey must be a 1312-byte ML-DSA-44 public key, got {}",
                pk.len()
            )));
        }
    }
    if amount == 0 {
        return Err(WalletError::NonPositiveAmount);
    }
    // Security audit finding #23 family (2026-12-18): client-side only --
    // this never touches consensus, and the real chain-side validation
    // (Transaction::verify, via a u128 accumulator) is the actual backstop
    // against a corrupted amount ever being accepted. Hardened anyway: an
    // attacker-sized `fee` (self-supplied by this wallet's own owner, not
    // exploitable against anyone else) overflowing `amount + fee` would
    // otherwise make this function under-select UTXOs against a wrapped,
    // too-small target -- a robustness bug for the wallet's own user, not
    // a monetary-integrity one.
    let target = amount.saturating_add(fee);
    let mut sorted: Vec<&SpendableUtxo> = available_utxos.iter().collect();
    sorted.sort_by(|a, b| b.value.cmp(&a.value));
    let mut chosen = Vec::new();
    let mut total: u64 = 0;
    for u in sorted {
        if total >= target {
            break;
        }
        chosen.push(u.clone());
        total = total.saturating_add(u.value);
    }
    if total < target {
        return Err(WalletError::InsufficientFunds { have: total, need: target });
    }
    let change = total - target;
    Ok(SigningRequest {
        to_address: to_address.to_string(),
        amount,
        fee,
        network: network_magic.to_string(),
        inputs: chosen,
        change_address: if change > 0 { Some(change_address.to_string()) } else { None },
        change_amount: change,
        to_pq_pubkey,
    })
}

/// Builds the transaction from exactly `request`'s fields and signs it --
/// never reads amount/destination/fee from anywhere else. `use_hybrid_pq`
/// is a request, not the final word: if any spent input is itself a
/// "p2pkh_hybrid" UTXO, a matching PQ signature is attached regardless
/// (see SigningRequest::requires_hybrid_pq_signing), and this now errors
/// instead of silently building a classical-only signature for it, since
/// such a transaction would always be rejected on broadcast.
pub fn approve_and_sign(request: &SigningRequest, wallet: &Wallet, version_byte: u8, use_hybrid_pq: bool) -> Result<Transaction, WalletError> {
    let mut outputs = vec![match &request.to_pq_pubkey {
        Some(pq_pubkey) => TxOut::to_hybrid_address(request.amount, &request.to_address, version_byte, pq_pubkey)?,
        None => TxOut::to_address(request.amount, &request.to_address, version_byte)?,
    }];
    if let Some(change_address) = &request.change_address {
        if request.change_amount > 0 {
            outputs.push(TxOut::to_address(request.change_amount, change_address, version_byte)?);
        }
    }
    let mut tx = Transaction {
        inputs: request
            .inputs
            .iter()
            .map(|u| TxIn { prev_txid: u.txid.clone(), prev_index: u.index, witness: Witness::default() })
            .collect(),
        outputs,
        locktime: 0,
        network: request.network.clone(),
    };
    let needs_pq = use_hybrid_pq || request.requires_hybrid_pq_signing();
    for (i, u) in request.inputs.iter().enumerate() {
        let keypair = wallet.keypair_for(&u.address, version_byte)?;
        let pq_kp = if needs_pq { wallet.pq_keypair_for(&u.address)? } else { None };
        match &pq_kp {
            Some((pub_bytes, sec_bytes)) => tx.sign_input_p2pkh_hybrid(i, &keypair, (pub_bytes, sec_bytes))?,
            None if needs_pq => {
                return Err(WalletError::MissingRequiredPqKey { index: i, address: u.address.clone() });
            }
            None => tx.sign_input_p2pkh(i, &keypair),
        }
    }
    Ok(tx)
}

/// Not derived from `Script` directly in `sixcoin-wallet` -- just a thin
/// helper so callers building `SpendableUtxo` lists from a UTXO set don't
/// need to reach into `sixcoin-core` themselves for the common p2pkh case.
pub fn hash160_matches_address(script: &Script, address: &str, version_byte: u8) -> bool {
    match script {
        Script::P2pkh { hash160 } | Script::P2pkhHybrid { hash160, .. } => {
            sixcoin_crypto::address_to_hash160(address, version_byte)
                .map(|h| hex::encode(h) == *hash160)
                .unwrap_or(false)
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_cleartext() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        let addr = w.new_address("test", 0x1E, false).unwrap();
        assert!(!w.is_encrypted);

        let reopened = Wallet::open(&path, None).unwrap();
        assert_eq!(reopened.addresses(0x1E).unwrap(), vec![addr]);
    }

    #[test]
    fn roundtrip_encrypted_and_wrong_passphrase_rejected() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, Some("correct horse".to_string())).unwrap();
        let addr = w.new_address("test", 0x1E, false).unwrap();
        assert!(w.is_encrypted);

        let reopened = Wallet::open(&path, Some("correct horse".to_string())).unwrap();
        assert_eq!(reopened.addresses(0x1E).unwrap(), vec![addr]);

        let wrong = Wallet::open(&path, Some("wrong passphrase".to_string()));
        assert!(matches!(wrong, Err(WalletError::WrongPassphraseOrTampered)));

        let no_passphrase = Wallet::open(&path, None);
        assert!(matches!(no_passphrase, Err(WalletError::PassphraseRequired(_))));
    }

    /// Security audit finding #16 (2026-12-17): see `write_owner_only`'s
    /// doc comment. POSIX-only -- Windows has no equivalent permission
    /// model for `std::os::unix::fs::PermissionsExt` to check.
    #[test]
    #[cfg(unix)]
    fn wallet_files_are_written_owner_only_not_default_permissions() {
        use std::os::unix::fs::PermissionsExt;

        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        w.new_address("test", 0x1E, false).unwrap();
        let mode = fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600, "wallet.json must be owner-only (0600), got {mode:o}");

        let enc_path = dir.path().join("wallet.enc.json");
        let mut w2 = Wallet::open(&enc_path, Some("correct horse battery staple".to_string())).unwrap();
        w2.new_address("test", 0x1E, false).unwrap();
        let mode = fs::metadata(&enc_path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600, "encrypted wallet file must be owner-only (0600), got {mode:o}");

        let backup = migrate_to_encrypted(&path, "another pass", true).unwrap().unwrap();
        let mode = fs::metadata(&backup).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600, "the cleartext migration backup must be owner-only (0600), got {mode:o}");
    }

    #[test]
    fn migrate_preserves_keys_and_backs_up() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        let addr = w.new_address("test", 0x1E, false).unwrap();

        let backup = migrate_to_encrypted(&path, "new pass", true).unwrap().unwrap();
        assert!(backup.exists());

        let reopened = Wallet::open(&path, Some("new pass".to_string())).unwrap();
        assert!(reopened.is_encrypted);
        assert_eq!(reopened.addresses(0x1E).unwrap(), vec![addr]);

        let already = migrate_to_encrypted(&path, "again", true);
        assert!(matches!(already, Err(WalletError::AlreadyEncrypted(_))));
    }

    #[test]
    fn prepare_and_sign_a_real_spend() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        let from = w.new_address("from", 0x1E, false).unwrap();

        let utxos = vec![SpendableUtxo::new("a".repeat(64), 0, 1000, from.clone())];
        let request = prepare_send(&utxos, "DGEX9JsfNuCCA3ovxAmUSM1GCea1BpY4Et", 400, 10, &from, "sixcoin-mainnet", None).unwrap();
        assert_eq!(request.change_amount, 590);

        let tx = approve_and_sign(&request, &w, 0x1E, false).unwrap();
        assert_eq!(tx.outputs.len(), 2);
        assert_eq!(tx.outputs[0].value, 400);
        assert_eq!(tx.outputs[1].value, 590);
    }

    #[test]
    fn new_address_with_pq_and_hybrid_sign_round_trips_through_verify() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        let from = w.new_address("from", 0x1E, true).unwrap();
        assert!(w.pq_keypair_for(&from).unwrap().is_some(), "a --pq address should have a stored ML-DSA-44 key");

        let utxos = vec![SpendableUtxo::new("a".repeat(64), 0, 1000, from.clone())];
        let request = prepare_send(&utxos, "DGEX9JsfNuCCA3ovxAmUSM1GCea1BpY4Et", 400, 10, &from, "sixcoin-mainnet", None).unwrap();
        let tx = approve_and_sign(&request, &w, 0x1E, true).unwrap();
        assert!(tx.inputs[0].witness.get_str("pq_sig").is_some(), "hybrid signing should attach a pq_sig witness field");

        let spent_script = sixcoin_core::tx::Script::p2pkh_for_address(&from, 0x1E).unwrap();
        let spent = sixcoin_core::tx::SpentOutput { value: 1000, script: spent_script };
        let fee = tx.verify(|_, _| Some(sixcoin_core::tx::SpentOutput { value: spent.value, script: spent.script.clone() }), true, "sixcoin-mainnet", 100_000).unwrap();
        assert_eq!(fee, 10);
    }

    #[test]
    fn hybrid_sign_requested_but_no_pq_key_is_rejected_before_signing() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wallet.json");
        let mut w = Wallet::open(&path, None).unwrap();
        let from = w.new_address("from", 0x1E, false).unwrap(); // no --pq

        let utxos = vec![SpendableUtxo::new("a".repeat(64), 0, 1000, from.clone())];
        let request = prepare_send(&utxos, "DGEX9JsfNuCCA3ovxAmUSM1GCea1BpY4Et", 400, 10, &from, "sixcoin-mainnet", None).unwrap();
        // use_hybrid_pq=true requested, but this address has no PQ key -- approve_and_sign
        // must fail fast instead of silently producing a classical-only transaction that
        // claims hybrid protection it does not have (matches sixcoin/wallet.py).
        let err = approve_and_sign(&request, &w, 0x1E, true).unwrap_err();
        assert!(matches!(err, WalletError::MissingRequiredPqKey { .. }), "unexpected error: {err:?}");
    }
}
