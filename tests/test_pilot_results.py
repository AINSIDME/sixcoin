"""Proves scripts/pilot_results.py correctly aggregates operator result
files (synthetic data here, never real pilot data -- see
docs/PILOT_RESULT_SCHEMA.md for the schema real operators fill in).
"""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "pilot_results.py"

STEPS = [
    "received_package", "verified_hashes", "installed_deps", "tests_passed",
    "node_started", "synced_with_network", "wallet_created", "mined_first_block",
    "sent_test_tx", "received_test_tx", "restarted_node", "balance_correct_after_restart",
]


def _write(directory: Path, name: str, data: dict) -> None:
    (directory / name).write_text(json.dumps(data))


def _run(directory: Path) -> str:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(directory)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_empty_directory_reports_no_results(tmp_path):
    out = _run(tmp_path)
    assert "0 operator result file(s)" in out
    assert "No results yet" in out


def test_missing_directory_does_not_crash(tmp_path):
    out = _run(tmp_path / "does_not_exist")
    assert "does not exist yet" in out


def test_aggregates_completion_blockers_sync_and_concentration(tmp_path):
    full_steps = {step: True for step in STEPS}
    _write(tmp_path, "op-1.json", {
        "operator_id": "op-1",
        "steps": full_steps,
        "blocked_at": None,
        "sync_seconds": 30.0,
        "reconnect_test": {"disconnected": True, "reconnected_automatically": True, "seconds_to_reconnect": 5.0},
        "reused_network_again": True,
        "blocks_mined_by_me": 7,
    })
    stuck_steps = dict(full_steps)
    for step in ("sent_test_tx", "received_test_tx", "restarted_node", "balance_correct_after_restart"):
        stuck_steps[step] = False
    _write(tmp_path, "op-2.json", {
        "operator_id": "op-2",
        "steps": stuck_steps,
        "blocked_at": "sent_test_tx",
        "blocker_description": "wallet-send raised an error",
        "sync_seconds": 90.0,
        "reconnect_test": {"disconnected": False, "reconnected_automatically": None, "seconds_to_reconnect": None},
        "reused_network_again": False,
        "blocks_mined_by_me": 3,
    })

    out = _run(tmp_path)

    assert "2 operator result file(s) loaded" in out
    assert "mined_first_block: 2/2" in out
    assert "sent_test_tx: 1/2" in out
    assert "Blocked before finishing: 1/2" in out
    assert "op-2" in out and "wallet-send raised an error" in out
    assert "min=30.0" in out and "max=90.0" in out
    assert "1/1 reconnected automatically" in out
    assert "Returned to use the network again (not just the first session): 1/2" in out
    assert "op-1: 7 (70%)" in out
    assert "op-2: 3 (30%)" in out
