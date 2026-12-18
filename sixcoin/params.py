"""Consensus parameters for SixCoin.

These values are deliberately scaled down from Bitcoin's (small halving
interval, low starting difficulty, fast target block time) so that a full
emission curve, several difficulty retargets and a reorg can all be observed
in a short local-network demo on ordinary hardware with a pure-Python miner.
They are NOT a claim about appropriate values for any public network.

Multiple named profiles coexist deliberately (see NETWORK_PROFILES below
and docs/EXCHANGE_LISTING_STATUS.md section 1): "local-dev" is this
module's long-standing default, used by scripts/demo_three_nodes.py and
by manual local iteration (never by the unit test suite, which overrides
individual constants per-test via monkeypatch instead of switching
profiles). "testnet-v1" is a *separate, documented* parameter set for
SixCoin's first public testnet -- distinct from both local-dev and from
mainnet (docs/EMISSION.md section 2), so that no one parameter set is
accidentally mistaken for a production decision.

"mainnet" exists as a named profile with its consensus parameters
confirmed (2026-12-13, docs/EMISSION.md section 7: max supply, halving
interval, block time, initial subsidy) -- but no genesis for it has been
created, let alone distributed. Defining this profile in code is
reversible (it is configuration, nothing has mined against it); actually
running `genesis-init --network-profile mainnet` and distributing the
resulting genesis.json is the real, effectively-irreversible launch act,
and that has deliberately NOT been done. `INITIAL_DIFFICULTY_BITS` for
this profile is an explicit placeholder, not a decision: a real value
depends on actual network hashrate that cannot exist before launch (see
the profile's own comment below) and must be recalibrated with
scripts/calibrate_mining.py against real mining hardware first.
"""

NETWORK_MAGIC = "sixcoin-local-testnet-1"  # included in every signature's sighash

GENESIS_TIMESTAMP = 1700000000
GENESIS_NONCE = 0

COIN = 100_000_000  # smallest unit per whole coin, same scale as Bitcoin's satoshi

INITIAL_SUBSIDY = 50 * COIN
HALVING_INTERVAL = 150  # blocks (Bitcoin: 210_000)

TARGET_BLOCK_TIME_SECONDS = 2
RETARGET_INTERVAL = 10  # blocks (Bitcoin: 2016)
MAX_RETARGET_FACTOR = 4  # clamp like Bitcoin's nPowTargetTimespan clamp of 4x/0.25x

# Initial difficulty: target = 2**(256 - INITIAL_DIFFICULTY_BITS).
# miner.py recomputes the merkle root and re-serializes the header to JSON on
# *every* nonce attempt (see its docstring: not performance-optimized), which
# dominates cost over the raw SHA-256d work. Measured on this project's dev
# machine: ~99,000 effective attempts/sec (docs/TEST_RESULTS.md has the exact
# run). INITIAL_DIFFICULTY_BITS=16 -> 2**16 = 65,536 average attempts ->
# ~0.66s/block average, which keeps a multi-block interactive demo pleasant;
# =20 (2**20 attempts) measured ~10.6s/block average, too slow to demo
# several blocks and a reorg interactively.
INITIAL_DIFFICULTY_BITS = 16
MIN_DIFFICULTY_BITS = 8
MAX_DIFFICULTY_BITS = 256

MAX_BLOCK_TXS = 2000
MAX_TX_SIZE_BYTES = 100_000
MAX_BLOCK_SIZE_BYTES = 2_000_000
# Security audit finding #13 (2026-12-17): MAX_BLOCK_TXS * MAX_TX_SIZE_BYTES
# is ~100x MAX_BLOCK_SIZE_BYTES, so the tx-count cap alone never actually
# bounded a mined block's byte size -- Mempool.select_for_block() used to
# only cap by count, and build_block_template() included every tx it was
# given with no size check at all. As few as ~20 full-size (100KB) mempool
# txs together already exceed MAX_BLOCK_SIZE_BYTES, so this could trip under
# ordinary load, not just an attack: the resulting oversized block template
# still gets mined (wasting the whole PoW attempt) and then rejected by
# accept_block's own block-too-large check, forever, since nothing ever
# removes the stuck txs from the pool. See Mempool.select_for_block's fix
# and tests/test_security_audit.py's test_finding13_... . 1024 bytes is a
# generous reserve for the one coinbase tx actually mined blocks carry
# (measured ~325 bytes for a typical one here) -- not a tight budget, just
# enough margin that address/extra-field size variation never eats into it.
COINBASE_RESERVED_BYTES = 1024

COINBASE_MATURITY = 10  # blocks before a coinbase output can be spent (Bitcoin: 100)

# Base58check address version byte (crypto.py reads this at call time, same
# as every other constant here). Bitcoin itself uses a different P2PKH
# version byte for mainnet vs. testnet so a wallet cannot accidentally pay a
# mainnet-shaped address with testnet coins or vice versa; each SixCoin
# profile below does the same, with values that are NOT numerically related
# to Bitcoin's own (0x00 mainnet / 0x6F testnet) -- only the same idea.
ADDRESS_VERSION_BYTE = 0x3F

# Post-quantum hybrid signatures: when True, every transaction input MUST carry
# a valid ML-DSA-44 signature in addition to its classical ECDSA signature.
# Default False models "not yet activated"; flipping it models a flag-day
# consensus upgrade. See docs/SECURITY_COMPARISON.md section 5.
HYBRID_PQ_REQUIRED_DEFAULT = False

# P2P / DoS resilience limits (see docs/THREAT_MODEL.md section 3).
MAX_MESSAGE_BYTES = 4_000_000
MAX_PEER_CONNECTIONS = 16
# Security audit finding #18 (2026-12-17): MAX_PEER_CONNECTIONS used to be
# the only cap, applied identically to inbound and outbound connections --
# P2PNode.connect()'s own outbound attempts were refused by the exact same
# "len(self.peers) >= MAX_PEER_CONNECTIONS" check that _accept_loop uses to
# reject excess inbound ones. A cheap flood of inbound connections (no
# handshake, no message, not even a valid one -- just held open) could fill
# every slot and leave this node permanently unable to make ANY outbound
# connection of its own, including to its configured seed node, for as
# long as the attacker keeps those connections open: a textbook eclipse-
# attack precursor, not merely an inbound-capacity exhaustion. Reserving
# MAX_PEER_CONNECTIONS - MAX_INBOUND_PEER_CONNECTIONS slots exclusively for
# outbound use (enforced in P2PNode._accept_loop, which now checks this
# separately-tracked inbound count in addition to the unchanged total cap)
# guarantees this node can always still reach out on its own, regardless of
# how many inbound connections an attacker holds open.
MAX_INBOUND_PEER_CONNECTIONS = 10
# How long a newly accepted or newly opened connection is given to send its
# very first byte of data before being dropped (see Peer._recv_loop and
# P2PNode._accept_loop/connect). Without this, a connection that never
# sends anything at all -- the cheapest possible way to occupy a peer slot,
# since it costs the far side nothing beyond the initial TCP handshake --
# held its slot forever. Generous on purpose: a slow but genuine peer
# should never be punished for taking a few seconds to say hello.
PEER_HANDSHAKE_TIMEOUT_SECONDS = 20.0
PEER_RATE_LIMIT_MSGS_PER_SEC = 50
PEER_RATE_LIMIT_BURST = 100
MEMPOOL_MAX_TXS = 10_000
# Security audit finding #8 (2026-12-17): a block whose prev_hash is unknown
# raises KeyError in Blockchain.accept_block() *before* any proof-of-work or
# structural check runs (see Node._try_accept_block) -- so a peer can stash
# an unbounded number of "orphan" blocks in Node.orphans at essentially zero
# cost (no real mining work needed, just a plausible-looking message under
# MAX_MESSAGE_BYTES). Node.orphans used to have no size limit at all: an
# unbounded memory-exhaustion DoS from a single misbehaving peer, bounded
# only by how fast it could keep sending (the per-peer rate limiter slows
# this but never stops it). Oldest orphans are evicted (FIFO) once this is
# exceeded -- see Node._try_accept_block.
MAX_ORPHAN_BLOCKS = 50

# Security audit finding #22 (2026-12-18): inv_block gossip, by itself, has
# no self-healing mechanism -- it is the ONLY way an already-connected,
# already-handshaken peer learns about a new block, and this node's own
# per-peer rate limiter (PEER_RATE_LIMIT_MSGS_PER_SEC/_BURST above) can
# silently drop an inv_block during a mining burst, with nothing ever
# re-announcing the dropped one. A peer could then fall permanently behind
# the tip with zero symptom. The real fix (see Node._sync_reconcile_loop)
# is a periodic reconciliation loop that compares this node's own tip
# against each peer's last-known height -- refreshed independently of
# inv_block, via the height/hash now piggybacked on ping/pong -- and
# proactively (re-)requests a bounded batch whenever it's behind, on a
# fixed timer that keeps running even if no further block is ever mined
# or announced. These constants bound that loop so it can never itself
# become a new amplification or resource-exhaustion vector.
SYNC_RECONCILE_INTERVAL_SECONDS = 2.0  # how often the reconciliation loop re-checks every peer
PING_INTERVAL_SECONDS = 5.0  # how often this node proactively pings each peer, refreshing its last-known height
SYNC_REQUEST_TIMEOUT_SECONDS = 8.0  # how long to wait for a get_blocks response before treating the request as failed
SYNC_INITIAL_BACKOFF_SECONDS = 1.0  # first retry delay after a failed/timed-out sync request to one peer
SYNC_MAX_BACKOFF_SECONDS = 30.0  # retry backoff is capped here -- a stuck peer is retried forever, just slowly
SYNC_MAX_CONSECUTIVE_FAILURES_BEFORE_STALE = 5  # this many failed-in-a-row syncs marks a peer "stale" (see sync_stats)
# Rate-limits on the *sync protocol itself* (get_blocks/get_block requests
# THIS node answers from a peer), independent of the general per-message
# token bucket -- so a peer legitimately retrying a timed-out sync request
# (bounded above by backoff) is never itself mistaken for request
# amplification, while a peer spamming sync requests well beyond anything
# legitimate retry/backoff would ever produce is still bounded.
MAX_GET_BLOCKS_REQUESTS_PER_PEER_PER_MINUTE = 60
# A peer's self-reported best_height is never trusted for consensus (every
# block is independently validated and chain selection is by cumulative
# chainwork, not by announced height -- see Blockchain.accept_block) --
# but an absurd claimed height is still rejected as a sync target before
# spending even one request chasing it, bounding the cost of a peer that
# simply lies about being far ahead.
MAX_PLAUSIBLE_PEER_HEIGHT_AHEAD = 1_000_000


def target_from_bits(bits: int) -> int:
    bits = max(MIN_DIFFICULTY_BITS, min(MAX_DIFFICULTY_BITS, bits))
    if bits >= 256:
        return 0
    return (1 << (256 - bits)) - 1


def subsidy_at_height(height: int) -> int:
    halvings = height // HALVING_INTERVAL
    if halvings >= 64:
        return 0
    return INITIAL_SUBSIDY >> halvings


# ---------------------------------------------------------------------------
# Named network profiles. Every value above this point is "local-dev" --
# the profile every existing test, script and manual command used before
# profiles existed, left exactly as it was so nothing that already worked
# changes behavior by default. apply_network_profile() mutates this
# module's globals in place (the same way tests already monkeypatch
# individual constants); every function in this module re-reads its
# globals on every call, so calling it before building a genesis block or
# starting a node is enough -- no other module needs to change.
#
# All participating nodes, and any wallet signing against them, MUST use
# the same profile: NETWORK_MAGIC differs per profile specifically so a
# signature produced under one can never validate under another (see
# Transaction.sighash_preimage, which includes the network string) --
# mixing profiles is rejected as "wrong-network", not silently accepted.
NETWORK_PROFILES: dict[str, dict] = {
    "local-dev": {
        "network_magic": "sixcoin-local-testnet-1",
        "genesis_timestamp": 1700000000,
        "initial_subsidy": 50 * COIN,
        "halving_interval": 150,
        "target_block_time_seconds": 2,
        "retarget_interval": 10,
        "initial_difficulty_bits": 16,
        "coinbase_maturity": 10,
        "address_version_byte": 0x3F,
    },
    # SixCoin's first public testnet identity (docs/EXCHANGE_LISTING_STATUS.md,
    # docs/EMISSION.md section 7). Chosen to be slow enough to look and feel
    # like a real, independently-operable network rather than a demo
    # fixture, while staying fast enough to actually observe a halving and
    # several retargets within a practical testing session -- see
    # docs/EMISSION.md section 7 for the exact reasoning behind each value.
    # NOT a statement of mainnet's eventual parameters.
    "testnet-v1": {
        "network_magic": "sixcoin-testnet-v1",
        "genesis_timestamp": 1797120000,  # 2026-12-13T00:00:00Z, fixed at profile creation
        "initial_subsidy": 50 * COIN,
        "halving_interval": 1000,
        "target_block_time_seconds": 20,
        "retarget_interval": 10,
        # ~99,000 effective attempts/sec measured (see INITIAL_DIFFICULTY_BITS
        # comment above) * 20s target ~= 2,000,000 attempts -> bits=21
        # (2**21 = 2,097,152) lands close to that average.
        "initial_difficulty_bits": 21,
        "coinbase_maturity": 10,
        "address_version_byte": 0x7A,
    },
    # Mainnet. Parameters confirmed by the project owner on 2026-12-13
    # (docs/EMISSION.md section 7: ~21,000,000 max supply, Bitcoin-equivalent
    # 210,000-block halving interval and 10-minute block time, chosen for the
    # three reasons given there -- not because copying Bitcoin's order of
    # magnitude is itself a technical advantage). Ticker: SIXC (confirmed the
    # same day; not used anywhere in this module, it has no code meaning).
    #
    # What is explicitly NOT decided by this entry existing:
    #   - genesis_timestamp below is the date these parameters were
    #     confirmed, not a launch date -- pick a real one (and consider
    #     regenerating with it) at actual launch time, since the genesis
    #     hash depends on it.
    #   - initial_difficulty_bits is a placeholder (same order of magnitude
    #     as testnet-v1's own calibrated value), not a measured result --
    #     real mainnet hashrate cannot exist before mainnet exists. Running
    #     scripts/calibrate_mining.py against real mining hardware and
    #     recalibrating this value is required before an honest launch.
    #     Re-run 2026-12-14 on this same dev machine: still ~95,000
    #     attempts/sec, consistent with the original measurement -- a
    #     reproducibility check, not a recalibration (docs/TEST_RESULTS.md
    #     section 14). One dev machine's single-threaded rate still says
    #     nothing about real aggregate hashrate at mainnet launch.
    #   - No genesis.json for this profile has been created or distributed.
    #     Defining the profile is reversible; running genesis-init under it
    #     and distributing the result is the real launch act, and that is a
    #     separate decision, not implied by this entry.
    "mainnet": {
        "network_magic": "sixcoin-mainnet",
        "genesis_timestamp": 1797120000,  # 2026-12-13T00:00:00Z -- confirmation date, not necessarily launch date
        "initial_subsidy": 50 * COIN,
        "halving_interval": 210_000,
        "target_block_time_seconds": 600,
        "retarget_interval": 2016,
        "initial_difficulty_bits": 21,  # PLACEHOLDER -- see module docstring and comment above
        "coinbase_maturity": 100,
        "address_version_byte": 0x1E,
    },
}

ACTIVE_NETWORK_PROFILE = "local-dev"


def apply_network_profile(name: str) -> None:
    global ACTIVE_NETWORK_PROFILE, NETWORK_MAGIC, GENESIS_TIMESTAMP, INITIAL_SUBSIDY, \
        HALVING_INTERVAL, TARGET_BLOCK_TIME_SECONDS, RETARGET_INTERVAL, \
        INITIAL_DIFFICULTY_BITS, COINBASE_MATURITY, ADDRESS_VERSION_BYTE
    if name not in NETWORK_PROFILES:
        raise ValueError(f"unknown network profile {name!r}; known: {sorted(NETWORK_PROFILES)}")
    p = NETWORK_PROFILES[name]
    ACTIVE_NETWORK_PROFILE = name
    NETWORK_MAGIC = p["network_magic"]
    GENESIS_TIMESTAMP = p["genesis_timestamp"]
    INITIAL_SUBSIDY = p["initial_subsidy"]
    HALVING_INTERVAL = p["halving_interval"]
    TARGET_BLOCK_TIME_SECONDS = p["target_block_time_seconds"]
    RETARGET_INTERVAL = p["retarget_interval"]
    INITIAL_DIFFICULTY_BITS = p["initial_difficulty_bits"]
    COINBASE_MATURITY = p["coinbase_maturity"]
    ADDRESS_VERSION_BYTE = p["address_version_byte"]
