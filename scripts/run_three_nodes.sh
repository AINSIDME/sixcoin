#!/usr/bin/env bash
# Manually launch a 3-node SixCoin local test network (POSIX shell).
# Run from the repository root:
#   ./scripts/run_three_nodes.sh
# Each node logs to demo_run/nodeN.log; stop all three with:
#   kill $(cat demo_run/node1.pid demo_run/node2.pid demo_run/node3.pid)
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p demo_run
if [ ! -f demo_run/genesis.json ]; then
    echo "No genesis.json yet. Generating one with a fresh miner address first..."
    addr=$(python -m sixcoin.cli wallet-newaddress --wallet demo_run/wallet_a.json --label alice-mining)
    python -m sixcoin.cli genesis-init --address "$addr" --out demo_run/genesis.json
    echo "alice (miner) address: $addr"
fi

python -m sixcoin.cli node --host 127.0.0.1 --port 19201 --rpc-host 127.0.0.1 --rpc-port 19301 \
    --genesis demo_run/genesis.json --peers 127.0.0.1:19202,127.0.0.1:19203 --name node1 \
    > demo_run/node1.log 2>&1 & echo $! > demo_run/node1.pid

python -m sixcoin.cli node --host 127.0.0.1 --port 19202 --rpc-host 127.0.0.1 --rpc-port 19302 \
    --genesis demo_run/genesis.json --peers 127.0.0.1:19201,127.0.0.1:19203 --name node2 \
    > demo_run/node2.log 2>&1 & echo $! > demo_run/node2.pid

python -m sixcoin.cli node --host 127.0.0.1 --port 19203 --rpc-host 127.0.0.1 --rpc-port 19303 \
    --genesis demo_run/genesis.json --peers 127.0.0.1:19201,127.0.0.1:19202 --name node3 \
    > demo_run/node3.log 2>&1 & echo $! > demo_run/node3.pid

echo "3 nodes launched: RPC on 19301/19302/19303, P2P on 19201/19202/19203."
echo "Logs: demo_run/node{1,2,3}.log"
