import pytest

from sixcoin import crypto, params
from sixcoin.transaction import Transaction, TxIn, TxOut, TxValidationError, verify_transaction


def _funded_utxo(value=5 * params.COIN):
    owner = crypto.KeyPair.generate()
    txout = TxOut.to_address(value, owner.address)
    utxo = {("fund_txid", 0): txout}
    lookup = lambda t, i: utxo.get((t, i))
    return owner, lookup


def test_sighash_binds_destination_amount_fee_network():
    owner, lookup = _funded_utxo()
    recipient = crypto.KeyPair.generate().address
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(4 * params.COIN, recipient)])
    tx.sign_input_p2pkh(0, owner)
    fee = verify_transaction(tx, lookup)
    assert fee == 1 * params.COIN

    # tamper the amount after signing -> signature no longer covers these bytes
    tx.outputs[0].value = 1  # attacker tries to redirect almost all the value to "fee"/themselves
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_sighash_binds_destination_address():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(4 * params.COIN, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner)
    attacker_address = crypto.KeyPair.generate().address
    tx.outputs[0].script = TxOut.to_address(0, attacker_address).script
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_wrong_network_rejected():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)], network="some-other-chain")
    tx.sign_input_p2pkh(0, owner)
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_duplicate_input_rejected():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0), TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_negative_or_zero_output_rejected():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(0, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner)
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_outputs_exceeding_inputs_rejected():
    owner, lookup = _funded_utxo(value=1 * params.COIN)
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(2 * params.COIN, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner)
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)


def test_multisig_requires_m_distinct_valid_signatures():
    signers = [crypto.KeyPair.generate() for _ in range(3)]
    pubkeys = [s.pubkey_hex for s in signers]
    txout = TxOut.to_multisig(5 * params.COIN, m=2, pubkeys=pubkeys)
    lookup = lambda t, i: txout if (t, i) == ("ms_txid", 0) else None

    def build():
        return Transaction(inputs=[TxIn("ms_txid", 0)], outputs=[TxOut.to_address(5 * params.COIN, crypto.KeyPair.generate().address)])

    tx = build()
    tx.sign_input_multisig(0, signers[0])
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)  # only 1 of 2 required

    tx = build()
    tx.sign_input_multisig(0, signers[0])
    tx.sign_input_multisig(0, signers[1])
    verify_transaction(tx, lookup)  # 2 of 2 present, m=2 satisfied

    tx = build()
    tx.sign_input_multisig(0, signers[0])
    tx.sign_input_multisig(0, signers[0])  # same signer twice
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lookup)  # must not count a duplicate signer as 2
