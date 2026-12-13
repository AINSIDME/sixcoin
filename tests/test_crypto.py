from sixcoin import crypto


def test_address_roundtrip():
    kp = crypto.KeyPair.generate()
    addr = kp.address
    assert crypto.address_to_hash160(addr) == crypto.hash160(kp.pubkey_bytes)


def test_address_checksum_rejects_corruption():
    kp = crypto.KeyPair.generate()
    addr = kp.address
    corrupted = addr[:-1] + ("1" if addr[-1] != "1" else "2")
    try:
        crypto.address_to_hash160(corrupted)
        assert False, "corrupted address should fail checksum"
    except ValueError:
        pass


def test_ecdsa_sign_verify():
    kp = crypto.KeyPair.generate()
    digest = crypto.sha256(b"hello sixcoin")
    sig = kp.sign_digest(digest)
    assert crypto.ecdsa_verify(kp.pubkey_bytes, digest, sig)


def test_ecdsa_rejects_wrong_key():
    kp = crypto.KeyPair.generate()
    other = crypto.KeyPair.generate()
    digest = crypto.sha256(b"hello sixcoin")
    sig = kp.sign_digest(digest)
    assert not crypto.ecdsa_verify(other.pubkey_bytes, digest, sig)


def test_ecdsa_rejects_tampered_digest():
    kp = crypto.KeyPair.generate()
    digest = crypto.sha256(b"hello sixcoin")
    sig = kp.sign_digest(digest)
    tampered_digest = crypto.sha256(b"hello sixcoin!!")
    assert not crypto.ecdsa_verify(kp.pubkey_bytes, tampered_digest, sig)


def test_pq_sign_verify_and_tamper_rejected():
    assert crypto.PQ_AVAILABLE, "pqcrypto (ML-DSA-44 / FIPS 204) must be installed for this project"
    pub, sec = crypto.pq_generate_keypair()
    msg = b"hybrid signature test"
    sig = crypto.pq_sign(sec, msg)
    assert crypto.pq_verify(pub, msg, sig)
    assert not crypto.pq_verify(pub, b"different message", sig)


def test_sha256d_matches_double_sha256():
    import hashlib
    data = b"sixcoin"
    assert crypto.sha256d(data) == hashlib.sha256(hashlib.sha256(data).digest()).digest()
