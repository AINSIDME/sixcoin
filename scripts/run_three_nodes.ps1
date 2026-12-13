# Manually launch a 3-node SixCoin local test network (PowerShell).
# Run from the repository root. Each node runs in its own window so you can
# watch its log live; stop each with Ctrl+C.
#
#   .\scripts\run_three_nodes.ps1
#
# Then, in another terminal, use the CLI against any of the 3 RPC ports:
#   python -m sixcoin.cli wallet-newaddress --wallet demo_run\wallet_a.json
#   python -m sixcoin.cli genesis-init --address <addr> --out demo_run\genesis.json
#   python -m sixcoin.cli wallet-mine --rpc http://127.0.0.1:19301 --address <addr> --blocks 5
#   python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19302 --address <addr>
#   python -m sixcoin.cli wallet-send --rpc http://127.0.0.1:19301 --wallet demo_run\wallet_a.json --frm <addr> --to <addr2> --amount 100000000 --fee 1000
#
# See scripts/demo_three_nodes.py for a fully automated version of the same
# flow with assertions, and docs/TEST_RESULTS.md for its recorded output.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path "demo_run")) { New-Item -ItemType Directory -Path "demo_run" | Out-Null }
if (-not (Test-Path "demo_run\genesis.json")) {
    Write-Host "No genesis.json yet. Generating one with a fresh miner address first..."
    python -m sixcoin.cli wallet-newaddress --wallet demo_run\wallet_a.json --label alice-mining > demo_run\alice_address.txt
    $addr = Get-Content demo_run\alice_address.txt
    python -m sixcoin.cli genesis-init --address $addr --out demo_run\genesis.json
    Write-Host "alice (miner) address: $addr"
}

Start-Process python -ArgumentList "-m sixcoin.cli node --host 127.0.0.1 --port 19201 --rpc-host 127.0.0.1 --rpc-port 19301 --genesis demo_run\genesis.json --peers 127.0.0.1:19202,127.0.0.1:19203 --name node1"
Start-Process python -ArgumentList "-m sixcoin.cli node --host 127.0.0.1 --port 19202 --rpc-host 127.0.0.1 --rpc-port 19302 --genesis demo_run\genesis.json --peers 127.0.0.1:19201,127.0.0.1:19203 --name node2"
Start-Process python -ArgumentList "-m sixcoin.cli node --host 127.0.0.1 --port 19203 --rpc-host 127.0.0.1 --rpc-port 19303 --genesis demo_run\genesis.json --peers 127.0.0.1:19201,127.0.0.1:19202 --name node3"

Write-Host "3 nodes launched: RPC on 19301/19302/19303, P2P on 19201/19202/19203."
