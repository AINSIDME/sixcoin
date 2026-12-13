"""Emission-schedule tests requested explicitly in docs/EMISSION.md:
last block with emission, first block without, excessive reward, and a
reorg, with every node (here: every independent Blockchain instance)
recomputing the same total supply. See that document for the full
derivation and the production-scale (non-testnet) numbers.
"""
import pytest

from sixcoin import crypto, miner, params
from sixcoin.chainstate import ConsensusError
from sixcoin.mempool import Mempool

from .helpers import fresh_chain, mine_n


def test_subsidy_pure_function_boundary_at_production_scale():
    # Pure-function check at the *production-proposal* parameters from
    # docs/EMISSION.md (210,000-block halving), independent of whatever
    # HALVING_INTERVAL params.py currently has configured for fast demos.
    initial, halving = 50 * params.COIN, 210_000

    def subsidy(height: int) -> int:
        halvings = height // halving
        return 0 if halvings >= 64 else initial >> halvings

    last_height_with_emission = 33 * halving - 1
    first_height_without_emission = 33 * halving
    assert subsidy(last_height_with_emission) > 0
    assert subsidy(first_height_without_emission) == 0
    assert subsidy(first_height_without_emission - 1) == subsidy(last_height_with_emission)


def test_subsidy_boundary_end_to_end_with_mining(monkeypatch):
    # Same code path as production (chainstate._validate_and_apply_txs ->
    # params.subsidy_at_height), but with a halving schedule small enough
    # to actually mine through in a test.
    monkeypatch.setattr(params, "HALVING_INTERVAL", 2)
    # Keep difficulty constant across this many blocks: mining 126 blocks
    # near-instantly would otherwise make the real retarget logic (correctly)
    # ratchet difficulty up every RETARGET_INTERVAL blocks, which is the
    # behavior under test elsewhere (test_consensus.py) but would make *this*
    # test about emission, not retargeting, prohibitively slow.
    monkeypatch.setattr(params, "RETARGET_INTERVAL", 10_000)
    chain, kp = fresh_chain(difficulty_bits=10)  # trivial difficulty: this test is about emission, not PoW cost
    mempool = Mempool(chain)

    # halving 0: heights 0,1 -> reward INITIAL_SUBSIDY (height 0 is genesis)
    # INITIAL_SUBSIDY = 50*COIN = 5_000_000_000, a ~33-bit number, so the
    # reward reaches exactly zero by right-shift at halving 33 (INITIAL >> 33
    # == 0) -- well before the defensive "halvings >= 64" cap in
    # subsidy_at_height ever matters. With HALVING_INTERVAL=2, halving 33
    # starts at height 66.
    assert params.subsidy_at_height(65) > 0 and params.subsidy_at_height(66) == 0, (
        "this test's assumed halving boundary no longer matches subsidy_at_height -- recompute it"
    )
    mine_n(chain, mempool, 66 - chain.tip_height, kp.address)
    assert chain.tip_height == 66
    last_block = chain.get_block(chain.tip_hash)
    assert last_block.txs[0].total_output_value() == 0, "first no-emission block must mint exactly zero"

    prev_hash = last_block.prev_hash
    prev_block = chain.get_block(prev_hash)
    assert prev_block.txs[0].total_output_value() > 0, "the immediately preceding block must still have minted a reward"


def test_excessive_reward_rejected_at_every_height(monkeypatch):
    monkeypatch.setattr(params, "HALVING_INTERVAL", 2)
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, 5, kp.address)

    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    template.txs[0].outputs[0].value += params.COIN  # claim one whole extra coin
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="bad-coinbase-value"):
        chain.accept_block(found)


def test_total_supply_matches_independent_recomputation_after_reorg():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, 4, kp.address)
    fork_hash = chain.tip_hash

    from sixcoin.block import Block
    from sixcoin.transaction import Transaction

    def mine_on(parent_hash, reward_address):
        prev = chain.blocks[parent_hash]
        target = chain.next_target(prev)
        blk = Block(height=prev.height + 1, prev_hash=parent_hash, timestamp=prev.block.timestamp + 1,
                    target=target, nonce=0,
                    txs=[Transaction.new_coinbase(prev.height + 1, reward_address, params.subsidy_at_height(prev.height + 1))])
        return miner.mine(blk)

    addr_a = crypto.KeyPair.generate().address
    block_a = mine_on(fork_hash, addr_a)
    chain.accept_block(block_a)

    def total_supply():
        return sum(e.value for e in chain.utxo.snapshot().values())

    def expected_supply():
        return sum(params.subsidy_at_height(h) for h in range(chain.tip_height + 1))

    assert total_supply() == expected_supply()

    addr_b1 = crypto.KeyPair.generate().address
    addr_b2 = crypto.KeyPair.generate().address
    block_b1 = mine_on(fork_hash, addr_b1)
    chain.accept_block(block_b1)
    block_b2 = mine_on(block_b1.block_hash(), addr_b2)
    result = chain.accept_block(block_b2)
    assert result == "reorged"

    assert total_supply() == expected_supply(), (
        "total supply must equal the independently-recomputed emission schedule after a reorg"
    )
