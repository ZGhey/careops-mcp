"""SQLite data layer for the CareOps demo.

The database simulates a small home-care provider's operational data:
clients, support workers (carers), scheduled visits, and carer
certifications with expiry dates. Seed data is created on first use so
the server works out of the box.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "careops.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    suburb TEXT NOT NULL,
    language TEXT NOT NULL,
    care_level TEXT NOT NULL CHECK (care_level IN ('1', '2', '3', '4')),
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS carers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    languages TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS certifications (
    id INTEGER PRIMARY KEY,
    carer_id INTEGER NOT NULL REFERENCES carers(id),
    name TEXT NOT NULL,
    expires_on TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    carer_id INTEGER NOT NULL REFERENCES carers(id),
    visit_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    service TEXT NOT NULL
);
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    _seed_if_empty(conn)
    return conn


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0] > 0:
        return
    today = date.today()
    conn.executemany(
        "INSERT INTO clients (name, suburb, language, care_level, notes) VALUES (?, ?, ?, ?, ?)",
        [
            ("Mei Lin", "Eastwood", "Mandarin", "3", "Prefers morning visits."),
            ("Jae-won Park", "Epping", "Korean", "2", "Diabetic meal plan."),
            ("Margaret Hughes", "Ryde", "English", "4", "Mobility assistance required."),
            ("Wei Chen", "Eastwood", "Mandarin", "1", "Social support visits only."),
        ],
    )
    conn.executemany(
        "INSERT INTO carers (name, languages) VALUES (?, ?)",
        [
            ("Anna Zhao", "Mandarin,English"),
            ("Min-ji Kim", "Korean,English"),
            ("Tom Reilly", "English"),
        ],
    )
    conn.executemany(
        "INSERT INTO certifications (carer_id, name, expires_on) VALUES (?, ?, ?)",
        [
            (1, "First Aid (HLTAID011)", (today + timedelta(days=14)).isoformat()),
            (1, "Police Check", (today + timedelta(days=300)).isoformat()),
            (2, "First Aid (HLTAID011)", (today + timedelta(days=200)).isoformat()),
            (2, "Police Check", (today + timedelta(days=21)).isoformat()),
            (3, "First Aid (HLTAID011)", (today - timedelta(days=3)).isoformat()),
            (3, "Police Check", (today + timedelta(days=90)).isoformat()),
        ],
    )
    conn.executemany(
        "INSERT INTO visits (client_id, carer_id, visit_date, start_time, duration_minutes, service) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 1, (today + timedelta(days=1)).isoformat(), "09:00", 90, "personal care"),
            (2, 2, (today + timedelta(days=1)).isoformat(), "10:30", 60, "meal preparation"),
            (3, 3, (today + timedelta(days=2)).isoformat(), "08:00", 120, "mobility support"),
        ],
    )
    conn.commit()
