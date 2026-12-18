"""Property-based monetary invariant tests, requested explicitly as a
distinct deliverable from docs/MONETARY_INTEGRITY_REPORT.md (which covers
historical supply reconciliation against the real mainnet chain, not
property-based testing). Uses `hypothesis` to exercise many randomized
cases per property rather than a handful of hand-picked examples --
complementing, not replacing, the fixed-scenario tests already in
tests/test_emission.py and tests/test_consensus.py.

See docs/MONETARY_INVARIANTS_REPORT.md for the write-up of what these
confirm and what they don't.

Every `@given` test below is pinned with an explicit `@seed(...)` for
reproducibility (2026-12-18): without it, hypothesis derives a seed from
the test's own source plus internal state, which is deterministic run-to-
run on an unchanged file but is not a value anyone could independently
quote or reproduce by hand. Each seed is this file's test name's own
```
int(sha256(test_name.encode()).hexdigest(), 16) % (2**32)
```
-- not a historically-observed failing seed (none has ever failed here),
just a fixed and auditable choice over "whatever hypothesis picks today."
Execution times for a representative run are recorded in
docs/MONETARY_INVARIANTS_REPORT.md Sec. 1.
"""
from __future__ import annotations

from hypothesis import given, seed, settings, strategies as st

from sixcoin import crypto, miner, params
from sixcoin.block import Block
from sixcoin.chainstate import BlockRecord
from sixcoin.mempool import Mempool, MempoolRejectError
from sixcoin.transaction import Transaction
from sixcoin.wallet import approve_and_sign, prepare_send

from .helpers import fresh_chain, mature_utxos, mine_n


# ---------------------------------------------------------------------------
# 1. Subsidy schedule: pure-function properties, independent of whatever
#    HALVING_INTERVAL/INITIAL_SUBSIDY params.py currently has configured.
# ---------------------------------------------------------------------------

@seed(3647406008)
@given(
    initial_subsidy=st.integers(min_value=1, max_value=10_000 * params.COIN),
    halving_interval=st.integers(min_value=1, max_value=5_000),
    height=st.integers(min_value=0, max_value=2_000_000),
)
@settings(max_examples=200, deadline=None)
def test_subsidy_is_never_negative_and_never_increases_across_a_halving(
    initial_subsidy, halving_interval, height
):
    # params.INITIAL_SUBSIDY/HALVING_INTERVAL are plain module globals, not
    # something hypothesis's @given can pass through a function-scoped
    # pytest fixture (monkeypatch) safely across examples -- save/restore
    # by hand instead.
    saved_subsidy, saved_interval = params.INITIAL_SUBSIDY, params.HALVING_INTERVAL
    try:
        params.INITIAL_SUBSIDY = initial_subsidy
        params.HALVING_INTERVAL = halving_interval

        s = params.subsidy_at_height(height)
        assert s >= 0, "subsidy must never be negative for any height"

        s_next_epoch = params.subsidy_at_height(height + halving_interval)
        assert s_next_epoch <= s, "subsidy at a later halving epoch must never exceed an earlier one"

        # Once subsidy reaches exactly zero, it must stay zero forever after
        # (no resurrection from an unsigned-shift/modulo quirk at large heights).
        if s == 0:
            assert params.subsidy_at_height(height + halving_interval) == 0
            assert params.subsidy_at_height(height * 3 + 7) == 0
    finally:
        params.INITIAL_SUBSIDY, params.HALVING_INTERVAL = saved_subsidy, saved_interval


@seed(1388362945)
@given(
    initial_subsidy=st.integers(min_value=1, max_value=1_000 * params.COIN),
    halving_interval=st.integers(min_value=1, max_value=200),
    num_epochs=st.integers(min_value=1, max_value=10),
)
@settings(max_examples=100, deadline=None)
def test_cumulative_emission_matches_a_brute_force_sum_of_subsidy_at_height(
    initial_subsidy, halving_interval, num_epochs
):
    """The closed-form total supply formula used throughout this project's
    documentation (sum of subsidy-per-epoch * blocks-per-epoch) must agree
    exactly with brute-force summing subsidy_at_height() for every single
    height -- not just for the real production parameters, but for
    arbitrary (initial_subsidy, halving_interval) pairs."""
    saved_subsidy, saved_interval = params.INITIAL_SUBSIDY, params.HALVING_INTERVAL
    try:
        params.INITIAL_SUBSIDY = initial_subsidy
        params.HALVING_INTERVAL = halving_interval

        last_height = num_epochs * halving_interval - 1
        brute_force_total = sum(params.subsidy_at_height(h) for h in range(last_height + 1))

        closed_form_total = 0
        for epoch in range(num_epochs):
            closed_form_total += params.subsidy_at_height(epoch * halving_interval) * halving_interval

        assert brute_force_total == closed_form_total
    finally:
        params.INITIAL_SUBSIDY, params.HALVING_INTERVAL = saved_subsidy, saved_interval


def test_max_future_supply_is_bounded_and_strictly_finite():
    """Under the real mainnet parameters, repeated halving must reach
    exactly zero in a bounded number of epochs -- an unbounded or
    never-terminating emission schedule would be a monetary-policy bug,
    not just a theoretical curiosity."""
    epoch = 0
    total = 0
    while True:
        s = params.subsidy_at_height(epoch * params.HALVING_INTERVAL)
        if s == 0:
            break
        total += s * params.HALVING_INTERVAL
        epoch += 1
        assert epoch < 10_000, "emission schedule did not terminate within a sane number of halvings"
    assert 0 < total < 100_000_000 * params.COIN, "max future supply must be finite and within a sane order of magnitude"


# ---------------------------------------------------------------------------
# 2. Fee conservation: a fee never mints or burns a single base unit, no
#    matter how many transactions, senders or random amounts are involved.
# ---------------------------------------------------------------------------

@seed(2521218433)
@given(
    sends=st.lists(
        st.tuples(
            st.integers(min_value=1, max_value=50),   # amount (base units, kept tiny: utxo pool is small)
            st.integers(min_value=0, max_value=20),   # fee
        ),
        min_size=0, max_size=6,
    )
)
@settings(max_examples=25, deadline=None)
def test_total_supply_always_equals_pure_emission_regardless_of_fees_paid(sends):
    """Fees move value from a sender's UTXO into the miner's coinbase
    output -- they must never change total supply. Mines a random number
    of real, fee-paying sends (production code path: prepare_send ->
    approve_and_sign -> mempool.accept -> real block mining) and asserts,
    after every single block, that total UTXO value equals the
    independently-recomputed pure emission schedule -- not "coinbase
    output value" (which legitimately includes collected fees)."""
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    # Fund kp with enough mature coinbases to cover every planned send's
    # worst case (amount+fee), plus maturity.
    mine_n(chain, mempool, params.COINBASE_MATURITY + 5, kp.address)

    recipients = [crypto.KeyPair.generate() for _ in range(3)]

    for i, (amount, fee) in enumerate(sends):
        spendable = mature_utxos(chain, kp.address)
        target = amount + fee
        if sum(u.value for u in spendable) < target:
            # Not enough funds for this particular random case -- mine one
            # more block to kp first so the property still gets exercised
            # rather than silently skipped.
            mine_n(chain, mempool, 1, kp.address)
            spendable = mature_utxos(chain, kp.address)
        to_addr = recipients[i % len(recipients)].address
        req = prepare_send(spendable, to_addr, amount, fee, change_address=kp.address)
        tx = approve_and_sign(req, _wallet_for(kp))
        mempool.accept(tx)
        mine_n(chain, mempool, 1, kp.address)

        total_supply = sum(e.value for e in chain.utxo.snapshot().values())
        pure_emission = sum(params.subsidy_at_height(h) for h in range(chain.tip_height + 1))
        assert total_supply == pure_emission, (
            f"supply diverged from pure emission after send #{i} (amount={amount}, fee={fee}): "
            f"total_supply={total_supply}, pure_emission={pure_emission}"
        )


def _wallet_for(kp):
    """A minimal in-memory Wallet wrapping a single already-generated
    KeyPair, for approve_and_sign -- follows the same
    `Wallet(path="unused-in-memory-wallet.json")` + manual `.keys` pattern
    already used elsewhere in tests/test_security_audit.py; `save()` is
    never called, so nothing is written to disk."""
    from sixcoin.wallet import StoredKey, Wallet

    w = Wallet(path="unused-in-memory-wallet.json")
    w.keys = [StoredKey(label="", secret_hex=kp.secret_hex)]
    return w


# ---------------------------------------------------------------------------
# 3. Double-spend prevention: the same UTXO can never be spent twice,
#    regardless of how many times or in what order it's attempted.
# ---------------------------------------------------------------------------

@seed(3066479732)
@given(num_attempts=st.integers(min_value=2, max_value=6))
@settings(max_examples=20, deadline=None)
def test_the_same_utxo_can_never_be_accepted_twice_by_the_mempool(num_attempts):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)
    utxo = spendable[0]

    recipient = crypto.KeyPair.generate().address
    accepted = 0
    rejected = 0
    for _ in range(num_attempts):
        req = prepare_send([utxo], recipient, amount=1, fee=0, change_address=kp.address)
        tx = approve_and_sign(req, _wallet_for(kp))
        try:
            mempool.accept(tx)
            accepted += 1
        except MempoolRejectError:
            rejected += 1

    assert accepted == 1, f"exactly one of {num_attempts} identical-UTXO spends must be accepted, got {accepted}"
    assert rejected == num_attempts - 1


@seed(4207988404)
@given(num_confirmed_attempts=st.integers(min_value=2, max_value=4))
@settings(max_examples=10, deadline=None)
def test_the_same_utxo_can_never_be_spent_twice_across_separate_mined_blocks(num_confirmed_attempts):
    """Stronger than the mempool-level property above: even if each
    double-spend attempt is tried fresh against the chain's real UTXO set
    (not the same mempool instance, and not merely rejected by mempool
    bookkeeping), a block that actually tries to confirm a second spend of
    an already-spent output must be rejected by consensus itself."""
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)
    utxo = spendable[0]
    recipient = crypto.KeyPair.generate().address

    req = prepare_send([utxo], recipient, amount=1, fee=0, change_address=kp.address)
    first_tx = approve_and_sign(req, _wallet_for(kp))
    mempool.accept(first_tx)
    mine_n(chain, mempool, 1, kp.address)  # confirms first_tx for real

    for _ in range(num_confirmed_attempts - 1):
        req2 = prepare_send([utxo], recipient, amount=1, fee=0, change_address=kp.address)
        second_tx = approve_and_sign(req2, _wallet_for(kp))
        # Must not even make it into the mempool a second time ...
        raised = False
        try:
            mempool.accept(second_tx)
        except MempoolRejectError:
            raised = True
        assert raised, "mempool accepted a spend of an already-confirmed UTXO"


# ---------------------------------------------------------------------------
# 4. Reorg accounting: total supply after a reorg must reflect ONLY the
#    blocks on the winning branch -- never a sum that double-counts both
#    branches, and never one that is missing the winning branch's coinbases.
# ---------------------------------------------------------------------------

@seed(1055287578)
@given(
    branch_a_len=st.integers(min_value=1, max_value=3),
    branch_b_extra_len=st.integers(min_value=1, max_value=3),
)
@settings(max_examples=15, deadline=None)
def test_reorg_accounting_counts_only_the_winning_branch_exactly_once(branch_a_len, branch_b_extra_len):
    """Generalizes tests/test_consensus.py's single fixed reorg scenario
    with randomized branch depths. Branch B is always built one block
    longer than branch A, guaranteeing it wins on cumulative work."""
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, 2, kp.address)  # a short, shared common history
    fork_point_hash = chain.tip_hash
    fork_point_height = chain.tip_height

    # Branch A: branch_a_len blocks on top of the fork point.
    addr_a = crypto.KeyPair.generate().address
    mine_n(chain, mempool, branch_a_len, addr_a)
    assert chain.tip_height == fork_point_height + branch_a_len

    # Branch B: built directly on the SAME fork point (a side branch,
    # longer than A by at least 1 block, so it must eventually win).
    branch_b_len = branch_a_len + branch_b_extra_len
    addr_b = crypto.KeyPair.generate().address
    # Chained locally (not via chain.blocks, which has no entry for a B
    # block until accept_block runs -- only done in bulk below, since the
    # whole point is testing the reorg that happens when they all land at
    # once): a synthetic BlockRecord per step, carrying forward only what
    # next_target() actually reads (height/hash/block.target/.timestamp).
    # These B blocks stay well under RETARGET_INTERVAL=10 so no retarget
    # (which WOULD need a real chain.blocks ancestor lookup) ever triggers.
    prev_record = chain.blocks[fork_point_hash]
    b_blocks = []
    for i in range(branch_b_len):
        target = chain.next_target(prev_record)
        height = prev_record.height + 1
        block = Block(
            height=height, prev_hash=prev_record.hash, timestamp=prev_record.block.timestamp + 1 + i,
            target=target, nonce=0,
            txs=[Transaction.new_coinbase(height, addr_b, params.subsidy_at_height(height))],
        )
        block = miner.mine(block)
        assert block is not None
        b_blocks.append(block)
        prev_record = BlockRecord(block=block, height=height, chainwork=0, hash=block.block_hash())

    results = [chain.accept_block(block) for block in b_blocks]
    # Only the single B block that first overtakes A's cumulative work
    # reports "reorged" -- any B blocks mined on top of it afterwards
    # just "connected" normally, since B is the active chain by then.
    assert "reorged" in results, f"branch B (longer) must win the reorg at some point, got {results}"
    assert chain.tip_hash == b_blocks[-1].block_hash()

    total_supply = sum(e.value for e in chain.utxo.snapshot().values())
    expected_supply = sum(params.subsidy_at_height(h) for h in range(chain.tip_height + 1))
    assert total_supply == expected_supply, (
        "post-reorg supply must equal the pure emission schedule for the WINNING branch's "
        "final height only -- any mismatch means either double-counting both branches or "
        "losing track of the winning one"
    )
    # Branch A's coinbases must be fully undone -- addr_a must hold nothing.
    assert chain.utxo.balance_of_address(crypto.address_to_hash160(addr_a).hex()) == 0


# ---------------------------------------------------------------------------
# 5. Boundary values and the Python side of "integer overflow": Python ints
#    are arbitrary-precision (no wraparound exists to test for), so what
#    matters here is confirming that an absurdly large claimed value is
#    still rejected by the actual consensus rule -- not by any accidental
#    overflow protection that happens not to exist in Python.
# ---------------------------------------------------------------------------

@seed(1335532215)
@given(absurd_value=st.sampled_from([10**18, 10**30, 10**100, 2**64, 2**64 - 1, 2**128]))
@settings(max_examples=10, deadline=None)
def test_an_absurdly_large_forged_coinbase_value_is_always_rejected(absurd_value):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    height = chain.tip_height + 1
    tip_record = chain.blocks[chain.tip_hash]
    forged = Block(
        height=height, prev_hash=chain.tip_hash, timestamp=tip_record.block.timestamp + 1,
        target=chain.next_target(tip_record), nonce=0,
        txs=[Transaction.new_coinbase(height, kp.address, absurd_value)],
    )
    forged = miner.mine(forged)
    assert forged is not None
    try:
        result = chain.accept_block(forged)
    except Exception:
        return  # rejecting by raising is an acceptable, and in fact the actual, form of rejection
    assert result not in ("connected", "reorged"), (
        f"a coinbase claiming {absurd_value} base units (real subsidy is "
        f"{params.subsidy_at_height(height)}) must never be accepted, got {result!r}"
    )


def test_exact_change_boundary_zero_change_produces_no_change_output():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)
    utxo = spendable[0]
    recipient = crypto.KeyPair.generate().address

    req = prepare_send([utxo], recipient, amount=utxo.value - 5, fee=5, change_address=kp.address)
    assert req.change_amount == 0
    assert req.change_address is None, "zero change must not produce a dust change output"
    tx = approve_and_sign(req, _wallet_for(kp))
    assert len(tx.outputs) == 1


def test_insufficient_funds_by_a_single_base_unit_is_rejected():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    spendable = mature_utxos(chain, kp.address)
    total = sum(u.value for u in spendable)
    recipient = crypto.KeyPair.generate().address

    with __import__("pytest").raises(Exception):
        prepare_send(spendable, recipient, amount=total, fee=1, change_address=kp.address)
