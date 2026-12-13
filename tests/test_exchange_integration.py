"""Exchange-integration mechanics, run against this prototype's real
consensus/mempool/wallet code on the local test network:

  - deposit detection and confirmation counting (scan_deposits)
  - a deposit's confirmation count growing as blocks are mined on top
  - a reorg removing a deposit that was only confirmed on the losing branch
  - a withdrawal round-trip through the same two-phase signer used elsewhere

See docs/EXCHANGE_INTEGRATION_GUIDE.md for what an integrator is expected
to do with these pieces, and docs/EXCHANGE_LISTING_STATUS.md for what this
does and does not demonstrate about a real, public deployment.
"""
from __future__ import annotations

from sixcoin import crypto, params
from sixcoin.block import Block
from sixcoin.exchange_integration import scan_deposits
from sixcoin.mempool import Mempool
from sixcoin.transaction import Transaction
from sixcoin.wallet import StoredKey, Wallet, approve_and_sign, prepare_send

from .helpers import fresh_chain, mature_utxos, mine_n


def _wallet_with_key(tmp_path, kp, label="k"):
    w = Wallet(str(tmp_path / "wallet.json"))
    w.keys.append(StoredKey(label=label, secret_hex=kp.secret_hex))
    return w


def test_deposit_detected_with_growing_confirmations(tmp_path):
    chain, miner_kp = fresh_chain()
    mempool = Mempool(chain)
    exchange_kp = crypto.KeyPair.generate()  # the "exchange hot wallet" receiving a deposit

    assert scan_deposits(chain, exchange_kp.address) == []  # nothing deposited yet

    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, miner_kp.address)
    utxos = mature_utxos(chain, miner_kp.address)
    w = _wallet_with_key(tmp_path, miner_kp)

    request = prepare_send(utxos, exchange_kp.address, amount=5 * params.COIN, fee=0, change_address=miner_kp.address)
    tx = approve_and_sign(request, w)
    mempool.accept(tx)
    mine_n(chain, mempool, 1, miner_kp.address)  # deposit confirms in this block

    deposits = scan_deposits(chain, exchange_kp.address)
    assert len(deposits) == 1
    assert deposits[0].value == 5 * params.COIN
    assert deposits[0].confirmations == 1
    assert not deposits[0].is_coinbase

    mine_n(chain, mempool, 3, miner_kp.address)
    deposits = scan_deposits(chain, exchange_kp.address)
    assert deposits[0].confirmations == 4, "confirmations must grow by one per block mined on top"


def test_reorg_can_remove_a_shallow_deposit(tmp_path):
    """A deposit credited at only 1 confirmation can vanish if the branch
    it was confirmed on loses a reorg -- this is why an integrator chooses
    a confirmation depth greater than any reorg they are willing to risk,
    not why "1 confirmation" is ever treated as final."""
    chain, miner_kp = fresh_chain()
    mempool = Mempool(chain)
    exchange_kp = crypto.KeyPair.generate()

    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, miner_kp.address)
    utxos = mature_utxos(chain, miner_kp.address)
    w = _wallet_with_key(tmp_path, miner_kp)
    fork_point_hash = chain.tip_hash

    # Branch A: the deposit tx confirms here, at 1 confirmation.
    request = prepare_send(utxos, exchange_kp.address, amount=5 * params.COIN, fee=0, change_address=miner_kp.address)
    deposit_tx = approve_and_sign(request, w)
    mempool.accept(deposit_tx)
    mine_n(chain, mempool, 1, miner_kp.address)
    deposits = scan_deposits(chain, exchange_kp.address)
    assert len(deposits) == 1 and deposits[0].confirmations == 1

    # Branch B: two competing blocks mined directly on the same fork point,
    # without the deposit tx -- more cumulative work, so it wins the reorg.
    from sixcoin import miner

    prev_record = chain.blocks[fork_point_hash]
    target_b1 = chain.next_target(prev_record)
    other_addr = crypto.KeyPair.generate().address
    b1 = Block(height=prev_record.height + 1, prev_hash=fork_point_hash, timestamp=chain.tip_block().timestamp + 1,
               target=target_b1, nonce=0,
               txs=[Transaction.new_coinbase(prev_record.height + 1, other_addr, params.subsidy_at_height(prev_record.height + 1))])
    b1 = miner.mine(b1)
    assert chain.accept_block(b1) == "accepted-side-branch"

    prev_record_b1 = chain.blocks[b1.block_hash()]
    target_b2 = chain.next_target(prev_record_b1)
    b2 = Block(height=prev_record_b1.height + 1, prev_hash=b1.block_hash(), timestamp=b1.timestamp + 1,
               target=target_b2, nonce=0,
               txs=[Transaction.new_coinbase(prev_record_b1.height + 1, other_addr, params.subsidy_at_height(prev_record_b1.height + 1))])
    b2 = miner.mine(b2)
    assert chain.accept_block(b2) == "reorged"

    # The deposit was only ever on the losing branch: it is gone now, even
    # though it briefly showed 1 confirmation.
    assert scan_deposits(chain, exchange_kp.address) == []


def test_withdrawal_round_trip(tmp_path):
    """The same prepare_send/approve_and_sign flow used by any wallet,
    exercised as an exchange hot-wallet withdrawal: review the exact
    destination/amount before signing, broadcast, confirm, and verify the
    customer's balance increases by exactly the withdrawn amount."""
    chain, hotwallet_kp = fresh_chain()
    mempool = Mempool(chain)
    customer_kp = crypto.KeyPair.generate()

    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, hotwallet_kp.address)
    utxos = mature_utxos(chain, hotwallet_kp.address)
    w = _wallet_with_key(tmp_path, hotwallet_kp)

    request = prepare_send(utxos, customer_kp.address, amount=7 * params.COIN, fee=100, change_address=hotwallet_kp.address)
    assert request.to_address == customer_kp.address and request.amount == 7 * params.COIN  # what a human reviews

    withdrawal_tx = approve_and_sign(request, w)
    mempool.accept(withdrawal_tx)
    mine_n(chain, mempool, 1, hotwallet_kp.address)

    customer_balance = chain.utxo.balance_of_address(crypto.address_to_hash160(customer_kp.address).hex())
    assert customer_balance == 7 * params.COIN
