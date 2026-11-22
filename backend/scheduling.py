"""Timezone-aware scheduling engine & atomic appointment booking for Nymphaea Mind."""

from __future__ import annotations

import calendar
import secrets
import sqlite3
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from backend.database import (
    get_blocked_dates,
    get_profile,
    get_scheduling_settings,
    get_weekly_availability,
    utc_now_iso,
)
from backend.security import encrypt_field


class SchedulingError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _parse_hhmm(hhmm: str) -> dt_time:
    hour_s, min_s = hhmm.split(":")
    return dt_time(int(hour_s), int(min_s))


def _is_date_blocked(d: date, blocked_ranges: list[dict[str, Any]]) -> bool:
    iso = d.isoformat()
    for blk in blocked_ranges:
        if blk["start_date"] <= iso <= blk["end_date"]:
            return True
    return False


def _load_active_bookings(
    conn: sqlite3.Connection,
    window_start_utc: datetime,
    window_end_utc: datetime,
    exclude_appointment_id: int | None = None,
) -> list[tuple[datetime, datetime]]:
    """Fetch active appointments overlapping a UTC search window."""
    # Pad window by 1 day on both sides to avoid edge clipping
    pad_start = (window_start_utc - timedelta(days=1)).isoformat()
    pad_end = (window_end_utc + timedelta(days=1)).isoformat()
    if exclude_appointment_id is not None:
        rows = conn.execute(
            """
            SELECT slot_start_utc, slot_end_utc
            FROM appointments
            WHERE status IN ('confirmed', 'pending')
              AND id != ?
              AND slot_end_utc > ?
              AND slot_start_utc < ?
            """,
            (exclude_appointment_id, pad_start, pad_end),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT slot_start_utc, slot_end_utc
            FROM appointments
            WHERE status IN ('confirmed', 'pending')
              AND slot_end_utc > ?
              AND slot_start_utc < ?
            """,
            (pad_start, pad_end),
        ).fetchall()

    intervals: list[tuple[datetime, datetime]] = []
    for row in rows:
        intervals.append(
            (
                datetime.fromisoformat(row["slot_start_utc"]),
                datetime.fromisoformat(row["slot_end_utc"]),
            )
        )
    return intervals


def _overlaps_any(
    candidate_start: datetime,
    candidate_end: datetime,
    existing: list[tuple[datetime, datetime]],
    buffer_delta: timedelta,
) -> bool:
    for booked_start, booked_end in existing:
        if candidate_start < (booked_end + buffer_delta) and candidate_end > (
            booked_start - buffer_delta
        ):
            return True
    return False


def compute_slots_for_utc_window(
    conn: sqlite3.Connection,
    service: dict[str, Any],
    window_start_utc: datetime,
    window_end_utc: datetime,
    exclude_appointment_id: int | None = None,
    now_utc: datetime | None = None,
) -> list[tuple[datetime, datetime]]:
    """Generate all available (start_utc, end_utc) pairs within a UTC window."""
    settings = get_scheduling_settings(conn)
    practice_tz = ZoneInfo(settings["timezone"])
    weekly = {row["day_of_week"]: row for row in get_weekly_availability(conn)}
    blocked = get_blocked_dates(conn)

    duration = timedelta(minutes=int(service["duration_minutes"]))
    buffer_delta = timedelta(minutes=int(settings["buffer_minutes"]))
    step_minutes = int(settings.get("slot_interval_minutes", 30))
    # Use 15-minute step for short 15-min consultations so clients get smooth choices
    if int(service["duration_minutes"]) <= 20:
        step_minutes = min(step_minutes, 15)
    step = timedelta(minutes=step_minutes)

    now = now_utc or datetime.now(timezone.utc)
    earliest_allowed = now + timedelta(hours=int(settings["min_notice_hours"]))
    latest_allowed = now + timedelta(days=int(settings["max_advance_days"]))

    # Clamp search dates in practice timezone
    start_practice_date = (window_start_utc - timedelta(days=1)).astimezone(practice_tz).date()
    end_practice_date = (window_end_utc + timedelta(days=1)).astimezone(practice_tz).date()

    existing = _load_active_bookings(
        conn, window_start_utc, window_end_utc, exclude_appointment_id=exclude_appointment_id
    )

    slots: list[tuple[datetime, datetime]] = []
    seen_starts: set[datetime] = set()
    cur_date = start_practice_date
    while cur_date <= end_practice_date:
        day_cfg = weekly.get(cur_date.weekday())
        if day_cfg and int(day_cfg["enabled"]) == 1 and not _is_date_blocked(cur_date, blocked):
            open_t = _parse_hhmm(day_cfg["start_time"])
            close_t = _parse_hhmm(day_cfg["end_time"])
            day_open_local = datetime.combine(cur_date, open_t, tzinfo=practice_tz)
            day_close_local = datetime.combine(cur_date, close_t, tzinfo=practice_tz)

            cursor_local = day_open_local
            while cursor_local + duration <= day_close_local:
                start_utc = cursor_local.astimezone(timezone.utc).replace(microsecond=0)
                end_utc = (cursor_local + duration).astimezone(timezone.utc).replace(microsecond=0)
                if (
                    start_utc not in seen_starts
                    and window_start_utc <= start_utc < window_end_utc
                    and start_utc >= earliest_allowed
                    and start_utc <= latest_allowed
                    and not _overlaps_any(start_utc, end_utc, existing, buffer_delta)
                ):
                    seen_starts.add(start_utc)
                    slots.append((start_utc, end_utc))
                cursor_local += step
        cur_date += timedelta(days=1)

    slots.sort(key=lambda pair: pair[0])
    return slots


def get_month_availability(
    conn: sqlite3.Connection,
    service_id: int,
    year: int,
    month: int,
    client_timezone: str,
    exclude_appointment_id: int | None = None,
) -> dict[str, Any]:
    """Return available slot counts per YYYY-MM-DD date in client's timezone for a month."""
    service = conn.execute(
        "SELECT * FROM services WHERE id = ? AND active = 1", (service_id,)
    ).fetchone()
    if not service:
        raise SchedulingError("Selected therapy service was not found.", 404)

    client_tz = ZoneInfo(client_timezone)
    days_in_month = calendar.monthrange(year, month)[1]
    month_start_local = datetime(year, month, 1, 0, 0, tzinfo=client_tz)
    month_end_local = datetime(year, month, days_in_month, 23, 59, 59, tzinfo=client_tz) + timedelta(
        seconds=1
    )

    slots = compute_slots_for_utc_window(
        conn,
        dict(service),
        month_start_local.astimezone(timezone.utc),
        month_end_local.astimezone(timezone.utc),
        exclude_appointment_id=exclude_appointment_id,
    )

    counts: dict[str, int] = {}
    for start_utc, _ in slots:
        day_str = start_utc.astimezone(client_tz).date().isoformat()
        counts[day_str] = counts.get(day_str, 0) + 1

    return {
        "month": f"{year:04d}-{month:02d}",
        "timezone": client_timezone,
        "serviceId": service_id,
        "availableDays": counts,
    }


def get_day_slots(
    conn: sqlite3.Connection,
    service_id: int,
    target_date: date,
    client_timezone: str,
    exclude_appointment_id: int | None = None,
) -> dict[str, Any]:
    """Return all open time slots for a single calendar date in client's timezone."""
    service = conn.execute(
        "SELECT * FROM services WHERE id = ? AND active = 1", (service_id,)
    ).fetchone()
    if not service:
        raise SchedulingError("Selected therapy service was not found.", 404)

    client_tz = ZoneInfo(client_timezone)
    day_start_local = datetime.combine(target_date, dt_time(0, 0), tzinfo=client_tz)
    day_end_local = day_start_local + timedelta(days=1)

    slots = compute_slots_for_utc_window(
        conn,
        dict(service),
        day_start_local.astimezone(timezone.utc),
        day_end_local.astimezone(timezone.utc),
        exclude_appointment_id=exclude_appointment_id,
    )

    formatted: list[dict[str, str]] = []
    for start_utc, end_utc in slots:
        local_start = start_utc.astimezone(client_tz)
        local_end = end_utc.astimezone(client_tz)
        hour = local_start.hour
        period = "morning" if hour < 12 else ("afternoon" if hour < 17 else "evening")
        formatted.append(
            {
                "startUtc": start_utc.isoformat(),
                "endUtc": end_utc.isoformat(),
                "localLabel": local_start.strftime("%-I:%M %p"),
                "localEndLabel": local_end.strftime("%-I:%M %p"),
                "localDate": local_start.date().isoformat(),
                "period": period,
            }
        )

    return {
        "date": target_date.isoformat(),
        "timezone": client_timezone,
        "serviceId": service_id,
        "durationMinutes": int(service["duration_minutes"]),
        "slots": formatted,
    }


def _generate_reference_code(conn: sqlite3.Connection) -> str:
    year = datetime.now(timezone.utc).year
    for _ in range(10):
        suffix = secrets.token_hex(2).upper()
        code = f"NM-{year}-{suffix}"
        if not conn.execute(
            "SELECT 1 FROM appointments WHERE reference_code = ?", (code,)
        ).fetchone():
            return code
    return f"NM-{year}-{secrets.token_hex(4).upper()}"


def book_appointment_atomic(
    conn: sqlite3.Connection,
    *,
    client_user_id: int,
    service_id: int,
    modality: str,
    slot_start_utc_str: str,
    client_timezone: str,
    client_name: str,
    client_email: str,
    client_phone: str,
    pronouns: str,
    intake_notes: str,
) -> dict[str, Any]:
    """Atomically verify availability and create a confirmed therapy appointment.

    Caller must manage the outer transaction (or this method runs BEGIN IMMEDIATE if idle).
    """
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN IMMEDIATE;")
    try:
        service_row = conn.execute(
            "SELECT * FROM services WHERE id = ? AND active = 1", (service_id,)
        ).fetchone()
        if not service_row:
            raise SchedulingError("Selected therapy service is no longer available.", 404)
        service = dict(service_row)

        if modality == "telehealth" and not service["allows_telehealth"]:
            raise SchedulingError("Telehealth is not available for this session type.", 400)
        if modality == "in_person" and not service["allows_in_person"]:
            raise SchedulingError("In-person sessions are not available for this session type.", 400)

        try:
            requested_start = datetime.fromisoformat(slot_start_utc_str)
        except ValueError as exc:
            raise SchedulingError("Invalid appointment time format.", 400) from exc

        if requested_start.tzinfo is None:
            raise SchedulingError("Appointment time must include timezone offset.", 400)
        requested_start = requested_start.astimezone(timezone.utc).replace(microsecond=0)

        # Verify requested slot is genuinely open in the real-time scheduling engine
        valid_slots = compute_slots_for_utc_window(
            conn,
            service,
            requested_start - timedelta(minutes=1),
            requested_start + timedelta(minutes=1),
        )
        matched = next((pair for pair in valid_slots if pair[0] == requested_start), None)
        if not matched:
            raise SchedulingError(
                "This time slot is no longer available. Please choose another open time.", 409
            )

        slot_start_utc, slot_end_utc = matched
        reference_code = _generate_reference_code(conn)
        now_iso = utc_now_iso()

        cursor = conn.execute(
            """
            INSERT INTO appointments (
                reference_code, client_user_id, service_id, modality,
                slot_start_utc, slot_end_utc, client_timezone, status,
                client_name, client_email, client_phone_enc, pronouns,
                intake_notes_enc, practitioner_notes_enc, cancellation_reason,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?, ?, '', '', ?, ?)
            """,
            (
                reference_code,
                client_user_id,
                service_id,
                modality,
                slot_start_utc.isoformat(),
                slot_end_utc.isoformat(),
                client_timezone,
                client_name,
                client_email,
                encrypt_field(client_phone),
                pronouns,
                encrypt_field(intake_notes),
                now_iso,
                now_iso,
            ),
        )
        appt_id = cursor.lastrowid
        if own_tx:
            conn.execute("COMMIT;")
        return {
            "id": appt_id,
            "referenceCode": reference_code,
            "serviceId": service_id,
            "serviceName": service["name"],
            "durationMinutes": int(service["duration_minutes"]),
            "feeDisplay": service["fee_display"],
            "modality": modality,
            "slotStartUtc": slot_start_utc.isoformat(),
            "slotEndUtc": slot_end_utc.isoformat(),
            "clientTimezone": client_timezone,
            "status": "confirmed",
        }
    except sqlite3.IntegrityError as exc:
        if own_tx:
            conn.execute("ROLLBACK;")
        raise SchedulingError(
            "This time slot was just reserved by someone else. Please pick another time.", 409
        ) from exc
    except Exception:
        if own_tx and conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


def reschedule_appointment_atomic(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    actor_user_id: int,
    actor_role: str,
    new_slot_start_utc_str: str,
    new_timezone: str | None = None,
) -> dict[str, Any]:
    """Atomically reschedule an appointment with strict ownership/role check."""
    conn.execute("BEGIN IMMEDIATE;")
    try:
        if actor_role == "practitioner":
            appt = conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
        else:
            appt = conn.execute(
                "SELECT * FROM appointments WHERE id = ? AND client_user_id = ?",
                (appointment_id, actor_user_id),
            ).fetchone()

        if not appt:
            raise SchedulingError("Appointment not found.", 404)
        if appt["status"] not in ("confirmed", "pending"):
            raise SchedulingError("Only active upcoming appointments can be rescheduled.", 400)

        settings = get_scheduling_settings(conn)
        current_start = datetime.fromisoformat(appt["slot_start_utc"])
        now_utc = datetime.now(timezone.utc)
        if actor_role != "practitioner":
            notice_hours = int(settings["cancellation_notice_hours"])
            if current_start - now_utc < timedelta(hours=notice_hours):
                raise SchedulingError(
                    f"Online rescheduling requires at least {notice_hours} hours notice. "
                    "Please contact Nilofer directly if an urgent change is needed.",
                    400,
                )

        service_row = conn.execute(
            "SELECT * FROM services WHERE id = ?", (appt["service_id"],)
        ).fetchone()
        if not service_row:
            raise SchedulingError("Associated therapy service not found.", 404)

        try:
            requested_start = datetime.fromisoformat(new_slot_start_utc_str)
        except ValueError as exc:
            raise SchedulingError("Invalid appointment time format.", 400) from exc
        if requested_start.tzinfo is None:
            raise SchedulingError("Appointment time must include timezone offset.", 400)
        requested_start = requested_start.astimezone(timezone.utc).replace(microsecond=0)

        valid_slots = compute_slots_for_utc_window(
            conn,
            dict(service_row),
            requested_start - timedelta(minutes=1),
            requested_start + timedelta(minutes=1),
            exclude_appointment_id=appointment_id,
        )
        matched = next((pair for pair in valid_slots if pair[0] == requested_start), None)
        if not matched:
            raise SchedulingError("Selected time slot is no longer open.", 409)

        slot_start_utc, slot_end_utc = matched
        tz_to_store = new_timezone or appt["client_timezone"]
        now_iso = utc_now_iso()

        conn.execute(
            """
            UPDATE appointments
            SET slot_start_utc = ?, slot_end_utc = ?, client_timezone = ?, updated_at = ?
            WHERE id = ?
            """,
            (slot_start_utc.isoformat(), slot_end_utc.isoformat(), tz_to_store, now_iso, appointment_id),
        )
        conn.execute("COMMIT;")
        return {
            "id": appointment_id,
            "referenceCode": appt["reference_code"],
            "slotStartUtc": slot_start_utc.isoformat(),
            "slotEndUtc": slot_end_utc.isoformat(),
            "clientTimezone": tz_to_store,
            "status": appt["status"],
        }
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK;")
        raise SchedulingError("That slot was just booked. Please select another time.", 409) from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


def cancel_appointment_atomic(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    actor_user_id: int,
    actor_role: str,
    reason: str = "",
) -> dict[str, Any]:
    """Cancel an appointment and immediately release its time slot."""
    conn.execute("BEGIN IMMEDIATE;")
    try:
        if actor_role == "practitioner":
            appt = conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
        else:
            appt = conn.execute(
                "SELECT * FROM appointments WHERE id = ? AND client_user_id = ?",
                (appointment_id, actor_user_id),
            ).fetchone()

        if not appt:
            raise SchedulingError("Appointment not found.", 404)
        if appt["status"] == "cancelled":
            raise SchedulingError("This appointment is already cancelled.", 400)
        if appt["status"] not in ("confirmed", "pending"):
            raise SchedulingError("Past sessions cannot be cancelled.", 400)

        now_iso = utc_now_iso()
        conn.execute(
            """
            UPDATE appointments
            SET status = 'cancelled', cancellation_reason = ?, updated_at = ?
            WHERE id = ?
            """,
            (reason, now_iso, appointment_id),
        )
        conn.execute("COMMIT;")
        return {
            "id": appointment_id,
            "referenceCode": appt["reference_code"],
            "status": "cancelled",
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


def _ics_escape(value: str) -> str:
    """Escape RFC 5545 text fields to prevent calendar property injection."""
    safe = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    safe = safe.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "")
    return safe


def generate_appointment_ics(conn: sqlite3.Connection, appt: dict[str, Any]) -> str:
    """Generate a standards-compliant RFC 5545 .ics calendar invite."""
    profile = get_profile(conn)
    start_dt = datetime.fromisoformat(appt["slot_start_utc"]).astimezone(timezone.utc)
    end_dt = datetime.fromisoformat(appt["slot_end_utc"]).astimezone(timezone.utc)
    stamp_dt = datetime.now(timezone.utc)

    modality_label = (
        "Private Telehealth Video Session"
        if appt["modality"] == "telehealth"
        else f"In-Person Session ({profile.get('location', 'Nymphaea Mind')})"
    )
    summary = f"Nymphaea Mind: {appt['service_name']} with {profile.get('display_name', 'Nilofer')}"
    description = (
        f"Therapy session with {profile.get('practitioner_name', 'Nilofer Z.')} at Nymphaea Mind.\n"
        f"Reference Code: {appt['reference_code']}\n"
        f"Format: {modality_label}\n"
        "Manage or reschedule anytime inside your Nymphaea Mind Client Portal."
    )

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Nymphaea Mind//Therapy Scheduling//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{_ics_escape(appt['reference_code'])}@nymphaeamind.local",
        f"DTSTAMP:{stamp_dt.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_ics_escape(summary)}",
        f"LOCATION:{_ics_escape(modality_label)}",
        f"DESCRIPTION:{_ics_escape(description)}",
        "STATUS:CONFIRMED",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
    return "\r\n".join(lines)
