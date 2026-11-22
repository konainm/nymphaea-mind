"""SQLite database initialization and parameterized query layer for Nymphaea Mind.

Security guarantees:
- All SQL queries use strict parameterization (?) — zero string concatenation.
- Foreign keys and WAL mode enforced on every connection.
- Partial UNIQUE index prevents double-booking active appointment slots at the DB level.
- TODO(security): For multi-instance production deployments, migrate to PostgreSQL with a
  dedicated least-privilege application role (no DDL/admin grants) authenticated via mTLS.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.security import DATA_DIR

DEFAULT_DB_PATH = DATA_DIR / "nymphaea_mind.db"

DEFAULT_PROFILE: dict[str, Any] = {
    "practitioner_name": "Nilofer Z.",
    "display_name": "Nilofer",
    "practice_name": "Nymphaea Mind",
    "headline": "Therapist & Founder of Nymphaea Mind",
    "credentials": "Mental Health Clinician · Private Therapy Practice",
    "location": "Telehealth & Private Practice Sessions",
    "linkedin_url": "https://www.linkedin.com/in/nilofer-z-825605184/",
    "languages": ["English"],
    "philosophy_quote": (
        "Like a water lily rising calmly through still water, healing does not require "
        "erasing where you have been—it asks only for steady light, safety, and space to unfold."
    ),
    "intro_summary": (
        "Nymphaea Mind is Nilofer's private mental health practice—a calm, grounded space "
        "for thoughtful psychotherapy, emotional self-understanding, and lasting personal growth."
    ),
    "bio_paragraphs": [
        (
            "Starting therapy can feel vulnerable, especially when you are already carrying "
            "the weight of anxiety, burnout, life transitions, or unspoken grief. I founded "
            "Nymphaea Mind to offer a warm, unhurried therapeutic space where you do not have "
            "to perform strength or rush toward quick fixes."
        ),
        (
            "My work is collaborative, compassionate, and tailored to your lived story. "
            "Together, we explore emotional patterns with curiosity rather than judgment, "
            "strengthen healthy boundaries, and build practical, evidence-informed tools "
            "that support your nervous system in everyday life."
        ),
        (
            "Whether this is your very first therapy conversation or you are returning to "
            "deepen previous work, we move at a pace that honors your autonomy, cultural "
            "context, and personal values. You can view my professional background on "
            "LinkedIn or book a complimentary 15-minute intro consultation to see how "
            "working together feels."
        ),
    ],
    "approaches": [
        {
            "title": "Person-Centered & Relational",
            "description": (
                "Therapy begins with genuine safety and attunement. You are met as a whole "
                "person—never reduced to a checklist of symptoms."
            ),
        },
        {
            "title": "Evidence-Informed & Practical",
            "description": (
                "Integrating cognitive, somatic, and mindfulness-based frameworks so insights "
                "from our sessions translate into calmer days between appointments."
            ),
        },
        {
            "title": "Trauma-Informed & Culturally Attuned",
            "description": (
                "Honoring your boundaries, nervous-system pacing, identity, and family or "
                "cultural context without assumptions."
            ),
        },
    ],
    "specialties": [
        "Anxiety & Overthinking",
        "Stress, Burnout & Career Transitions",
        "Healthy Boundaries & Relationships",
        "Self-Worth & Identity Exploration",
        "Life Transitions & Grief",
        "Emotional Regulation & Mindfulness",
    ],
    "credentials_timeline": [
        {
            "period": "Private Practice",
            "title": "Founder & Clinician — Nymphaea Mind",
            "detail": (
                "Providing individual therapy, introductory consultations, and integrative "
                "mental wellness support."
            ),
        },
        {
            "period": "Professional Profile",
            "title": "Verified Career & Academic History on LinkedIn",
            "detail": (
                "View Nilofer's full education, clinical training, and professional experience "
                "on LinkedIn, or customize these entries directly inside the Practitioner Portal."
            ),
        },
    ],
    "session_fee_note": (
        "Introductory 15-minute consultations are complimentary. Full session rates, sliding-scale "
        "availability, and superbill options are reviewed transparently during your consultation."
    ),
}

DEFAULT_SERVICES: list[dict[str, Any]] = [
    {
        "slug": "intro-consultation",
        "name": "Complimentary Intro Consultation",
        "duration_minutes": 15,
        "fee_display": "Complimentary",
        "description": (
            "A relaxed 15-minute video conversation with Nilofer to share what brings you to "
            "therapy, ask questions about her approach, and explore whether working together "
            "feels like the right fit."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 0,
        "active": 1,
        "sort_order": 1,
    },
    {
        "slug": "initial-intake",
        "name": "Initial Therapy Intake & Assessment",
        "duration_minutes": 60,
        "fee_display": "$165 · 60 min",
        "description": (
            "Our first full therapeutic session together. We gently map your history, current "
            "challenges, personal strengths, and intentions so we can shape a care plan that "
            "fits your pace."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 1,
        "active": 1,
        "sort_order": 2,
    },
    {
        "slug": "individual-therapy",
        "name": "Individual Therapy Session",
        "duration_minutes": 50,
        "fee_display": "$145 · 50 min",
        "description": (
            "Ongoing one-on-one psychotherapy dedicated to navigating anxiety, boundaries, "
            "emotional overwhelm, relationship patterns, and sustainable personal growth."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 1,
        "active": 1,
        "sort_order": 3,
    },
    {
        "slug": "extended-therapy",
        "name": "Extended Deep-Work Session",
        "duration_minutes": 80,
        "fee_display": "$215 · 80 min",
        "description": (
            "An unhurried 80-minute session designed for deeper reflective integration, "
            "navigating major life transitions, or giving complex topics extra breathing room."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 1,
        "active": 1,
        "sort_order": 4,
    },
]

# Python weekday(): 0=Monday ... 6=Sunday
DEFAULT_WEEKLY_AVAILABILITY: list[tuple[int, int, str, str]] = [
    (0, 1, "09:00", "17:30"),  # Monday
    (1, 1, "09:00", "18:00"),  # Tuesday
    (2, 1, "09:00", "18:00"),  # Wednesday
    (3, 1, "10:00", "18:00"),  # Thursday
    (4, 1, "09:00", "15:00"),  # Friday
    (5, 1, "10:00", "13:00"),  # Saturday
    (6, 0, "10:00", "14:00"),  # Sunday (closed)
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db_path() -> Path:
    custom = os.getenv("NYMPHAEA_DB_PATH", "").strip()
    if custom:
        return Path(custom)
    return DEFAULT_DB_PATH


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Create schema and seed initial practice configuration if empty."""
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('client', 'practitioner')),
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                csrf_token TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);

            CREATE TABLE IF NOT EXISTS practitioner_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                profile_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 10 AND 180),
                fee_display TEXT NOT NULL,
                description TEXT NOT NULL,
                allows_telehealth INTEGER NOT NULL DEFAULT 1,
                allows_in_person INTEGER NOT NULL DEFAULT 1,
                active INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS weekly_availability (
                day_of_week INTEGER PRIMARY KEY CHECK (day_of_week BETWEEN 0 AND 6),
                enabled INTEGER NOT NULL DEFAULT 0,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scheduling_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                timezone TEXT NOT NULL,
                buffer_minutes INTEGER NOT NULL CHECK (buffer_minutes BETWEEN 0 AND 60),
                min_notice_hours INTEGER NOT NULL CHECK (min_notice_hours BETWEEN 0 AND 168),
                max_advance_days INTEGER NOT NULL CHECK (max_advance_days BETWEEN 7 AND 180),
                cancellation_notice_hours INTEGER NOT NULL CHECK (cancellation_notice_hours BETWEEN 0 AND 168),
                slot_interval_minutes INTEGER NOT NULL DEFAULT 30 CHECK (slot_interval_minutes IN (15, 20, 30, 60)),
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS blocked_dates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference_code TEXT NOT NULL UNIQUE,
                client_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                service_id INTEGER NOT NULL REFERENCES services(id),
                modality TEXT NOT NULL CHECK (modality IN ('telehealth', 'in_person')),
                slot_start_utc TEXT NOT NULL,
                slot_end_utc TEXT NOT NULL,
                client_timezone TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('confirmed', 'pending', 'completed', 'cancelled', 'no_show')),
                client_name TEXT NOT NULL,
                client_email TEXT NOT NULL,
                client_phone_enc TEXT NOT NULL DEFAULT '',
                pronouns TEXT NOT NULL DEFAULT '',
                intake_notes_enc TEXT NOT NULL DEFAULT '',
                practitioner_notes_enc TEXT NOT NULL DEFAULT '',
                cancellation_reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_active_slot
                ON appointments(slot_start_utc)
                WHERE status IN ('confirmed', 'pending');

            CREATE INDEX IF NOT EXISTS idx_appointments_client
                ON appointments(client_user_id, slot_start_utc);

            CREATE INDEX IF NOT EXISTS idx_appointments_time_status
                ON appointments(slot_start_utc, status);
            """
        )

        conn.execute("BEGIN IMMEDIATE;")
        now = utc_now_iso()

        if not conn.execute("SELECT 1 FROM practitioner_profile WHERE id = 1").fetchone():
            conn.execute(
                "INSERT INTO practitioner_profile (id, profile_json, updated_at) VALUES (1, ?, ?)",
                (json.dumps(DEFAULT_PROFILE), now),
            )

        if not conn.execute("SELECT 1 FROM services LIMIT 1").fetchone():
            for svc in DEFAULT_SERVICES:
                conn.execute(
                    """
                    INSERT INTO services (
                        slug, name, duration_minutes, fee_display, description,
                        allows_telehealth, allows_in_person, active, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        svc["slug"],
                        svc["name"],
                        svc["duration_minutes"],
                        svc["fee_display"],
                        svc["description"],
                        svc["allows_telehealth"],
                        svc["allows_in_person"],
                        svc["active"],
                        svc["sort_order"],
                    ),
                )

        if not conn.execute("SELECT 1 FROM weekly_availability LIMIT 1").fetchone():
            conn.executemany(
                "INSERT INTO weekly_availability (day_of_week, enabled, start_time, end_time) VALUES (?, ?, ?, ?)",
                DEFAULT_WEEKLY_AVAILABILITY,
            )

        if not conn.execute("SELECT 1 FROM scheduling_settings WHERE id = 1").fetchone():
            conn.execute(
                """
                INSERT INTO scheduling_settings (
                    id, timezone, buffer_minutes, min_notice_hours,
                    max_advance_days, cancellation_notice_hours, slot_interval_minutes, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("America/New_York", 15, 4, 60, 24, 30, now),
            )

        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def get_profile(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT profile_json FROM practitioner_profile WHERE id = 1").fetchone()
    if not row:
        return dict(DEFAULT_PROFILE)
    try:
        data = json.loads(row["profile_json"])
        merged = dict(DEFAULT_PROFILE)
        merged.update(data)
        return merged
    except json.JSONDecodeError:
        return dict(DEFAULT_PROFILE)


def get_scheduling_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM scheduling_settings WHERE id = 1").fetchone()
    if not row:
        return {
            "timezone": "America/New_York",
            "buffer_minutes": 15,
            "min_notice_hours": 4,
            "max_advance_days": 60,
            "cancellation_notice_hours": 24,
            "slot_interval_minutes": 30,
        }
    return dict(row)


def get_weekly_availability(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT day_of_week, enabled, start_time, end_time FROM weekly_availability ORDER BY day_of_week ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def get_services(conn: sqlite3.Connection, active_only: bool = True) -> list[dict[str, Any]]:
    if active_only:
        rows = conn.execute(
            "SELECT * FROM services WHERE active = 1 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM services ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_blocked_dates(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, start_date, end_date, reason, created_at FROM blocked_dates ORDER BY start_date ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def practitioner_exists(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'practitioner' AND active = 1"
    ).fetchone()
    return bool(row and row["cnt"] > 0)
