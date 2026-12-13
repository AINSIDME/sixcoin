"""Shared test helpers: not a test file itself (no test_ functions here)."""
from __future__ import annotations

from sixcoin import crypto, miner, params
from sixcoin.block import genesis_block
from sixcoin.chainstate import Blockchain
from sixcoin.mempool import Mempool
from sixcoin.wallet import SpendableUTXO


TEST_DIFFICULTY_BITS = 10  # trivial PoW: these tests are about consensus rules, not mining cost.
# The real demo (scripts/) and the shipped default in params.py use the slower,
# demo-appropriate INITIAL_DIFFICULTY_BITS=20 -- see docs/TEST_RESULTS.md for
# the measured hashrate that value is calibrated against.


def fresh_chain(difficulty_bits: int = TEST_DIFFICULTY_BITS, require_hybrid_pq: bool = False):
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(difficulty_bits)
    g = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    chain = Blockchain(g, require_hybrid_pq=require_hybrid_pq)
    return chain, kp


def mine_n(chain: Blockchain, mempool: Mempool, n: int, address: str) -> list[str]:
    mined = []
    for _ in range(n):
        txs = mempool.select_for_block()
        template = chain.build_block_template(chain.tip_height + 1, txs, address)
        found = miner.mine(template)
        assert found is not None, "miner exhausted max_attempts; lower difficulty_bits for tests"
        result = chain.accept_block(found)
        assert result in ("connected", "reorged")
        mempool.remove_confirmed(found.txs)
        mined.append(found.block_hash())
    return mined


def mature_utxos(chain: Blockchain, address: str) -> list[SpendableUTXO]:
    h160 = crypto.address_to_hash160(address).hex()
    out = []
    for (txid, idx), entry in chain.utxo.snapshot().items():
        if entry.script.get("type") != "p2pkh" or entry.script.get("hash160") != h160:
            continue
        if entry.is_coinbase and (chain.tip_height - entry.height) < params.COINBASE_MATURITY:
            continue
        out.append(SpendableUTXO(txid, idx, entry.value, address))
    return out
