//! Cryptographic primitives for SixCoin, ported from `sixcoin/crypto.py`.
//!
//! Every function here must match the Python reference byte-for-byte:
//! this is consensus-critical code, and a divergence here forks the chain.
//! `tests/vectors.rs` checks known input/output pairs computed against the
//! live Python implementation.

use ripemd::Ripemd160;
use sha2::{Digest, Sha256};
use thiserror::Error;

const B58_ALPHABET: &[u8] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

pub fn sha256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hasher.finalize().into()
}

/// Double SHA-256, as used by Bitcoin (and SixCoin) for txids and block hashes.
pub fn sha256d(data: &[u8]) -> [u8; 32] {
    sha256(&sha256(data))
}

/// RIPEMD160(SHA256(data)), exactly as Bitcoin's P2PKH address derivation does.
pub fn hash160(data: &[u8]) -> [u8; 20] {
    let mut hasher = Ripemd160::new();
    hasher.update(sha256(data));
    hasher.finalize().into()
}

/// Base58 encoding with SixCoin/Bitcoin's alphabet (no 0, O, I, l), preserving
/// leading zero bytes as leading '1's. Ported from Bitcoin Core's
/// `EncodeBase58` (src/base58.cpp), which is the reference algorithm Python's
/// simple bigint-based version in `sixcoin/crypto.py` also implements.
pub fn b58encode(data: &[u8]) -> String {
    let mut zeroes = 0usize;
    let mut i = 0usize;
    while i < data.len() && data[i] == 0 {
        zeroes += 1;
        i += 1;
    }
    let size = (data.len() - i) * 138 / 100 + 1;
    let mut b58 = vec![0u8; size];
    let mut length = 0usize;
    while i < data.len() {
        let mut carry = data[i] as u32;
        let mut j = 0usize;
        let mut idx = b58.len();
        while (carry != 0 || j < length) && idx > 0 {
            idx -= 1;
            carry += 256 * b58[idx] as u32;
            b58[idx] = (carry % 58) as u8;
            carry /= 58;
            j += 1;
        }
        length = j;
        i += 1;
    }
    let mut it = b58.len() - length;
    while it < b58.len() && b58[it] == 0 {
        it += 1;
    }
    let mut out = String::with_capacity(zeroes + (b58.len() - it));
    for _ in 0..zeroes {
        out.push('1');
    }
    for &d in &b58[it..] {
        out.push(B58_ALPHABET[d as usize] as char);
    }
    out
}

#[derive(Debug, Error, PartialEq, Eq)]
pub enum AddressError {
    #[error("invalid base58 character {0:?}")]
    InvalidBase58Char(char),
    #[error("invalid address checksum")]
    InvalidChecksum,
    #[error("invalid address version byte")]
    InvalidVersionByte,
}

/// Base58 decoding, the inverse of [`b58encode`]. Ported from Bitcoin Core's
/// `DecodeBase58` (src/base58.cpp).
pub fn b58decode(s: &str) -> Result<Vec<u8>, AddressError> {
    let chars: Vec<char> = s.chars().collect();
    let mut zeroes = 0usize;
    let mut pos = 0usize;
    while pos < chars.len() && chars[pos] == '1' {
        zeroes += 1;
        pos += 1;
    }
    let size = (chars.len() - pos) * 733 / 1000 + 1;
    let mut b256 = vec![0u8; size];
    let mut length = 0usize;
    while pos < chars.len() {
        let ch = chars[pos];
        let digit = B58_ALPHABET
            .iter()
            .position(|&c| c as char == ch)
            .ok_or(AddressError::InvalidBase58Char(ch))? as u32;
        let mut carry = digit;
        let mut j = 0usize;
        let mut idx = b256.len();
        while (carry != 0 || j < length) && idx > 0 {
            idx -= 1;
            carry += 58 * b256[idx] as u32;
            b256[idx] = (carry % 256) as u8;
            carry /= 256;
            j += 1;
        }
        length = j;
        pos += 1;
    }
    let mut it = b256.len() - length;
    while it < b256.len() && b256[it] == 0 {
        it += 1;
    }
    let mut out = vec![0u8; zeroes];
    out.extend_from_slice(&b256[it..]);
    Ok(out)
}

/// Derives a SixCoin address from a compressed public key, under the given
/// network profile's address version byte (e.g. mainnet: 0x1E).
pub fn address_from_pubkey(pubkey_bytes: &[u8], version_byte: u8) -> String {
    let mut payload = Vec::with_capacity(21);
    payload.push(version_byte);
    payload.extend_from_slice(&hash160(pubkey_bytes));
    let checksum = sha256d(&payload);
    let mut full = payload;
    full.extend_from_slice(&checksum[..4]);
    b58encode(&full)
}

/// Decodes an address back to its 20-byte hash160, verifying the checksum
/// and that it was minted under `version_byte`.
pub fn address_to_hash160(address: &str, version_byte: u8) -> Result<[u8; 20], AddressError> {
    let raw = b58decode(address)?;
    if raw.len() != 25 {
        return Err(AddressError::InvalidChecksum);
    }
    let (payload, checksum) = raw.split_at(21);
    if &sha256d(payload)[..4] != checksum {
        return Err(AddressError::InvalidChecksum);
    }
    if payload[0] != version_byte {
        return Err(AddressError::InvalidVersionByte);
    }
    let mut out = [0u8; 20];
    out.copy_from_slice(&payload[1..]);
    Ok(out)
}

// ---------------------------------------------------------------------------
// Classical secp256k1 keys and signatures, via the same underlying
// libsecp256k1 C library that Python's `coincurve` wraps -- chosen
// specifically so signing/verification behavior matches bit-for-bit.
// ---------------------------------------------------------------------------

use secp256k1::{ecdsa, Message, PublicKey, SecretKey, SECP256K1};

#[derive(Debug, Error)]
pub enum KeyError {
    #[error("invalid secret key: {0}")]
    InvalidSecret(#[from] secp256k1::Error),
}

pub struct KeyPair {
    secret_key: SecretKey,
}

impl KeyPair {
    pub fn generate() -> Self {
        let (secret_key, _pubkey) = SECP256K1.generate_keypair(&mut rand::thread_rng());
        Self { secret_key }
    }

    pub fn from_secret(secret: &[u8]) -> Result<Self, KeyError> {
        Ok(Self {
            secret_key: SecretKey::from_slice(secret)?,
        })
    }

    pub fn secret_hex(&self) -> String {
        hex::encode(self.secret_key.secret_bytes())
    }

    pub fn pubkey_bytes(&self) -> [u8; 33] {
        PublicKey::from_secret_key(SECP256K1, &self.secret_key).serialize()
    }

    pub fn pubkey_hex(&self) -> String {
        hex::encode(self.pubkey_bytes())
    }

    pub fn address(&self, version_byte: u8) -> String {
        address_from_pubkey(&self.pubkey_bytes(), version_byte)
    }

    /// Signs a precomputed 32-byte digest. Returns a DER-encoded ECDSA signature.
    pub fn sign_digest(&self, digest32: &[u8; 32]) -> Vec<u8> {
        let message = Message::from_digest(*digest32);
        let sig: ecdsa::Signature = SECP256K1.sign_ecdsa(&message, &self.secret_key);
        sig.serialize_der().to_vec()
    }
}

pub fn ecdsa_verify(pubkey_bytes: &[u8], digest32: &[u8; 32], der_sig: &[u8]) -> bool {
    let Ok(pubkey) = PublicKey::from_slice(pubkey_bytes) else {
        return false;
    };
    let Ok(sig) = ecdsa::Signature::from_der(der_sig) else {
        return false;
    };
    let message = Message::from_digest(*digest32);
    SECP256K1.verify_ecdsa(&message, &sig, &pubkey).is_ok()
}

// ---------------------------------------------------------------------------
// Post-quantum (ML-DSA-44 / FIPS 204) hybrid signatures: an *additional*
// authorization factor on a tx input, never a replacement for the classical
// secp256k1 signature above -- matches the hybrid-migration design in
// `sixcoin/crypto.py`'s pq_* functions, which wrap the `pqcrypto` package's
// PQClean ML-DSA-44 bindings. This side uses the pure-Rust `fips204` crate
// instead. Both implement the same final FIPS 204 standard with an empty
// context string and the same fixed 1312/2560/2420-byte public-key/
// secret-key/signature encodings -- confirmed to cross-verify both
// directions against the live Python code (see tests/pq_interop.rs).
// ---------------------------------------------------------------------------

use fips204::ml_dsa_44::{self, PrivateKey as PqPrivateKey, PublicKey as PqPublicKey};
use fips204::traits::{SerDes, Signer, Verifier};

pub const PQ_PUBLIC_KEY_LEN: usize = 1312;
pub const PQ_SECRET_KEY_LEN: usize = 2560;
pub const PQ_SIGNATURE_LEN: usize = 2420;

#[derive(Debug, Error)]
pub enum PqError {
    #[error("post-quantum key/signature error: {0}")]
    Fips204(&'static str),
    #[error("expected a {expected}-byte value, got {got}")]
    WrongLength { expected: usize, got: usize },
}

/// Generates a fresh ML-DSA-44 keypair: (public key bytes, secret key bytes).
pub fn pq_generate_keypair() -> Result<(Vec<u8>, Vec<u8>), PqError> {
    let (pk, sk) = ml_dsa_44::try_keygen().map_err(PqError::Fips204)?;
    Ok((pk.into_bytes().to_vec(), sk.into_bytes().to_vec()))
}

pub fn pq_sign(secret_key_bytes: &[u8], message: &[u8]) -> Result<Vec<u8>, PqError> {
    let arr: [u8; PQ_SECRET_KEY_LEN] = secret_key_bytes
        .try_into()
        .map_err(|_| PqError::WrongLength { expected: PQ_SECRET_KEY_LEN, got: secret_key_bytes.len() })?;
    let sk = PqPrivateKey::try_from_bytes(arr).map_err(PqError::Fips204)?;
    let sig = sk.try_sign(message, &[]).map_err(PqError::Fips204)?;
    Ok(sig.to_vec())
}

/// `false` on any malformed input (wrong-length key/signature, or a
/// signature that just doesn't verify) -- mirrors `sixcoin/crypto.py`'s
/// `pq_verify`, which also collapses every failure mode to `False`.
pub fn pq_verify(public_key_bytes: &[u8], message: &[u8], signature: &[u8]) -> bool {
    let Ok(pk_arr): Result<[u8; PQ_PUBLIC_KEY_LEN], _> = public_key_bytes.try_into() else { return false };
    let Ok(sig_arr): Result<[u8; PQ_SIGNATURE_LEN], _> = signature.try_into() else { return false };
    let Ok(pk) = PqPublicKey::try_from_bytes(pk_arr) else { return false };
    pk.verify(message, &sig_arr, &[])
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The same vector used to verify the browser-JS wallet generator against
    /// the Python reference implementation this session: a 32-byte secret of
    /// all 0x01 bytes, under mainnet's address version byte (0x1E), must
    /// produce the exact address the live Python code produces.
    #[test]
    fn mainnet_vector_matches_python() {
        let secret = [0x01u8; 32];
        let kp = KeyPair::from_secret(&secret).expect("valid secret");
        assert_eq!(
            kp.pubkey_hex(),
            "031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078f"
        );
        assert_eq!(kp.address(0x1E), "DGEX9JsfNuCCA3ovxAmUSM1GCea1BpY4Et");
    }

    #[test]
    fn base58_roundtrip_with_leading_zero() {
        let data = vec![0u8, 1, 2, 3, 255, 254];
        let encoded = b58encode(&data);
        let decoded = b58decode(&encoded).expect("decodes");
        assert_eq!(decoded, data);
    }

    #[test]
    fn address_roundtrip_and_checksum_rejection() {
        let kp = KeyPair::generate();
        let addr = kp.address(0x1E);
        let hash = address_to_hash160(&addr, 0x1E).expect("valid address");
        assert_eq!(hash, hash160(&kp.pubkey_bytes()));

        // Flipping the last character should break the checksum.
        let mut broken = addr.clone();
        let last = broken.pop().unwrap();
        let replacement = if last == '1' { '2' } else { '1' };
        broken.push(replacement);
        assert!(matches!(
            address_to_hash160(&broken, 0x1E),
            Err(AddressError::InvalidChecksum)
        ));

        // Right network's address, wrong network's version byte.
        assert!(matches!(
            address_to_hash160(&addr, 0x7A),
            Err(AddressError::InvalidVersionByte)
        ));
    }

    #[test]
    fn sign_and_verify_roundtrip() {
        let kp = KeyPair::generate();
        let digest = sha256(b"sixcoin rust port");
        let sig = kp.sign_digest(&digest);
        assert!(ecdsa_verify(&kp.pubkey_bytes(), &digest, &sig));

        let mut tampered_digest = digest;
        tampered_digest[0] ^= 0xFF;
        assert!(!ecdsa_verify(&kp.pubkey_bytes(), &tampered_digest, &sig));
    }
}
