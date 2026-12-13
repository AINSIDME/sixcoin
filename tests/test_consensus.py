import pytest

from sixcoin import crypto, params
from sixcoin.chainstate import ConsensusError
from sixcoin.mempool import Mempool
from sixcoin.transaction import Transaction, TxIn, TxOut

from .helpers import fresh_chain, mature_utxos, mine_n


def test_reject_invalid_signature_in_block():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)[0]

    tx = Transaction(inputs=[TxIn(spendable.txid, spendable.index)],
                      outputs=[TxOut.to_address(spendable.value, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, crypto.KeyPair.generate())  # wrong signer

    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.txs.append(tx)
    from sixcoin import miner
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="invalid"):
        chain.accept_block(found)


def test_reject_double_spend_within_block():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)[0]

    recipient1, recipient2 = crypto.KeyPair.generate().address, crypto.KeyPair.generate().address
    tx1 = Transaction(inputs=[TxIn(spendable.txid, spendable.index)], outputs=[TxOut.to_address(spendable.value - 100, recipient1)])
    tx1.sign_input_p2pkh(0, kp)
    tx2 = Transaction(inputs=[TxIn(spendable.txid, spendable.index)], outputs=[TxOut.to_address(spendable.value - 100, recipient2)])
    tx2.sign_input_p2pkh(0, kp)

    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.txs.extend([tx1, tx2])
    from sixcoin import miner
    found = miner.mine(template)
    with pytest.raises(ConsensusError):
        chain.accept_block(found)


def test_reject_excessive_coinbase():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    from sixcoin import miner
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.txs[0].outputs[0].value += 1
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="bad-coinbase-value"):
        chain.accept_block(found)


def test_reject_bad_pow():
    chain, kp = fresh_chain()
    from sixcoin import miner
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    found = miner.mine(template)
    # miner.mine() searches nonces sequentially from 0, so any nonce strictly
    # below the one it returned is *known* to have failed meets_pow() already.
    if found.nonce > 0:
        found.nonce -= 1
    else:
        found.nonce += 1
        assert not found.meets_pow(), "flaky test: nonce+1 coincidentally also satisfies PoW"
    with pytest.raises(ConsensusError, match="hash-does-not-meet-target"):
        chain.accept_block(found)


def test_reject_duplicate_txid_in_block():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)[0]
    tx = Transaction(inputs=[TxIn(spendable.txid, spendable.index)],
                      outputs=[TxOut.to_address(spendable.value - 100, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, kp)

    from sixcoin import miner
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.txs.extend([tx, tx])  # literal duplicate
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="duplicate-txid-in-block"):
        chain.accept_block(found)


def test_reject_timestamp_moving_backwards():
    chain, kp = fresh_chain()
    from sixcoin import miner
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.timestamp = chain.tip_block().timestamp - 1  # strictly before the parent
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="timestamp-too-old"):
        chain.accept_block(found)


def test_reject_timestamp_too_far_in_future():
    chain, kp = fresh_chain()
    from sixcoin import miner
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.timestamp += 7201  # one second past the 7200s allowance
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="timestamp-too-far-in-future"):
        chain.accept_block(found)


def test_reject_too_many_txs():
    chain, kp = fresh_chain()
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    # Distinct (not duplicate) placeholder txs -- the duplicate-txid check
    # runs before the too-many-txs check, so these must each have a unique
    # txid. Signatures are never checked: validate_block_structure() raises
    # before any transaction is cryptographically validated.
    for i in range(params.MAX_BLOCK_TXS + 1 - len(template.txs)):
        template.txs.append(Transaction(
            inputs=[TxIn(f"{i:064x}", 0)],
            outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)],
        ))
    assert len(template.txs) == params.MAX_BLOCK_TXS + 1
    with pytest.raises(ConsensusError, match="too-many-txs"):
        chain.accept_block(template)  # unmined: structure checks raise first


def test_reject_block_too_large():
    chain, kp = fresh_chain()
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    oversized = TxOut(value=1, script={"type": "p2pkh", "hash160": "00" * 20,
                                        "padding": "x" * (params.MAX_BLOCK_SIZE_BYTES + 1)})
    template.txs.append(Transaction(inputs=[TxIn("1" * 64, 0)], outputs=[oversized]))
    assert template.serialized_size() > params.MAX_BLOCK_SIZE_BYTES
    with pytest.raises(ConsensusError, match="block-too-large"):
        chain.accept_block(template)  # unmined: structure checks raise first


def test_coinbase_maturity_enforced():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, 2, kp.address)  # well below COINBASE_MATURITY
    immature = mature_utxos(chain, kp.address)
    assert immature == [], "coinbase outputs must not be spendable before maturity"


def test_reorg_switches_to_more_work_and_preserves_balances():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, 3, kp.address)
    fork_point_hash = chain.tip_hash

    from sixcoin import miner

    # Branch A: a single block, as if one miner extended the tip.
    addr_a = crypto.KeyPair.generate().address
    template_a = chain.build_block_template(chain.tip_height + 1, [], addr_a)
    block_a = miner.mine(template_a)
    result = chain.accept_block(block_a)
    assert result == "connected"
    balance_a = chain.utxo.balance_of_address(crypto.address_to_hash160(addr_a).hex())
    assert balance_a == params.subsidy_at_height(block_a.height)

    # Branch B: two blocks built directly on the same fork point, as if a
    # different miner had been extending it in parallel and both blocks
    # reach this node together -- more cumulative work than branch A.
    addr_b1, addr_b2 = crypto.KeyPair.generate().address, crypto.KeyPair.generate().address

    # Build block B1 directly on top of fork_point_hash (a side branch relative to block_a)
    from sixcoin.block import Block

    prev_record = chain.blocks[fork_point_hash]
    target_b1 = chain.next_target(prev_record)
    b1 = Block(height=prev_record.height + 1, prev_hash=fork_point_hash, timestamp=block_a.timestamp + 1,
               target=target_b1, nonce=0, txs=[Transaction.new_coinbase(
                   prev_record.height + 1, addr_b1, params.subsidy_at_height(prev_record.height + 1))])
    b1 = miner.mine(b1)
    result = chain.accept_block(b1)
    assert result == "accepted-side-branch"  # same height as block_a, not more work yet

    prev_record_b1 = chain.blocks[b1.block_hash()]
    target_b2 = chain.next_target(prev_record_b1)
    b2 = Block(height=prev_record_b1.height + 1, prev_hash=b1.block_hash(), timestamp=b1.timestamp + 1,
               target=target_b2, nonce=0, txs=[Transaction.new_coinbase(
                   prev_record_b1.height + 1, addr_b2, params.subsidy_at_height(prev_record_b1.height + 1))])
    b2 = miner.mine(b2)
    result = chain.accept_block(b2)
    assert result == "reorged", f"expected reorg to the longer B branch, got {result}"

    assert chain.tip_hash == b2.block_hash()
    assert chain.utxo.balance_of_address(crypto.address_to_hash160(addr_a).hex()) == 0, "block A's coinbase must be undone after reorg"
    assert chain.utxo.balance_of_address(crypto.address_to_hash160(addr_b1).hex()) == params.subsidy_at_height(b1.height)
    assert chain.utxo.balance_of_address(crypto.address_to_hash160(addr_b2).hex()) == params.subsidy_at_height(b2.height)

    total_supply = sum(e.value for e in chain.utxo.snapshot().values())
    expected_supply = sum(params.subsidy_at_height(h) for h in range(chain.tip_height + 1))
    assert total_supply == expected_supply, "total supply after reorg must equal the independently-recomputed emission schedule"
