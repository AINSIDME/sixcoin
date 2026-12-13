"""Network profiles: "testnet-v1" is a separate, documented parameter set
from both "local-dev" (this project's long-standing default) and any
eventual mainnet proposal (docs/EMISSION.md section 2). These tests
confirm the two profiles are actually isolated from each other -- not
just documented as different -- and that testnet-v1's own emission rule
is enforced by the exact same consensus code path as local-dev's.
"""
from __future__ import annotations

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.chainstate import Blockchain, ConsensusError
from sixcoin.mempool import Mempool

from .helpers import mine_n


@pytest.fixture(autouse=True)
def _restore_default_profile():
    yield
    params.apply_network_profile("local-dev")


def test_testnet_v1_profile_is_distinct_from_local_dev():
    params.apply_network_profile("local-dev")
    local_magic, local_byte = params.NETWORK_MAGIC, params.ADDRESS_VERSION_BYTE

    params.apply_network_profile("testnet-v1")
    assert params.NETWORK_MAGIC != local_magic
    assert params.ADDRESS_VERSION_BYTE != local_byte
    assert params.HALVING_INTERVAL == 1000
    assert params.ACTIVE_NETWORK_PROFILE == "testnet-v1"


def test_mainnet_profile_is_distinct_from_both_test_profiles():
    """Mainnet's consensus parameters were confirmed 2026-12-13
    (docs/EMISSION.md section 7) -- no genesis exists for it yet, but the
    profile itself must already be as isolated from local-dev/testnet-v1
    as they are from each other."""
    params.apply_network_profile("local-dev")
    local_magic, local_byte = params.NETWORK_MAGIC, params.ADDRESS_VERSION_BYTE

    params.apply_network_profile("testnet-v1")
    testnet_magic, testnet_byte = params.NETWORK_MAGIC, params.ADDRESS_VERSION_BYTE

    params.apply_network_profile("mainnet")
    assert params.NETWORK_MAGIC not in (local_magic, testnet_magic)
    assert params.ADDRESS_VERSION_BYTE not in (local_byte, testnet_byte)
    assert params.HALVING_INTERVAL == 210_000
    assert params.INITIAL_SUBSIDY == 50 * params.COIN
    assert params.TARGET_BLOCK_TIME_SECONDS == 600
    assert params.ACTIVE_NETWORK_PROFILE == "mainnet"


def test_address_generated_under_one_profile_rejected_under_another():
    params.apply_network_profile("testnet-v1")
    testnet_address = crypto.KeyPair.generate().address  # stamped with testnet-v1's version byte

    params.apply_network_profile("local-dev")
    with pytest.raises(ValueError, match="version byte"):
        crypto.address_to_hash160(testnet_address)


def test_testnet_v1_rejects_excess_coinbase_emission():
    """Same rule, same code path as
    tests/test_consensus.py::test_reject_excessive_coinbase, exercised
    explicitly under testnet-v1's own parameters, not local-dev's."""
    params.apply_network_profile("testnet-v1")
    kp = crypto.KeyPair.generate()
    # trivial PoW for test speed: this test is about the emission rule, not
    # testnet-v1's real (much higher) difficulty -- that is exercised
    # separately in docs/EXCHANGE_INTEGRATION_GUIDE.md's manual sync test.
    target = params.target_from_bits(10)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    chain = Blockchain(genesis)

    from sixcoin import miner

    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    assert template.txs[0].outputs[0].value == params.INITIAL_SUBSIDY  # sanity: testnet-v1's own subsidy
    template.txs[0].outputs[0].value += 1
    found = miner.mine(template)
    with pytest.raises(ConsensusError, match="bad-coinbase-value"):
        chain.accept_block(found)


def test_testnet_v1_halving_boundary_end_to_end(monkeypatch):
    """Mines through a (test-shrunk) halving boundary under testnet-v1's
    profile -- same style as
    tests/test_emission.py::test_subsidy_boundary_end_to_end_with_mining --
    confirming accept_block() enforces testnet-v1's own emission schedule,
    not a schedule borrowed from local-dev."""
    params.apply_network_profile("testnet-v1")
    monkeypatch.setattr(params, "HALVING_INTERVAL", 2)  # shrunk for test speed only
    # Keep difficulty constant across 66 near-instantly-mined blocks -- same
    # reasoning as test_emission.py::test_subsidy_boundary_end_to_end_with_mining.
    monkeypatch.setattr(params, "RETARGET_INTERVAL", 10_000)
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(10)  # trivial PoW: this test is about emission, not mining cost
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    chain = Blockchain(genesis)
    mempool = Mempool(chain)

    mine_n(chain, mempool, 65, kp.address)
    assert params.subsidy_at_height(65) > 0
    mine_n(chain, mempool, 1, kp.address)  # height 66: INITIAL_SUBSIDY >> 33 == 0
    assert params.subsidy_at_height(66) == 0
    assert chain.tip_height == 66


def test_unknown_profile_rejected():
    with pytest.raises(ValueError, match="unknown network profile"):
        params.apply_network_profile("mainnet-does-not-exist-yet")
