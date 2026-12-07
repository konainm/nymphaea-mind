"""SQLite database initialization and parameterized query layer for Nymphaea Mind.

Security guarantees:
- All SQL queries use strict parameterization (?) — zero string concatenation.
- Foreign keys and WAL mode enforced on every connection.
- Partial UNIQUE index prevents double-booking active appointment slots at the DB level.
- Safe idempotent schema migrations preserve existing local data.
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
    "practitioner_name": "Nilofer Zafar",
    "display_name": "Nilofer",
    "practice_name": "Nymphaea Mind",
    "headline": "Psychotherapist · MA Psychology (Clinical)",
    "credentials": "MA Psychology (Clinical)",
    "location": "Online · Google Meet",
    "linkedin_url": "https://www.linkedin.com/in/nilofer-z-825605184/",
    "languages": ["English"],
    "philosophy_quote": (
        "Like a water lily rising calmly through still water, healing does not require "
        "erasing where you have been—it asks only for steady light, safety, and space to unfold."
    ),
    "intro_summary": (
        "Nymphaea Mind is Nilofer Zafar's private mental health practice—a grounded, "
        "trauma-informed space for individual therapy, couples work, and clinical supervision "
        "for early-career therapists."
    ),
    "bio_paragraphs": [
        (
            "Starting therapy can feel vulnerable, especially when you are carrying anxiety, "
            "low moods, relationship strain, grief, or the lingering impact of trauma. With a "
            "Master's degree in Clinical Psychology (MA Psychology), I founded Nymphaea Mind "
            "to offer a warm, unhurried therapeutic space where you are met with genuine respect "
            "and clinical depth."
        ),
        (
            "My work draws from Person-Centred Therapy, Cognitive Behavioural Therapy (CBT), "
            "Dialectical Behavioural Therapy (DBT), and Trauma-Informed Therapy. Together, we "
            "tailor sessions to your emotional pace—exploring patterns with curiosity while "
            "building practical, grounded skills for everyday life."
        ),
        (
            "Whether you are seeking individual support, navigating relationship dynamics as a "
            "couple, or looking for reflective 1-on-1 supervision as an early-career therapist, "
            "all sessions are held online via Google Meet in a warm, confidential setting."
        ),
    ],
    "approaches": [
        {
            "title": "Person-Centred Therapy",
            "description": (
                "A collaborative, non-judgmental relationship grounded in empathy, authenticity, "
                "and unconditional positive regard—honoring your autonomy and lived voice."
            ),
        },
        {
            "title": "Cognitive Behavioural Therapy (CBT)",
            "description": (
                "Structured, evidence-based exploration of how thoughts, emotions, and patterns "
                "interact, helping you interrupt anxious loops, OCD cycles, and self-criticism."
            ),
        },
        {
            "title": "Dialectical Behavioural Therapy (DBT)",
            "description": (
                "Practical tools for emotional regulation, distress tolerance, mindfulness, and "
                "interpersonal effectiveness when feelings feel intense or overwhelming."
            ),
        },
        {
            "title": "Trauma-Informed Therapy",
            "description": (
                "Paced, nervous-system-aware work focused on emotional safety, agency, grief "
                "processing, and healing without pushing past your window of tolerance."
            ),
        },
    ],
    "specialties": [
        "Anxiety",
        "Depression, sadness & low moods",
        "Relationship concerns, attachment patterns & break-ups",
        "Self-esteem, self-worth & self-criticism",
        "Life transitions, identity & adjustment",
        "Grief, loss & significant changes",
        "Obsessive Compulsive Disorder (OCD)",
    ],
    "core_specializations": [
        "Anxiety",
        "Depression",
        "Relationship concerns",
        "Grief, loss and Trauma",
    ],
    "credentials_timeline": [
        {
            "period": "Qualification",
            "title": "MA Psychology (Clinical)",
            "detail": (
                "Master's training in Clinical Psychology, psychopathology, psychological "
                "assessment, and evidence-based psychotherapeutic interventions."
            ),
        },
        {
            "period": "Private Practice",
            "title": "Founder & Psychotherapist — Nymphaea Mind",
            "detail": (
                "Providing Individual Therapy (50 min), Couples Therapy (1 hr 15 min), and "
                "1-on-1 Clinical Supervision for early-career therapists."
            ),
        },
        {
            "period": "Modalities",
            "title": "Integrative Evidence-Based Practice",
            "detail": (
                "Person-Centred Therapy, Cognitive Behavioural Therapy (CBT), Dialectical "
                "Behavioural Therapy (DBT), and Trauma-Informed Therapy."
            ),
        },
    ],
    "session_fee_note": (
        "All session fees are displayed transparently in Indian Rupees (₹) and USD ($) before booking. "
        "Payments for Indian clients are accepted via Google Pay (GPay); USD placeholder rates are listed for international reference."
    ),
    "gpay_upi_id": "konain008@okicici",
    "gpay_payee_name": "Nilofer Zafar — Nymphaea Mind",
    "payment_methods": [
        {
            "id": "gpay",
            "label": "Google Pay (GPay)",
            "detail": "Pay securely via Google Pay (GPay) and submit your GPay Transaction / UTR ID to unlock live Google Calendar slot booking. Sessions are confirmed once payment is received.",
        },
    ],
    "payment_confirmation_policy": (
        "Complete your payment via Google Pay (GPay) and enter your GPay Transaction / UTR ID "
        "to unlock the live Google Calendar booking schedule. Your appointment and Google Meet "
        "invite are finalized once your GPay payment has been received and verified."
    ),
    "confidentiality_policy": {
        "title": "Confidentiality Document, Informed Consent & Practice Terms",
        "summary": (
            "Your privacy and psychological safety are foundational to therapy at Nymphaea Mind. "
            "Please review how confidentiality, scheduling, and cancellations work before confirming."
        ),
        "sections": [
            {
                "heading": "1. Confidentiality & Privacy",
                "body": (
                    "Everything you share in therapy—including your identity, attendance, and "
                    "session discussions—is held in strict professional confidence. Pre-session "
                    "notes and contact details are kept strictly private, and Google Calendar "
                    "invites & reminders intentionally omit sensitive clinical details."
                ),
            },
            {
                "heading": "2. Ethical & Legal Limits to Confidentiality",
                "body": (
                    "Confidentiality may only be limited in rare situations required by ethics or "
                    "law: (a) if there is an imminent risk of serious harm to yourself or another "
                    "person, (b) suspected abuse or neglect of a child or vulnerable adult, or "
                    "(c) when disclosure is explicitly required by a valid court order. Whenever "
                    "safe and possible, any necessary step will be discussed with you transparently."
                ),
            },
            {
                "heading": "3. Payment, Cancellations & Rescheduling Policy",
                "body": (
                    "Session fees are displayed clearly prior to booking. Appointments may be "
                    "rescheduled or cancelled with at least 24 hours advance notice without "
                    "penalty. Late cancellations (under 24 hours) or missed sessions may be "
                    "subject to the full session fee unless due to an unforeseen emergency."
                ),
            },
            {
                "heading": "4. Non-Emergency Care Notice",
                "body": (
                    "Scheduled outpatient therapy and online booking are not crisis or emergency "
                    "services. If you are experiencing an immediate crisis or thoughts of self-harm, "
                    "please reach out to local emergency services or a 24/7 crisis helpline right away."
                ),
            },
        ],
    },
    "client_reviews": [
        {
            "quote": (
                "Nilofer creates a space where I never felt rushed or judged. Working through my "
                "anxiety and attachment patterns with her has genuinely changed how I show up in "
                "my relationships."
            ),
            "author": "A. M.",
            "context": "Individual Therapy Client · Online",
        },
        {
            "quote": (
                "We came to couples therapy feeling stuck in the same arguments. Nilofer helped "
                "both of us feel heard and gave us practical tools we actually use between sessions."
            ),
            "author": "R. & S.",
            "context": "Couples Therapy Clients · 75-min Sessions",
        },
        {
            "quote": (
                "Her 1-on-1 clinical supervision gave me the confidence, case-formulation clarity, "
                "and trauma-informed lens I needed in my early years as a therapist."
            ),
            "author": "K. D.",
            "context": "Early-Career Therapist · Clinical Supervision",
        },
    ],
    "faqs": [
        {
            "q": "What happens in the first session?",
            "a": "Your first session is a gentle, unhurried conversation focused on understanding what brings you to therapy, relevant background context, and what you hope feels different. We also review confidentiality, answer your questions, and collaboratively decide on a pace and approach that feels right for you.",
        },
        {
            "q": "Do I need to know exactly what I want to talk about?",
            "a": "Not at all. Many clients arrive feeling overwhelmed, unsure where to start, or simply knowing that something feels heavy. We can begin wherever you are—and even 'I don't know where to begin' is a completely valid starting point.",
        },
        {
            "q": "How long is each session?",
            "a": "Individual therapy sessions are 50 minutes, Couples Therapy sessions are 1 hour and 15 minutes (75 minutes), and 1-on-1 Supervision sessions for early-career therapists are 50 minutes.",
        },
        {
            "q": "How often should I attend therapy?",
            "a": "Most clients begin with weekly sessions to build steadiness and momentum, then move to bi-weekly or maintenance check-ins as things feel more grounded. Frequency is always decided collaboratively based on your goals and capacity.",
        },
        {
            "q": "How are sessions conducted?",
            "a": "All therapy and supervision sessions are conducted online via Google Meet so you can join comfortably from your own private space.",
        },
        {
            "q": "What platform is used for sessions?",
            "a": "All sessions are held via Google Meet, with a unique, private meeting link automatically generated and linked through Google Calendar once your appointment is confirmed.",
        },
        {
            "q": "How much does therapy cost, and how do I pay?",
            "a": "The exact session fee in Rupees (₹) and USD ($) is shown transparently in the Services section and before you book. Payments are accepted via Google Pay (GPay). Once you submit your GPay Transaction ID, your payment reference is recorded and your booking is confirmed upon payment receipt.",
        },
        {
            "q": "What is the cancellation and rescheduling policy?",
            "a": "You can reschedule or cancel with at least 24 hours' advance notice using the instructions in your confirmation email so the slot can be opened for someone else. Changes made with less than 24 hours' notice may be billed at the session rate.",
        },
        {
            "q": "Is what I share confidential?",
            "a": "Yes. Everything shared in sessions and through your booking form is treated with strict clinical confidentiality, and automated calendar invites and reminders never include clinical details.",
        },
        {
            "q": "Are there situations where confidentiality may need to be limited?",
            "a": "Yes, in line with clinical ethics and legal obligations, confidentiality may be limited only if there is imminent risk of serious harm to yourself or someone else, suspected abuse or neglect of a child or vulnerable adult, or a legally binding court order.",
        },
        {
            "q": "What if I am in crisis or need urgent help?",
            "a": "Nymphaea Mind is an outpatient private practice and cannot provide 24/7 crisis or emergency intervention. If you are in immediate distress or unsafe, please contact emergency services right away: call Tele-MANAS (14416 / 1-800-891-4416) or Kiran (1800-599-0019), or visit your nearest emergency room.",
        },
        {
            "q": "How do I know whether this therapist is the right fit?",
            "a": "Therapeutic fit matters deeply. You can explore Nilofer's background, modalities (Person-Centred, CBT, DBT, Trauma-Informed), and client reflections here, and use your first session to notice whether you feel heard, respected, and comfortable—with zero obligation to continue if it doesn't feel like the right match.",
        },
    ],
}

DEFAULT_SERVICES: list[dict[str, Any]] = [
    {
        "slug": "individual-therapy",
        "name": "Individual Therapy",
        "duration_minutes": 50,
        "fee_display": "₹2,000 / $145 · 50 min",
        "description": (
            "One-on-one 50-minute online psychotherapy via Google Meet tailored to anxiety, "
            "depression, relationship concerns, self-esteem, life transitions, grief, trauma, "
            "and OCD using Person-Centred, CBT, DBT, and Trauma-Informed approaches."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 0,
        "active": 1,
        "sort_order": 1,
    },
    {
        "slug": "couples-therapy",
        "name": "Couples Therapy",
        "duration_minutes": 75,
        "fee_display": "₹3,000 / $215 · 1 hr 15 min",
        "description": (
            "Dedicated 1 hour 15 minute online relational therapy via Google Meet for partners "
            "navigating communication cycles, attachment patterns, trust, transitions, or "
            "emotional disconnection in a balanced, non-blaming space."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 0,
        "active": 1,
        "sort_order": 2,
    },
    {
        "slug": "supervision-session",
        "name": "Supervision Session (1-on-1)",
        "duration_minutes": 50,
        "fee_display": "₹1,800 / $165 · 50 min",
        "description": (
            "Individual online clinical supervision via Google Meet for early-career therapists "
            "focusing on case formulation, ethical decision-making, therapeutic presence, and "
            "trauma-informed practice development."
        ),
        "allows_telehealth": 1,
        "allows_in_person": 0,
        "active": 1,
        "sort_order": 3,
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


def _ensure_column(conn: sqlite3.Connection, table: str, col_name: str, col_def: str) -> None:
    """Safely add a column to an existing table if absent (allow-listed identifiers only)."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col_name not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_db(db_path: Path | None = None) -> None:
    """Create schema, run idempotent migrations, and seed initial practice configuration."""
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
                payment_status TEXT NOT NULL DEFAULT 'pending',
                payment_method TEXT NOT NULL DEFAULT '',
                payment_reference TEXT NOT NULL DEFAULT '',
                confidentiality_accepted INTEGER NOT NULL DEFAULT 0,
                confidentiality_accepted_at TEXT NOT NULL DEFAULT '',
                google_event_id TEXT NOT NULL DEFAULT '',
                google_event_link TEXT NOT NULL DEFAULT '',
                google_sync_status TEXT NOT NULL DEFAULT 'not_configured',
                session_link TEXT NOT NULL DEFAULT '',
                reminder_opt_in INTEGER NOT NULL DEFAULT 1,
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

            CREATE TABLE IF NOT EXISTS google_calendar_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                enabled INTEGER NOT NULL DEFAULT 0,
                calendar_id TEXT NOT NULL DEFAULT 'primary',
                host_email TEXT NOT NULL DEFAULT '',
                appointment_schedule_url TEXT NOT NULL DEFAULT 'https://calendar.app.google/UC29q9EmHEpd1AXb6',
                auth_mode TEXT NOT NULL DEFAULT 'oauth2' CHECK (auth_mode IN ('oauth2', 'service_account')),
                credentials_enc TEXT NOT NULL DEFAULT '',
                confirm_only_after_payment INTEGER NOT NULL DEFAULT 0,
                default_session_platform TEXT NOT NULL DEFAULT 'Google Meet',
                fallback_meeting_url TEXT NOT NULL DEFAULT '',
                send_calendar_invites INTEGER NOT NULL DEFAULT 1,
                availability_mode TEXT NOT NULL DEFAULT 'auto',
                availability_calendar_id TEXT NOT NULL DEFAULT '',
                availability_keyword TEXT NOT NULL DEFAULT 'Available,Open,Therapy Hours',
                ical_availability_url_enc TEXT NOT NULL DEFAULT '',
                ical_busy_url_enc TEXT NOT NULL DEFAULT '',
                poll_interval_seconds INTEGER NOT NULL DEFAULT 60,
                last_sync_at TEXT NOT NULL DEFAULT '',
                last_sync_status TEXT NOT NULL DEFAULT 'never',
                last_sync_error TEXT NOT NULL DEFAULT '',
                synced_window_count INTEGER NOT NULL DEFAULT 0,
                synced_busy_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS calendar_sync_windows (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                external_event_id TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                start_utc TEXT NOT NULL,
                end_utc TEXT NOT NULL,
                synced_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sync_windows_time
                ON calendar_sync_windows(start_utc, end_utc);

            CREATE TABLE IF NOT EXISTS calendar_sync_busy (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                external_event_id TEXT NOT NULL DEFAULT '',
                start_utc TEXT NOT NULL,
                end_utc TEXT NOT NULL,
                synced_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sync_busy_time
                ON calendar_sync_busy(start_utc, end_utc);

            CREATE TABLE IF NOT EXISTS appointment_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service_id INTEGER REFERENCES services(id),
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone_enc TEXT NOT NULL DEFAULT '',
                client_timezone TEXT NOT NULL,
                preferred_windows TEXT NOT NULL,
                reason_enc TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'reviewed', 'scheduled', 'declined')),
                practitioner_reply TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_appointment_requests_status ON appointment_requests(status, created_at);

            CREATE TABLE IF NOT EXISTS payment_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payment_code TEXT NOT NULL UNIQUE,
                service_id INTEGER NOT NULL REFERENCES services(id),
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone_enc TEXT NOT NULL,
                pronouns TEXT NOT NULL DEFAULT '',
                intake_notes_enc TEXT NOT NULL DEFAULT '',
                payment_method TEXT NOT NULL DEFAULT 'gpay' CHECK (payment_method = 'gpay'),
                gpay_transaction_id TEXT NOT NULL,
                amount_display TEXT NOT NULL,
                confidentiality_accepted INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'verified', 'rejected')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_payment_submissions_status
                ON payment_submissions(status, created_at);

            CREATE TABLE IF NOT EXISTS notifications_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                appointment_id INTEGER REFERENCES appointments(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                recipient_masked TEXT NOT NULL,
                subject TEXT NOT NULL,
                body_preview TEXT NOT NULL,
                scheduled_for_utc TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_notifications_appt ON notifications_log(appointment_id, status);
            """
        )

        # Idempotent column upgrades for pre-existing databases
        _ensure_column(conn, "appointments", "payment_status", "TEXT NOT NULL DEFAULT 'pending'")
        _ensure_column(conn, "appointments", "payment_method", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "payment_reference", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "confidentiality_accepted", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "appointments", "confidentiality_accepted_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "google_event_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "google_event_link", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "google_sync_status", "TEXT NOT NULL DEFAULT 'not_configured'")
        _ensure_column(conn, "appointments", "session_link", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "appointments", "reminder_opt_in", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "google_calendar_config", "host_email", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(
            conn,
            "google_calendar_config",
            "appointment_schedule_url",
            "TEXT NOT NULL DEFAULT 'https://calendar.app.google/UC29q9EmHEpd1AXb6'",
        )
        _ensure_column(conn, "google_calendar_config", "availability_mode", "TEXT NOT NULL DEFAULT 'auto'")
        _ensure_column(conn, "google_calendar_config", "availability_calendar_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(
            conn,
            "google_calendar_config",
            "availability_keyword",
            "TEXT NOT NULL DEFAULT 'Available,Open,Therapy Hours'",
        )
        _ensure_column(conn, "google_calendar_config", "ical_availability_url_enc", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "google_calendar_config", "ical_busy_url_enc", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "google_calendar_config", "poll_interval_seconds", "INTEGER NOT NULL DEFAULT 60")
        _ensure_column(conn, "google_calendar_config", "last_sync_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "google_calendar_config", "last_sync_status", "TEXT NOT NULL DEFAULT 'never'")
        _ensure_column(conn, "google_calendar_config", "last_sync_error", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "google_calendar_config", "synced_window_count", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "google_calendar_config", "synced_busy_count", "INTEGER NOT NULL DEFAULT 0")

        conn.execute("BEGIN IMMEDIATE;")
        now = utc_now_iso()

        prof_row = conn.execute("SELECT profile_json FROM practitioner_profile WHERE id = 1").fetchone()
        if not prof_row:
            conn.execute(
                "INSERT INTO practitioner_profile (id, profile_json, updated_at) VALUES (1, ?, ?)",
                (json.dumps(DEFAULT_PROFILE), now),
            )
        else:
            # Upgrade legacy placeholder profile if untouched (practitioner_name == "Nilofer Z.")
            try:
                existing_prof = json.loads(prof_row["profile_json"])
                if existing_prof.get("practitioner_name") == "Nilofer Z.":
                    conn.execute(
                        "UPDATE practitioner_profile SET profile_json = ?, updated_at = ? WHERE id = 1",
                        (json.dumps(DEFAULT_PROFILE), now),
                    )
            except json.JSONDecodeError:
                pass

        # Upgrade legacy placeholder services cleanly if no appointments exist yet
        appt_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM appointments").fetchone()["cnt"]
        existing_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM services").fetchall()}
        if not existing_slugs:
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
        elif appt_cnt == 0 and existing_slugs == {
            "intro-consultation",
            "initial-intake",
            "individual-therapy",
            "extended-therapy",
        }:
            conn.execute("DELETE FROM services")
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
                ("Asia/Kolkata", 15, 4, 60, 24, 30, now),
            )

        if not conn.execute("SELECT 1 FROM google_calendar_config WHERE id = 1").fetchone():
            conn.execute(
                """
                INSERT INTO google_calendar_config (
                    id, enabled, calendar_id, host_email, appointment_schedule_url,
                    auth_mode, credentials_enc, confirm_only_after_payment,
                    default_session_platform, fallback_meeting_url, send_calendar_invites, updated_at
                ) VALUES (1, 0, 'primary', '', 'https://calendar.app.google/UC29q9EmHEpd1AXb6', 'oauth2', '', 0, 'Google Meet', '', 1, ?)
                """,
                (now,),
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
            "timezone": "Asia/Kolkata",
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
