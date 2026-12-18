//! Transactions, ported from `sixcoin/transaction.py`.

use sixcoin_crypto as crypto;
use thiserror::Error;

use crate::canonical::Canonical;

pub const COINBASE_PREV_TXID: &str = "0000000000000000000000000000000000000000000000000000000000000000";
pub const COINBASE_PREV_INDEX: i64 = -1;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Script {
    P2pkh { hash160: String },
    /// `pubkeys` is kept in whatever order it was constructed/parsed with --
    /// only JSON *object keys* get sorted at hash time, never list elements,
    /// so re-sorting here would silently change already-published hashes.
    P2ms { m: u32, pubkeys: Vec<String> },
    /// Security audit finding #2 (2026-12-16) / cross-client parity gap
    /// (2026-12-17): ported from `sixcoin/transaction.py`'s
    /// `_p2pkh_hybrid_script`. Like `P2pkh`, but also commits to a specific
    /// ML-DSA public key's sha256 at output-creation time, closing the gap
    /// where plain "p2pkh" + require_hybrid_pq only requires *some* valid
    /// ML-DSA signature, never the address owner's specific one. Before
    /// this variant existed, a block containing such an output (which
    /// every real Python node accepts) was rejected outright by every Rust
    /// node as `TxError::UnknownScriptType("p2pkh_hybrid")` -- a genuine
    /// Python/Rust consensus split, not merely a missing convenience.
    P2pkhHybrid { hash160: String, pq_hash: String },
    /// Security audit finding #4 (2026-12-17) / cross-client parity gap:
    /// ported from `sixcoin/transaction.py`'s `_p2ms_hybrid_script`. Like
    /// `P2ms`, but each classical pubkey has its own committed ML-DSA
    /// pubkey hash, so a signer only counts toward `m` if they reveal the
    /// exact PQ key their own slot committed to. `pq_hashes` pairs are kept
    /// in sorted-pubkey order (matching `pubkeys`); which order they're
    /// serialized in doesn't affect the hash, since they're nested in a
    /// JSON object that gets key-sorted at hash time same as everything else.
    P2msHybrid {
        m: u32,
        pubkeys: Vec<String>,
        pq_hashes: Vec<(String, String)>,
    },
}

/// Security audit finding #17 (2026-12-17): rejects a script JSON object
/// whose key set is not *exactly* `expected` -- neither an extra key
/// (which would otherwise be silently dropped by `Script::from_json`,
/// see that function's doc comment) nor a missing one.
fn check_exact_keys(v: &serde_json::Value, expected: &[&str]) -> Result<(), TxError> {
    let obj = v.as_object().ok_or(TxError::Malformed)?;
    if obj.len() != expected.len() {
        return Err(TxError::Malformed);
    }
    for key in expected {
        if !obj.contains_key(*key) {
            return Err(TxError::Malformed);
        }
    }
    Ok(())
}

impl Script {
    pub fn p2pkh_for_address(address: &str, version_byte: u8) -> Result<Self, TxError> {
        let hash160 = crypto::address_to_hash160(address, version_byte)
            .map_err(|_| TxError::InvalidAddress(address.to_string()))?;
        Ok(Script::P2pkh {
            hash160: hex::encode(hash160),
        })
    }

    pub fn p2ms(m: u32, mut pubkeys: Vec<String>) -> Result<Self, TxError> {
        if m < 1 || (m as usize) > pubkeys.len() {
            return Err(TxError::InvalidMultisig);
        }
        pubkeys.sort();
        Ok(Script::P2ms { m, pubkeys })
    }

    /// `pq_pubkey` is the raw ML-DSA public key, not its hex encoding --
    /// matches `TxOut.to_hybrid_address`'s Python signature.
    pub fn p2pkh_hybrid_for_address(address: &str, version_byte: u8, pq_pubkey: &[u8]) -> Result<Self, TxError> {
        let hash160 = crypto::address_to_hash160(address, version_byte)
            .map_err(|_| TxError::InvalidAddress(address.to_string()))?;
        Ok(Script::P2pkhHybrid {
            hash160: hex::encode(hash160),
            pq_hash: hex::encode(crypto::sha256(pq_pubkey)),
        })
    }

    /// `pairs` is (classical_pubkey_hex, raw_pq_pubkey_bytes) per signer --
    /// matches `TxOut.to_hybrid_multisig`'s Python signature.
    pub fn p2ms_hybrid(m: u32, mut pairs: Vec<(String, Vec<u8>)>) -> Result<Self, TxError> {
        if m < 1 || (m as usize) > pairs.len() {
            return Err(TxError::InvalidMultisig);
        }
        pairs.sort_by(|a, b| a.0.cmp(&b.0));
        let pubkeys: Vec<String> = pairs.iter().map(|(pk, _)| pk.clone()).collect();
        let pq_hashes: Vec<(String, String)> = pairs
            .iter()
            .map(|(pk, pq_pub)| (pk.clone(), hex::encode(crypto::sha256(pq_pub))))
            .collect();
        Ok(Script::P2msHybrid { m, pubkeys, pq_hashes })
    }

    pub fn script_type(&self) -> &'static str {
        match self {
            Script::P2pkh { .. } => "p2pkh",
            Script::P2ms { .. } => "p2ms",
            Script::P2pkhHybrid { .. } => "p2pkh_hybrid",
            Script::P2msHybrid { .. } => "p2ms_hybrid",
        }
    }

    fn to_canonical(&self) -> Canonical {
        match self {
            Script::P2pkh { hash160 } => Canonical::obj(vec![
                ("type", Canonical::str("p2pkh")),
                ("hash160", Canonical::str(hash160.clone())),
            ]),
            Script::P2ms { m, pubkeys } => Canonical::obj(vec![
                ("type", Canonical::str("p2ms")),
                ("m", Canonical::Int(*m as i128)),
                (
                    "pubkeys",
                    Canonical::Arr(pubkeys.iter().cloned().map(Canonical::Str).collect()),
                ),
            ]),
            Script::P2pkhHybrid { hash160, pq_hash } => Canonical::obj(vec![
                ("type", Canonical::str("p2pkh_hybrid")),
                ("hash160", Canonical::str(hash160.clone())),
                ("pq_hash", Canonical::str(pq_hash.clone())),
            ]),
            Script::P2msHybrid { m, pubkeys, pq_hashes } => Canonical::obj(vec![
                ("type", Canonical::str("p2ms_hybrid")),
                ("m", Canonical::Int(*m as i128)),
                (
                    "pubkeys",
                    Canonical::Arr(pubkeys.iter().cloned().map(Canonical::Str).collect()),
                ),
                (
                    "pq_hashes",
                    Canonical::Obj(
                        pq_hashes
                            .iter()
                            .map(|(pk, h)| (pk.clone(), Canonical::Str(h.clone())))
                            .collect(),
                    ),
                ),
            ]),
        }
    }

    /// Security audit finding #17 (2026-12-17), found by the directed
    /// Python/Rust differential fuzzing corpus
    /// (rust/core/tests/security_audit_differential_corpus.rs /
    /// tests/test_differential_fuzz_corpus.py): this used to only ever
    /// *read* each type's declared fields, silently ignoring anything
    /// else present in the JSON object -- so an output script with an
    /// extra, unrecognized key parsed "successfully" but with that key
    /// dropped, never making it into the resulting `Script` value at all.
    /// Since `to_canonical()` (and therefore the sighash/txid) is computed
    /// from the parsed `Script`, not from the original bytes, that dropped
    /// key meant Rust computed a different hash than Python did for the
    /// identical incoming transaction -- a genuine cross-client consensus
    /// fork, not a cosmetic parsing difference. `check_exact_keys` makes
    /// the field set itself part of what's validated, matching the
    /// equally-new `validate_script_shape` check on the Python side
    /// (see `sixcoin/transaction.py`'s comment above `COINBASE_PREV_TXID`).
    fn from_json(v: &serde_json::Value) -> Result<Self, TxError> {
        let type_ = v.get("type").and_then(|t| t.as_str()).ok_or(TxError::Malformed)?;
        match type_ {
            "p2pkh" => {
                check_exact_keys(v, &["type", "hash160"])?;
                Ok(Script::P2pkh {
                    hash160: v
                        .get("hash160")
                        .and_then(|h| h.as_str())
                        .ok_or(TxError::Malformed)?
                        .to_string(),
                })
            }
            "p2ms" => {
                check_exact_keys(v, &["type", "m", "pubkeys"])?;
                let m = v.get("m").and_then(|m| m.as_u64()).ok_or(TxError::Malformed)? as u32;
                let pubkeys = v
                    .get("pubkeys")
                    .and_then(|p| p.as_array())
                    .ok_or(TxError::Malformed)?
                    .iter()
                    .map(|p| p.as_str().map(str::to_string).ok_or(TxError::Malformed))
                    .collect::<Result<Vec<_>, _>>()?;
                // Security audit finding #20 (2026-12-17): see the identical
                // fix and comment on Python's validate_script_shape
                // (sixcoin/transaction.py). `Script::p2ms` below already
                // enforces 1 <= m <= pubkeys.len() when a *fresh* output is
                // built by ordinary wallet code, but from_json is the path
                // every output takes when parsing an incoming transaction --
                // before this check, "m": 0 parsed straight through, and
                // verify()'s `(valid_used.len() as u32) < *m` then accepted
                // a spend with ZERO signatures, since "0 < 0" is false.
                // Confirmed exploitable end-to-end before this fix existed.
                if m < 1 || (m as usize) > pubkeys.len() || pubkeys.is_empty() {
                    return Err(TxError::InvalidMultisig);
                }
                Ok(Script::P2ms { m, pubkeys })
            }
            "p2pkh_hybrid" => {
                check_exact_keys(v, &["type", "hash160", "pq_hash"])?;
                Ok(Script::P2pkhHybrid {
                    hash160: v
                        .get("hash160")
                        .and_then(|h| h.as_str())
                        .ok_or(TxError::Malformed)?
                        .to_string(),
                    pq_hash: v
                        .get("pq_hash")
                        .and_then(|h| h.as_str())
                        .ok_or(TxError::Malformed)?
                        .to_string(),
                })
            }
            "p2ms_hybrid" => {
                check_exact_keys(v, &["type", "m", "pubkeys", "pq_hashes"])?;
                let m = v.get("m").and_then(|m| m.as_u64()).ok_or(TxError::Malformed)? as u32;
                let pubkeys = v
                    .get("pubkeys")
                    .and_then(|p| p.as_array())
                    .ok_or(TxError::Malformed)?
                    .iter()
                    .map(|p| p.as_str().map(str::to_string).ok_or(TxError::Malformed))
                    .collect::<Result<Vec<_>, _>>()?;
                // Security audit finding #20 (2026-12-17): see the "p2ms"
                // arm above -- identical bug, identical fix.
                if m < 1 || (m as usize) > pubkeys.len() || pubkeys.is_empty() {
                    return Err(TxError::InvalidMultisig);
                }
                let pq_hashes_obj = v
                    .get("pq_hashes")
                    .and_then(|p| p.as_object())
                    .ok_or(TxError::Malformed)?;
                if pq_hashes_obj.len() != pubkeys.len() {
                    return Err(TxError::Malformed);
                }
                let pq_hashes = pubkeys
                    .iter()
                    .map(|pk| {
                        pq_hashes_obj
                            .get(pk)
                            .and_then(|h| h.as_str())
                            .map(|h| (pk.clone(), h.to_string()))
                            .ok_or(TxError::Malformed)
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                Ok(Script::P2msHybrid { m, pubkeys, pq_hashes })
            }
            other => Err(TxError::UnknownScriptType(other.to_string())),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TxOut {
    pub value: u64,
    pub script: Script,
}

impl TxOut {
    pub fn to_address(value: u64, address: &str, version_byte: u8) -> Result<Self, TxError> {
        Ok(Self {
            value,
            script: Script::p2pkh_for_address(address, version_byte)?,
        })
    }

    pub fn to_multisig(value: u64, m: u32, pubkeys: Vec<String>) -> Result<Self, TxError> {
        Ok(Self { value, script: Script::p2ms(m, pubkeys)? })
    }

    pub fn to_hybrid_address(value: u64, address: &str, version_byte: u8, pq_pubkey: &[u8]) -> Result<Self, TxError> {
        Ok(Self {
            value,
            script: Script::p2pkh_hybrid_for_address(address, version_byte, pq_pubkey)?,
        })
    }

    pub fn to_hybrid_multisig(value: u64, m: u32, pairs: Vec<(String, Vec<u8>)>) -> Result<Self, TxError> {
        Ok(Self { value, script: Script::p2ms_hybrid(m, pairs)? })
    }

    pub fn to_canonical(&self) -> Canonical {
        Canonical::obj(vec![
            ("value", Canonical::Int(self.value as i128)),
            ("script", self.script.to_canonical()),
        ])
    }

    pub fn from_json(v: &serde_json::Value) -> Result<Self, TxError> {
        Ok(Self {
            value: v.get("value").and_then(|x| x.as_u64()).ok_or(TxError::Malformed)?,
            script: Script::from_json(v.get("script").ok_or(TxError::Malformed)?)?,
        })
    }
}

/// Free-form witness data: a coinbase carries `{height, extra}`, a p2pkh
/// spend carries `{pubkey, sig, [pq_pubkey, pq_sig]}`, a p2ms spend carries
/// `{sigs: [{pubkey, sig}, ...]}`. Kept generic (not a fixed struct per
/// script type) because that's exactly how the Python side treats it too --
/// an arbitrary dict, hashed as-is.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Witness(pub Vec<(String, Canonical)>);

impl Witness {
    pub fn get(&self, key: &str) -> Option<&Canonical> {
        self.0.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }

    pub fn get_str(&self, key: &str) -> Option<&str> {
        self.get(key).and_then(|v| match v {
            Canonical::Str(s) => Some(s.as_str()),
            _ => None,
        })
    }

    pub fn set(&mut self, key: &str, value: Canonical) {
        if let Some(entry) = self.0.iter_mut().find(|(k, _)| k == key) {
            entry.1 = value;
        } else {
            self.0.push((key.to_string(), value));
        }
    }

    fn to_canonical(&self) -> Canonical {
        Canonical::Obj(self.0.clone())
    }

    fn from_json(v: &serde_json::Value) -> Result<Self, TxError> {
        let obj = v.as_object().ok_or(TxError::Malformed)?;
        let mut out = Vec::with_capacity(obj.len());
        for (k, val) in obj {
            out.push((k.clone(), json_to_canonical(val)?));
        }
        Ok(Witness(out))
    }
}

fn json_to_canonical(v: &serde_json::Value) -> Result<Canonical, TxError> {
    Ok(match v {
        serde_json::Value::String(s) => Canonical::Str(s.clone()),
        serde_json::Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Canonical::Int(i as i128)
            } else {
                // arbitrary_precision: fall back to the exact decimal text.
                Canonical::Int(n.to_string().parse().map_err(|_| TxError::Malformed)?)
            }
        }
        serde_json::Value::Array(items) => {
            Canonical::Arr(items.iter().map(json_to_canonical).collect::<Result<_, _>>()?)
        }
        serde_json::Value::Object(obj) => Canonical::Obj(
            obj.iter()
                .map(|(k, v)| Ok((k.clone(), json_to_canonical(v)?)))
                .collect::<Result<_, TxError>>()?,
        ),
        serde_json::Value::Null | serde_json::Value::Bool(_) => return Err(TxError::Malformed),
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TxIn {
    pub prev_txid: String,
    pub prev_index: i64,
    pub witness: Witness,
}

impl TxIn {
    pub fn outpoint(&self) -> (String, i64) {
        (self.prev_txid.clone(), self.prev_index)
    }

    fn to_canonical(&self) -> Canonical {
        Canonical::obj(vec![
            ("prev_txid", Canonical::str(self.prev_txid.clone())),
            ("prev_index", Canonical::Int(self.prev_index as i128)),
            ("witness", self.witness.to_canonical()),
        ])
    }

    fn from_json(v: &serde_json::Value) -> Result<Self, TxError> {
        Ok(Self {
            prev_txid: v
                .get("prev_txid")
                .and_then(|x| x.as_str())
                .ok_or(TxError::Malformed)?
                .to_string(),
            prev_index: v
                .get("prev_index")
                .and_then(|x| x.as_i64())
                .ok_or(TxError::Malformed)?,
            witness: v
                .get("witness")
                .map(Witness::from_json)
                .transpose()?
                .unwrap_or_default(),
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Transaction {
    pub inputs: Vec<TxIn>,
    pub outputs: Vec<TxOut>,
    pub locktime: i64,
    pub network: String,
}

#[derive(Debug, Error, PartialEq, Eq)]
pub enum TxError {
    #[error("malformed transaction JSON")]
    Malformed,
    #[error("unknown script type {0:?}")]
    UnknownScriptType(String),
    #[error("invalid address {0:?}")]
    InvalidAddress(String),
    #[error("invalid m-of-n multisig parameters")]
    InvalidMultisig,
}

#[derive(Debug, Error, PartialEq, Eq)]
pub enum TxValidationError {
    #[error("verify_transaction called on a coinbase transaction")]
    IsCoinbase,
    #[error("transaction has no inputs")]
    NoInputs,
    #[error("transaction has no outputs")]
    NoOutputs,
    #[error("wrong network magic")]
    WrongNetwork,
    #[error("transaction too large")]
    TooLarge,
    #[error("output value must be positive")]
    NonPositiveOutput,
    #[error("duplicate input within the same transaction")]
    DuplicateInput,
    #[error("input {0}: referenced output is unspent-unknown or already spent")]
    MissingInput(usize),
    #[error("input {0}: missing pubkey/signature")]
    MissingWitness(usize),
    #[error("input {0}: pubkey does not match output hash160")]
    PubkeyMismatch(usize),
    #[error("input {0}: invalid ECDSA signature")]
    BadSignature(usize),
    #[error("input {0}: hybrid policy requires a valid ML-DSA signature")]
    MissingPqSignature(usize),
    #[error("input {0}: invalid post-quantum (ML-DSA) signature")]
    BadPqSignature(usize),
    #[error("input {0}: multisig requires {1} valid distinct signatures, got {2}")]
    InsufficientMultisig(usize, u32, usize),
    #[error("input {0}: the revealed PQ public key does not match the one this output committed to")]
    PqKeyMismatch(usize),
    #[error("input {0}: hybrid multisig requires {1} valid bound signatures, got {2}")]
    InsufficientHybridMultisig(usize, u32, usize),
    #[error("outputs exceed inputs (would create money)")]
    NegativeFee,
}

/// What a UTXO lookup gives back during validation: just enough to check a
/// spend against (full entry bookkeeping -- height, coinbase-ness for
/// maturity -- lives in `utxo::UTXOSet`, not here).
pub struct SpentOutput {
    pub value: u64,
    pub script: Script,
}

impl Transaction {
    pub fn is_coinbase(&self) -> bool {
        self.inputs.len() == 1
            && self.inputs[0].prev_txid == COINBASE_PREV_TXID
            && self.inputs[0].prev_index == COINBASE_PREV_INDEX
    }

    /// `network` is hardcoded to local-dev's magic string regardless of the
    /// active profile -- faithfully reproducing a real quirk in the Python
    /// reference (`Transaction.network`'s dataclass default is
    /// `params.NETWORK_MAGIC` evaluated once at *module import time*, not at
    /// construction time, so every coinbase ever built by that code carries
    /// "sixcoin-local-testnet-1" no matter which profile is active -- see
    /// docs/ROADMAP_PENDING.md). It's harmless only because coinbase
    /// transactions never go through `verify_transaction`'s network check;
    /// "fixing" it here would compute a different hash than the real chain
    /// already has on disk, which is a fork, not a fix.
    pub fn new_coinbase(height: u64, reward_address: &str, total_value: u64, extra: &str, version_byte: u8) -> Result<Self, TxError> {
        let mut witness = Witness::default();
        witness.set("height", Canonical::Int(height as i128));
        let extra_value = if extra.is_empty() {
            hex::encode(rand_nonce_bytes())
        } else {
            extra.to_string()
        };
        witness.set("extra", Canonical::str(extra_value));
        let txin = TxIn {
            prev_txid: COINBASE_PREV_TXID.to_string(),
            prev_index: COINBASE_PREV_INDEX,
            witness,
        };
        let txout = TxOut::to_address(total_value, reward_address, version_byte)?;
        Ok(Self {
            inputs: vec![txin],
            outputs: vec![txout],
            locktime: 0,
            network: "sixcoin-local-testnet-1".to_string(),
        })
    }

    pub fn sighash_preimage(&self) -> Canonical {
        Canonical::obj(vec![
            ("network", Canonical::str(self.network.clone())),
            ("locktime", Canonical::Int(self.locktime as i128)),
            (
                "inputs",
                Canonical::Arr(
                    self.inputs
                        .iter()
                        .map(|i| {
                            Canonical::obj(vec![
                                ("prev_txid", Canonical::str(i.prev_txid.clone())),
                                ("prev_index", Canonical::Int(i.prev_index as i128)),
                            ])
                        })
                        .collect(),
                ),
            ),
            (
                "outputs",
                Canonical::Arr(self.outputs.iter().map(TxOut::to_canonical).collect()),
            ),
        ])
    }

    pub fn sighash(&self) -> [u8; 32] {
        crypto::sha256d(&self.sighash_preimage().to_bytes())
    }

    pub fn sign_input_p2pkh(&mut self, index: usize, keypair: &crypto::KeyPair) {
        let digest = self.sighash();
        let sig = hex::encode(keypair.sign_digest(&digest));
        let witness = &mut self.inputs[index].witness;
        witness.set("pubkey", Canonical::str(keypair.pubkey_hex()));
        witness.set("sig", Canonical::str(sig));
    }

    /// Like [`Self::sign_input_p2pkh`], but also attaches an ML-DSA-44
    /// (FIPS 204) signature over the same digest as an additional
    /// authorization factor -- `pq_keypair` is `(public_key_bytes,
    /// secret_key_bytes)`. Matches `sixcoin/transaction.py`'s
    /// `sign_input_p2pkh(..., pq_keypair=...)`.
    pub fn sign_input_p2pkh_hybrid(&mut self, index: usize, keypair: &crypto::KeyPair, pq_keypair: (&[u8], &[u8])) -> Result<(), TxError> {
        let digest = self.sighash();
        let sig = hex::encode(keypair.sign_digest(&digest));
        let (pq_pub, pq_sec) = pq_keypair;
        let pq_sig = hex::encode(crypto::pq_sign(pq_sec, &digest).map_err(|_| TxError::Malformed)?);
        let witness = &mut self.inputs[index].witness;
        witness.set("pubkey", Canonical::str(keypair.pubkey_hex()));
        witness.set("sig", Canonical::str(sig));
        witness.set("pq_pubkey", Canonical::str(hex::encode(pq_pub)));
        witness.set("pq_sig", Canonical::str(pq_sig));
        Ok(())
    }

    /// Appends one more signer's entry to the input's "sigs" array. Matches
    /// `sixcoin/transaction.py`'s `sign_input_multisig`.
    pub fn sign_input_multisig(&mut self, index: usize, keypair: &crypto::KeyPair) {
        let digest = self.sighash();
        let sig = hex::encode(keypair.sign_digest(&digest));
        let entry = Canonical::obj(vec![
            ("pubkey", Canonical::str(keypair.pubkey_hex())),
            ("sig", Canonical::str(sig)),
        ]);
        self.push_multisig_sig(index, entry);
    }

    /// Like [`Self::sign_input_multisig`], but also attaches this signer's
    /// ML-DSA signature, as a "p2ms_hybrid" output requires. Matches
    /// `sixcoin/transaction.py`'s `sign_input_multisig_hybrid`.
    pub fn sign_input_multisig_hybrid(
        &mut self,
        index: usize,
        keypair: &crypto::KeyPair,
        pq_keypair: (&[u8], &[u8]),
    ) -> Result<(), TxError> {
        let digest = self.sighash();
        let sig = hex::encode(keypair.sign_digest(&digest));
        let (pq_pub, pq_sec) = pq_keypair;
        let pq_sig = hex::encode(crypto::pq_sign(pq_sec, &digest).map_err(|_| TxError::Malformed)?);
        let entry = Canonical::obj(vec![
            ("pubkey", Canonical::str(keypair.pubkey_hex())),
            ("sig", Canonical::str(sig)),
            ("pq_pubkey", Canonical::str(hex::encode(pq_pub))),
            ("pq_sig", Canonical::str(pq_sig)),
        ]);
        self.push_multisig_sig(index, entry);
        Ok(())
    }

    fn push_multisig_sig(&mut self, index: usize, entry: Canonical) {
        let witness = &mut self.inputs[index].witness;
        let mut sigs = match witness.get("sigs") {
            Some(Canonical::Arr(items)) => items.clone(),
            _ => Vec::new(),
        };
        sigs.push(entry);
        witness.set("sigs", Canonical::Arr(sigs));
    }

    pub fn to_canonical(&self) -> Canonical {
        Canonical::obj(vec![
            ("network", Canonical::str(self.network.clone())),
            ("locktime", Canonical::Int(self.locktime as i128)),
            (
                "inputs",
                Canonical::Arr(self.inputs.iter().map(TxIn::to_canonical).collect()),
            ),
            (
                "outputs",
                Canonical::Arr(self.outputs.iter().map(TxOut::to_canonical).collect()),
            ),
        ])
    }

    pub fn from_json(v: &serde_json::Value) -> Result<Self, TxError> {
        let inputs = v
            .get("inputs")
            .and_then(|x| x.as_array())
            .ok_or(TxError::Malformed)?
            .iter()
            .map(TxIn::from_json)
            .collect::<Result<_, _>>()?;
        let outputs = v
            .get("outputs")
            .and_then(|x| x.as_array())
            .ok_or(TxError::Malformed)?
            .iter()
            .map(TxOut::from_json)
            .collect::<Result<_, _>>()?;
        Ok(Self {
            inputs,
            outputs,
            locktime: v.get("locktime").and_then(|x| x.as_i64()).unwrap_or(0),
            network: v
                .get("network")
                .and_then(|x| x.as_str())
                .unwrap_or("sixcoin-local-testnet-1")
                .to_string(),
        })
    }

    pub fn txid(&self) -> String {
        hex::encode(crypto::sha256d(&self.to_canonical().to_bytes()))
    }

    pub fn serialized_size(&self) -> usize {
        self.to_canonical().to_bytes().len()
    }

    /// Security audit finding #1 (2026-12-16): plain `Iterator::sum` on
    /// `u64` wraps silently in a release build (this workspace sets no
    /// `overflow-checks` profile, so `cargo build --release` -- what is
    /// actually deployed -- truly wraps instead of panicking). Two outputs
    /// near `u64::MAX` could sum back down to a small, legitimate-looking
    /// value and pass every caller's "claimed <= subsidy+fees"-style check,
    /// while the individually-huge output was still added to the UTXO set,
    /// fully spendable once mature. Same class of bug as Bitcoin's real
    /// August 2010 value-overflow incident. `saturating_add` instead:
    /// a genuine overflow now clamps to `u64::MAX`, which can never be
    /// mistaken for a small, valid sum by any caller's comparison.
    /// Reproduced in core/tests/security_audit_coinbase_overflow.rs, which
    /// must be run with `cargo test --release` to actually exercise the
    /// overflow path (a debug build panics on overflow instead, hiding it).
    pub fn total_output_value(&self) -> u64 {
        self.outputs.iter().fold(0u64, |acc, o| acc.saturating_add(o.value))
    }

    pub fn verify_non_coinbase_input(
        &self,
        index: usize,
        spent: &SpentOutput,
        require_hybrid_pq: bool,
    ) -> Result<(), TxValidationError> {
        let digest = self.sighash();
        let txin = &self.inputs[index];
        match &spent.script {
            Script::P2pkh { hash160 } => {
                let pubkey_hex = txin
                    .witness
                    .get_str("pubkey")
                    .ok_or(TxValidationError::MissingWitness(index))?;
                let sig_hex = txin
                    .witness
                    .get_str("sig")
                    .ok_or(TxValidationError::MissingWitness(index))?;
                let pubkey = hex::decode(pubkey_hex).map_err(|_| TxValidationError::MissingWitness(index))?;
                if &hex::encode(crypto::hash160(&pubkey)) != hash160 {
                    return Err(TxValidationError::PubkeyMismatch(index));
                }
                let sig = hex::decode(sig_hex).map_err(|_| TxValidationError::BadSignature(index))?;
                if !crypto::ecdsa_verify(&pubkey, &digest, &sig) {
                    return Err(TxValidationError::BadSignature(index));
                }
                let pq_sig_hex = txin.witness.get_str("pq_sig");
                if require_hybrid_pq || pq_sig_hex.is_some() {
                    let pq_pub_hex = txin.witness.get_str("pq_pubkey");
                    let (Some(pq_pub_hex), Some(pq_sig_hex)) = (pq_pub_hex, pq_sig_hex) else {
                        return Err(TxValidationError::MissingPqSignature(index));
                    };
                    let pq_pub = hex::decode(pq_pub_hex).map_err(|_| TxValidationError::MissingPqSignature(index))?;
                    let pq_sig = hex::decode(pq_sig_hex).map_err(|_| TxValidationError::BadPqSignature(index))?;
                    if !crypto::pq_verify(&pq_pub, &digest, &pq_sig) {
                        return Err(TxValidationError::BadPqSignature(index));
                    }
                }
                Ok(())
            }
            Script::P2ms { m, pubkeys } => {
                let sigs = txin
                    .witness
                    .get("sigs")
                    .and_then(|v| match v {
                        Canonical::Arr(items) => Some(items),
                        _ => None,
                    })
                    .cloned()
                    .unwrap_or_default();
                let allowed: std::collections::HashSet<&str> = pubkeys.iter().map(String::as_str).collect();
                let mut valid_used: std::collections::HashSet<String> = std::collections::HashSet::new();
                for entry in &sigs {
                    let (Some(pk_hex), Some(sig_hex)) = (
                        entry.get("pubkey").and_then(Canonical::as_str),
                        entry.get("sig").and_then(Canonical::as_str),
                    ) else {
                        continue;
                    };
                    if !allowed.contains(pk_hex) {
                        continue;
                    }
                    let (Ok(pk), Ok(sig)) = (hex::decode(pk_hex), hex::decode(sig_hex)) else {
                        continue;
                    };
                    if crypto::ecdsa_verify(&pk, &digest, &sig) {
                        valid_used.insert(pk_hex.to_string());
                    }
                }
                if (valid_used.len() as u32) < *m {
                    return Err(TxValidationError::InsufficientMultisig(index, *m, valid_used.len()));
                }
                Ok(())
            }
            Script::P2pkhHybrid { hash160, pq_hash } => {
                // Security audit finding #2 fix / cross-client parity: same
                // as P2pkh, but the PQ pubkey revealed here MUST be the one
                // this output committed to at creation time. Matches
                // `sixcoin/transaction.py`'s "p2pkh_hybrid" branch exactly.
                let pubkey_hex = txin
                    .witness
                    .get_str("pubkey")
                    .ok_or(TxValidationError::MissingWitness(index))?;
                let sig_hex = txin
                    .witness
                    .get_str("sig")
                    .ok_or(TxValidationError::MissingWitness(index))?;
                let pubkey = hex::decode(pubkey_hex).map_err(|_| TxValidationError::MissingWitness(index))?;
                if &hex::encode(crypto::hash160(&pubkey)) != hash160 {
                    return Err(TxValidationError::PubkeyMismatch(index));
                }
                let sig = hex::decode(sig_hex).map_err(|_| TxValidationError::BadSignature(index))?;
                if !crypto::ecdsa_verify(&pubkey, &digest, &sig) {
                    return Err(TxValidationError::BadSignature(index));
                }
                let pq_pub_hex = txin.witness.get_str("pq_pubkey");
                let pq_sig_hex = txin.witness.get_str("pq_sig");
                let (Some(pq_pub_hex), Some(pq_sig_hex)) = (pq_pub_hex, pq_sig_hex) else {
                    return Err(TxValidationError::MissingPqSignature(index));
                };
                let pq_pub = hex::decode(pq_pub_hex).map_err(|_| TxValidationError::MissingPqSignature(index))?;
                if &hex::encode(crypto::sha256(&pq_pub)) != pq_hash {
                    return Err(TxValidationError::PqKeyMismatch(index));
                }
                let pq_sig = hex::decode(pq_sig_hex).map_err(|_| TxValidationError::BadPqSignature(index))?;
                if !crypto::pq_verify(&pq_pub, &digest, &pq_sig) {
                    return Err(TxValidationError::BadPqSignature(index));
                }
                Ok(())
            }
            Script::P2msHybrid { m, pubkeys, pq_hashes } => {
                // Security audit finding #4 fix / cross-client parity: every
                // signer counted toward `m` must reveal the exact PQ key
                // their own slot committed to, not merely attach *some*
                // valid ML-DSA signature. Matches `sixcoin/transaction.py`'s
                // "p2ms_hybrid" branch exactly.
                let sigs = txin
                    .witness
                    .get("sigs")
                    .and_then(|v| match v {
                        Canonical::Arr(items) => Some(items),
                        _ => None,
                    })
                    .cloned()
                    .unwrap_or_default();
                let allowed: std::collections::HashSet<&str> = pubkeys.iter().map(String::as_str).collect();
                let pq_hash_for: std::collections::HashMap<&str, &str> =
                    pq_hashes.iter().map(|(pk, h)| (pk.as_str(), h.as_str())).collect();
                let mut valid_used: std::collections::HashSet<String> = std::collections::HashSet::new();
                for entry in &sigs {
                    let (Some(pk_hex), Some(sig_hex), Some(pq_pub_hex), Some(pq_sig_hex)) = (
                        entry.get("pubkey").and_then(Canonical::as_str),
                        entry.get("sig").and_then(Canonical::as_str),
                        entry.get("pq_pubkey").and_then(Canonical::as_str),
                        entry.get("pq_sig").and_then(Canonical::as_str),
                    ) else {
                        continue;
                    };
                    if !allowed.contains(pk_hex) {
                        continue;
                    }
                    let Some(expected_pq_hash) = pq_hash_for.get(pk_hex) else {
                        continue;
                    };
                    let (Ok(pk), Ok(sig), Ok(pq_pub), Ok(pq_sig)) = (
                        hex::decode(pk_hex),
                        hex::decode(sig_hex),
                        hex::decode(pq_pub_hex),
                        hex::decode(pq_sig_hex),
                    ) else {
                        continue;
                    };
                    if &hex::encode(crypto::sha256(&pq_pub)) != *expected_pq_hash {
                        continue; // revealed PQ key doesn't match this signer's commitment
                    }
                    if !crypto::ecdsa_verify(&pk, &digest, &sig) {
                        continue;
                    }
                    if !crypto::pq_verify(&pq_pub, &digest, &pq_sig) {
                        continue;
                    }
                    valid_used.insert(pk_hex.to_string());
                }
                if (valid_used.len() as u32) < *m {
                    return Err(TxValidationError::InsufficientHybridMultisig(index, *m, valid_used.len()));
                }
                Ok(())
            }
        }
    }

    pub fn verify<F>(
        &self,
        mut lookup: F,
        require_hybrid_pq: bool,
        network_magic: &str,
        max_tx_size_bytes: usize,
    ) -> Result<u64, TxValidationError>
    where
        F: FnMut(&str, i64) -> Option<SpentOutput>,
    {
        if self.is_coinbase() {
            return Err(TxValidationError::IsCoinbase);
        }
        if self.inputs.is_empty() {
            return Err(TxValidationError::NoInputs);
        }
        if self.outputs.is_empty() {
            return Err(TxValidationError::NoOutputs);
        }
        if self.network != network_magic {
            return Err(TxValidationError::WrongNetwork);
        }
        if self.serialized_size() > max_tx_size_bytes {
            return Err(TxValidationError::TooLarge);
        }
        if self.outputs.iter().any(|o| o.value == 0) {
            return Err(TxValidationError::NonPositiveOutput);
        }

        let mut seen = std::collections::HashSet::new();
        let mut total_in: u128 = 0;
        for (i, txin) in self.inputs.iter().enumerate() {
            let op = txin.outpoint();
            if !seen.insert(op.clone()) {
                return Err(TxValidationError::DuplicateInput);
            }
            let spent = lookup(&op.0, op.1).ok_or(TxValidationError::MissingInput(i))?;
            total_in += spent.value as u128;
            self.verify_non_coinbase_input(i, &spent, require_hybrid_pq)?;
        }
        let total_out = self.total_output_value() as u128;
        if total_out > total_in {
            return Err(TxValidationError::NegativeFee);
        }
        // Security audit finding #23 family (2026-12-18): total_in/total_out
        // are u128 specifically so the SUBTRACTION above can never itself
        // overflow -- but if total_in legitimately exceeds u64::MAX (needs
        // 2+ inputs each near u64::MAX, unreachable at the real chain's
        // current total supply, ~3*10^13 base units out of u64::MAX's
        // ~1.8*10^19), `total_in - total_out` can still exceed u64::MAX, and
        // a plain `as u64` cast truncates silently rather than saturating.
        // This can only ever make the reported fee SMALLER than the true
        // value (truncation drops high bits), which can only make
        // downstream ceilings (mempool fee ordering, the coinbase subsidy
        // cap in chainstate.rs) more conservative, never permit an
        // over-claim -- same safe direction as every other site in this
        // family. Saturating the cast anyway, for defense-in-depth and to
        // avoid a deceptively-small truncated value being mistaken for a
        // small legitimate fee.
        Ok((total_in - total_out).min(u64::MAX as u128) as u64)
    }
}

fn rand_nonce_bytes() -> [u8; 8] {
    use rand::RngCore;
    let mut bytes = [0u8; 8];
    rand::thread_rng().fill_bytes(&mut bytes);
    bytes
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::params::Params;

    #[test]
    fn coinbase_txid_matches_network_quirk() {
        let tx = Transaction::new_coinbase(0, "DCHbVXMQDcSxwByyKKujEscDG1kaBPuTtM", 5_000_000_000, "genesis", 0x1E)
            .unwrap();
        assert_eq!(tx.network, "sixcoin-local-testnet-1");
        assert!(tx.is_coinbase());
    }

    #[test]
    fn sign_and_verify_p2pkh_roundtrip() {
        let kp = crypto::KeyPair::generate();
        let prev_script = Script::p2pkh_for_address(&kp.address(Params::mainnet().address_version_byte), Params::mainnet().address_version_byte).unwrap();
        let mut tx = Transaction {
            inputs: vec![TxIn {
                prev_txid: "a".repeat(64),
                prev_index: 0,
                witness: Witness::default(),
            }],
            outputs: vec![TxOut {
                value: 100,
                script: prev_script.clone(),
            }],
            locktime: 0,
            network: Params::mainnet().network_magic.to_string(),
        };
        tx.sign_input_p2pkh(0, &kp);

        let spent = SpentOutput { value: 1000, script: prev_script };
        let fee = tx
            .verify(|_, _| Some(spent_clone(&spent)), false, Params::mainnet().network_magic, 100_000)
            .unwrap();
        assert_eq!(fee, 900);
    }

    fn spent_clone(s: &SpentOutput) -> SpentOutput {
        SpentOutput { value: s.value, script: s.script.clone() }
    }
}
