"""Cryptographic primitives for SixCoin.

Classical signatures: ECDSA on secp256k1 via `coincurve` (libsecp256k1 bindings,
the same constant-time, audited C library Bitcoin Core itself uses). We deliberately
avoid the pure-Python `ecdsa` package: it has a known, unpatched timing-attack
weakness (Minerva, CVE-2024-23342) that the maintainers do not consider in scope.

Post-quantum signatures (optional, hybrid mode): ML-DSA-44 (FIPS 204) via `pqcrypto`,
a PyPI package shipping prebuilt wheels around the PQClean reference implementations
of the final NIST PQC standards. See docs/SECURITY_COMPARISON.md section 5.

Hashing: SHA-256 (double, Bitcoin-style) for txids/block hashes; RIPEMD-160(SHA-256(.))
("hash160") for address derivation, exactly as Bitcoin's P2PKH does.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from coincurve import PrivateKey, PublicKey

from . import params

try:
    from pqcrypto.sign import ml_dsa_44 as _mldsa
    PQ_AVAILABLE = True
except Exception:  # pragma: no cover - environment without pqcrypto
    _mldsa = None
    PQ_AVAILABLE = False


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256d(data: bytes) -> bytes:
    """Double SHA-256, as used by Bitcoin for txids and block hashes."""
    return sha256(sha256(data))


def hash160(data: bytes) -> bytes:
    h = hashlib.new("ripemd160")
    h.update(sha256(data))
    return h.digest()


_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n > 0:
        n, rem = divmod(n, 58)
        out = _B58_ALPHABET[rem] + out
    # preserve leading zero bytes as leading '1's
    n_leading_zeros = len(data) - len(data.lstrip(b"\x00"))
    return _B58_ALPHABET[0] * n_leading_zeros + out


def b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        n = n * 58 + _B58_ALPHABET.index(ch)
    n_leading_ones = len(s) - len(s.lstrip(_B58_ALPHABET[0]))
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n > 0 else b""
    return b"\x00" * n_leading_ones + body


def address_from_pubkey(pubkey_bytes: bytes) -> str:
    # Reads params.ADDRESS_VERSION_BYTE at call time (not a module-level
    # constant here) so an address is always stamped with whichever network
    # profile is active when it is generated -- see params.apply_network_profile.
    payload = bytes([params.ADDRESS_VERSION_BYTE]) + hash160(pubkey_bytes)
    checksum = sha256d(payload)[:4]
    return b58encode(payload + checksum)


def address_to_hash160(address: str) -> bytes:
    raw = b58decode(address)
    payload, checksum = raw[:-4], raw[-4:]
    if sha256d(payload)[:4] != checksum:
        raise ValueError("invalid address checksum")
    if payload[0] != params.ADDRESS_VERSION_BYTE:
        raise ValueError("invalid address version byte")
    return payload[1:]


@dataclass
class KeyPair:
    private_key: PrivateKey

    @classmethod
    def generate(cls) -> "KeyPair":
        return cls(PrivateKey())

    @classmethod
    def from_secret(cls, secret: bytes) -> "KeyPair":
        return cls(PrivateKey(secret))

    @property
    def secret_hex(self) -> str:
        return self.private_key.secret.hex()

    @property
    def pubkey_bytes(self) -> bytes:
        return self.private_key.public_key.format(compressed=True)

    @property
    def pubkey_hex(self) -> str:
        return self.pubkey_bytes.hex()

    @property
    def address(self) -> str:
        return address_from_pubkey(self.pubkey_bytes)

    def sign_digest(self, digest32: bytes) -> bytes:
        """Sign a precomputed 32-byte digest. DER-encoded ECDSA signature."""
        assert len(digest32) == 32
        return self.private_key.sign(digest32, hasher=None)


def ecdsa_verify(pubkey_bytes: bytes, digest32: bytes, der_sig: bytes) -> bool:
    try:
        pub = PublicKey(pubkey_bytes)
        return pub.verify(der_sig, digest32, hasher=None)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Post-quantum (ML-DSA-44 / FIPS 204) hybrid signature support.
# Classical secp256k1 keys remain the sole basis for addresses in this
# prototype; PQ keys are an *additional* authorization factor on a tx input,
# not a replacement, matching the hybrid-migration prototype requested.
# ---------------------------------------------------------------------------

def pq_generate_keypair() -> tuple[bytes, bytes]:
    if not PQ_AVAILABLE:
        raise RuntimeError("pqcrypto not installed")
    pk, sk = _mldsa.keygen()
    return pk, sk


def pq_sign(secret_key: bytes, message: bytes) -> bytes:
    if not PQ_AVAILABLE:
        raise RuntimeError("pqcrypto not installed")
    return _mldsa.sign(secret_key, message)


def pq_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    if not PQ_AVAILABLE:
        raise RuntimeError("pqcrypto not installed")
    try:
        _mldsa.verify(public_key, message, signature)
        return True
    except Exception:
        return False


def random_nonce(n: int = 8) -> int:
    return int.from_bytes(os.urandom(n), "big")
