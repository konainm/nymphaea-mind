"""Privacy-conscious confirmation & automated reminder service for Nymphaea Mind.

Sends confirmation emails + RFC 5545 `.ics` calendar meeting invites to BOTH:
1. The Client (privacy-conscious: zero clinical intake notes)
2. The Host (booking details + Google Calendar link + Google Meet link + `.ics` invite)

Security & Clinical Privacy Guarantees:
- Client confirmations, reminders, and `.ics` invites NEVER include clinical notes,
  reasons for seeking therapy, or diagnostic language.
- Email dispatch uses STARTTLS / TLS 1.2+ via Python stdlib `smtplib` when SMTP_HOST
  is configured via environment variables (no hardcoded credentials).
- All outbound notifications and scheduled 24h/1h reminders are persisted to
  `notifications_log` with masked recipients and non-clinical previews for auditability.
"""

from __future__ import annotations

import logging
import os
import smtplib
import sqlite3
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Callable
from zoneinfo import ZoneInfo

from backend.database import utc_now_iso
from backend.security import mask_email

logger = logging.getLogger("nymphaea.notifications")

# Optional test hook: fn(to_email, subject, body_text, ics_content, ics_filename) -> bool
_EMAIL_SENDER_FOR_TESTING: Callable[[str, str, str, str, str], bool] | None = None


def set_email_sender_for_testing(
    sender: Callable[[str, str, str, str, str], bool] | None,
) -> None:
    """Inject a mock SMTP sender during unit tests."""
    global _EMAIL_SENDER_FOR_TESTING
    _EMAIL_SENDER_FOR_TESTING = sender


def _format_local_datetime(slot_start_utc: str, client_tz: str) -> str:
    try:
        dt = datetime.fromisoformat(slot_start_utc).astimezone(ZoneInfo(client_tz))
        return dt.strftime("%A, %B %-d, %Y at %-I:%M %p")
    except Exception:
        return slot_start_utc


def _send_smtp_email(
    to_email: str,
    subject: str,
    body_text: str,
    *,
    ics_content: str = "",
    ics_filename: str = "",
) -> bool:
    """Send a plain-text email (with optional .ics invite attachment) over TLS 1.2+."""
    if not to_email:
        return False

    if _EMAIL_SENDER_FOR_TESTING is not None:
        return bool(_EMAIL_SENDER_FOR_TESTING(to_email, subject, body_text, ics_content, ics_filename))

    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        return False

    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip() or user or "no-reply@nymphaeamind.local"

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body_text)

    if ics_content:
        fname = ics_filename or "nymphaea-mind-invite.ics"
        msg.add_attachment(
            ics_content.encode("utf-8"),
            maintype="text",
            subtype="calendar",
            filename=fname,
            params={"method": "PUBLISH", "charset": "UTF-8"},
        )

    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with smtplib.SMTP(host, port, timeout=8) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ctx)
            smtp.ehlo()
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
        return True
    except Exception:
        logger.warning("SMTP dispatch failed; notification retained in local outbox log.")
        return False


def _record_notification(
    conn: sqlite3.Connection,
    *,
    appointment_id: int | None,
    kind: str,
    recipient_email: str,
    subject: str,
    body_preview: str,
    scheduled_for_utc: str,
    status: str,
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO notifications_log (
            appointment_id, kind, recipient_masked, subject, body_preview,
            scheduled_for_utc, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            appointment_id,
            kind,
            mask_email(recipient_email),
            subject[:180],
            body_preview[:1000],
            scheduled_for_utc,
            status,
            now_iso,
        ),
    )
    return {
        "id": int(cur.lastrowid),
        "kind": kind,
        "recipientMasked": mask_email(recipient_email),
        "subject": subject,
        "scheduledForUtc": scheduled_for_utc,
        "status": status,
    }


def dispatch_booking_notifications(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    reference_code: str,
    service_name: str,
    duration_minutes: int,
    fee_display: str,
    slot_start_utc: str,
    client_timezone: str,
    client_name: str,
    client_email: str,
    client_phone: str = "",
    payment_method: str = "",
    payment_reference: str = "",
    status: str,
    payment_status: str,
    session_link: str,
    google_event_link: str = "",
    host_email: str = "",
    ics_content: str = "",
    cancellation_notice_hours: int,
    reminder_opt_in: bool = True,
) -> list[dict[str, Any]]:
    """Send/log confirmation + .ics invite to BOTH client and host, and schedule 24h & 1h reminders."""
    local_str = _format_local_datetime(slot_start_utc, client_timezone)
    is_confirmed = status == "confirmed"
    status_label = "Confirmed" if is_confirmed else "Reserved (Awaiting Payment Confirmation)"
    pay_label = payment_status.replace("_", " ").title()
    ics_filename = f"nymphaea-mind-{reference_code}.ics"

    # 1. Client Confirmation Email (strictly privacy-conscious, zero clinical notes)
    client_subject = (
        f"Nymphaea Mind — Appointment Confirmed ({reference_code})"
        if is_confirmed
        else f"Nymphaea Mind — Slot Reserved, Pending Payment ({reference_code})"
    )

    session_link_line = (
        f"Google Meet Link: {session_link}\n"
        if session_link
        else "Google Meet Link: Your meeting link will be sent as soon as payment is confirmed.\n"
    )
    client_body = (
        f"Hello {client_name},\n\n"
        f"Booking Status: {status_label}\n"
        f"Session: {service_name} ({duration_minutes} min · {fee_display})\n"
        f"Date & Time: {local_str}\n"
        f"Payment Status: {pay_label}\n"
        f"{session_link_line}"
        f"Reference Code: {reference_code}\n\n"
        "A calendar meeting invite (.ics) is attached to this email.\n"
        f"Rescheduling & Cancellation: Please provide at least {cancellation_notice_hours} hours' "
        "advance notice by replying to this email.\n\n"
        "Warm regards,\n"
        "Nymphaea Mind · Nilofer Zafar, MA Psychology (Clinical)"
    )

    client_sent = _send_smtp_email(
        client_email,
        client_subject,
        client_body,
        ics_content=ics_content,
        ics_filename=ics_filename,
    )
    results = [
        _record_notification(
            conn,
            appointment_id=appointment_id,
            kind="client_confirmation",
            recipient_email=client_email,
            subject=client_subject,
            body_preview=client_body,
            scheduled_for_utc=utc_now_iso(),
            status="sent" if client_sent else "queued",
        )
    ]

    # 2. Host Confirmation Email + Meeting Invite
    resolved_host = host_email.strip() or os.getenv("HOST_EMAIL", "").strip()
    if resolved_host:
        host_subject = f"New Nymphaea Mind Booking: {service_name} with {client_name} ({reference_code})"
        host_lines = [
            "A new therapy booking was received through Nymphaea Mind:",
            "",
            f"Reference Code: {reference_code}",
            f"Booking Status: {status_label}",
            f"Session: {service_name} ({duration_minutes} min · {fee_display})",
            f"Date & Time: {local_str}",
            f"Client Name: {client_name}",
            f"Client Email: {client_email}",
        ]
        if client_phone:
            host_lines.append(f"Client Phone: {client_phone}")
        pay_detail = pay_label
        if payment_method:
            pay_detail += f" ({payment_method.upper()})"
        if payment_reference:
            pay_detail += f" · Ref: {payment_reference}"
        host_lines.append(f"Payment: {pay_detail}")
        if session_link:
            host_lines.append(f"Google Meet Link: {session_link}")
        if google_event_link:
            host_lines.append(f"Google Calendar Event: {google_event_link}")
        host_lines.append("")
        host_lines.append("A calendar meeting invite (.ics) is attached to this email.")

        host_body = "\n".join(host_lines)
        host_sent = _send_smtp_email(
            resolved_host,
            host_subject,
            host_body,
            ics_content=ics_content,
            ics_filename=ics_filename,
        )
        # Log safe preview without full client phone/email in notifications_log
        safe_host_preview = (
            f"Host notification for {reference_code}: {service_name} on {local_str} "
            f"(Status: {status_label}, Payment: {pay_label})."
        )
        results.append(
            _record_notification(
                conn,
                appointment_id=appointment_id,
                kind="host_confirmation",
                recipient_email=resolved_host,
                subject=host_subject,
                body_preview=safe_host_preview,
                scheduled_for_utc=utc_now_iso(),
                status="sent" if host_sent else "queued",
            )
        )

    # 3. Privacy-Conscious Automated Reminders (24h & 1h prior)
    if reminder_opt_in:
        start_dt = datetime.fromisoformat(slot_start_utc).astimezone(timezone.utc)
        now_dt = datetime.now(timezone.utc)
        for kind, offset_hours, label in (
            ("reminder_24h", 24, "24 hours"),
            ("reminder_1h", 1, "1 hour"),
        ):
            remind_at = start_dt - timedelta(hours=offset_hours)
            if remind_at > now_dt:
                rem_subject = f"Reminder: Upcoming appointment with Nymphaea Mind ({reference_code})"
                rem_body = (
                    f"Hello {client_name},\n\n"
                    f"This is a gentle reminder that your scheduled appointment ({reference_code}) "
                    f"begins in {label}: {local_str}.\n"
                    + (f"Google Meet Link: {session_link}\n" if session_link else "")
                    + "If you need to reschedule, please reply to your confirmation email."
                )
                results.append(
                    _record_notification(
                        conn,
                        appointment_id=appointment_id,
                        kind=kind,
                        recipient_email=client_email,
                        subject=rem_subject,
                        body_preview=rem_body,
                        scheduled_for_utc=remind_at.replace(microsecond=0).isoformat(),
                        status="scheduled",
                    )
                )

    return results


def cancel_pending_reminders(conn: sqlite3.Connection, appointment_id: int) -> None:
    """Cancel scheduled reminders when an appointment is cancelled or rescheduled."""
    conn.execute(
        """
        UPDATE notifications_log
        SET status = 'cancelled'
        WHERE appointment_id = ? AND status = 'scheduled'
        """,
        (appointment_id,),
    )


def dispatch_reschedule_notification(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    reference_code: str,
    slot_start_utc: str,
    client_timezone: str,
    client_name: str,
    client_email: str,
) -> None:
    cancel_pending_reminders(conn, appointment_id)
    local_str = _format_local_datetime(slot_start_utc, client_timezone)
    subject = f"Nymphaea Mind — Appointment Rescheduled ({reference_code})"
    body = (
        f"Hello {client_name},\n\n"
        f"Your appointment ({reference_code}) has been updated to {local_str}.\n"
        "Your calendar invite and reminders have been updated accordingly."
    )
    sent = _send_smtp_email(client_email, subject, body)
    _record_notification(
        conn,
        appointment_id=appointment_id,
        kind="reschedule",
        recipient_email=client_email,
        subject=subject,
        body_preview=body,
        scheduled_for_utc=utc_now_iso(),
        status="sent" if sent else "queued",
    )


def dispatch_cancellation_notification(
    conn: sqlite3.Connection,
    *,
    appointment_id: int,
    reference_code: str,
    client_name: str,
    client_email: str,
) -> None:
    cancel_pending_reminders(conn, appointment_id)
    subject = f"Nymphaea Mind — Appointment Cancelled ({reference_code})"
    body = (
        f"Hello {client_name},\n\n"
        f"Your appointment ({reference_code}) has been cancelled and the time slot has been released.\n"
        "Whenever you are ready, you can select a new time at /schedule."
    )
    sent = _send_smtp_email(client_email, subject, body)
    _record_notification(
        conn,
        appointment_id=appointment_id,
        kind="cancellation",
        recipient_email=client_email,
        subject=subject,
        body_preview=body,
        scheduled_for_utc=utc_now_iso(),
        status="sent" if sent else "queued",
    )


def dispatch_gpay_payment_submission_alert(
    conn: sqlite3.Connection,
    *,
    payment_code: str,
    service_name: str,
    amount_display: str,
    gpay_transaction_id: str,
    client_name: str,
    client_email: str,
    client_phone: str,
    host_email: str = "",
) -> None:
    """Record & dispatch privacy-conscious GPay payment receipt notifications to client and host."""
    client_subject = f"Nymphaea Mind — GPay Payment Reference Received ({payment_code})"
    client_body = (
        f"Hello {client_name},\n\n"
        f"We have recorded your Google Pay (GPay) payment reference for {service_name} ({amount_display}).\n"
        f"Payment Reference Code: {payment_code}\n"
        f"GPay Transaction ID: {gpay_transaction_id}\n\n"
        "Please select your preferred open time slot on the unlocked Google Calendar schedule. "
        "Your session is finalized once your GPay payment is verified.\n\n"
        "Warm regards,\n"
        "Nymphaea Mind · Nilofer Zafar, MA Psychology (Clinical)"
    )
    client_sent = _send_smtp_email(client_email, client_subject, client_body)
    _record_notification(
        conn,
        appointment_id=None,
        kind="gpay_payment_received",
        recipient_email=client_email,
        subject=client_subject,
        body_preview=client_body,
        scheduled_for_utc=utc_now_iso(),
        status="sent" if client_sent else "queued",
    )

    resolved_host = host_email.strip() or os.getenv("HOST_EMAIL", "").strip()
    if resolved_host:
        host_subject = f"New GPay Payment Submitted: {service_name} · {client_name} ({payment_code})"
        host_body = (
            "A client submitted a Google Pay (GPay) payment reference to unlock Google Calendar booking:\n\n"
            f"Payment Code: {payment_code}\n"
            f"Session: {service_name} ({amount_display})\n"
            f"GPay Transaction / UTR ID: {gpay_transaction_id}\n"
            f"Client Name: {client_name}\n"
            f"Client Email: {client_email}\n"
            f"Client Phone: {client_phone}\n\n"
            "Verify receipt of this GPay Transaction ID to confirm their Google Calendar appointment."
        )
        host_sent = _send_smtp_email(resolved_host, host_subject, host_body)
        safe_preview = (
            f"Host GPay payment alert for {payment_code}: {service_name} ({amount_display}), "
            f"GPay ref {gpay_transaction_id}."
        )
        _record_notification(
            conn,
            appointment_id=None,
            kind="host_gpay_alert",
            recipient_email=resolved_host,
            subject=host_subject,
            body_preview=safe_preview,
            scheduled_for_utc=utc_now_iso(),
            status="sent" if host_sent else "queued",
        )
