"""Timezone-aware scheduling engine & atomic appointment booking for Nymphaea Mind.

Option B Google Calendar Architecture:
- Availability reads live busy intervals from Google Calendar FreeBusy API and merges them
  with local SQLite active bookings (confirmed + pending holds).
- Confirmed bookings create a privacy-conscious event on Nilofer's Google Calendar with
  auto-generated Google Meet conference link.
- Rescheduling and cancellations automatically patch/delete the synced Google Calendar event
  and update scheduled privacy-conscious reminders.
- Network calls to Google Calendar always occur outside SQLite write transactions.
"""

from __future__ import annotations

import calendar
import secrets
import sqlite3
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from backend.calendar_sync import (
    get_synced_availability,
    trigger_background_sync,
)
from backend.database import (
    get_blocked_dates,
    get_profile,
    get_scheduling_settings,
    get_weekly_availability,
    utc_now_iso,
)
from backend.google_calendar import (
    create_calendar_event,
    delete_calendar_event,
    get_calendar_settings,
    update_calendar_event,
)
from backend.notifications import (
    dispatch_booking_notifications,
    dispatch_cancellation_notification,
    dispatch_reschedule_notification,
)
from backend.security import decrypt_field, encrypt_field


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
    external_busy: list[tuple[datetime, datetime]] | None = None,
    synced_availability: dict[str, Any] | None = None,
) -> list[tuple[datetime, datetime]]:
    """Generate all available (start_utc, end_utc) pairs within a UTC window.

    When Google Calendar availability windows are active (`useCalendarWindows=True`),
    slots are generated strictly from those synced Google Calendar windows minus busy
    blocks and local bookings. Otherwise falls back to weekly hours minus busy blocks.
    """
    settings = get_scheduling_settings(conn)
    practice_tz = ZoneInfo(settings["timezone"])
    blocked = get_blocked_dates(conn)

    duration = timedelta(minutes=int(service["duration_minutes"]))
    buffer_delta = timedelta(minutes=int(settings["buffer_minutes"]))
    step_minutes = int(settings.get("slot_interval_minutes", 30))
    if int(service["duration_minutes"]) <= 20:
        step_minutes = min(step_minutes, 15)
    step = timedelta(minutes=step_minutes)

    now = now_utc or datetime.now(timezone.utc)
    earliest_allowed = now + timedelta(hours=int(settings["min_notice_hours"]))
    latest_allowed = now + timedelta(days=int(settings["max_advance_days"]))

    existing = _load_active_bookings(
        conn, window_start_utc, window_end_utc, exclude_appointment_id=exclude_appointment_id
    )
    if synced_availability is None:
        synced_availability = get_synced_availability(
            conn,
            window_start_utc,
            window_end_utc,
            now_utc=now,
        )

    use_calendar_windows = bool(synced_availability.get("useCalendarWindows"))
    effective_busy = (
        external_busy
        if external_busy is not None
        else list(synced_availability.get("busy") or [])
    )
    zero_buf = timedelta(0)

    slots: list[tuple[datetime, datetime]] = []
    seen_starts: set[datetime] = set()

    if use_calendar_windows:
        for win_start_utc, win_end_utc in synced_availability.get("windows") or []:
            cursor_local = win_start_utc.astimezone(practice_tz).replace(second=0, microsecond=0)
            close_local = win_end_utc.astimezone(practice_tz).replace(second=0, microsecond=0)
            while cursor_local + duration <= close_local:
                cand_date = cursor_local.date()
                start_utc = cursor_local.astimezone(timezone.utc).replace(microsecond=0)
                end_utc = (cursor_local + duration).astimezone(timezone.utc).replace(microsecond=0)
                if (
                    not _is_date_blocked(cand_date, blocked)
                    and start_utc not in seen_starts
                    and window_start_utc <= start_utc < window_end_utc
                    and start_utc >= earliest_allowed
                    and start_utc <= latest_allowed
                    and not _overlaps_any(start_utc, end_utc, existing, buffer_delta)
                    and not _overlaps_any(start_utc, end_utc, effective_busy, zero_buf)
                ):
                    seen_starts.add(start_utc)
                    slots.append((start_utc, end_utc))
                cursor_local += step
    else:
        weekly = {row["day_of_week"]: row for row in get_weekly_availability(conn)}
        start_practice_date = (window_start_utc - timedelta(days=1)).astimezone(practice_tz).date()
        end_practice_date = (window_end_utc + timedelta(days=1)).astimezone(practice_tz).date()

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
                        and not _overlaps_any(start_utc, end_utc, effective_busy, zero_buf)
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

    win_start_utc = month_start_local.astimezone(timezone.utc)
    win_end_utc = month_end_local.astimezone(timezone.utc)
    synced = get_synced_availability(conn, win_start_utc, win_end_utc)
    slots = compute_slots_for_utc_window(
        conn,
        dict(service),
        win_start_utc,
        win_end_utc,
        exclude_appointment_id=exclude_appointment_id,
        synced_availability=synced,
    )

    counts: dict[str, int] = {}
    for start_utc, _ in slots:
        day_str = start_utc.astimezone(client_tz).date().isoformat()
        counts[day_str] = counts.get(day_str, 0) + 1

    cal_cfg = get_calendar_settings(conn)
    return {
        "month": f"{year:04d}-{month:02d}",
        "timezone": client_timezone,
        "serviceId": service_id,
        "availableDays": counts,
        "googleCalendarSynced": cal_cfg["availabilitySynced"],
        "availabilitySource": synced["source"],
        "lastSyncAt": synced["lastSyncAt"],
        "pollIntervalSeconds": cal_cfg["pollIntervalSeconds"],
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

    win_start_utc = day_start_local.astimezone(timezone.utc)
    win_end_utc = day_end_local.astimezone(timezone.utc)
    synced = get_synced_availability(conn, win_start_utc, win_end_utc)
    slots = compute_slots_for_utc_window(
        conn,
        dict(service),
        win_start_utc,
        win_end_utc,
        exclude_appointment_id=exclude_appointment_id,
        synced_availability=synced,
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

    cal_cfg = get_calendar_settings(conn)
    return {
        "date": target_date.isoformat(),
        "timezone": client_timezone,
        "serviceId": service_id,
        "durationMinutes": int(service["duration_minutes"]),
        "slots": formatted,
        "googleCalendarSynced": cal_cfg["availabilitySynced"],
        "availabilitySource": synced["source"],
        "lastSyncAt": synced["lastSyncAt"],
        "pollIntervalSeconds": cal_cfg["pollIntervalSeconds"],
    }


def get_next_available_slot(
    conn: sqlite3.Connection,
    service_id: int,
    client_timezone: str,
) -> dict[str, Any]:
    """Return the earliest open slot within max_advance_days using live synced availability."""
    service = conn.execute(
        "SELECT * FROM services WHERE id = ? AND active = 1", (service_id,)
    ).fetchone()
    if not service:
        raise SchedulingError("Selected therapy service was not found.", 404)

    settings = get_scheduling_settings(conn)
    max_days = max(7, int(settings.get("max_advance_days", 60)))
    now = datetime.now(timezone.utc)
    win_end = now + timedelta(days=max_days + 1)

    synced = get_synced_availability(conn, now, win_end, now_utc=now)
    slots = compute_slots_for_utc_window(
        conn,
        dict(service),
        now,
        win_end,
        now_utc=now,
        synced_availability=synced,
    )

    cal_cfg = get_calendar_settings(conn)
    client_tz = ZoneInfo(client_timezone)
    next_slot = None
    if slots:
        start_utc, end_utc = slots[0]
        local_start = start_utc.astimezone(client_tz)
        local_end = end_utc.astimezone(client_tz)
        next_slot = {
            "startUtc": start_utc.isoformat(),
            "endUtc": end_utc.isoformat(),
            "localDate": local_start.date().isoformat(),
            "localLabel": local_start.strftime("%-I:%M %p"),
            "localEndLabel": local_end.strftime("%-I:%M %p"),
        }

    return {
        "serviceId": service_id,
        "timezone": client_timezone,
        "nextSlot": next_slot,
        "googleCalendarSynced": cal_cfg["availabilitySynced"],
        "availabilitySource": synced["source"],
        "lastSyncAt": synced["lastSyncAt"],
        "pollIntervalSeconds": cal_cfg["pollIntervalSeconds"],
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


def finalize_booking_external_sync(
    conn: sqlite3.Connection,
    appointment: dict[str, Any],
    *,
    client_name: str,
    client_email: str,
    client_phone: str = "",
    reminder_opt_in: bool = True,
) -> dict[str, Any]:
    """Post-commit hook: sync confirmed appointments to Google Calendar and dispatch client + host invites.

    Must be called AFTER the SQLite booking transaction commits so external HTTP calls
    never hold a database write lock.
    """
    profile = get_profile(conn)
    settings = get_scheduling_settings(conn)
    cal_cfg = get_calendar_settings(conn)

    google_event_id = appointment.get("googleEventId", "")
    google_event_link = appointment.get("googleEventLink", "")
    google_sync_status = appointment.get("googleSyncStatus", "not_configured")
    session_link = appointment.get("sessionLink", "")

    if appointment["status"] == "confirmed":
        sync_res = create_calendar_event(
            conn,
            reference_code=appointment["referenceCode"],
            service_name=appointment["serviceName"],
            duration_minutes=int(appointment["durationMinutes"]),
            fee_display=appointment.get("feeDisplay", ""),
            modality=appointment["modality"],
            slot_start_utc=appointment["slotStartUtc"],
            slot_end_utc=appointment["slotEndUtc"],
            client_name=client_name,
            client_email=client_email,
            client_timezone=appointment["clientTimezone"],
            payment_method=appointment.get("paymentMethod", ""),
            payment_reference=appointment.get("paymentReference", ""),
            payment_status=appointment["paymentStatus"],
            practitioner_name=profile.get("practitioner_name", "Nilofer Zafar"),
            cancellation_notice_hours=int(settings.get("cancellation_notice_hours", 24)),
        )
        google_event_id = sync_res["googleEventId"]
        google_event_link = sync_res["googleEventLink"]
        google_sync_status = sync_res["syncStatus"]
        session_link = sync_res["sessionLink"]
    else:
        google_sync_status = "pending_payment" if cal_cfg["calendarConnected"] else "not_configured"

    ics_content = generate_appointment_ics(
        conn,
        {
            "reference_code": appointment["referenceCode"],
            "service_name": appointment["serviceName"],
            "modality": appointment["modality"],
            "slot_start_utc": appointment["slotStartUtc"],
            "slot_end_utc": appointment["slotEndUtc"],
            "payment_status": appointment["paymentStatus"],
            "status": appointment["status"],
            "session_link": session_link,
        },
    )

    conn.execute("BEGIN IMMEDIATE;")
    try:
        conn.execute(
            """
            UPDATE appointments
            SET google_event_id = ?, google_event_link = ?, google_sync_status = ?,
                session_link = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                google_event_id,
                google_event_link,
                google_sync_status,
                session_link,
                utc_now_iso(),
                appointment["id"],
            ),
        )
        notifs = dispatch_booking_notifications(
            conn,
            appointment_id=appointment["id"],
            reference_code=appointment["referenceCode"],
            service_name=appointment["serviceName"],
            duration_minutes=appointment["durationMinutes"],
            fee_display=appointment["feeDisplay"],
            slot_start_utc=appointment["slotStartUtc"],
            client_timezone=appointment["clientTimezone"],
            client_name=client_name,
            client_email=client_email,
            client_phone=client_phone,
            payment_method=appointment.get("paymentMethod", ""),
            payment_reference=appointment.get("paymentReference", ""),
            status=appointment["status"],
            payment_status=appointment["paymentStatus"],
            session_link=session_link,
            google_event_link=google_event_link,
            host_email=cal_cfg.get("hostEmail", ""),
            ics_content=ics_content,
            cancellation_notice_hours=int(settings.get("cancellation_notice_hours", 24)),
            reminder_opt_in=reminder_opt_in,
        )
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    updated = dict(appointment)
    updated["googleEventId"] = google_event_id
    updated["googleEventLink"] = google_event_link
    updated["googleSyncStatus"] = google_sync_status
    updated["sessionLink"] = session_link
    updated["notifications"] = notifs
    trigger_background_sync()
    return updated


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
    payment_method: str = "",
    payment_reference: str = "",
    payment_confirmed: bool = False,
    confidentiality_accepted: bool = True,
    reminder_opt_in: bool = True,
    external_busy: list[tuple[datetime, datetime]] | None = None,
    synced_availability: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically verify availability and create a therapy appointment (confirmed or pending payment).

    Caller may manage an outer transaction (e.g., book-with-account). External Google Calendar
    sync & notification dispatch should be invoked right after COMMIT via
    `finalize_booking_external_sync`.
    """
    try:
        requested_start = datetime.fromisoformat(slot_start_utc_str)
    except ValueError as exc:
        raise SchedulingError("Invalid appointment time format.", 400) from exc

    if requested_start.tzinfo is None:
        raise SchedulingError("Appointment time must include timezone offset.", 400)
    requested_start = requested_start.astimezone(timezone.utc).replace(microsecond=0)

    # Fetch fresh live Google Calendar availability BEFORE opening SQLite write lock
    if synced_availability is None and not conn.in_transaction:
        synced_availability = get_synced_availability(
            conn,
            requested_start - timedelta(hours=4),
            requested_start + timedelta(hours=6),
            force_refresh=True,
        )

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

        valid_slots = compute_slots_for_utc_window(
            conn,
            service,
            requested_start - timedelta(minutes=1),
            requested_start + timedelta(minutes=1),
            external_busy=external_busy,
            synced_availability=synced_availability,
        )
        matched = next((pair for pair in valid_slots if pair[0] == requested_start), None)
        if not matched:
            raise SchedulingError(
                "This time slot is no longer available. Please choose another open time.", 409
            )

        slot_start_utc, slot_end_utc = matched
        reference_code = _generate_reference_code(conn)
        now_iso = utc_now_iso()

        cal_cfg = get_calendar_settings(conn)
        is_complimentary = "complimentary" in (service["fee_display"] or "").lower()
        has_paid_proof = bool(payment_confirmed or payment_reference.strip())

        if is_complimentary:
            appt_status = "confirmed"
            pay_status = "not_required"
        elif not cal_cfg["confirmOnlyAfterPayment"]:
            appt_status = "confirmed"
            pay_status = "paid" if has_paid_proof else "pending"
        elif has_paid_proof:
            appt_status = "confirmed"
            pay_status = "paid"
        else:
            appt_status = "pending"
            pay_status = "pending"

        cursor = conn.execute(
            """
            INSERT INTO appointments (
                reference_code, client_user_id, service_id, modality,
                slot_start_utc, slot_end_utc, client_timezone, status,
                client_name, client_email, client_phone_enc, pronouns,
                intake_notes_enc, practitioner_notes_enc, cancellation_reason,
                payment_status, payment_method, payment_reference,
                confidentiality_accepted, confidentiality_accepted_at,
                google_event_id, google_event_link, google_sync_status,
                session_link, reminder_opt_in, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?, ?, ?, '', '', 'not_configured', '', ?, ?, ?)
            """,
            (
                reference_code,
                client_user_id,
                service_id,
                modality,
                slot_start_utc.isoformat(),
                slot_end_utc.isoformat(),
                client_timezone,
                appt_status,
                client_name,
                client_email,
                encrypt_field(client_phone),
                pronouns,
                encrypt_field(intake_notes),
                pay_status,
                payment_method,
                payment_reference,
                1 if confidentiality_accepted else 0,
                now_iso if confidentiality_accepted else "",
                1 if reminder_opt_in else 0,
                now_iso,
                now_iso,
            ),
        )
        appt_id = int(cursor.lastrowid)
        if own_tx:
            conn.execute("COMMIT;")

        result = {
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
            "status": appt_status,
            "paymentStatus": pay_status,
            "paymentMethod": payment_method,
            "paymentReference": payment_reference,
            "confidentialityAccepted": bool(confidentiality_accepted),
            "reminderOptIn": bool(reminder_opt_in),
            "googleEventId": "",
            "googleEventLink": "",
            "googleSyncStatus": "not_configured",
            "sessionLink": "",
        }
        if own_tx:
            return finalize_booking_external_sync(
                conn,
                result,
                client_name=client_name,
                client_email=client_email,
                client_phone=client_phone,
                reminder_opt_in=reminder_opt_in,
            )
        return result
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


def confirm_payment_and_sync(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    payment_reference: str = "",
) -> dict[str, Any]:
    """Practitioner marks an appointment paid -> confirms it and syncs to Google Calendar."""
    conn.execute("BEGIN IMMEDIATE;")
    try:
        row = conn.execute(
            """
            SELECT a.*, s.name AS service_name, s.duration_minutes, s.fee_display
            FROM appointments a
            JOIN services s ON s.id = a.service_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        ).fetchone()
        if not row:
            raise SchedulingError("Appointment not found.", 404)
        if row["status"] in ("cancelled", "no_show"):
            raise SchedulingError("Cancelled or no-show appointments cannot be confirmed.", 400)

        new_ref = payment_reference.strip() or row["payment_reference"]
        now_iso = utc_now_iso()
        conn.execute(
            """
            UPDATE appointments
            SET status = 'confirmed', payment_status = 'paid',
                payment_reference = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_ref, now_iso, appointment_id),
        )
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    appt_payload = {
        "id": int(row["id"]),
        "referenceCode": row["reference_code"],
        "serviceId": int(row["service_id"]),
        "serviceName": row["service_name"],
        "durationMinutes": int(row["duration_minutes"]),
        "feeDisplay": row["fee_display"],
        "modality": row["modality"],
        "slotStartUtc": row["slot_start_utc"],
        "slotEndUtc": row["slot_end_utc"],
        "clientTimezone": row["client_timezone"],
        "status": "confirmed",
        "paymentStatus": "paid",
        "paymentMethod": row["payment_method"],
        "paymentReference": new_ref,
        "googleEventId": row["google_event_id"],
        "googleEventLink": row["google_event_link"],
        "googleSyncStatus": row["google_sync_status"],
        "sessionLink": row["session_link"],
    }

    if not row["google_event_id"]:
        return finalize_booking_external_sync(
            conn,
            appt_payload,
            client_name=row["client_name"],
            client_email=row["client_email"],
            client_phone=decrypt_field(row["client_phone_enc"]),
            reminder_opt_in=bool(row["reminder_opt_in"]),
        )
    return appt_payload


def reschedule_appointment_atomic(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    actor_user_id: int,
    actor_role: str,
    new_slot_start_utc_str: str,
    new_timezone: str | None = None,
) -> dict[str, Any]:
    """Atomically reschedule an appointment and sync the new time to Google Calendar."""
    try:
        requested_start = datetime.fromisoformat(new_slot_start_utc_str)
    except ValueError as exc:
        raise SchedulingError("Invalid appointment time format.", 400) from exc
    if requested_start.tzinfo is None:
        raise SchedulingError("Appointment time must include timezone offset.", 400)
    requested_start = requested_start.astimezone(timezone.utc).replace(microsecond=0)

    synced_avail = get_synced_availability(
        conn,
        requested_start - timedelta(hours=4),
        requested_start + timedelta(hours=6),
        force_refresh=True,
    )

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

        valid_slots = compute_slots_for_utc_window(
            conn,
            dict(service_row),
            requested_start - timedelta(minutes=1),
            requested_start + timedelta(minutes=1),
            exclude_appointment_id=appointment_id,
            synced_availability=synced_avail,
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
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK;")
        raise SchedulingError("That slot was just booked. Please select another time.", 409) from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    google_updated = False
    if appt["google_event_id"]:
        google_updated = update_calendar_event(
            conn,
            google_event_id=appt["google_event_id"],
            slot_start_utc=slot_start_utc.isoformat(),
            slot_end_utc=slot_end_utc.isoformat(),
        )

    conn.execute("BEGIN IMMEDIATE;")
    try:
        dispatch_reschedule_notification(
            conn,
            appointment_id=appointment_id,
            reference_code=appt["reference_code"],
            slot_start_utc=slot_start_utc.isoformat(),
            client_timezone=tz_to_store,
            client_name=appt["client_name"],
            client_email=appt["client_email"],
        )
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    trigger_background_sync()
    return {
        "id": appointment_id,
        "referenceCode": appt["reference_code"],
        "slotStartUtc": slot_start_utc.isoformat(),
        "slotEndUtc": slot_end_utc.isoformat(),
        "clientTimezone": tz_to_store,
        "status": appt["status"],
        "googleEventUpdated": google_updated,
    }


def cancel_appointment_atomic(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    actor_user_id: int,
    actor_role: str,
    reason: str = "",
) -> dict[str, Any]:
    """Cancel an appointment, release its slot, and delete any synced Google Calendar event."""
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
            SET status = 'cancelled', cancellation_reason = ?,
                google_sync_status = CASE WHEN google_event_id != '' THEN 'cancelled' ELSE google_sync_status END,
                updated_at = ?
            WHERE id = ?
            """,
            (reason, now_iso, appointment_id),
        )
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    google_deleted = False
    if appt["google_event_id"]:
        google_deleted = delete_calendar_event(conn, google_event_id=appt["google_event_id"])

    conn.execute("BEGIN IMMEDIATE;")
    try:
        dispatch_cancellation_notification(
            conn,
            appointment_id=appointment_id,
            reference_code=appt["reference_code"],
            client_name=appt["client_name"],
            client_email=appt["client_email"],
        )
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise

    trigger_background_sync()
    return {
        "id": appointment_id,
        "referenceCode": appt["reference_code"],
        "status": "cancelled",
        "googleEventDeleted": google_deleted,
    }


def _ics_escape(value: str) -> str:
    """Escape RFC 5545 text fields to prevent calendar property injection."""
    safe = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    safe = safe.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "")
    return safe


def generate_appointment_ics(conn: sqlite3.Connection, appt: dict[str, Any]) -> str:
    """Generate a privacy-conscious RFC 5545 .ics calendar invite (zero clinical notes)."""
    profile = get_profile(conn)
    start_dt = datetime.fromisoformat(appt["slot_start_utc"]).astimezone(timezone.utc)
    end_dt = datetime.fromisoformat(appt["slot_end_utc"]).astimezone(timezone.utc)
    stamp_dt = datetime.now(timezone.utc)

    session_link = appt.get("session_link") or ""
    modality_label = (
        session_link
        if (appt["modality"] == "telehealth" and session_link)
        else (
            "Private Telehealth Video Session (Google Meet)"
            if appt["modality"] == "telehealth"
            else f"In-Person Session ({profile.get('location', 'Nymphaea Mind')})"
        )
    )
    summary = f"Nymphaea Mind: {appt['service_name']} with {profile.get('display_name', 'Nilofer')}"
    desc_lines = [
        f"Appointment with {profile.get('practitioner_name', 'Nilofer Zafar')} at Nymphaea Mind.",
        f"Reference Code: {appt['reference_code']}",
        f"Format: {modality_label}",
        f"Payment Status: {str(appt.get('payment_status', 'pending')).replace('_', ' ').title()}",
    ]
    if session_link:
        desc_lines.append(f"Session Link: {session_link}")
    desc_lines.append("Manage or reschedule anytime inside your Nymphaea Mind Client Portal.")
    description = "\n".join(desc_lines)

    ics_status = "CONFIRMED" if appt.get("status") == "confirmed" else "TENTATIVE"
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
        f"STATUS:{ics_status}",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
    return "\r\n".join(lines)
