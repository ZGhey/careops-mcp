"""Tamper-evident audit log.

Every tool invocation is appended to a JSONL file as a hash-chained
entry: each record carries the SHA-256 of the previous record, so any
retroactive edit or deletion breaks the chain and is detectable by
``verify_chain``. This is the property audit and compliance settings
care about: not just *what* the AI did, but proof the record of it
hasn't been altered.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG_PATH = Path(__file__).resolve().parent.parent / "audit.log.jsonl"

_GENESIS = "0" * 64


def _hash_entry(prev_hash: str, payload: str) -> str:
    return hashlib.sha256((prev_hash + payload).encode("utf-8")).hexdigest()


def _last_hash(log_path: Path) -> str:
    if not log_path.exists():
        return _GENESIS
    last = None
    with log_path.open() as fh:
        for line in fh:
            if line.strip():
                last = line
    if last is None:
        return _GENESIS
    return json.loads(last)["hash"]


def record(tool: str, arguments: dict[str, Any], status: str, log_path: Path | None = None) -> dict[str, Any]:
    """Append one audit entry and return it."""
    path = log_path or LOG_PATH
    prev = _last_hash(path)
    body = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "arguments": arguments,
        "status": status,
        "prev_hash": prev,
    }
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"))
    body["hash"] = _hash_entry(prev, payload)
    with path.open("a") as fh:
        fh.write(json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n")
    return body


def verify_chain(log_path: Path | None = None) -> dict[str, Any]:
    """Re-walk the log and confirm every hash links to its predecessor."""
    path = log_path or LOG_PATH
    if not path.exists():
        return {"valid": True, "entries": 0}
    prev = _GENESIS
    count = 0
    with path.open() as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            claimed = entry.pop("hash")
            payload = json.dumps(entry, sort_keys=True, separators=(",", ":"))
            if entry.get("prev_hash") != prev or _hash_entry(prev, payload) != claimed:
                return {"valid": False, "entries": count, "broken_at_line": line_no}
            prev = claimed
            count += 1
    return {"valid": True, "entries": count}


def read_entries(log_path: Path | None = None) -> list[dict[str, Any]]:
    path = log_path or LOG_PATH
    if not path.exists():
        return []
    with path.open() as fh:
        return [json.loads(line) for line in fh if line.strip()]
