"""Passphrase-encrypted wallet storage (sixcoin/wallet.py): authenticated
encryption via `cryptography`, migration of an existing cleartext wallet,
backup/recovery, and keeping the passphrase and raw keys out of the CLI's
process arguments and output.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sixcoin import params
from sixcoin.wallet import StoredKey, Wallet, WalletError, export_web_wallet, migrate_to_encrypted

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_encrypted_wallet_round_trips_with_correct_passphrase(tmp_path):
    path = str(tmp_path / "wallet.json")
    w1 = Wallet(path, passphrase="correct horse battery staple")
    addr = w1.new_address(label="alice")
    assert w1.is_encrypted

    w2 = Wallet(path, passphrase="correct horse battery staple")
    assert w2.is_encrypted
    assert w2.addresses() == [addr]
    assert w2.keypair_for(addr).secret_hex == w1.keypair_for(addr).secret_hex


def test_wrong_passphrase_rejected_not_silently_garbled(tmp_path):
    path = str(tmp_path / "wallet.json")
    Wallet(path, passphrase="right passphrase").new_address()

    with pytest.raises(WalletError, match="wrong passphrase"):
        Wallet(path, passphrase="wrong passphrase")


def test_opening_encrypted_wallet_without_passphrase_rejected(tmp_path):
    path = str(tmp_path / "wallet.json")
    Wallet(path, passphrase="a passphrase").new_address()

    with pytest.raises(WalletError, match="passphrase is required"):
        Wallet(path)


def test_tampered_ciphertext_rejected(tmp_path):
    path = Path(tmp_path / "wallet.json")
    Wallet(str(path), passphrase="a passphrase").new_address()

    raw = json.loads(path.read_text())
    tampered = bytearray(bytes.fromhex(raw["ciphertext"]))
    tampered[0] ^= 0xFF
    raw["ciphertext"] = tampered.hex()
    path.write_text(json.dumps(raw))

    with pytest.raises(WalletError, match="wrong passphrase, or the wallet file is corrupted"):
        Wallet(str(path), passphrase="a passphrase")


def test_secret_and_passphrase_never_appear_in_encrypted_file_bytes(tmp_path):
    path = Path(tmp_path / "wallet.json")
    passphrase = "a passphrase nobody should see on disk"
    w = Wallet(str(path), passphrase=passphrase)
    addr = w.new_address()
    secret_hex = w.keypair_for(addr).secret_hex

    raw_bytes = path.read_bytes()
    assert passphrase.encode() not in raw_bytes
    assert secret_hex.encode() not in raw_bytes


def test_migrate_existing_cleartext_wallet_preserves_keys_and_backs_up(tmp_path):
    path = tmp_path / "wallet.json"
    plain = Wallet(str(path))  # no passphrase -- today's default cleartext format
    addr = plain.new_address(label="legacy")
    secret_hex = plain.keypair_for(addr).secret_hex
    assert not plain.is_encrypted
    cleartext_bytes_before = path.read_bytes()
    assert secret_hex.encode() in cleartext_bytes_before  # sanity: really was cleartext

    backup_path = migrate_to_encrypted(str(path), "new passphrase")
    assert backup_path is not None and backup_path.read_bytes() == cleartext_bytes_before

    migrated = Wallet(str(path), passphrase="new passphrase")
    assert migrated.is_encrypted
    assert migrated.addresses() == [addr]
    assert migrated.keypair_for(addr).secret_hex == secret_hex
    assert secret_hex.encode() not in path.read_bytes()  # no longer sitting in cleartext


def test_migrate_already_encrypted_wallet_rejected(tmp_path):
    path = tmp_path / "wallet.json"
    Wallet(str(path), passphrase="p").new_address()
    with pytest.raises(WalletError, match="already encrypted"):
        migrate_to_encrypted(str(path), "p")


def test_backup_and_recovery_cycle(tmp_path):
    original = tmp_path / "wallet.json"
    w = Wallet(str(original), passphrase="backup-test passphrase")
    addr = w.new_address()
    secret_hex = w.keypair_for(addr).secret_hex

    backup = tmp_path / "wallet_backup.json"
    backup.write_bytes(original.read_bytes())  # the whole point: an encrypted file is safe to copy anywhere
    original.unlink()  # simulate losing the original (disk failure, wrong rm, etc.)

    recovered = Wallet(str(backup), passphrase="backup-test passphrase")
    assert recovered.addresses() == [addr]
    assert recovered.keypair_for(addr).secret_hex == secret_hex


def _run_cli(args: list[str], env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "sixcoin.cli", *args],
                           cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=30)


def test_cli_passphrase_never_in_argv_or_output(tmp_path):
    """The CLI only ever takes --passphrase-env (a variable *name*), never
    the passphrase itself as an argument -- so there is no flag whose value
    could leak the secret into shell history or a process listing. This
    confirms the secret truly travels only through the environment, and
    that the CLI's own stdout and the resulting wallet file never contain it."""
    wallet_path = tmp_path / "wallet.json"
    secret_passphrase = "S3cr3t-Pa55phrase-not-in-argv-or-logs"
    env = {**os.environ, "SIXCOIN_TEST_PASSPHRASE": secret_passphrase}
    argv = ["wallet-newaddress", "--wallet", str(wallet_path), "--passphrase-env", "SIXCOIN_TEST_PASSPHRASE"]

    assert secret_passphrase not in argv  # the invocation itself never names the secret

    result = _run_cli(argv, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert secret_passphrase not in result.stdout
    assert secret_passphrase not in result.stderr

    raw_bytes = wallet_path.read_bytes()
    assert json.loads(raw_bytes).get("encrypted") is True
    assert secret_passphrase.encode() not in raw_bytes


def test_cli_wallet_encrypt_subcommand_migrates_and_reports_backup(tmp_path):
    wallet_path = tmp_path / "wallet.json"
    # Create a cleartext wallet first, the same way any existing script does today.
    Wallet(str(wallet_path)).new_address()
    assert not json.loads(wallet_path.read_text()).get("encrypted")

    env = {**os.environ, "SIXCOIN_TEST_PASSPHRASE": "encrypt-me-please"}
    result = _run_cli(["wallet-encrypt", "--wallet", str(wallet_path), "--passphrase-env", "SIXCOIN_TEST_PASSPHRASE"], env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "encrypt-me-please" not in result.stdout

    assert json.loads(wallet_path.read_text()).get("encrypted") is True
    backup_path = wallet_path.with_name(wallet_path.name + ".cleartext.bak")
    assert backup_path.exists()


# ---------------------------------------------------------------------------
# Interop with docs/wallet.html's own format ("sixc-wallet-web" v1), added
# 2026-12-18 alongside that page's new client-side encryption. See
# docs/WALLET_FORMAT_SPEC.md for the envelope shape these tests exercise.

def test_export_web_wallet_round_trips_through_a_real_wallet_json(tmp_path):
    path = tmp_path / "wallet.json"
    original = params.ACTIVE_NETWORK_PROFILE
    try:
        params.apply_network_profile("mainnet")  # must match docs/wallet.html's hardcoded address version byte
        w = Wallet(str(path))
        addr = w.new_address(label="alice")
        secret_hex = w.keypair_for(addr).secret_hex

        out_path = export_web_wallet(str(path), new_passphrase="a brand new export passphrase")
        assert out_path.exists()
        envelope = json.loads(out_path.read_text())
        assert envelope["format"] == "sixc-wallet-web"
        assert envelope["version"] == 1
        assert envelope["address"] == addr  # only true when the exporter's active network profile matches the reader's

        reopened = Wallet(str(out_path), passphrase="a brand new export passphrase")
        assert reopened.addresses() == [addr]
        assert reopened.keypair_for(addr).secret_hex == secret_hex
    finally:
        params.apply_network_profile(original)


def test_web_wallet_file_wrong_password_rejected(tmp_path):
    path = tmp_path / "wallet.json"
    Wallet(str(path)).new_address()
    out_path = export_web_wallet(str(path), new_passphrase="right one")

    with pytest.raises(WalletError, match="wrong passphrase, or the web wallet file is corrupted"):
        Wallet(str(out_path), passphrase="wrong one")


def test_web_wallet_file_tampered_ciphertext_rejected(tmp_path):
    path = tmp_path / "wallet.json"
    Wallet(str(path)).new_address()
    out_path = export_web_wallet(str(path), new_passphrase="a passphrase")

    raw = json.loads(out_path.read_text())
    tampered = bytearray(bytes.fromhex(raw["ciphertext"]))
    tampered[0] ^= 0xFF
    raw["ciphertext"] = tampered.hex()
    out_path.write_text(json.dumps(raw))

    with pytest.raises(WalletError, match="wrong passphrase, or the web wallet file is corrupted"):
        Wallet(str(out_path), passphrase="a passphrase")


def test_web_wallet_file_secret_and_passphrase_never_appear_in_its_bytes(tmp_path):
    path = tmp_path / "wallet.json"
    w = Wallet(str(path))
    addr = w.new_address()
    secret_hex = w.keypair_for(addr).secret_hex
    passphrase = "an export passphrase nobody should see on disk"

    out_path = export_web_wallet(str(path), new_passphrase=passphrase)
    raw_bytes = out_path.read_bytes()
    assert passphrase.encode() not in raw_bytes
    assert secret_hex.encode() not in raw_bytes


def test_export_web_wallet_requires_explicit_address_for_a_multi_key_wallet(tmp_path):
    path = tmp_path / "wallet.json"
    w = Wallet(str(path))
    addr1 = w.new_address(label="one")
    addr2 = w.new_address(label="two")

    with pytest.raises(WalletError, match="holds 2 addresses"):
        export_web_wallet(str(path), new_passphrase="x")

    out_path = export_web_wallet(str(path), new_passphrase="x", address=addr2)
    reopened = Wallet(str(out_path), passphrase="x")
    assert reopened.addresses() == [addr2]
    assert reopened.keypair_for(addr2).secret_hex == w.keypair_for(addr2).secret_hex


def test_a_web_wallet_file_opened_by_the_cli_refuses_to_silently_change_format_on_save(tmp_path):
    path = tmp_path / "wallet.json"
    Wallet(str(path)).new_address()
    out_path = export_web_wallet(str(path), new_passphrase="a passphrase")

    reopened = Wallet(str(out_path), passphrase="a passphrase")
    with pytest.raises(WalletError, match="export_web_wallet"):
        reopened.save()
    # the file on disk must be completely unchanged by the attempted save
    assert json.loads(out_path.read_text())["format"] == "sixc-wallet-web"
