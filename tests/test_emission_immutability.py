"""Mechanizes, as a failing test rather than only as a comment in
docs/EMISSION.md, the rule that no code change may increase an existing
network profile's maximum supply.

Once a profile's parameters are a deliberate decision rather than a draft
(even just "local-dev" and "testnet-v1" in this prototype, and now
"mainnet" too -- confirmed 2026-12-13, no genesis created yet), changing
its INITIAL_SUBSIDY or
HALVING_INTERVAL retroactively is a consensus-breaking hard fork, not an
ordinary edit -- there is no activation mechanism (docs/ROADMAP_PENDING.md,
"Actualizaciones de consenso / gobernanza") that could roll such a change
out safely. This pins each existing profile's exact parameters and total
supply; changing EXPECTED below must be a deliberate, documented decision
(docs/EMISSION.md), never a side effect of editing something else in
params.py. A brand-new profile is fine to add -- this only constrains
profiles that already exist.
"""
from __future__ import annotations

from sixcoin import params

# Total supply = sum of subsidy_at_height(h) for every height the chain will
# ever reach, computed the same way regardless of block count: each of the 64
# possible halving epochs contributes (initial_subsidy >> epoch) * halving_interval
# base units (epochs past ~33 contribute 0, since the subsidy has already
# right-shifted to zero by then -- the loop bound of 64 in subsidy_at_height
# is a safety margin, not a claim that 64 epochs each add real emission).
EXPECTED = {
    "local-dev": {
        "network_magic": "sixcoin-local-testnet-1",
        "initial_subsidy": 50 * params.COIN,
        "halving_interval": 150,
        "address_version_byte": 0x3F,
        "total_supply": 1_499_999_998_350,  # == 14,999.9999835 coins
    },
    "testnet-v1": {
        "network_magic": "sixcoin-testnet-v1",
        "initial_subsidy": 50 * params.COIN,
        "halving_interval": 1000,
        "address_version_byte": 0x7A,
        "total_supply": 9_999_999_989_000,  # == 99,999.99989 coins
    },
    # Mainnet: parameters confirmed by the project owner on 2026-12-13
    # (docs/EMISSION.md section 7). Pinned here like the others the moment
    # they stopped being a proposal -- no genesis has been created under
    # this profile yet, but the parameters themselves are now a deliberate
    # decision, not a draft that's fine to drift.
    "mainnet": {
        "network_magic": "sixcoin-mainnet",
        "initial_subsidy": 50 * params.COIN,
        "halving_interval": 210_000,
        "address_version_byte": 0x1E,
        "total_supply": 2_099_999_997_690_000,  # == 20,999,999.9769 coins
    },
}


def _total_supply(initial_subsidy: int, halving_interval: int) -> int:
    return sum(initial_subsidy >> h for h in range(64)) * halving_interval


def test_no_unexpected_profiles_silently_added_or_removed():
    # A brand-new profile is fine; this just makes sure one isn't added or
    # removed without updating EXPECTED (and this file) deliberately.
    assert set(params.NETWORK_PROFILES) >= set(EXPECTED)


def test_existing_profiles_parameters_and_max_supply_unchanged():
    for name, expected in EXPECTED.items():
        profile = params.NETWORK_PROFILES[name]
        for key in ("network_magic", "initial_subsidy", "halving_interval", "address_version_byte"):
            assert profile[key] == expected[key], (
                f"{name}.{key} changed from {expected[key]!r} to {profile[key]!r} -- "
                f"this is a consensus-breaking change for any node already running "
                f"{name}. If deliberate, update EXPECTED here *and* docs/EMISSION.md."
            )
        computed = _total_supply(profile["initial_subsidy"], profile["halving_interval"])
        assert computed == expected["total_supply"]


def test_existing_profiles_max_supply_matches_live_subsidy_at_height():
    """Cross-check EXPECTED against the actual consensus function
    (subsidy_at_height), not just against the static profile dict -- so a
    bug in subsidy_at_height itself, not only a change to NETWORK_PROFILES,
    would also be caught here."""
    for name, expected in EXPECTED.items():
        params.apply_network_profile(name)
        try:
            total = sum(params.subsidy_at_height(h) for h in range(64 * params.HALVING_INTERVAL))
            assert total == expected["total_supply"]
        finally:
            params.apply_network_profile("local-dev")
