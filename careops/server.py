"""CareOps MCP server.

Exposes a home-care provider's operational database to Claude via the
Model Context Protocol: read tools for clients and visits, a
schema-validated write tool for scheduling, a compliance check, and a
hash-chained audit trail of every call (also exposed as a resource).

Run directly (stdio transport):

    python -m careops.server

Or register with Claude Code:

    claude mcp add careops -- python -m careops.server
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from careops import audit, db

mcp = FastMCP("careops")


def _audited(tool: str, arguments: dict[str, Any], status: str) -> None:
    audit.record(tool, arguments, status)


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------


@mcp.tool()
def list_clients(suburb: str | None = None, language: str | None = None) -> list[dict[str, Any]]:
    """List clients, optionally filtered by suburb or preferred language.

    Use this to find a client before scheduling a visit or answering
    questions about the client base.
    """
    conn = db.connect()
    query = "SELECT * FROM clients WHERE 1=1"
    params: list[str] = []
    if suburb:
        query += " AND suburb = ?"
        params.append(suburb)
    if language:
        query += " AND language = ?"
        params.append(language)
    rows = [dict(r) for r in conn.execute(query, params).fetchall()]
    _audited("list_clients", {"suburb": suburb, "language": language}, f"ok:{len(rows)}")
    return rows


@mcp.tool()
def get_client(client_id: int) -> dict[str, Any]:
    """Get one client's full record, including their upcoming visits."""
    conn = db.connect()
    row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    if row is None:
        _audited("get_client", {"client_id": client_id}, "error:not_found")
        raise ValueError(f"No client with id {client_id}")
    visits = [
        dict(v)
        for v in conn.execute(
            """SELECT v.visit_date, v.start_time, v.duration_minutes, v.service, c.name AS carer
               FROM visits v JOIN carers c ON c.id = v.carer_id
               WHERE v.client_id = ? ORDER BY v.visit_date""",
            (client_id,),
        ).fetchall()
    ]
    _audited("get_client", {"client_id": client_id}, "ok")
    return {**dict(row), "visits": visits}


# ---------------------------------------------------------------------------
# Write tool with strict schema validation (Pydantic)
# ---------------------------------------------------------------------------


class VisitRequest(BaseModel):
    """A validated request to schedule a care visit."""

    client_id: int = Field(description="ID of the client receiving care")
    carer_id: int = Field(description="ID of the support worker delivering the visit")
    visit_date: str = Field(description="Visit date, ISO format YYYY-MM-DD, must not be in the past")
    start_time: str = Field(description="Start time, 24h format HH:MM")
    duration_minutes: int = Field(ge=15, le=480, description="Visit length in minutes (15-480)")
    service: str = Field(min_length=3, description="Service delivered, e.g. 'personal care'")

    @field_validator("visit_date")
    @classmethod
    def _not_in_past(cls, v: str) -> str:
        if date.fromisoformat(v) < date.today():
            raise ValueError("visit_date must not be in the past")
        return v

    @field_validator("start_time")
    @classmethod
    def _valid_time(cls, v: str) -> str:
        datetime.strptime(v, "%H:%M")
        return v


@mcp.tool()
def schedule_visit(request: VisitRequest) -> dict[str, Any]:
    """Schedule a care visit. Input is strictly validated (Pydantic).

    Rejects past dates, malformed times, and out-of-range durations
    before anything touches the database. Refuses to double-book a
    carer at an already-scheduled date and start time.
    """
    conn = db.connect()
    for fk, table in ((request.client_id, "clients"), (request.carer_id, "carers")):
        if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (fk,)).fetchone() is None:
            _audited("schedule_visit", request.model_dump(), f"error:unknown_{table[:-1]}")
            raise ValueError(f"Unknown {table[:-1]} id {fk}")
    clash = conn.execute(
        "SELECT 1 FROM visits WHERE carer_id = ? AND visit_date = ? AND start_time = ?",
        (request.carer_id, request.visit_date, request.start_time),
    ).fetchone()
    if clash:
        _audited("schedule_visit", request.model_dump(), "error:double_booking")
        raise ValueError("Carer already has a visit at that date and time")
    cur = conn.execute(
        "INSERT INTO visits (client_id, carer_id, visit_date, start_time, duration_minutes, service) VALUES (?, ?, ?, ?, ?, ?)",
        (
            request.client_id,
            request.carer_id,
            request.visit_date,
            request.start_time,
            request.duration_minutes,
            request.service,
        ),
    )
    conn.commit()
    _audited("schedule_visit", request.model_dump(), "ok")
    return {"visit_id": cur.lastrowid, "status": "scheduled", **request.model_dump()}


# ---------------------------------------------------------------------------
# Compliance tool
# ---------------------------------------------------------------------------


@mcp.tool()
def check_compliance(days_ahead: int = 30) -> dict[str, Any]:
    """Report carer certifications that are expired or expiring soon.

    Aged-care providers must not roster carers with lapsed mandatory
    certifications (First Aid, Police Check). Use this before assigning
    visits or for a weekly compliance review.
    """
    conn = db.connect()
    rows = conn.execute(
        """SELECT c.name AS carer, ct.name AS certification, ct.expires_on
           FROM certifications ct JOIN carers c ON c.id = ct.carer_id
           ORDER BY ct.expires_on"""
    ).fetchall()
    today = date.today()
    expired, expiring = [], []
    for r in rows:
        d = date.fromisoformat(r["expires_on"])
        item = dict(r)
        if d < today:
            item["days_overdue"] = (today - d).days
            expired.append(item)
        elif (d - today).days <= days_ahead:
            item["days_remaining"] = (d - today).days
            expiring.append(item)
    _audited("check_compliance", {"days_ahead": days_ahead}, f"ok:{len(expired)}expired,{len(expiring)}expiring")
    return {"expired": expired, "expiring_soon": expiring, "checked_days_ahead": days_ahead}


# ---------------------------------------------------------------------------
# Audit surface
# ---------------------------------------------------------------------------


@mcp.tool()
def verify_audit_log() -> dict[str, Any]:
    """Verify the integrity of the hash-chained audit log.

    Re-computes every entry's SHA-256 link. Returns valid=false with the
    breaking line number if any record was altered or removed.
    """
    return audit.verify_chain()


@mcp.resource("audit://log")
def audit_log() -> str:
    """The full audit trail of tool calls, one JSON entry per line."""
    entries = audit.read_entries()
    import json

    return "\n".join(json.dumps(e) for e in entries) or "(empty)"


if __name__ == "__main__":
    mcp.run()
