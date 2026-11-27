#!/usr/bin/env python3
"""Nymphaea Mind — Private Therapy Practice & Full Scheduling Server (Option B Google Calendar).

Runs on 127.0.0.1 (never 0.0.0.0 by default) using Python 3.12 standard library + cryptography.
Enforces strict security controls:
- Strict CSP (zero unsafe-inline / unsafe-eval), X-Frame-Options: DENY, X-Content-Type-Options: nosniff,
  Permissions-Policy, Referrer-Policy, Cache-Control: no-store on all APIs.
- HTTP method allow-list: GET, POST, HEAD, OPTIONS only (PUT/DELETE/TRACE/PATCH rejected with 405).
- Same-origin CORS validation (no wildcard origins).
- Sliding-window per-IP rate limiting on every API endpoint.
- Memory-hard scrypt password hashing + HttpOnly SameSite=Lax sessions + CSRF token verification.
- Strict RBAC for /api/practitioner/* and resource ownership checks on /api/client/*.
- AES-256-GCM encryption at rest for sensitive intake notes, phone numbers, clinical notes,
  custom time requests, and practitioner Google Calendar credentials.
- Strict realpath directory-boundary static file serving preventing path traversal.
"""

from __future__ import annotations

import argparse
import getpass
import hmac
import json
import logging
import mimetypes
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.calendar_sync import (
    get_synced_availability,
    start_sync_poller,
    stop_sync_poller,
    sync_calendar_now,
    trigger_background_sync,
)
from backend.database import (
    get_blocked_dates,
    get_connection,
    get_profile,
    get_scheduling_settings,
    get_services,
    get_weekly_availability,
    init_db,
    practitioner_exists,
    utc_now_iso,
)
from backend.google_calendar import (
    DEFAULT_APPOINTMENT_SCHEDULE_URL,
    DEFAULT_AVAILABILITY_KEYWORD,
    GOOGLE_CALENDAR_SCOPE,
    VALID_AVAILABILITY_MODES,
    exchange_oauth_auth_code,
    get_calendar_settings,
    save_calendar_settings,
    test_calendar_connection,
    validate_google_ical_url,
)
from backend.notifications import dispatch_gpay_payment_submission_alert
from backend.scheduling import (
    SchedulingError,
    book_appointment_atomic,
    cancel_appointment_atomic,
    confirm_payment_and_sync,
    finalize_booking_external_sync,
    generate_appointment_ics,
    get_day_slots,
    get_month_availability,
    get_next_available_slot,
    reschedule_appointment_atomic,
)
from backend.security import (
    RateLimiter,
    csrf_cookie_name,
    decrypt_field,
    encrypt_field,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    is_https_mode,
    mask_email,
    mask_phone,
    session_cookie_name,
    validate_email,
    validate_https_url,
    validate_iso_date,
    validate_month_str,
    validate_name,
    validate_password_strength,
    validate_phone,
    validate_text,
    validate_time_hhmm,
    validate_timezone,
    verify_password,
    verify_signed_csrf_token,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nymphaea.server")

ROOT_DIR = Path(__file__).resolve().parent
STATIC_ALLOWED_DIRS = frozenset({"assets", "css", "js"})
STATIC_ALLOWED_ROOT_FILES = frozenset({"index.html", "404.html", "robots.txt"})
STATIC_ALLOWED_EXTENSIONS = frozenset(
    {".html", ".css", ".js", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".txt", ".ico"}
)
SPA_ROUTES = frozenset(
    {"/", "/about", "/schedule", "/my-sessions", "/mindfulness", "/practitioner"}
)

MAX_JSON_BODY_BYTES = 64 * 1024  # 64 KB
SESSION_IDLE_TIMEOUT_SECONDS = 30 * 60  # 30 minutes
SESSION_ABSOLUTE_LIFETIME_SECONDS = 8 * 60 * 60  # 8 hours

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-src https://calendar.google.com; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none';"
)

RATE_LIMITER = RateLimiter()


def _format_cookie(
    name: str,
    value: str,
    *,
    http_only: bool = True,
    max_age: int | None = None,
) -> str:
    parts = [f"{name}={value}", "Path=/", "SameSite=Lax"]
    if http_only:
        parts.append("HttpOnly")
    if is_https_mode():
        parts.append("Secure")
    if max_age is not None:
        parts.append(f"Max-Age={max_age}")
    return "; ".join(parts)


def _create_session(conn: sqlite3.Connection, user_id: int) -> tuple[str, str]:
    """Create a fresh session in SQLite storing only the SHA-256 hash of the session token."""
    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)
    csrf_token = generate_csrf_token()
    now = int(time.time())
    expires_at = now + SESSION_ABSOLUTE_LIFETIME_SECONDS
    conn.execute(
        """
        INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at, last_seen_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (token_hash, user_id, csrf_token, expires_at, now, now),
    )
    return raw_token, csrf_token


def _invalidate_user_sessions(conn: sqlite3.Connection, user_id: int) -> None:
    """Invalidate ALL active sessions for a user on logout or deactivation."""
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def _serialize_appointment_for_client(row: sqlite3.Row) -> dict[str, Any]:
    phone = decrypt_field(row["client_phone_enc"])
    intake_notes = decrypt_field(row["intake_notes_enc"])
    return {
        "id": row["id"],
        "referenceCode": row["reference_code"],
        "serviceId": row["service_id"],
        "serviceName": row["service_name"],
        "durationMinutes": row["duration_minutes"],
        "feeDisplay": row["fee_display"],
        "modality": row["modality"],
        "slotStartUtc": row["slot_start_utc"],
        "slotEndUtc": row["slot_end_utc"],
        "clientTimezone": row["client_timezone"],
        "status": row["status"],
        "paymentStatus": row["payment_status"],
        "paymentMethod": row["payment_method"],
        "paymentReference": row["payment_reference"],
        "confidentialityAccepted": bool(row["confidentiality_accepted"]),
        "googleEventId": row["google_event_id"],
        "googleEventLink": row["google_event_link"],
        "googleSyncStatus": row["google_sync_status"],
        "sessionLink": row["session_link"],
        "reminderOptIn": bool(row["reminder_opt_in"]),
        "clientName": row["client_name"],
        "clientEmailMasked": mask_email(row["client_email"]),
        "clientPhoneMasked": mask_phone(phone),
        "pronouns": row["pronouns"],
        "intakeNotes": intake_notes,
        "cancellationReason": row["cancellation_reason"],
        "createdAt": row["created_at"],
    }


def _serialize_appointment_for_practitioner(row: sqlite3.Row) -> dict[str, Any]:
    phone = decrypt_field(row["client_phone_enc"])
    intake_notes = decrypt_field(row["intake_notes_enc"])
    practitioner_notes = decrypt_field(row["practitioner_notes_enc"])
    return {
        "id": row["id"],
        "referenceCode": row["reference_code"],
        "serviceId": row["service_id"],
        "serviceName": row["service_name"],
        "durationMinutes": row["duration_minutes"],
        "feeDisplay": row["fee_display"],
        "modality": row["modality"],
        "slotStartUtc": row["slot_start_utc"],
        "slotEndUtc": row["slot_end_utc"],
        "clientTimezone": row["client_timezone"],
        "status": row["status"],
        "paymentStatus": row["payment_status"],
        "paymentMethod": row["payment_method"],
        "paymentReference": row["payment_reference"],
        "confidentialityAccepted": bool(row["confidentiality_accepted"]),
        "confidentialityAcceptedAt": row["confidentiality_accepted_at"],
        "googleEventId": row["google_event_id"],
        "googleEventLink": row["google_event_link"],
        "googleSyncStatus": row["google_sync_status"],
        "sessionLink": row["session_link"],
        "reminderOptIn": bool(row["reminder_opt_in"]),
        "clientName": row["client_name"],
        "clientEmail": row["client_email"],
        "clientEmailMasked": mask_email(row["client_email"]),
        "clientPhone": phone,
        "clientPhoneMasked": mask_phone(phone),
        "pronouns": row["pronouns"],
        "intakeNotes": intake_notes,
        "practitionerNotes": practitioner_notes,
        "cancellationReason": row["cancellation_reason"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _serialize_time_request_for_practitioner(row: sqlite3.Row) -> dict[str, Any]:
    phone = decrypt_field(row["phone_enc"])
    reason = decrypt_field(row["reason_enc"])
    return {
        "id": row["id"],
        "serviceId": row["service_id"],
        "serviceName": row["service_name"] or "General Session",
        "fullName": row["full_name"],
        "email": row["email"],
        "emailMasked": mask_email(row["email"]),
        "phone": phone,
        "phoneMasked": mask_phone(phone),
        "clientTimezone": row["client_timezone"],
        "preferredWindows": row["preferred_windows"],
        "reason": reason,
        "status": row["status"],
        "practitionerReply": row["practitioner_reply"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


class NymphaeaHandler(BaseHTTPRequestHandler):
    server_version = "NymphaeaMind/2.0"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        logger.info("%s - %s", self.client_address[0], format % args)

    # ---- HTTP Method Allow-List (GET, POST, HEAD, OPTIONS only) ----

    def do_GET(self) -> None:
        self._handle_request("GET")

    def do_HEAD(self) -> None:
        self._handle_request("HEAD")

    def do_POST(self) -> None:
        self._handle_request("POST")

    def do_OPTIONS(self) -> None:
        if not self._check_origin():
            self._send_json({"error": "Cross-origin request denied."}, 403)
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_security_headers(is_api=True)
        self.send_header("Allow", "GET, POST, HEAD, OPTIONS")
        self.end_headers()

    def _reject_disallowed_method(self) -> None:
        self._send_json(
            {"error": "HTTP method not allowed."},
            HTTPStatus.METHOD_NOT_ALLOWED,
            extra_headers={"Allow": "GET, POST, HEAD, OPTIONS"},
        )

    def do_PUT(self) -> None:
        self._reject_disallowed_method()

    def do_DELETE(self) -> None:
        self._reject_disallowed_method()

    def do_PATCH(self) -> None:
        self._reject_disallowed_method()

    def do_TRACE(self) -> None:
        self._reject_disallowed_method()

    # ---- Security & Response Helpers ----

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "unknown"

    def _parse_cookies(self) -> dict[str, str]:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return {}
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return {}
        return {k: morsel.value for k, morsel in jar.items()}

    def _check_origin(self) -> bool:
        """Enforce strict same-origin policy (no wildcard CORS)."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https"):
            return False
        return parsed.netloc == host

    def _send_security_headers(self, *, is_api: bool = False) -> None:
        self.send_header("Content-Security-Policy", CSP_POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        if is_https_mode():
            self.send_header(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if is_api:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Pragma", "no-cache")

    def _send_json(
        self,
        payload: dict[str, Any],
        status: int = 200,
        *,
        cookies: list[str] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_security_headers(is_api=True)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookies:
            for c in cookies:
                self.send_header("Set-Cookie", c)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any] | None:
        ctype = self.headers.get("Content-Type", "")
        if "application/json" not in ctype.lower():
            self._send_json({"error": "Content-Type must be application/json."}, 415)
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length header."}, 400)
            return None
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            self._send_json({"error": "Request body exceeds size limit."}, 413)
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"error": "Malformed JSON payload."}, 400)
            return None
        if not isinstance(data, dict):
            self._send_json({"error": "JSON payload must be an object."}, 400)
            return None
        return data

    def _load_session(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
        """Resolve and validate the current authenticated session from HttpOnly cookie."""
        cookies = self._parse_cookies()
        raw_token = cookies.get(session_cookie_name(), "")
        if not raw_token:
            return None

        token_hash = hash_session_token(raw_token)
        row = conn.execute(
            """
            SELECT s.token_hash, s.user_id, s.csrf_token, s.expires_at, s.last_seen_at,
                   u.email, u.full_name, u.role, u.active
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if not row:
            return None

        now = int(time.time())
        if (
            not row["active"]
            or now >= int(row["expires_at"])
            or (now - int(row["last_seen_at"])) > SESSION_IDLE_TIMEOUT_SECONDS
        ):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None

        conn.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, token_hash)
        )
        return dict(row)

    def _verify_csrf(self, session: dict[str, Any] | None) -> bool:
        """Verify CSRF token on every state-changing POST request."""
        header_token = (self.headers.get("X-CSRF-Token") or "").strip()
        cookie_token = self._parse_cookies().get(csrf_cookie_name(), "").strip()
        if not header_token or not cookie_token:
            return False
        if not hmac.compare_digest(header_token, cookie_token):
            return False
        if session is not None:
            return hmac.compare_digest(header_token, session["csrf_token"])
        return verify_signed_csrf_token(header_token)

    def _check_rate_limit(self, bucket: str, limit: int, window: int) -> bool:
        allowed, retry_after = RATE_LIMITER.allow(bucket, self._client_ip(), limit, window)
        if not allowed:
            self._send_json(
                {"error": "Too many requests. Please pause briefly and try again."},
                429,
                extra_headers={"Retry-After": str(retry_after)},
            )
            return False
        return True

    # ---- Main Router ----

    def _handle_request(self, method: str) -> None:
        if not self._check_origin():
            self._send_json({"error": "Cross-origin request denied."}, 403)
            return

        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path.startswith("/api/"):
            self._route_api(method, path, query)
        else:
            if method not in ("GET", "HEAD"):
                self._reject_disallowed_method()
                return
            self._serve_static_or_spa(path)

    # ---- Static File & SPA Routing (Path Traversal Hardened) ----

    def _serve_file(self, file_path: Path, status: int = 200) -> None:
        try:
            resolved = file_path.resolve(strict=True)
            root_resolved = ROOT_DIR.resolve(strict=True)
        except OSError:
            self._serve_404()
            return

        if not str(resolved).startswith(str(root_resolved) + os.sep):
            self._send_json({"error": "Forbidden"}, 403)
            return
        if resolved.suffix.lower() not in STATIC_ALLOWED_EXTENSIONS:
            self._serve_404()
            return

        content_type, _ = mimetypes.guess_type(str(resolved))
        if resolved.suffix.lower() == ".js":
            content_type = "application/javascript; charset=utf-8"
        elif resolved.suffix.lower() == ".css":
            content_type = "text/css; charset=utf-8"
        elif resolved.suffix.lower() == ".html":
            content_type = "text/html; charset=utf-8"
        elif not content_type:
            content_type = "application/octet-stream"

        data = resolved.read_bytes()
        self.send_response(status)
        self._send_security_headers(is_api=False)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _serve_404(self) -> None:
        not_found = ROOT_DIR / "404.html"
        if not_found.exists():
            self._serve_file(not_found, status=404)
        else:
            self._send_json({"error": "Not found"}, 404)

    def _serve_static_or_spa(self, raw_path: str) -> None:
        if "\\" in raw_path or "\x00" in raw_path or ".." in raw_path:
            self._send_json({"error": "Invalid path."}, 400)
            return

        clean = raw_path.rstrip("/") or "/"
        if clean in SPA_ROUTES:
            self._serve_file(ROOT_DIR / "index.html", status=200)
            return

        rel = raw_path.lstrip("/")
        parts = Path(rel).parts
        if not parts:
            self._serve_file(ROOT_DIR / "index.html", status=200)
            return

        if len(parts) == 1 and parts[0] in STATIC_ALLOWED_ROOT_FILES:
            self._serve_file(ROOT_DIR / parts[0], status=200)
            return

        if len(parts) == 2 and parts[0] in STATIC_ALLOWED_DIRS:
            safe_name = os.path.basename(parts[1])
            if safe_name != parts[1] or safe_name.startswith("."):
                self._serve_404()
                return
            self._serve_file(ROOT_DIR / parts[0] / safe_name, status=200)
            return

        if len(parts) == 3 and parts[0] == "js" and parts[1] == "views":
            safe_name = os.path.basename(parts[2])
            if safe_name != parts[2] or safe_name.startswith("."):
                self._serve_404()
                return
            self._serve_file(ROOT_DIR / "js" / "views" / safe_name, status=200)
            return

        self._serve_404()

    # ---- API Endpoints ----

    def _route_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        is_auth_path = path.startswith("/api/auth/") and method == "POST"
        if is_auth_path:
            if not self._check_rate_limit("auth_post", 20, 60):
                return
        elif method == "POST":
            if not self._check_rate_limit("api_post", 45, 60):
                return
        else:
            if not self._check_rate_limit("api_get", 120, 60):
                return

        conn = get_connection()
        try:
            session = self._load_session(conn)

            # Enforce CSRF on ALL state-changing API POST requests
            if method == "POST":
                if not self._verify_csrf(session):
                    self._send_json(
                        {"error": "Security verification failed (CSRF token missing or expired). Please refresh and try again."},
                        403,
                    )
                    return

            # ---- Public Read-Only Practice & Availability Endpoints ----
            # TODO(security): Practice overview, service catalog, and open non-PII slot timestamps
            # are intentionally public so prospective therapy clients can explore Nilofer's practice
            # and see open appointment times prior to signing in. All booking mutations, PII access,
            # client session management, and practitioner portal endpoints strictly require
            # authenticated sessions + CSRF + RBAC/ownership checks.

            if method == "GET" and path == "/api/health":
                self._send_json({"status": "ok", "service": "nymphaea-mind"})
                return

            if method == "GET" and path == "/api/auth/csrf":
                self._api_auth_csrf(conn, session)
                return

            if method == "GET" and path == "/api/practice":
                self._api_get_practice(conn)
                return

            if method == "GET" and path == "/api/availability/month":
                self._api_availability_month(conn, query, session)
                return

            if method == "GET" and path == "/api/availability/day":
                self._api_availability_day(conn, query, session)
                return

            if method == "GET" and path == "/api/availability/next":
                self._api_availability_next(conn, query)
                return

            # ---- Custom Time Request Fallback & GPay Payment Submission (CSRF + rate-limited) ----
            if method == "POST" and path == "/api/appointment-requests":
                self._api_create_appointment_request(conn, session)
                return

            if method == "POST" and path == "/api/payment-submissions":
                self._api_create_payment_submission(conn)
                return

            # ---- Auth Endpoints ----
            if method == "POST" and path == "/api/auth/register":
                self._api_register(conn)
                return

            if method == "POST" and path == "/api/auth/login":
                self._api_login(conn)
                return

            if method == "POST" and path == "/api/auth/logout":
                self._api_logout(conn, session)
                return

            if method == "POST" and path == "/api/auth/setup-practitioner":
                self._api_setup_practitioner(conn)
                return

            # ---- Booking (direct guest booking + legacy account booking) ----
            if method == "POST" and path == "/api/appointments/book":
                self._api_book_direct(conn)
                return

            if method == "POST" and path == "/api/appointments/book-with-account":
                self._api_book_with_account(conn, session)
                return

            # ---- Authenticated Client & Shared Endpoints ----
            if method == "POST" and path == "/api/appointments":
                if not session:
                    self._send_json({"error": "Please sign in to confirm your appointment."}, 401)
                    return
                self._api_book_appointment(conn, session)
                return

            if method == "GET" and path == "/api/client/appointments":
                if not session:
                    self._send_json({"error": "Authentication required."}, 401)
                    return
                self._api_client_list_appointments(conn, session)
                return

            m_resched = re.fullmatch(r"/api/client/appointments/(\d+)/reschedule", path)
            if method == "POST" and m_resched:
                if not session:
                    self._send_json({"error": "Authentication required."}, 401)
                    return
                self._api_client_reschedule(conn, session, int(m_resched.group(1)))
                return

            m_cancel = re.fullmatch(r"/api/client/appointments/(\d+)/cancel", path)
            if method == "POST" and m_cancel:
                if not session:
                    self._send_json({"error": "Authentication required."}, 401)
                    return
                self._api_client_cancel(conn, session, int(m_cancel.group(1)))
                return

            m_ics = re.fullmatch(r"/api/client/appointments/(\d+)/ics", path)
            if method == "GET" and m_ics:
                if not session:
                    self._send_json({"error": "Authentication required."}, 401)
                    return
                self._api_download_ics(conn, session, int(m_ics.group(1)))
                return

            # ---- Practitioner Portal (Strict RBAC: role == 'practitioner') ----
            if path.startswith("/api/practitioner/"):
                if not session:
                    self._send_json({"error": "Practitioner sign-in required."}, 401)
                    return
                if session["role"] != "practitioner":
                    self._send_json({"error": "Forbidden: Practitioner access required."}, 403)
                    return

                if method == "GET" and path == "/api/practitioner/dashboard":
                    self._api_practitioner_dashboard(conn)
                    return

                m_p_status = re.fullmatch(r"/api/practitioner/appointments/(\d+)/status", path)
                if method == "POST" and m_p_status:
                    self._api_practitioner_update_appointment(conn, int(m_p_status.group(1)))
                    return

                m_p_pay = re.fullmatch(r"/api/practitioner/appointments/(\d+)/confirm-payment", path)
                if method == "POST" and m_p_pay:
                    self._api_practitioner_confirm_payment(conn, int(m_p_pay.group(1)))
                    return

                m_req_status = re.fullmatch(r"/api/practitioner/appointment-requests/(\d+)/status", path)
                if method == "POST" and m_req_status:
                    self._api_practitioner_update_time_request(conn, int(m_req_status.group(1)))
                    return

                if method == "POST" and path == "/api/practitioner/google-calendar":
                    self._api_practitioner_save_google_calendar(conn)
                    return

                if method == "POST" and path == "/api/practitioner/google-calendar/test":
                    self._api_practitioner_test_google_calendar(conn)
                    return

                if method == "POST" and path == "/api/practitioner/google-calendar/sync-now":
                    self._api_practitioner_sync_google_calendar_now(conn)
                    return

                if method == "POST" and path == "/api/practitioner/availability":
                    self._api_practitioner_save_availability(conn)
                    return

                if method == "POST" and path == "/api/practitioner/blocked-dates/add":
                    self._api_practitioner_add_block(conn)
                    return

                if method == "POST" and path == "/api/practitioner/blocked-dates/remove":
                    self._api_practitioner_remove_block(conn)
                    return

                if method == "POST" and path == "/api/practitioner/services/save":
                    self._api_practitioner_save_service(conn)
                    return

                if method == "POST" and path == "/api/practitioner/profile":
                    self._api_practitioner_save_profile(conn)
                    return

            self._send_json({"error": "API endpoint not found."}, 404)
        except SchedulingError as err:
            self._send_json({"error": err.message}, err.status_code)
        except Exception:
            logger.exception("Unhandled error while processing API request.")
            self._send_json({"error": "An unexpected server error occurred. Please try again."}, 500)
        finally:
            conn.close()

    # ---- Individual API Implementations ----

    def _api_auth_csrf(self, conn: sqlite3.Connection, session: dict[str, Any] | None) -> None:
        if session:
            csrf_token = session["csrf_token"]
            user_info = {
                "id": session["user_id"],
                "fullName": session["full_name"],
                "emailMasked": mask_email(session["email"]),
                "role": session["role"],
            }
        else:
            csrf_token = generate_csrf_token()
            user_info = None

        cookies = [
            _format_cookie(
                csrf_cookie_name(),
                csrf_token,
                http_only=False,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            )
        ]
        self._send_json(
            {
                "csrfToken": csrf_token,
                "authenticated": session is not None,
                "user": user_info,
                "practitionerInitialized": practitioner_exists(conn),
            },
            200,
            cookies=cookies,
        )

    def _api_get_practice(self, conn: sqlite3.Connection) -> None:
        profile = get_profile(conn)
        services = get_services(conn, active_only=True)
        settings = get_scheduling_settings(conn)
        weekly = get_weekly_availability(conn)
        cal_cfg = get_calendar_settings(conn)
        env_gpay_upi = os.getenv("GPAY_UPI_ID", "").strip()
        if env_gpay_upi:
            profile["gpay_upi_id"] = env_gpay_upi
        self._send_json(
            {
                "profile": profile,
                "services": services,
                "scheduling": {
                    "timezone": settings["timezone"],
                    "bufferMinutes": settings["buffer_minutes"],
                    "minNoticeHours": settings["min_notice_hours"],
                    "maxAdvanceDays": settings["max_advance_days"],
                    "cancellationNoticeHours": settings["cancellation_notice_hours"],
                },
                "googleCalendar": {
                    "enabled": cal_cfg["enabled"],
                    "calendarConnected": cal_cfg["calendarConnected"],
                    "availabilitySynced": cal_cfg["availabilitySynced"],
                    "availabilityMode": cal_cfg["availabilityMode"],
                    "pollIntervalSeconds": cal_cfg["pollIntervalSeconds"],
                    "lastSyncAt": cal_cfg["lastSyncAt"],
                    "lastSyncStatus": cal_cfg["lastSyncStatus"],
                    "appointmentScheduleUrl": cal_cfg["appointmentScheduleUrl"],
                    "appointmentEmbedUrl": cal_cfg["appointmentEmbedUrl"],
                    "confirmOnlyAfterPayment": cal_cfg["confirmOnlyAfterPayment"],
                    "sessionPlatform": cal_cfg["defaultSessionPlatform"],
                },
                "weeklyHours": weekly,
            }
        )

    def _api_availability_month(
        self, conn: sqlite3.Connection, query: dict[str, list[str]], session: dict[str, Any] | None
    ) -> None:
        try:
            service_id = int((query.get("serviceId") or ["0"])[0])
        except ValueError:
            self._send_json({"error": "Invalid serviceId."}, 400)
            return

        ym = validate_month_str((query.get("month") or [""])[0])
        if not ym:
            self._send_json({"error": "Invalid month format (expected YYYY-MM)."}, 400)
            return

        settings = get_scheduling_settings(conn)
        tz_raw = (query.get("tz") or [settings["timezone"]])[0]
        client_tz = validate_timezone(tz_raw) or settings["timezone"]

        exclude_id = None
        if session and query.get("excludeId"):
            try:
                cand = int(query["excludeId"][0])
                owner_ok = conn.execute(
                    "SELECT 1 FROM appointments WHERE id = ? AND (client_user_id = ? OR ? = 'practitioner')",
                    (cand, session["user_id"], session["role"]),
                ).fetchone()
                if owner_ok:
                    exclude_id = cand
            except ValueError:
                pass

        result = get_month_availability(
            conn, service_id, ym[0], ym[1], client_tz, exclude_appointment_id=exclude_id
        )
        self._send_json(result)

    def _api_availability_day(
        self, conn: sqlite3.Connection, query: dict[str, list[str]], session: dict[str, Any] | None
    ) -> None:
        try:
            service_id = int((query.get("serviceId") or ["0"])[0])
        except ValueError:
            self._send_json({"error": "Invalid serviceId."}, 400)
            return

        target_date = validate_iso_date((query.get("date") or [""])[0])
        if not target_date:
            self._send_json({"error": "Invalid date format (expected YYYY-MM-DD)."}, 400)
            return

        settings = get_scheduling_settings(conn)
        tz_raw = (query.get("tz") or [settings["timezone"]])[0]
        client_tz = validate_timezone(tz_raw) or settings["timezone"]

        exclude_id = None
        if session and query.get("excludeId"):
            try:
                cand = int(query["excludeId"][0])
                owner_ok = conn.execute(
                    "SELECT 1 FROM appointments WHERE id = ? AND (client_user_id = ? OR ? = 'practitioner')",
                    (cand, session["user_id"], session["role"]),
                ).fetchone()
                if owner_ok:
                    exclude_id = cand
            except ValueError:
                pass

        result = get_day_slots(
            conn, service_id, target_date, client_tz, exclude_appointment_id=exclude_id
        )
        self._send_json(result)

    def _api_availability_next(
        self, conn: sqlite3.Connection, query: dict[str, list[str]]
    ) -> None:
        try:
            service_id = int((query.get("serviceId") or ["0"])[0])
        except ValueError:
            self._send_json({"error": "Invalid serviceId."}, 400)
            return

        settings = get_scheduling_settings(conn)
        tz_raw = (query.get("tz") or [settings["timezone"]])[0]
        client_tz = validate_timezone(tz_raw) or settings["timezone"]

        result = get_next_available_slot(conn, service_id, client_tz)
        self._send_json(result)

    def _api_create_appointment_request(
        self, conn: sqlite3.Connection, session: dict[str, Any] | None
    ) -> None:
        """Allow prospective clients to request an appointment when listed times don't work."""
        body = self._read_json_body()
        if body is None:
            return

        full_name = validate_name(body.get("fullName") or (session["full_name"] if session else None))
        email = validate_email(body.get("email") or (session["email"] if session else None))
        phone = validate_phone(body.get("phone"))
        client_tz = validate_timezone(body.get("clientTimezone"))
        preferred_windows = validate_text(body.get("preferredWindows"), max_len=500, allow_empty=False)
        reason = validate_text(body.get("reason", ""), max_len=1000, allow_empty=True)

        service_id = None
        if body.get("serviceId") is not None:
            try:
                sid = int(body.get("serviceId"))
                if conn.execute("SELECT 1 FROM services WHERE id = ? AND active = 1", (sid,)).fetchone():
                    service_id = sid
            except (TypeError, ValueError):
                pass

        if not full_name:
            self._send_json({"error": "Please enter your full name."}, 400)
            return
        if not email:
            self._send_json({"error": "Please enter a valid email address."}, 400)
            return
        if not phone:
            self._send_json({"error": "Please enter a valid contact phone number."}, 400)
            return
        if not client_tz:
            self._send_json({"error": "Please select a valid timezone."}, 400)
            return
        if not preferred_windows:
            self._send_json(
                {"error": "Please share a few preferred days or time windows that work for you."},
                400,
            )
            return
        if reason is None:
            self._send_json({"error": "Optional note must be 1,000 characters or fewer."}, 400)
            return

        now_iso = utc_now_iso()
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = conn.execute(
                """
                INSERT INTO appointment_requests (
                    service_id, full_name, email, phone_enc, client_timezone,
                    preferred_windows, reason_enc, status, practitioner_reply,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'new', '', ?, ?)
                """,
                (
                    service_id,
                    full_name,
                    email,
                    encrypt_field(phone),
                    client_tz,
                    preferred_windows,
                    encrypt_field(reason),
                    now_iso,
                    now_iso,
                ),
            )
            req_id = int(cur.lastrowid)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json(
            {
                "ok": True,
                "requestId": req_id,
                "message": "Your custom time request has been sent privately to Nilofer. She will follow up with available options.",
            },
            201,
        )

    def _api_create_payment_submission(self, conn: sqlite3.Connection) -> None:
        """Record a verified-format GPay payment reference before unlocking the live Google Calendar embed."""
        body = self._read_json_body()
        if body is None:
            return

        try:
            service_id = int(body.get("serviceId"))
        except (TypeError, ValueError):
            self._send_json({"error": "Please select a valid therapy session."}, 400)
            return

        service_row = conn.execute(
            "SELECT * FROM services WHERE id = ? AND active = 1", (service_id,)
        ).fetchone()
        if not service_row:
            self._send_json({"error": "Selected therapy session was not found."}, 404)
            return

        full_name = validate_name(body.get("fullName"))
        email = validate_email(body.get("email"))
        phone = validate_phone(body.get("phone"))
        pronouns = validate_text(body.get("pronouns", ""), max_len=40, allow_empty=True)
        intake_notes = validate_text(body.get("intakeNotes", ""), max_len=1500, allow_empty=True)
        gpay_txn_raw = validate_text(body.get("gpayTransactionId", ""), max_len=80, allow_empty=False)

        if not full_name:
            self._send_json({"error": "Please enter your full name."}, 400)
            return
        if not email:
            self._send_json({"error": "Please enter a valid email address."}, 400)
            return
        if not phone:
            self._send_json({"error": "Please enter a valid phone number."}, 400)
            return
        if pronouns is None:
            self._send_json({"error": "Pronouns must be 40 characters or fewer."}, 400)
            return
        if intake_notes is None:
            self._send_json({"error": "Optional note must be 1,500 characters or fewer."}, 400)
            return
        if not gpay_txn_raw or not re.fullmatch(r"[A-Za-z0-9._:/#-]{6,80}", gpay_txn_raw):
            self._send_json(
                {
                    "error": (
                        "Please enter a valid Google Pay (GPay) Transaction ID / UTR Number "
                        "(6–80 letters or digits, no spaces)."
                    )
                },
                400,
            )
            return
        if not bool(body.get("confidentialityAccepted")) or not bool(body.get("consentAccepted")):
            self._send_json(
                {"error": "Please review and accept the Confidentiality Document and cancellation policy."},
                400,
            )
            return
        if not bool(body.get("paymentCompletedConfirmed")):
            self._send_json(
                {"error": "Please confirm that you have completed the Google Pay (GPay) payment."},
                400,
            )
            return

        now_iso = utc_now_iso()
        year = datetime.now(timezone.utc).year
        payment_code = f"NM-GPAY-{year}-{generate_session_token()[:6].upper()}"
        cal_cfg = get_calendar_settings(conn)

        conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = conn.execute(
                """
                INSERT INTO payment_submissions (
                    payment_code, service_id, full_name, email, phone_enc, pronouns,
                    intake_notes_enc, payment_method, gpay_transaction_id, amount_display,
                    confidentiality_accepted, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'gpay', ?, ?, 1, 'submitted', ?, ?)
                """,
                (
                    payment_code,
                    service_id,
                    full_name,
                    email,
                    encrypt_field(phone),
                    pronouns,
                    encrypt_field(intake_notes),
                    gpay_txn_raw,
                    service_row["fee_display"],
                    now_iso,
                    now_iso,
                ),
            )
            sub_id = int(cur.lastrowid)
            dispatch_gpay_payment_submission_alert(
                conn,
                payment_code=payment_code,
                service_name=service_row["name"],
                amount_display=service_row["fee_display"],
                gpay_transaction_id=gpay_txn_raw,
                client_name=full_name,
                client_email=email,
                client_phone=phone,
                host_email=cal_cfg.get("hostEmail", ""),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json(
            {
                "ok": True,
                "paymentSubmission": {
                    "id": sub_id,
                    "paymentCode": payment_code,
                    "serviceId": service_id,
                    "serviceName": service_row["name"],
                    "amountDisplay": service_row["fee_display"],
                    "paymentMethod": "gpay",
                    "gpayTransactionId": gpay_txn_raw,
                    "status": "submitted",
                },
                "embedUrl": cal_cfg["appointmentEmbedUrl"],
            },
            201,
        )

    def _api_register(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return

        full_name = validate_name(body.get("fullName"))
        email = validate_email(body.get("email"))
        password = body.get("password")

        if not full_name:
            self._send_json({"error": "Please enter your full name (2–100 characters)."}, 400)
            return
        if not email:
            self._send_json({"error": "Please enter a valid email address."}, 400)
            return

        ok_pw, pw_msg = validate_password_strength(password, email=email)
        if not ok_pw:
            self._send_json({"error": pw_msg}, 400)
            return

        pw_hash, pw_salt = hash_password(password)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                conn.execute("ROLLBACK;")
                self._send_json(
                    {"error": "An account with that email already exists. Please sign in instead."},
                    409,
                )
                return
            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, role, password_hash, password_salt, active, created_at)
                VALUES (?, ?, 'client', ?, ?, 1, ?)
                """,
                (email, full_name, pw_hash, pw_salt, utc_now_iso()),
            )
            user_id = int(cur.lastrowid)
            raw_session, csrf_token = _create_session(conn, user_id)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        cookies = [
            _format_cookie(
                session_cookie_name(),
                raw_session,
                http_only=True,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
            _format_cookie(
                csrf_cookie_name(),
                csrf_token,
                http_only=False,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
        ]
        self._send_json(
            {
                "csrfToken": csrf_token,
                "user": {
                    "id": user_id,
                    "fullName": full_name,
                    "emailMasked": mask_email(email),
                    "role": "client",
                },
            },
            201,
            cookies=cookies,
        )

    def _api_setup_practitioner(self, conn: sqlite3.Connection) -> None:
        if practitioner_exists(conn):
            self._send_json(
                {"error": "Practitioner account is already configured. Please sign in."},
                409,
            )
            return

        body = self._read_json_body()
        if body is None:
            return

        full_name = validate_name(body.get("fullName") or "Nilofer Zafar")
        email = validate_email(body.get("email"))
        password = body.get("password")

        if not full_name or not email:
            self._send_json({"error": "Please provide a valid practitioner name and email."}, 400)
            return

        ok_pw, pw_msg = validate_password_strength(password, email=email)
        if not ok_pw:
            self._send_json({"error": pw_msg}, 400)
            return

        pw_hash, pw_salt = hash_password(password)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            if practitioner_exists(conn):
                conn.execute("ROLLBACK;")
                self._send_json(
                    {"error": "Practitioner account is already configured. Please sign in."},
                    409,
                )
                return
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                conn.execute("ROLLBACK;")
                self._send_json({"error": "That email is already registered."}, 409)
                return

            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, role, password_hash, password_salt, active, created_at)
                VALUES (?, ?, 'practitioner', ?, ?, 1, ?)
                """,
                (email, full_name, pw_hash, pw_salt, utc_now_iso()),
            )
            user_id = int(cur.lastrowid)
            raw_session, csrf_token = _create_session(conn, user_id)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        cookies = [
            _format_cookie(
                session_cookie_name(),
                raw_session,
                http_only=True,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
            _format_cookie(
                csrf_cookie_name(),
                csrf_token,
                http_only=False,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
        ]
        self._send_json(
            {
                "csrfToken": csrf_token,
                "user": {
                    "id": user_id,
                    "fullName": full_name,
                    "emailMasked": mask_email(email),
                    "role": "practitioner",
                },
            },
            201,
            cookies=cookies,
        )

    def _api_login(self, conn: sqlite3.Connection) -> None:
        # TODO(security): Consider adding OAuth/OIDC sign-in and TOTP MFA for practitioner accounts.
        body = self._read_json_body()
        if body is None:
            return

        email = validate_email(body.get("email"))
        password = body.get("password")
        if not email or not isinstance(password, str) or len(password) > 128:
            self._send_json({"error": "Invalid email or passphrase."}, 401)
            return

        user = conn.execute(
            "SELECT id, email, full_name, role, password_hash, password_salt, active FROM users WHERE email = ?",
            (email,),
        ).fetchone()
        if not user or not user["active"]:
            hash_password("timing-padding-passphrase")
            self._send_json({"error": "Invalid email or passphrase."}, 401)
            return

        if not verify_password(password, user["password_hash"], user["password_salt"]):
            self._send_json({"error": "Invalid email or passphrase."}, 401)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            raw_session, csrf_token = _create_session(conn, int(user["id"]))
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

        cookies = [
            _format_cookie(
                session_cookie_name(),
                raw_session,
                http_only=True,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
            _format_cookie(
                csrf_cookie_name(),
                csrf_token,
                http_only=False,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
        ]
        self._send_json(
            {
                "csrfToken": csrf_token,
                "user": {
                    "id": user["id"],
                    "fullName": user["full_name"],
                    "emailMasked": mask_email(user["email"]),
                    "role": user["role"],
                },
            },
            200,
            cookies=cookies,
        )

    def _api_logout(self, conn: sqlite3.Connection, session: dict[str, Any] | None) -> None:
        if session:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                _invalidate_user_sessions(conn, int(session["user_id"]))
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        fresh_csrf = generate_csrf_token()
        cookies = [
            _format_cookie(session_cookie_name(), "", http_only=True, max_age=0),
            _format_cookie(csrf_cookie_name(), fresh_csrf, http_only=False, max_age=3600),
        ]
        self._send_json({"ok": True, "csrfToken": fresh_csrf}, 200, cookies=cookies)

    def _validate_booking_fields(self, body: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        try:
            service_id = int(body.get("serviceId"))
        except (TypeError, ValueError):
            return None, "Please select a valid therapy session type."

        modality = body.get("modality")
        if modality not in ("telehealth", "in_person"):
            return None, "Please select Telehealth or In-Person format."

        slot_start = body.get("slotStartUtc")
        if not isinstance(slot_start, str) or len(slot_start) > 40:
            return None, "Please choose an available appointment time."

        client_tz = validate_timezone(body.get("clientTimezone"))
        if not client_tz:
            return None, "Please select a valid timezone."

        client_phone = validate_phone(body.get("phone"))
        if not client_phone:
            return None, "Please enter a valid contact phone number."

        pronouns = validate_text(body.get("pronouns", ""), max_len=40, allow_empty=True)
        if pronouns is None:
            return None, "Pronouns must be 40 characters or fewer."

        intake_notes = validate_text(body.get("intakeNotes", ""), max_len=1500, allow_empty=True)
        if intake_notes is None:
            return None, "Reason for seeking support must be 1,500 characters or fewer."

        consent_ok = body.get("consentAccepted") is True
        conf_raw = body.get("confidentialityAccepted")
        conf_ok = consent_ok if conf_raw is None else (conf_raw is True)
        if not consent_ok or not conf_ok:
            return (
                None,
                "Please review and accept the confidentiality document, terms, and cancellation policy to continue.",
            )

        payment_method = validate_text(body.get("paymentMethod", ""), max_len=40, allow_empty=True)
        if payment_method is None:
            return None, "Invalid payment method."
        allowed_methods = {"", "gpay", "upi", "bank_transfer", "international_card", "pay_later"}
        if payment_method not in allowed_methods:
            return None, "Selected payment method is not recognized."

        payment_reference = validate_text(body.get("paymentReference", ""), max_len=120, allow_empty=True)
        if payment_reference is None:
            return None, "Payment reference must be 120 characters or fewer."

        payment_confirmed = body.get("paymentConfirmed") is True
        reminder_opt_in = body.get("reminderOptIn", True) is not False

        return (
            {
                "service_id": service_id,
                "modality": modality,
                "slot_start_utc_str": slot_start.strip(),
                "client_timezone": client_tz,
                "client_phone": client_phone,
                "pronouns": pronouns,
                "intake_notes": intake_notes,
                "payment_method": payment_method,
                "payment_reference": payment_reference,
                "payment_confirmed": payment_confirmed,
                "confidentiality_accepted": conf_ok,
                "reminder_opt_in": reminder_opt_in,
            },
            "",
        )

    def _api_book_direct(self, conn: sqlite3.Connection) -> None:
        """Direct single-form therapy booking without requiring client account/passphrase.

        TODO(security): Client account sign-in is intentionally deferred to a future phase.
        This endpoint enforces same-origin validation, per-IP rate limiting, signed
        double-submit CSRF tokens, strict allow-list validation, atomic slot locking,
        and AES-256-GCM encryption at rest for phone numbers and intake notes.
        """
        body = self._read_json_body()
        if body is None:
            return

        full_name = validate_name(body.get("fullName"))
        email = validate_email(body.get("email"))
        if not full_name:
            self._send_json({"error": "Please enter your full name."}, 400)
            return
        if not email:
            self._send_json({"error": "Please enter a valid email address."}, 400)
            return

        fields, err_msg = self._validate_booking_fields(body)
        if not fields:
            self._send_json({"error": err_msg}, 400)
            return

        # Pre-query live Google Calendar availability before acquiring SQLite write lock
        synced_avail = None
        try:
            req_start = datetime.fromisoformat(fields["slot_start_utc_str"])
            if req_start.tzinfo is not None:
                req_start_utc = req_start.astimezone(timezone.utc)
                synced_avail = get_synced_availability(
                    conn,
                    req_start_utc - timedelta(hours=4),
                    req_start_utc + timedelta(hours=6),
                    force_refresh=True,
                )
        except ValueError:
            synced_avail = None

        conn.execute("BEGIN IMMEDIATE;")
        try:
            user_row = conn.execute(
                "SELECT id FROM users WHERE email = ?", (email,)
            ).fetchone()
            if user_row:
                user_id = int(user_row["id"])
            else:
                # Non-login guest record (active = 0 with unguessable CSPRNG hash)
                pw_hash, pw_salt = hash_password(generate_session_token() + generate_session_token())
                cur = conn.execute(
                    """
                    INSERT INTO users (email, full_name, role, password_hash, password_salt, active, created_at)
                    VALUES (?, ?, 'client', ?, ?, 0, ?)
                    """,
                    (email, full_name, pw_hash, pw_salt, utc_now_iso()),
                )
                user_id = int(cur.lastrowid)

            appointment = book_appointment_atomic(
                conn,
                client_user_id=user_id,
                client_name=full_name,
                client_email=email,
                synced_availability=synced_avail,
                **fields,
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        appointment = finalize_booking_external_sync(
            conn,
            appointment,
            client_name=full_name,
            client_email=email,
            client_phone=fields["client_phone"],
            reminder_opt_in=fields["reminder_opt_in"],
        )

        self._send_json({"appointment": appointment}, 201)

    def _api_book_with_account(
        self, conn: sqlite3.Connection, session: dict[str, Any] | None
    ) -> None:
        """One-step new client registration + authenticated therapy booking in one atomic transaction."""
        if session is not None:
            self._api_book_appointment(conn, session)
            return

        body = self._read_json_body()
        if body is None:
            return

        full_name = validate_name(body.get("fullName"))
        email = validate_email(body.get("email"))
        password = body.get("password")
        if not full_name:
            self._send_json({"error": "Please enter your full name."}, 400)
            return
        if not email:
            self._send_json({"error": "Please enter a valid email address."}, 400)
            return

        ok_pw, pw_msg = validate_password_strength(password, email=email)
        if not ok_pw:
            self._send_json({"error": pw_msg}, 400)
            return

        fields, err_msg = self._validate_booking_fields(body)
        if not fields:
            self._send_json({"error": err_msg}, 400)
            return

        # Pre-query live Google Calendar availability before acquiring SQLite write lock
        synced_avail = None
        try:
            req_start = datetime.fromisoformat(fields["slot_start_utc_str"])
            if req_start.tzinfo is not None:
                req_start_utc = req_start.astimezone(timezone.utc)
                synced_avail = get_synced_availability(
                    conn,
                    req_start_utc - timedelta(hours=4),
                    req_start_utc + timedelta(hours=6),
                    force_refresh=True,
                )
        except ValueError:
            synced_avail = None

        pw_hash, pw_salt = hash_password(password)
        conn.execute("BEGIN IMMEDIATE;")
        try:
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                conn.execute("ROLLBACK;")
                self._send_json(
                    {
                        "error": (
                            "An account already exists for that email. Please switch to "
                            "Returning Client Sign-In to confirm your session."
                        )
                    },
                    409,
                )
                return

            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, role, password_hash, password_salt, active, created_at)
                VALUES (?, ?, 'client', ?, ?, 1, ?)
                """,
                (email, full_name, pw_hash, pw_salt, utc_now_iso()),
            )
            user_id = int(cur.lastrowid)

            appointment = book_appointment_atomic(
                conn,
                client_user_id=user_id,
                client_name=full_name,
                client_email=email,
                synced_availability=synced_avail,
                **fields,
            )
            raw_session, csrf_token = _create_session(conn, user_id)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        # Sync confirmed booking to Google Calendar + dispatch confirmation/reminders post-commit
        appointment = finalize_booking_external_sync(
            conn,
            appointment,
            client_name=full_name,
            client_email=email,
            client_phone=fields["client_phone"],
            reminder_opt_in=fields["reminder_opt_in"],
        )

        cookies = [
            _format_cookie(
                session_cookie_name(),
                raw_session,
                http_only=True,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
            _format_cookie(
                csrf_cookie_name(),
                csrf_token,
                http_only=False,
                max_age=SESSION_ABSOLUTE_LIFETIME_SECONDS,
            ),
        ]
        self._send_json(
            {
                "csrfToken": csrf_token,
                "user": {
                    "id": user_id,
                    "fullName": full_name,
                    "emailMasked": mask_email(email),
                    "role": "client",
                },
                "appointment": appointment,
            },
            201,
            cookies=cookies,
        )

    def _api_book_appointment(self, conn: sqlite3.Connection, session: dict[str, Any]) -> None:
        body = self._read_json_body()
        if body is None:
            return

        fields, err_msg = self._validate_booking_fields(body)
        if not fields:
            self._send_json({"error": err_msg}, 400)
            return

        client_name = validate_name(body.get("fullName") or session["full_name"])
        if not client_name:
            self._send_json({"error": "Please enter a valid full name."}, 400)
            return

        appointment = book_appointment_atomic(
            conn,
            client_user_id=int(session["user_id"]),
            client_name=client_name,
            client_email=session["email"],
            **fields,
        )
        self._send_json({"appointment": appointment}, 201)

    def _api_client_list_appointments(
        self, conn: sqlite3.Connection, session: dict[str, Any]
    ) -> None:
        rows = conn.execute(
            """
            SELECT a.*, s.name AS service_name, s.duration_minutes, s.fee_display
            FROM appointments a
            JOIN services s ON s.id = a.service_id
            WHERE a.client_user_id = ?
            ORDER BY a.slot_start_utc DESC
            """,
            (int(session["user_id"]),),
        ).fetchall()
        self._send_json(
            {"appointments": [_serialize_appointment_for_client(r) for r in rows]}
        )

    def _api_client_reschedule(
        self, conn: sqlite3.Connection, session: dict[str, Any], appointment_id: int
    ) -> None:
        body = self._read_json_body()
        if body is None:
            return

        slot_start = body.get("slotStartUtc")
        if not isinstance(slot_start, str) or len(slot_start) > 40:
            self._send_json({"error": "Please choose a valid new time slot."}, 400)
            return

        tz = validate_timezone(body.get("clientTimezone")) if body.get("clientTimezone") else None
        updated = reschedule_appointment_atomic(
            conn,
            appointment_id=appointment_id,
            actor_user_id=int(session["user_id"]),
            actor_role=session["role"],
            new_slot_start_utc_str=slot_start.strip(),
            new_timezone=tz,
        )
        self._send_json({"appointment": updated})

    def _api_client_cancel(
        self, conn: sqlite3.Connection, session: dict[str, Any], appointment_id: int
    ) -> None:
        body = self._read_json_body()
        if body is None:
            return
        reason = validate_text(body.get("reason", ""), max_len=300, allow_empty=True)
        if reason is None:
            self._send_json({"error": "Cancellation note must be 300 characters or fewer."}, 400)
            return

        cancelled = cancel_appointment_atomic(
            conn,
            appointment_id=appointment_id,
            actor_user_id=int(session["user_id"]),
            actor_role=session["role"],
            reason=reason,
        )
        self._send_json({"appointment": cancelled})

    def _api_download_ics(
        self, conn: sqlite3.Connection, session: dict[str, Any], appointment_id: int
    ) -> None:
        if session["role"] == "practitioner":
            row = conn.execute(
                """
                SELECT a.*, s.name AS service_name
                FROM appointments a JOIN services s ON s.id = a.service_id
                WHERE a.id = ?
                """,
                (appointment_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT a.*, s.name AS service_name
                FROM appointments a JOIN services s ON s.id = a.service_id
                WHERE a.id = ? AND a.client_user_id = ?
                """,
                (appointment_id, int(session["user_id"])),
            ).fetchone()

        if not row:
            self._send_json({"error": "Appointment not found."}, 404)
            return

        ics_text = generate_appointment_ics(conn, dict(row))
        data = ics_text.encode("utf-8")
        safe_ref = re.sub(r"[^A-Za-z0-9\-]", "", row["reference_code"]) or "session"
        self.send_response(200)
        self._send_security_headers(is_api=True)
        self.send_header("Content-Type", "text/calendar; charset=utf-8")
        self.send_header(
            "Content-Disposition", f'attachment; filename="nymphaea-mind-{safe_ref}.ics"'
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    # ---- Practitioner Portal API Implementations ----

    def _api_practitioner_dashboard(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            """
            SELECT a.*, s.name AS service_name, s.duration_minutes, s.fee_display
            FROM appointments a
            JOIN services s ON s.id = a.service_id
            ORDER BY a.slot_start_utc ASC
            """
        ).fetchall()

        appointments = [_serialize_appointment_for_practitioner(r) for r in rows]
        now_iso = utc_now_iso()
        upcoming_count = sum(
            1 for a in appointments if a["status"] in ("confirmed", "pending") and a["slotStartUtc"] >= now_iso
        )
        completed_count = sum(1 for a in appointments if a["status"] == "completed")
        unique_clients = len({a["clientEmail"] for a in appointments})

        req_rows = conn.execute(
            """
            SELECT r.*, s.name AS service_name
            FROM appointment_requests r
            LEFT JOIN services s ON s.id = r.service_id
            ORDER BY r.created_at DESC
            LIMIT 100
            """
        ).fetchall()
        time_requests = [_serialize_time_request_for_practitioner(r) for r in req_rows]

        notif_rows = conn.execute(
            """
            SELECT id, appointment_id, kind, recipient_masked, subject,
                   scheduled_for_utc, status, created_at
            FROM notifications_log
            ORDER BY id DESC
            LIMIT 40
            """
        ).fetchall()
        notifications = [dict(r) for r in notif_rows]

        self._send_json(
            {
                "stats": {
                    "upcomingSessions": upcoming_count,
                    "completedSessions": completed_count,
                    "totalClients": unique_clients,
                    "totalBookings": len(appointments),
                    "openTimeRequests": sum(1 for r in time_requests if r["status"] == "new"),
                },
                "appointments": appointments,
                "appointmentRequests": time_requests,
                "notifications": notifications,
                "googleCalendar": get_calendar_settings(conn),
                "weeklyAvailability": get_weekly_availability(conn),
                "settings": get_scheduling_settings(conn),
                "blockedDates": get_blocked_dates(conn),
                "services": get_services(conn, active_only=False),
                "profile": get_profile(conn),
            }
        )

    def _api_practitioner_update_appointment(
        self, conn: sqlite3.Connection, appointment_id: int
    ) -> None:
        body = self._read_json_body()
        if body is None:
            return

        status = body.get("status")
        if status not in ("confirmed", "pending", "completed", "cancelled", "no_show"):
            self._send_json({"error": "Invalid appointment status."}, 400)
            return

        payment_status = body.get("paymentStatus")
        if payment_status is not None and payment_status not in (
            "not_required",
            "pending",
            "paid",
            "refunded",
        ):
            self._send_json({"error": "Invalid payment status."}, 400)
            return

        notes = validate_text(body.get("practitionerNotes", ""), max_len=4000, allow_empty=True)
        if notes is None:
            self._send_json({"error": "Notes must be 4,000 characters or fewer."}, 400)
            return

        reason = validate_text(body.get("cancellationReason", ""), max_len=300, allow_empty=True)
        if reason is None:
            self._send_json({"error": "Reason must be 300 characters or fewer."}, 400)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            existing = conn.execute(
                "SELECT id, payment_status FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
            if not existing:
                conn.execute("ROLLBACK;")
                self._send_json({"error": "Appointment not found."}, 404)
                return

            new_pay_status = payment_status if payment_status is not None else existing["payment_status"]
            conn.execute(
                """
                UPDATE appointments
                SET status = ?, payment_status = ?, practitioner_notes_enc = ?,
                    cancellation_reason = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, new_pay_status, encrypt_field(notes), reason, utc_now_iso(), appointment_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json({"ok": True, "id": appointment_id, "status": status, "paymentStatus": new_pay_status})

    def _api_practitioner_confirm_payment(
        self, conn: sqlite3.Connection, appointment_id: int
    ) -> None:
        body = self._read_json_body()
        if body is None:
            return
        pay_ref = validate_text(body.get("paymentReference", ""), max_len=120, allow_empty=True)
        if pay_ref is None:
            self._send_json({"error": "Payment reference must be 120 characters or fewer."}, 400)
            return

        updated = confirm_payment_and_sync(
            conn, appointment_id=appointment_id, payment_reference=pay_ref
        )
        self._send_json({"ok": True, "appointment": updated})

    def _api_practitioner_update_time_request(
        self, conn: sqlite3.Connection, request_id: int
    ) -> None:
        body = self._read_json_body()
        if body is None:
            return
        status = body.get("status")
        if status not in ("new", "reviewed", "scheduled", "declined"):
            self._send_json({"error": "Invalid request status."}, 400)
            return
        reply = validate_text(body.get("practitionerReply", ""), max_len=600, allow_empty=True)
        if reply is None:
            self._send_json({"error": "Reply must be 600 characters or fewer."}, 400)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            if not conn.execute(
                "SELECT 1 FROM appointment_requests WHERE id = ?", (request_id,)
            ).fetchone():
                conn.execute("ROLLBACK;")
                self._send_json({"error": "Time request not found."}, 404)
                return
            conn.execute(
                """
                UPDATE appointment_requests
                SET status = ?, practitioner_reply = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, reply, utc_now_iso(), request_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        self._send_json({"ok": True, "id": request_id, "status": status})

    def _api_practitioner_save_google_calendar(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return

        enabled = bool(body.get("enabled", False))
        calendar_id = validate_text(body.get("calendarId", "primary"), max_len=200, allow_empty=False)
        if not calendar_id:
            self._send_json({"error": "Please enter a valid Google Calendar ID (e.g., primary or email)."}, 400)
            return

        auth_mode = body.get("authMode", "oauth2")
        if auth_mode not in ("oauth2", "service_account"):
            self._send_json({"error": "Auth mode must be oauth2 or service_account."}, 400)
            return

        confirm_only_after_payment = bool(body.get("confirmOnlyAfterPayment", False))
        send_invites = bool(body.get("sendCalendarInvites", True))

        host_email_raw = str(body.get("hostEmail", "")).strip()
        host_email = ""
        if host_email_raw:
            validated_host = validate_email(host_email_raw)
            if not validated_host:
                self._send_json({"error": "Host email must be a valid email address."}, 400)
                return
            host_email = validated_host

        sched_url_raw = str(body.get("appointmentScheduleUrl", "")).strip()
        sched_url = DEFAULT_APPOINTMENT_SCHEDULE_URL
        if sched_url_raw:
            validated_sched = validate_https_url(sched_url_raw)
            if not validated_sched:
                self._send_json({"error": "Appointment schedule URL must be a valid https:// URL."}, 400)
                return
            sched_url = validated_sched

        platform = validate_text(
            body.get("defaultSessionPlatform", "Google Meet"), max_len=60, allow_empty=False
        )
        if not platform:
            self._send_json({"error": "Please specify a valid session platform name."}, 400)
            return

        fallback_raw = str(body.get("fallbackMeetingUrl", "")).strip()
        fallback_url = ""
        if fallback_raw:
            validated_url = validate_https_url(fallback_raw)
            if not validated_url:
                self._send_json({"error": "Fallback meeting URL must be a valid https:// URL."}, 400)
                return
            fallback_url = validated_url

        clear_creds = bool(body.get("clearCredentials", False))
        new_creds: dict[str, Any] | None = None

        if not clear_creds:
            if auth_mode == "oauth2":
                cid = str(body.get("oauthClientId", "")).strip()
                csec = str(body.get("oauthClientSecret", "")).strip()
                rtok = str(body.get("oauthRefreshToken", "")).strip()
                if cid or csec or rtok:
                    if not (cid and csec and rtok):
                        self._send_json(
                            {"error": "Provide Client ID, Client Secret, and Refresh Token together."},
                            400,
                        )
                        return
                    new_creds = {
                        "client_id": cid,
                        "client_secret": csec,
                        "refresh_token": rtok,
                    }
            else:
                sa_raw = str(body.get("serviceAccountJson", "")).strip()
                if sa_raw:
                    try:
                        parsed_sa = json.loads(sa_raw)
                    except json.JSONDecodeError:
                        self._send_json({"error": "Service Account JSON is not valid JSON."}, 400)
                        return
                    if (
                        not isinstance(parsed_sa, dict)
                        or not parsed_sa.get("client_email")
                        or not parsed_sa.get("private_key")
                    ):
                        self._send_json(
                            {"error": "Service Account JSON must include client_email and private_key."},
                            400,
                        )
                        return
                    new_creds = {
                        "client_email": str(parsed_sa["client_email"]),
                        "private_key": str(parsed_sa["private_key"]),
                    }
                    if body.get("delegatedSubject"):
                        subj = validate_email(body.get("delegatedSubject"))
                        if subj:
                            new_creds["delegated_subject"] = subj

        availability_mode_raw = body.get("availabilityMode")
        availability_mode: str | None = None
        if availability_mode_raw is not None:
            mode_clean = str(availability_mode_raw).strip().lower()
            if mode_clean not in VALID_AVAILABILITY_MODES:
                self._send_json(
                    {"error": "availabilityMode must be auto, calendar_windows, or freebusy_only."},
                    400,
                )
                return
            availability_mode = mode_clean

        availability_calendar_id: str | None = None
        if "availabilityCalendarId" in body:
            avail_cal_val = validate_text(
                body.get("availabilityCalendarId", ""), max_len=200, allow_empty=True
            )
            if avail_cal_val is None:
                self._send_json({"error": "Invalid availabilityCalendarId."}, 400)
                return
            availability_calendar_id = avail_cal_val

        availability_keyword: str | None = None
        if "availabilityKeyword" in body:
            kw_val = validate_text(
                body.get("availabilityKeyword", ""), max_len=160, allow_empty=True
            )
            if kw_val is None:
                self._send_json({"error": "Invalid availabilityKeyword."}, 400)
                return
            availability_keyword = kw_val or DEFAULT_AVAILABILITY_KEYWORD

        poll_interval_seconds: int | None = None
        if "pollIntervalSeconds" in body and body.get("pollIntervalSeconds") is not None:
            try:
                poll_val = int(body["pollIntervalSeconds"])
            except (TypeError, ValueError):
                self._send_json({"error": "pollIntervalSeconds must be an integer."}, 400)
                return
            if not (15 <= poll_val <= 3600):
                self._send_json({"error": "pollIntervalSeconds must be between 15 and 3600."}, 400)
                return
            poll_interval_seconds = poll_val

        clear_ical_urls = bool(body.get("clearIcalUrls", False))
        ical_avail_url: str | None = None
        ical_busy_url: str | None = None
        if not clear_ical_urls:
            if "icalAvailabilityUrl" in body:
                try:
                    ical_avail_url = validate_google_ical_url(str(body.get("icalAvailabilityUrl") or ""))
                except ValueError as err:
                    self._send_json({"error": str(err)}, 400)
                    return
            if "icalBusyUrl" in body:
                try:
                    ical_busy_url = validate_google_ical_url(str(body.get("icalBusyUrl") or ""))
                except ValueError as err:
                    self._send_json({"error": str(err)}, 400)
                    return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            saved = save_calendar_settings(
                conn,
                enabled=enabled,
                calendar_id=calendar_id,
                host_email=host_email,
                appointment_schedule_url=sched_url,
                auth_mode=auth_mode,
                confirm_only_after_payment=confirm_only_after_payment,
                default_session_platform=platform,
                fallback_meeting_url=fallback_url,
                send_calendar_invites=send_invites,
                availability_mode=availability_mode,
                availability_calendar_id=availability_calendar_id,
                availability_keyword=availability_keyword,
                ical_availability_url=ical_avail_url,
                ical_busy_url=ical_busy_url,
                clear_ical_urls=clear_ical_urls,
                poll_interval_seconds=poll_interval_seconds,
                new_credentials=new_creds,
                clear_credentials=clear_creds,
                updated_at=utc_now_iso(),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        sync_result = None
        if saved["availabilitySynced"]:
            sync_result = sync_calendar_now(conn)
            saved = get_calendar_settings(conn)
            trigger_background_sync()

        self._send_json({"ok": True, "googleCalendar": saved, "syncResult": sync_result})

    def _api_practitioner_test_google_calendar(self, conn: sqlite3.Connection) -> None:
        result = test_calendar_connection(conn)
        self._send_json(result, 200 if result.get("ok") else 400)

    def _api_practitioner_sync_google_calendar_now(self, conn: sqlite3.Connection) -> None:
        result = sync_calendar_now(conn)
        cfg = get_calendar_settings(conn)
        self._send_json(
            {"ok": bool(result.get("ok")), "syncResult": result, "googleCalendar": cfg},
            200 if result.get("ok") else 400,
        )

    def _api_practitioner_save_availability(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return

        weekly = body.get("weeklyAvailability")
        settings = body.get("settings")
        if not isinstance(weekly, list) or len(weekly) != 7 or not isinstance(settings, dict):
            self._send_json({"error": "Invalid availability payload."}, 400)
            return

        validated_days: list[tuple[int, int, str, str]] = []
        seen_days: set[int] = set()
        for item in weekly:
            if not isinstance(item, dict):
                self._send_json({"error": "Invalid day schedule item."}, 400)
                return
            try:
                dow = int(item.get("day_of_week"))
            except (TypeError, ValueError):
                self._send_json({"error": "Invalid day_of_week."}, 400)
                return
            if dow < 0 or dow > 6 or dow in seen_days:
                self._send_json({"error": "Each weekday (0-6) must appear once."}, 400)
                return
            seen_days.add(dow)
            enabled = 1 if item.get("enabled") else 0
            start_t = validate_time_hhmm(item.get("start_time"))
            end_t = validate_time_hhmm(item.get("end_time"))
            if not start_t or not end_t or (enabled and start_t >= end_t):
                self._send_json(
                    {"error": "Each enabled day must have valid start and end times (start < end)."},
                    400,
                )
                return
            validated_days.append((dow, enabled, start_t, end_t))

        tz = validate_timezone(settings.get("timezone"))
        if not tz:
            self._send_json({"error": "Invalid practice timezone."}, 400)
            return

        try:
            buffer_min = int(settings.get("buffer_minutes", 15))
            min_notice = int(settings.get("min_notice_hours", 4))
            max_advance = int(settings.get("max_advance_days", 60))
            cancel_notice = int(settings.get("cancellation_notice_hours", 24))
            slot_interval = int(settings.get("slot_interval_minutes", 30))
        except (TypeError, ValueError):
            self._send_json({"error": "Scheduling numbers must be integers."}, 400)
            return

        if not (
            0 <= buffer_min <= 60
            and 0 <= min_notice <= 168
            and 7 <= max_advance <= 180
            and 0 <= cancel_notice <= 168
            and slot_interval in (15, 20, 30, 60)
        ):
            self._send_json({"error": "One or more scheduling settings are out of allowed bounds."}, 400)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            for dow, enabled, start_t, end_t in validated_days:
                conn.execute(
                    """
                    UPDATE weekly_availability
                    SET enabled = ?, start_time = ?, end_time = ?
                    WHERE day_of_week = ?
                    """,
                    (enabled, start_t, end_t, dow),
                )
            conn.execute(
                """
                UPDATE scheduling_settings
                SET timezone = ?, buffer_minutes = ?, min_notice_hours = ?,
                    max_advance_days = ?, cancellation_notice_hours = ?,
                    slot_interval_minutes = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    tz,
                    buffer_min,
                    min_notice,
                    max_advance,
                    cancel_notice,
                    slot_interval,
                    utc_now_iso(),
                ),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json({"ok": True})

    def _api_practitioner_add_block(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return
        start_d = validate_iso_date(body.get("startDate"))
        end_d = validate_iso_date(body.get("endDate") or body.get("startDate"))
        reason = validate_text(body.get("reason", "Time off"), max_len=120, allow_empty=False)
        if not start_d or not end_d or end_d < start_d:
            self._send_json({"error": "Please provide a valid date range (start <= end)."}, 400)
            return
        if not reason:
            self._send_json({"error": "Please include a short label for this blocked window."}, 400)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = conn.execute(
                "INSERT INTO blocked_dates (start_date, end_date, reason, created_at) VALUES (?, ?, ?, ?)",
                (start_d.isoformat(), end_d.isoformat(), reason, utc_now_iso()),
            )
            blk_id = cur.lastrowid
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json(
            {
                "blockedDate": {
                    "id": blk_id,
                    "start_date": start_d.isoformat(),
                    "end_date": end_d.isoformat(),
                    "reason": reason,
                }
            },
            201,
        )

    def _api_practitioner_remove_block(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return
        try:
            blk_id = int(body.get("id"))
        except (TypeError, ValueError):
            self._send_json({"error": "Invalid blocked date ID."}, 400)
            return

        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute("DELETE FROM blocked_dates WHERE id = ?", (blk_id,))
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        self._send_json({"ok": True})

    def _api_practitioner_save_service(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return

        name = validate_text(body.get("name"), max_len=90, allow_empty=False)
        fee_display = validate_text(body.get("fee_display"), max_len=50, allow_empty=False)
        description = validate_text(body.get("description"), max_len=500, allow_empty=False)
        try:
            duration = int(body.get("duration_minutes"))
        except (TypeError, ValueError):
            self._send_json({"error": "Duration must be a number of minutes."}, 400)
            return

        if not name or not fee_display or not description or not (10 <= duration <= 180):
            self._send_json({"error": "Please provide valid service details (10–180 min)."}, 400)
            return

        allows_telehealth = 1 if body.get("allows_telehealth") else 0
        allows_in_person = 1 if body.get("allows_in_person") else 0
        if not allows_telehealth and not allows_in_person:
            self._send_json(
                {"error": "A service must allow at least Telehealth or In-Person format."}, 400
            )
            return
        active = 1 if body.get("active", True) else 0
        service_id = body.get("id")

        conn.execute("BEGIN IMMEDIATE;")
        try:
            if service_id is not None:
                sid = int(service_id)
                conn.execute(
                    """
                    UPDATE services
                    SET name = ?, duration_minutes = ?, fee_display = ?, description = ?,
                        allows_telehealth = ?, allows_in_person = ?, active = ?
                    WHERE id = ?
                    """,
                    (
                        name,
                        duration,
                        fee_display,
                        description,
                        allows_telehealth,
                        allows_in_person,
                        active,
                        sid,
                    ),
                )
            else:
                slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "service"
                if conn.execute("SELECT 1 FROM services WHERE slug = ?", (slug,)).fetchone():
                    slug = f"{slug}-{int(time.time()) % 10000}"
                cur = conn.execute(
                    """
                    INSERT INTO services (
                        slug, name, duration_minutes, fee_display, description,
                        allows_telehealth, allows_in_person, active, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 10)
                    """,
                    (
                        slug,
                        name,
                        duration,
                        fee_display,
                        description,
                        allows_telehealth,
                        allows_in_person,
                        active,
                    ),
                )
                sid = int(cur.lastrowid)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json({"ok": True, "id": sid})

    def _api_practitioner_save_profile(self, conn: sqlite3.Connection) -> None:
        body = self._read_json_body()
        if body is None:
            return

        current = get_profile(conn)
        updated = dict(current)

        string_fields = [
            ("practitioner_name", 80),
            ("display_name", 40),
            ("headline", 140),
            ("credentials", 180),
            ("location", 140),
            ("philosophy_quote", 400),
            ("intro_summary", 400),
            ("session_fee_note", 500),
            ("payment_confirmation_policy", 800),
        ]
        for key, max_len in string_fields:
            if key in body:
                val = validate_text(body[key], max_len=max_len, allow_empty=False)
                if val is None:
                    self._send_json({"error": f"Invalid value for {key}."}, 400)
                    return
                updated[key] = val

        if "linkedin_url" in body:
            url = validate_https_url(body["linkedin_url"])
            if not url:
                self._send_json({"error": "LinkedIn URL must be a valid https:// link."}, 400)
                return
            updated["linkedin_url"] = url

        if "bio_paragraphs" in body:
            if not isinstance(body["bio_paragraphs"], list) or not (1 <= len(body["bio_paragraphs"]) <= 8):
                self._send_json({"error": "Bio must contain 1–8 paragraphs."}, 400)
                return
            cleaned_paras = []
            for p in body["bio_paragraphs"]:
                txt = validate_text(p, max_len=1200, allow_empty=False)
                if txt:
                    cleaned_paras.append(txt)
            if not cleaned_paras:
                self._send_json({"error": "Please include at least one bio paragraph."}, 400)
                return
            updated["bio_paragraphs"] = cleaned_paras

        if "specialties" in body:
            if not isinstance(body["specialties"], list) or len(body["specialties"]) > 16:
                self._send_json({"error": "Specialties list must have 16 items or fewer."}, 400)
                return
            specs = []
            for s in body["specialties"]:
                txt = validate_text(s, max_len=100, allow_empty=False)
                if txt:
                    specs.append(txt)
            updated["specialties"] = specs

        if "languages" in body:
            if not isinstance(body["languages"], list) or len(body["languages"]) > 10:
                self._send_json({"error": "Languages list must have 10 items or fewer."}, 400)
                return
            langs = []
            for lang in body["languages"]:
                txt = validate_text(lang, max_len=40, allow_empty=False)
                if txt:
                    langs.append(txt)
            if langs:
                updated["languages"] = langs

        if "credentials_timeline" in body:
            if not isinstance(body["credentials_timeline"], list) or len(body["credentials_timeline"]) > 10:
                self._send_json({"error": "Timeline must have 10 entries or fewer."}, 400)
                return
            cleaned_timeline = []
            for item in body["credentials_timeline"]:
                if not isinstance(item, dict):
                    continue
                period = validate_text(item.get("period", ""), max_len=50, allow_empty=False)
                title = validate_text(item.get("title", ""), max_len=140, allow_empty=False)
                detail = validate_text(item.get("detail", ""), max_len=400, allow_empty=True)
                if period and title:
                    cleaned_timeline.append(
                        {"period": period, "title": title, "detail": detail or ""}
                    )
            if cleaned_timeline:
                updated["credentials_timeline"] = cleaned_timeline

        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "UPDATE practitioner_profile SET profile_json = ?, updated_at = ? WHERE id = 1",
                (json.dumps(updated), utc_now_iso()),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        self._send_json({"ok": True, "profile": updated})


def run_cli_init_practitioner() -> None:
    """Interactive CLI helper to create Nilofer's practitioner account without secrets in code/logs."""
    init_db()
    conn = get_connection()
    try:
        if practitioner_exists(conn):
            print("A practitioner account is already initialized.")
            return
        name = input("Practitioner Name [Nilofer Zafar]: ").strip() or "Nilofer Zafar"
        email = validate_email(input("Practitioner Email: "))
        if not email:
            print("Invalid email address.", file=sys.stderr)
            sys.exit(1)
        password = getpass.getpass("Passphrase (12+ chars): ")
        confirm = getpass.getpass("Confirm Passphrase: ")
        if password != confirm:
            print("Passphrases do not match.", file=sys.stderr)
            sys.exit(1)
        ok, msg = validate_password_strength(password, email=email)
        if not ok:
            print(msg, file=sys.stderr)
            sys.exit(1)
        pw_hash, pw_salt = hash_password(password)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO users (email, full_name, role, password_hash, password_salt, active, created_at)
            VALUES (?, ?, 'practitioner', ?, ?, 1, ?)
            """,
            (email, name, pw_hash, pw_salt, utc_now_iso()),
        )
        conn.execute("COMMIT;")
        print("Practitioner account initialized successfully.")
    finally:
        conn.close()


def create_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Server must bind strictly to localhost / 127.0.0.1.")
    init_db()
    return ThreadingHTTPServer((host, port), NymphaeaHandler)


def run_cli_connect_ical() -> None:
    """Interactive helper to connect a Google Calendar Secret/Public iCal (.ics) feed.

    Requires zero Google Cloud setup: pulls recurring & one-off 'Available' windows and busy
    blocks directly from Google Calendar every 60 seconds automatically.
    """
    init_db()
    print("\n=== Nymphaea Mind — Automated Google Calendar iCal Sync Setup ===")
    print("In Google Calendar -> Settings -> select your calendar -> Integrate calendar ->")
    print("copy 'Secret address in iCal format' (starts with https://calendar.google.com/calendar/ical/...).\n")
    raw_avail = (
        os.getenv("GOOGLE_CALENDAR_ICAL_AVAILABILITY_URL", "").strip()
        or os.getenv("GOOGLE_CALENDAR_ICAL_URL", "").strip()
        or getpass.getpass("Google Calendar Secret/Public iCal URL (.ics): ").strip()
    )
    try:
        ical_avail = validate_google_ical_url(raw_avail)
    except ValueError as err:
        print(f"Invalid iCal URL: {err}", file=sys.stderr)
        sys.exit(1)
    if not ical_avail:
        print("An iCal URL is required.", file=sys.stderr)
        sys.exit(1)

    raw_busy = (
        os.getenv("GOOGLE_CALENDAR_ICAL_BUSY_URL", "").strip()
        or getpass.getpass("Optional separate Busy Calendar iCal URL (press Enter if using one calendar): ").strip()
    )
    ical_busy = ""
    if raw_busy:
        try:
            ical_busy = validate_google_ical_url(raw_busy)
        except ValueError as err:
            print(f"Invalid Busy iCal URL: {err}", file=sys.stderr)
            sys.exit(1)

    keyword = (
        os.getenv("GOOGLE_CALENDAR_AVAILABILITY_KEYWORD", "").strip()
        or input(f"Event title keyword(s) marking open slots [{DEFAULT_AVAILABILITY_KEYWORD}]: ").strip()
        or DEFAULT_AVAILABILITY_KEYWORD
    )

    conn = get_connection()
    try:
        existing = get_calendar_settings(conn)
        conn.execute("BEGIN IMMEDIATE;")
        save_calendar_settings(
            conn,
            enabled=True,
            calendar_id=existing["calendarId"],
            host_email=existing["hostEmail"],
            appointment_schedule_url=existing["appointmentScheduleUrl"],
            auth_mode=existing["authMode"],
            confirm_only_after_payment=existing["confirmOnlyAfterPayment"],
            default_session_platform=existing["defaultSessionPlatform"],
            fallback_meeting_url=existing["fallbackMeetingUrl"],
            send_calendar_invites=existing["sendCalendarInvites"],
            availability_mode="calendar_windows",
            availability_keyword=keyword,
            ical_availability_url=ical_avail,
            ical_busy_url=ical_busy,
            updated_at=utc_now_iso(),
        )
        conn.execute("COMMIT;")
        res = sync_calendar_now(conn)
        print(
            f"\nLive sync result: status={res['status']}, "
            f"open windows={res['windowCount']}, busy blocks={res['busyCount']}"
        )
        if not res["ok"]:
            print(f"Error: {res.get('error')}", file=sys.stderr)
            sys.exit(1)
        services = get_services(conn, active_only=True)
        if services:
            sched = get_scheduling_settings(conn)
            nxt = get_next_available_slot(conn, services[0]["id"], sched["timezone"])
            slot = nxt.get("nextSlot")
            if slot:
                print(f"Next available session on website: {slot['localDate']} at {slot['localLabel']}")
            else:
                print(
                    f"No open sessions found yet. Add an event titled '{keyword.split(',')[0].strip()}' "
                    "on your Google Calendar and the website will pick it up automatically within 60 seconds."
                )
    finally:
        conn.close()


def run_cli_connect_google_calendar() -> None:
    """Interactive one-time OAuth 2.0 helper to connect the host's Google Calendar.

    Binds a temporary loopback callback strictly on 127.0.0.1:8085, captures the
    one-time OAuth authorization code with CSRF state verification, exchanges it for
    an offline refresh token, encrypts credentials with AES-256-GCM in SQLite,
    and runs an immediate availability sync.
    """
    import urllib.parse

    init_db()
    client_id = (
        os.getenv("GOOGLE_CALENDAR_CLIENT_ID", "").strip()
        or input("Google OAuth Client ID: ").strip()
    )
    client_secret = (
        os.getenv("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()
        or getpass.getpass("Google OAuth Client Secret: ").strip()
    )
    calendar_id = (
        os.getenv("GOOGLE_CALENDAR_ID", "").strip()
        or input("Primary Google Calendar ID [primary]: ").strip()
        or "primary"
    )
    avail_cal_id = (
        os.getenv("GOOGLE_AVAILABILITY_CALENDAR_ID", "").strip()
        or input("Optional dedicated Availability Calendar ID (Enter to use same calendar with 'Available' events): ").strip()
    )
    avail_keyword = (
        os.getenv("GOOGLE_CALENDAR_AVAILABILITY_KEYWORD", "").strip()
        or input(f"Event title keyword(s) marking open slots [{DEFAULT_AVAILABILITY_KEYWORD}]: ").strip()
        or DEFAULT_AVAILABILITY_KEYWORD
    )
    avail_mode = (
        os.getenv("GOOGLE_CALENDAR_AVAILABILITY_MODE", "").strip().lower()
        or input("Availability mode ('calendar_windows' = strict Google Calendar windows, 'auto' = smart default) [calendar_windows]: ").strip().lower()
        or "calendar_windows"
    )
    if avail_mode not in VALID_AVAILABILITY_MODES:
        avail_mode = "calendar_windows"
    default_host = calendar_id if "@" in calendar_id else ""
    host_email_prompt = f"Host Notification Email [{default_host}]: " if default_host else "Host Notification Email: "
    host_email_in = (
        os.getenv("GOOGLE_CALENDAR_HOST_EMAIL", "").strip()
        or input(host_email_prompt).strip()
        or default_host
    )
    host_email = validate_email(host_email_in) or ""

    if not client_id or not client_secret:
        print("Client ID and Client Secret are required.", file=sys.stderr)
        sys.exit(1)

    redirect_uri = "http://127.0.0.1:8085/oauth2callback"
    expected_state = generate_session_token()
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_CALENDAR_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": expected_state,
        }
    )

    result_box: dict[str, str] = {}

    class _OAuthCallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/oauth2callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            state_val = (qs.get("state") or [""])[0]
            if not state_val or not hmac.compare_digest(state_val, expected_state):
                result_box["error"] = "OAuth state mismatch."
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Security check failed (state mismatch). You may close this window.")
                return
            if qs.get("error"):
                result_box["error"] = qs["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authorization denied. You may close this window.")
                return
            result_box["code"] = (qs.get("code") or [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<!DOCTYPE html><html><body style='font-family:sans-serif;padding:40px'>"
                b"<h2>Nymphaea Mind Connected to Google Calendar</h2>"
                b"<p>You may close this tab and return to your terminal.</p></body></html>"
            )

    cb_server = ThreadingHTTPServer(("127.0.0.1", 8085), _OAuthCallbackHandler)
    print("\nOpen this URL in your browser (signed in as the Google Calendar owner):\n")
    print(auth_url)
    print("\nWaiting for Google authorization callback on http://127.0.0.1:8085/oauth2callback ...")
    try:
        cb_server.handle_request()
    finally:
        cb_server.server_close()

    if result_box.get("error") or not result_box.get("code"):
        print(f"Authorization failed: {result_box.get('error', 'No authorization code received')}", file=sys.stderr)
        sys.exit(1)

    token_data = exchange_oauth_auth_code(
        client_id=client_id,
        client_secret=client_secret,
        code=result_box["code"],
        redirect_uri=redirect_uri,
    )
    refresh_token = str(token_data.get("refresh_token", "")).strip()
    if not refresh_token:
        print(
            "Google did not return a refresh_token. Revoke prior test app access in Google Account Security and retry.",
            file=sys.stderr,
        )
        sys.exit(1)

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        save_calendar_settings(
            conn,
            enabled=True,
            calendar_id=calendar_id,
            host_email=host_email,
            appointment_schedule_url=DEFAULT_APPOINTMENT_SCHEDULE_URL,
            auth_mode="oauth2",
            confirm_only_after_payment=False,
            default_session_platform="Google Meet",
            fallback_meeting_url="",
            send_calendar_invites=True,
            availability_mode=avail_mode,
            availability_calendar_id=avail_cal_id,
            availability_keyword=avail_keyword,
            new_credentials={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
            },
            updated_at=utc_now_iso(),
        )
        conn.execute("COMMIT;")
        check = test_calendar_connection(conn)
        print("Connection test:", check.get("message"), check.get("calendarSummary", ""))
        res = sync_calendar_now(conn)
        print(
            f"Initial live sync: status={res['status']}, "
            f"open windows={res['windowCount']}, busy blocks={res['busyCount']}"
        )
        services = get_services(conn, active_only=True)
        if services:
            sched = get_scheduling_settings(conn)
            nxt = get_next_available_slot(conn, services[0]["id"], sched["timezone"])
            slot = nxt.get("nextSlot")
            if slot:
                print(f"Next available session on website: {slot['localDate']} at {slot['localLabel']}")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Nymphaea Mind Therapy Scheduling Server")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    parser.add_argument(
        "--init-practitioner",
        action="store_true",
        help="Interactively create the initial practitioner account.",
    )
    parser.add_argument(
        "--connect-ical",
        action="store_true",
        help="Connect a Google Calendar Secret/Public iCal (.ics) URL for automated live availability sync.",
    )
    parser.add_argument(
        "--connect-google-calendar",
        action="store_true",
        help="Interactively authorize and connect Google Calendar via OAuth 2.0 (two-way sync + booking write-back).",
    )
    args = parser.parse_args()

    if args.init_practitioner:
        run_cli_init_practitioner()
        return
    if args.connect_ical:
        run_cli_connect_ical()
        return
    if args.connect_google_calendar:
        run_cli_connect_google_calendar()
        return

    server = create_server(host="127.0.0.1", port=args.port)
    start_sync_poller()
    logger.info("Nymphaea Mind server running at http://127.0.0.1:%d", args.port)
    if not is_https_mode():
        logger.info(
            "Running in local HTTP mode. Set NYMPHAEA_HTTPS=1 behind TLS 1.2+ in production for __Host- Secure cookies."
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down Nymphaea Mind server...")
    finally:
        stop_sync_poller()
        server.server_close()


if __name__ == "__main__":
    main()
