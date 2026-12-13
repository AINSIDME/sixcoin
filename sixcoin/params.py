"""Consensus parameters for SixCoin local test networks.

These values are deliberately scaled down from Bitcoin's (small halving
interval, low starting difficulty, fast target block time) so that a full
emission curve, several difficulty retargets and a reorg can all be observed
in a short local-network demo on ordinary hardware with a pure-Python miner.
They are NOT a claim about appropriate values for any public network.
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

COINBASE_MATURITY = 10  # blocks before a coinbase output can be spent (Bitcoin: 100)

# Post-quantum hybrid signatures: when True, every transaction input MUST carry
# a valid ML-DSA-44 signature in addition to its classical ECDSA signature.
# Default False models "not yet activated"; flipping it models a flag-day
# consensus upgrade. See docs/SECURITY_COMPARISON.md section 5.
HYBRID_PQ_REQUIRED_DEFAULT = False

# P2P / DoS resilience limits (see docs/THREAT_MODEL.md section 3).
MAX_MESSAGE_BYTES = 4_000_000
MAX_PEER_CONNECTIONS = 16
PEER_RATE_LIMIT_MSGS_PER_SEC = 50
PEER_RATE_LIMIT_BURST = 100
MEMPOOL_MAX_TXS = 10_000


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
