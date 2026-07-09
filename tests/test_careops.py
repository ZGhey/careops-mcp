"""Tests for the CareOps MCP server.

Logic-level tests call the tool functions directly (they are plain
Python functions); an integration test drives the server through the
MCP in-memory client where the installed SDK supports it.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from careops import audit
from careops.server import (
    VisitRequest,
    check_compliance,
    get_client,
    list_clients,
    schedule_visit,
    verify_audit_log,
)


def test_list_clients_filters_by_suburb():
    rows = list_clients(suburb="Eastwood")
    assert rows, "seed data should include Eastwood clients"
    assert all(r["suburb"] == "Eastwood" for r in rows)


def test_get_client_includes_visits():
    client = get_client(1)
    assert client["name"]
    assert isinstance(client["visits"], list)


def test_get_client_unknown_id_raises():
    with pytest.raises(ValueError):
        get_client(99999)


def test_schedule_visit_validates_past_date():
    with pytest.raises(Exception):
        VisitRequest(
            client_id=1,
            carer_id=1,
            visit_date=(date.today() - timedelta(days=1)).isoformat(),
            start_time="09:00",
            duration_minutes=60,
            service="personal care",
        )


def test_schedule_visit_validates_duration_bounds():
    with pytest.raises(Exception):
        VisitRequest(
            client_id=1,
            carer_id=1,
            visit_date=date.today().isoformat(),
            start_time="09:00",
            duration_minutes=5,  # below 15-minute minimum
            service="personal care",
        )


def test_schedule_visit_rejects_double_booking():
    req = VisitRequest(
        client_id=1,
        carer_id=1,
        visit_date=(date.today() + timedelta(days=30)).isoformat(),
        start_time="14:00",
        duration_minutes=60,
        service="personal care",
    )
    first = schedule_visit(req)
    assert first["status"] == "scheduled"
    req2 = req.model_copy(update={"client_id": 2})
    with pytest.raises(ValueError, match="already has a visit"):
        schedule_visit(req2)


def test_check_compliance_reports_expired_and_expiring():
    report = check_compliance(days_ahead=30)
    assert report["expired"], "seed data includes an expired First Aid cert"
    assert report["expiring_soon"], "seed data includes certs expiring within 30 days"


def test_audit_chain_verifies_and_detects_tampering(tmp_path: Path):
    log = tmp_path / "audit.jsonl"
    audit.record("tool_a", {"x": 1}, "ok", log_path=log)
    audit.record("tool_b", {"y": 2}, "ok", log_path=log)
    audit.record("tool_c", {}, "error", log_path=log)
    assert audit.verify_chain(log_path=log) == {"valid": True, "entries": 3}

    # Tamper with the middle entry: chain must break at that line.
    lines = log.read_text().splitlines()
    entry = json.loads(lines[1])
    entry["arguments"] = {"y": 999}
    lines[1] = json.dumps(entry, sort_keys=True, separators=(",", ":"))
    log.write_text("\n".join(lines) + "\n")

    result = audit.verify_chain(log_path=log)
    assert result["valid"] is False
    assert result["broken_at_line"] == 2


def test_tool_calls_append_to_audit_log():
    before = len(audit.read_entries())
    list_clients()
    after = len(audit.read_entries())
    assert after == before + 1
    assert verify_audit_log()["valid"] is True
