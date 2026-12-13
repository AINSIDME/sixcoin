"""Deterministic (canonical) encoding used anywhere a hash or signature covers
a structured object. Plain json.dumps with sort_keys + fixed separators is
sufficient here because every value we serialize is built from ints, str,
bool and nested dict/list -- no floats, no NaN, no surprise key ordering.
"""
from __future__ import annotations

import json
from typing import Any


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
