"""Google Calendar API v3 integration for Nymphaea Mind.

Uses only the Python standard library + already-installed `cryptography` package
(zero additional third-party dependencies).

Supports two server-side authentication modes (BFF pattern — credentials never touch the browser):
1. OAuth 2.0 Refresh Token (`oauth2`):
   - Env vars: GOOGLE_CALENDAR_CLIENT_ID, GOOGLE_CALENDAR_CLIENT_SECRET,
     GOOGLE_CALENDAR_REFRESH_TOKEN, GOOGLE_CALENDAR_ID, GOOGLE_CALENDAR_HOST_EMAIL
   - Or AES-256-GCM encrypted credentials saved via `python3 server.py --connect-google-calendar`
     or the Practitioner API.
2. Service Account JSON (`service_account`):
   - Env vars: GOOGLE_SERVICE_ACCOUNT_JSON (raw JSON string or absolute file path),
     GOOGLE_CALENDAR_ID, GOOGLE_CALENDAR_HOST_EMAIL
   - Signs RS256 JWT assertion locally with `cryptography` and exchanges at Google's token endpoint.

Security guarantees:
- Strict HTTPS-only endpoints (`oauth2.googleapis.com`, `www.googleapis.com`).
- Never logs OAuth secrets, private keys, access tokens, or client PII.
- Privacy-conscious event titles and descriptions: clinical intake notes are NEVER
  written to shared Google Calendar events or invites.
- Fails gracefully if not configured or temporarily unreachable.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from backend.security import decrypt_field, encrypt_field

logger = logging.getLogger("nymphaea.google_calendar")

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"
GOOGLE_CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"
DEFAULT_APPOINTMENT_SCHEDULE_URL = "https://calendar.app.google/UC29q9EmHEpd1AXb6"
DEFAULT_APPOINTMENT_EMBED_URL = (
    "https://calendar.google.com/calendar/appointments/schedules/"
    "AcZssZ3tjlaZXhT0uE7nGQclIKe05dqRd0TTRR2-k91OZpTgKhZb0YQxLJ_8EokrsO3aQWIdZGlfnM8b?gv=true"
)
HTTP_TIMEOUT_SECONDS = 8.0
ICAL_HTTP_TIMEOUT_SECONDS = 10.0
MAX_ICAL_BYTES = 5 * 1024 * 1024
FREEBUSY_CACHE_TTL_SECONDS = 15.0
DEFAULT_AVAILABILITY_KEYWORD = "Available,Open,Therapy Hours"
VALID_AVAILABILITY_MODES = ("auto", "calendar_windows", "freebusy_only")


def validate_google_ical_url(raw_url: str) -> str:
    """Strictly allow-list Google Calendar HTTPS iCal (.ics) feed URLs (SSRF defense)."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if len(url) > 600:
        raise ValueError("Google Calendar iCal URL is too long.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("Google Calendar iCal URL must use HTTPS.")
    if parsed.netloc != "calendar.google.com" or parsed.username or parsed.password or parsed.port:
        raise ValueError("iCal URL must point directly to https://calendar.google.com/calendar/ical/...")
    if not parsed.path.startswith("/calendar/ical/") or not parsed.path.endswith(".ics"):
        raise ValueError("iCal URL path must be a Google Calendar /calendar/ical/.../*.ics feed.")
    if ".." in parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Invalid characters or query parameters in Google Calendar iCal URL.")
    return url


class _StrictGoogleIcalRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that leave the allow-listed Google Calendar iCal origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_google_ical_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_google_ical_feed(url: str) -> str:
    """Fetch a Google Calendar .ics feed securely with SSRF allow-list & size cap."""
    safe_url = validate_google_ical_url(url)
    req_headers = {"Accept": "text/calendar, text/plain;q=0.9", "User-Agent": "NymphaeaMind-CalendarSync/1.0"}
    if _HTTP_TRANSPORT is not None:
        status, raw = _HTTP_TRANSPORT("GET", safe_url, req_headers, None)
        if status != 200:
            raise RuntimeError(f"Google Calendar iCal feed returned HTTP {status}.")
        if len(raw) > MAX_ICAL_BYTES:
            raise RuntimeError("Google Calendar iCal feed exceeded maximum allowed size.")
        return raw.decode("utf-8", errors="replace")

    opener = urllib.request.build_opener(_StrictGoogleIcalRedirectHandler())
    req = urllib.request.Request(safe_url, headers=req_headers, method="GET")
    try:
        with opener.open(req, timeout=ICAL_HTTP_TIMEOUT_SECONDS) as resp:
            status = int(getattr(resp, "status", 200))
            if status != 200:
                raise RuntimeError(f"Google Calendar iCal feed returned HTTP {status}.")
            raw = resp.read(MAX_ICAL_BYTES + 1)
            if len(raw) > MAX_ICAL_BYTES:
                raise RuntimeError("Google Calendar iCal feed exceeded maximum allowed size.")
            return raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Google Calendar iCal feed returned HTTP {err.code}.") from err

_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}

_FREEBUSY_LOCK = threading.Lock()
_FREEBUSY_CACHE: dict[tuple[str, str, str], tuple[list[tuple[datetime, datetime]], float]] = {}
_CACHE_EPOCH = 0

# Optional test transport override: fn(method, url, headers, body_bytes) -> (status_code, body_bytes)
_HTTP_TRANSPORT: Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]] | None = None


def get_cache_epoch() -> int:
    with _FREEBUSY_LOCK:
        return _CACHE_EPOCH


def set_http_transport_for_testing(
    transport: Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]] | None,
) -> None:
    """Inject a mock HTTP transport during unit tests and reset caches."""
    global _HTTP_TRANSPORT
    _HTTP_TRANSPORT = transport
    clear_caches()


def clear_caches() -> None:
    global _CACHE_EPOCH
    with _TOKEN_LOCK:
        _TOKEN_CACHE.clear()
    with _FREEBUSY_LOCK:
        _FREEBUSY_CACHE.clear()
        _CACHE_EPOCH += 1


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, bytes]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.netloc not in (
        "oauth2.googleapis.com",
        "www.googleapis.com",
    ):
        raise ValueError("Refused outbound request to untrusted Google API host.")

    req_headers = dict(headers or {})
    if _HTTP_TRANSPORT is not None:
        return _HTTP_TRANSPORT(method, url, req_headers, body)

    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as err:
        return int(err.code), err.read()


def _load_env_credentials() -> tuple[str, dict[str, Any]] | None:
    """Check environment variables for Google Calendar credentials (env overrides DB)."""
    sa_raw = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if sa_raw:
        try:
            if sa_raw.startswith("{"):
                sa_data = json.loads(sa_raw)
            else:
                sa_path = Path(sa_raw).resolve(strict=True)
                sa_data = json.loads(sa_path.read_text(encoding="utf-8"))
            if isinstance(sa_data, dict) and sa_data.get("client_email") and sa_data.get("private_key"):
                return "service_account", sa_data
        except Exception:
            logger.error("Failed to parse GOOGLE_SERVICE_ACCOUNT_JSON from environment.")

    client_id = os.getenv("GOOGLE_CALENDAR_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("GOOGLE_CALENDAR_REFRESH_TOKEN", "").strip()
    if client_id and client_secret and refresh_token:
        return (
            "oauth2",
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
            },
        )
    return None


def _load_env_ical_urls() -> tuple[str, str]:
    avail_raw = (
        os.getenv("GOOGLE_CALENDAR_ICAL_AVAILABILITY_URL", "").strip()
        or os.getenv("GOOGLE_CALENDAR_ICAL_URL", "").strip()
    )
    busy_raw = os.getenv("GOOGLE_CALENDAR_ICAL_BUSY_URL", "").strip()
    avail_url = ""
    busy_url = ""
    if avail_raw:
        try:
            avail_url = validate_google_ical_url(avail_raw)
        except ValueError:
            logger.error("Ignored invalid GOOGLE_CALENDAR_ICAL_URL from environment.")
    if busy_raw:
        try:
            busy_url = validate_google_ical_url(busy_raw)
        except ValueError:
            logger.error("Ignored invalid GOOGLE_CALENDAR_ICAL_BUSY_URL from environment.")
    return avail_url, busy_url


def resolve_ical_urls(conn: sqlite3.Connection) -> tuple[str, str]:
    """Resolve active Google Calendar iCal feed URLs from env or encrypted DB (internal use only)."""
    env_avail, env_busy = _load_env_ical_urls()
    row = conn.execute(
        "SELECT ical_availability_url_enc, ical_busy_url_enc FROM google_calendar_config WHERE id = 1"
    ).fetchone()
    db_avail = decrypt_field(row["ical_availability_url_enc"]) if row and row["ical_availability_url_enc"] else ""
    db_busy = decrypt_field(row["ical_busy_url_enc"]) if row and row["ical_busy_url_enc"] else ""
    avail = env_avail or db_avail
    busy = env_busy or db_busy
    try:
        avail = validate_google_ical_url(avail) if avail else ""
    except ValueError:
        avail = ""
    try:
        busy = validate_google_ical_url(busy) if busy else ""
    except ValueError:
        busy = ""
    return avail, busy


def get_calendar_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return Google Calendar configuration merged with environment overrides (no plaintext secrets)."""
    row = conn.execute("SELECT * FROM google_calendar_config WHERE id = 1").fetchone()
    db_cfg = dict(row) if row else {}

    env_creds = _load_env_credentials()
    env_ical_avail, env_ical_busy = _load_env_ical_urls()
    db_has_creds = bool(db_cfg.get("credentials_enc"))
    db_has_ical_avail = bool(db_cfg.get("ical_availability_url_enc"))
    db_has_ical_busy = bool(db_cfg.get("ical_busy_url_enc"))

    has_ical_avail = bool(env_ical_avail or db_has_ical_avail)
    has_ical_busy = bool(env_ical_busy or db_has_ical_busy)

    env_cal_id = os.getenv("GOOGLE_CALENDAR_ID", "").strip()
    calendar_id = env_cal_id or (db_cfg.get("calendar_id") or "primary")
    env_avail_cal_id = os.getenv("GOOGLE_AVAILABILITY_CALENDAR_ID", "").strip()
    availability_calendar_id = env_avail_cal_id or (db_cfg.get("availability_calendar_id") or "")

    env_mode = os.getenv("GOOGLE_CALENDAR_AVAILABILITY_MODE", "").strip().lower()
    raw_mode = env_mode or str(db_cfg.get("availability_mode") or "auto").strip().lower()
    availability_mode = raw_mode if raw_mode in VALID_AVAILABILITY_MODES else "auto"

    env_keyword = os.getenv("GOOGLE_CALENDAR_AVAILABILITY_KEYWORD", "").strip()
    availability_keyword = (
        env_keyword or str(db_cfg.get("availability_keyword") or DEFAULT_AVAILABILITY_KEYWORD).strip()
        or DEFAULT_AVAILABILITY_KEYWORD
    )

    raw_poll = os.getenv("GOOGLE_CALENDAR_POLL_SECONDS", "").strip() or str(
        db_cfg.get("poll_interval_seconds") or 60
    )
    try:
        poll_interval_seconds = max(15, min(3600, int(raw_poll)))
    except ValueError:
        poll_interval_seconds = 60

    env_host_email = (
        os.getenv("GOOGLE_CALENDAR_HOST_EMAIL", "").strip()
        or os.getenv("HOST_EMAIL", "").strip()
    )
    host_email = env_host_email or (db_cfg.get("host_email") or "")
    if not host_email and "@" in calendar_id:
        host_email = calendar_id
    schedule_url = (
        os.getenv("GOOGLE_APPOINTMENT_SCHEDULE_URL", "").strip()
        or db_cfg.get("appointment_schedule_url")
        or DEFAULT_APPOINTMENT_SCHEDULE_URL
    )
    embed_url = (
        os.getenv("GOOGLE_APPOINTMENT_EMBED_URL", "").strip()
        or DEFAULT_APPOINTMENT_EMBED_URL
    )
    if not embed_url.startswith("https://calendar.google.com/calendar/appointments/"):
        embed_url = DEFAULT_APPOINTMENT_EMBED_URL
    auth_mode = env_creds[0] if env_creds else (db_cfg.get("auth_mode") or "oauth2")
    has_creds = env_creds is not None or db_has_creds
    enabled = (
        bool(db_cfg.get("enabled", 0))
        or os.getenv("GOOGLE_CALENDAR_ENABLED", "").strip() == "1"
        or bool(env_ical_avail or env_ical_busy)
    )

    availability_synced = bool(enabled and (has_creds or has_ical_avail or has_ical_busy))

    return {
        "enabled": enabled,
        "calendarId": calendar_id,
        "availabilityCalendarId": availability_calendar_id,
        "availabilityMode": availability_mode,
        "availabilityKeyword": availability_keyword,
        "hostEmail": host_email,
        "appointmentScheduleUrl": schedule_url,
        "appointmentEmbedUrl": embed_url,
        "authMode": auth_mode,
        "hasCredentials": has_creds,
        "hasIcalAvailabilityUrl": has_ical_avail,
        "hasIcalBusyUrl": has_ical_busy,
        "credentialsSource": "environment" if env_creds else ("encrypted_db" if db_has_creds else "none"),
        "calendarConnected": bool(enabled and has_creds),
        "availabilitySynced": availability_synced,
        "pollIntervalSeconds": poll_interval_seconds,
        "lastSyncAt": str(db_cfg.get("last_sync_at") or ""),
        "lastSyncStatus": str(db_cfg.get("last_sync_status") or "never"),
        "lastSyncError": str(db_cfg.get("last_sync_error") or ""),
        "syncedWindowCount": int(db_cfg.get("synced_window_count") or 0),
        "syncedBusyCount": int(db_cfg.get("synced_busy_count") or 0),
        "confirmOnlyAfterPayment": bool(db_cfg.get("confirm_only_after_payment", 0)),
        "defaultSessionPlatform": db_cfg.get("default_session_platform") or "Google Meet",
        "fallbackMeetingUrl": db_cfg.get("fallback_meeting_url") or "",
        "sendCalendarInvites": bool(db_cfg.get("send_calendar_invites", 1)),
    }


def _resolve_credentials(conn: sqlite3.Connection) -> tuple[str, dict[str, Any]] | None:
    """Resolve active credentials from env or encrypted DB (internal use only)."""
    env_creds = _load_env_credentials()
    if env_creds:
        return env_creds
    row = conn.execute(
        "SELECT auth_mode, credentials_enc FROM google_calendar_config WHERE id = 1"
    ).fetchone()
    if not row or not row["credentials_enc"]:
        return None
    raw = decrypt_field(row["credentials_enc"])
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return row["auth_mode"] or "oauth2", parsed


def save_calendar_settings(
    conn: sqlite3.Connection,
    *,
    enabled: bool,
    calendar_id: str,
    auth_mode: str,
    confirm_only_after_payment: bool,
    default_session_platform: str,
    fallback_meeting_url: str,
    send_calendar_invites: bool,
    host_email: str = "",
    appointment_schedule_url: str = DEFAULT_APPOINTMENT_SCHEDULE_URL,
    availability_mode: str | None = None,
    availability_calendar_id: str | None = None,
    availability_keyword: str | None = None,
    ical_availability_url: str | None = None,
    ical_busy_url: str | None = None,
    clear_ical_urls: bool = False,
    poll_interval_seconds: int | None = None,
    new_credentials: dict[str, Any] | None = None,
    clear_credentials: bool = False,
    updated_at: str,
) -> dict[str, Any]:
    """Persist practitioner Google Calendar configuration with AES-256-GCM encrypted secrets."""
    existing = conn.execute(
        """
        SELECT credentials_enc, host_email, appointment_schedule_url,
               availability_mode, availability_calendar_id, availability_keyword,
               ical_availability_url_enc, ical_busy_url_enc, poll_interval_seconds
        FROM google_calendar_config WHERE id = 1
        """
    ).fetchone()
    creds_enc = existing["credentials_enc"] if existing else ""
    final_host_email = host_email.strip() if host_email else (existing["host_email"] if existing else "")
    final_sched_url = (
        appointment_schedule_url.strip()
        if appointment_schedule_url
        else (existing["appointment_schedule_url"] if existing else DEFAULT_APPOINTMENT_SCHEDULE_URL)
    )

    final_avail_mode = (
        availability_mode.strip().lower()
        if availability_mode is not None and availability_mode.strip().lower() in VALID_AVAILABILITY_MODES
        else (existing["availability_mode"] if existing else "auto")
    )
    final_avail_cal_id = (
        availability_calendar_id.strip()
        if availability_calendar_id is not None
        else (existing["availability_calendar_id"] if existing else "")
    )
    final_avail_kw = (
        availability_keyword.strip() or DEFAULT_AVAILABILITY_KEYWORD
        if availability_keyword is not None
        else (existing["availability_keyword"] if existing else DEFAULT_AVAILABILITY_KEYWORD)
    )
    final_poll = (
        max(15, min(3600, int(poll_interval_seconds)))
        if poll_interval_seconds is not None
        else int(existing["poll_interval_seconds"] if existing else 60)
    )

    ical_avail_enc = existing["ical_availability_url_enc"] if existing else ""
    ical_busy_enc = existing["ical_busy_url_enc"] if existing else ""
    if clear_ical_urls:
        ical_avail_enc = ""
        ical_busy_enc = ""
    else:
        if ical_availability_url is not None:
            cleaned = validate_google_ical_url(ical_availability_url)
            ical_avail_enc = encrypt_field(cleaned) if cleaned else ""
        if ical_busy_url is not None:
            cleaned_busy = validate_google_ical_url(ical_busy_url)
            ical_busy_enc = encrypt_field(cleaned_busy) if cleaned_busy else ""

    if clear_credentials:
        creds_enc = ""
    elif new_credentials is not None:
        creds_enc = encrypt_field(json.dumps(new_credentials))

    conn.execute(
        """
        UPDATE google_calendar_config
        SET enabled = ?, calendar_id = ?, host_email = ?, appointment_schedule_url = ?,
            auth_mode = ?, credentials_enc = ?, confirm_only_after_payment = ?,
            default_session_platform = ?, fallback_meeting_url = ?,
            send_calendar_invites = ?, availability_mode = ?, availability_calendar_id = ?,
            availability_keyword = ?, ical_availability_url_enc = ?, ical_busy_url_enc = ?,
            poll_interval_seconds = ?, last_sync_at = '', last_sync_status = 'never',
            last_sync_error = '', synced_window_count = 0, synced_busy_count = 0, updated_at = ?
        WHERE id = 1
        """,
        (
            1 if enabled else 0,
            calendar_id,
            final_host_email,
            final_sched_url,
            auth_mode,
            creds_enc,
            1 if confirm_only_after_payment else 0,
            default_session_platform,
            fallback_meeting_url,
            1 if send_calendar_invites else 0,
            final_avail_mode,
            final_avail_cal_id,
            final_avail_kw,
            ical_avail_enc,
            ical_busy_enc,
            final_poll,
            updated_at,
        ),
    )
    conn.execute("DELETE FROM calendar_sync_windows")
    conn.execute("DELETE FROM calendar_sync_busy")
    clear_caches()
    return get_calendar_settings(conn)


def exchange_oauth_auth_code(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """Exchange a one-time OAuth 2.0 authorization code for an offline refresh token."""
    form_body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    status, raw = _http_request(
        "POST",
        GOOGLE_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=form_body,
    )
    if status != 200:
        raise RuntimeError(f"Google OAuth code exchange failed with HTTP {status}.")
    return json.loads(raw.decode("utf-8"))


def _fetch_access_token(auth_mode: str, creds: dict[str, Any]) -> str | None:
    """Obtain a short-lived Google OAuth2 access token and cache it until expiry."""
    cache_key = f"{auth_mode}:{creds.get('client_email') or creds.get('client_id') or 'default'}"
    now = time.time()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > now + 60:
            return cached[0]

    if auth_mode == "service_account":
        client_email = str(creds.get("client_email", "")).strip()
        private_key_pem = str(creds.get("private_key", "")).strip()
        if not client_email or not private_key_pem:
            return None
        try:
            header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
            iat = int(now)
            claim_set: dict[str, Any] = {
                "iss": client_email,
                "scope": GOOGLE_CALENDAR_SCOPE,
                "aud": GOOGLE_TOKEN_URL,
                "iat": iat,
                "exp": iat + 3600,
            }
            if creds.get("delegated_subject"):
                claim_set["sub"] = str(creds["delegated_subject"]).strip()
            claims_b64 = _b64url(json.dumps(claim_set).encode("utf-8"))
            signing_input = f"{header_b64}.{claims_b64}".encode("ascii")

            private_key = serialization.load_pem_private_key(
                private_key_pem.encode("utf-8"), password=None
            )
            signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
            assertion = f"{header_b64}.{claims_b64}.{_b64url(signature)}"

            form_body = urllib.parse.urlencode(
                {
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                }
            ).encode("utf-8")
        except Exception:
            logger.error("Failed to construct Service Account JWT assertion.")
            return None
    else:
        client_id = str(creds.get("client_id", "")).strip()
        client_secret = str(creds.get("client_secret", "")).strip()
        refresh_token = str(creds.get("refresh_token", "")).strip()
        if not (client_id and client_secret and refresh_token):
            return None
        form_body = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")

    try:
        status, raw = _http_request(
            "POST",
            GOOGLE_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=form_body,
        )
        if status != 200:
            logger.warning("Google OAuth token exchange returned HTTP %d.", status)
            return None
        payload = json.loads(raw.decode("utf-8"))
        token = str(payload.get("access_token", "")).strip()
        expires_in = int(payload.get("expires_in", 3500))
        if not token:
            return None
        with _TOKEN_LOCK:
            _TOKEN_CACHE[cache_key] = (token, now + max(120, expires_in))
        return token
    except Exception:
        logger.warning("Google OAuth token exchange failed due to transport or parse error.")
        return None


def _parse_rfc3339_utc(raw: str) -> datetime:
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def list_calendar_events(
    conn: sqlite3.Connection,
    calendar_id: str,
    window_start_utc: datetime,
    window_end_utc: datetime,
) -> list[dict[str, Any]] | None:
    """List expanded single-instance events from Google Calendar API v3 in a UTC window.

    Returns None when credentials are unavailable or the API call fails (distinguishing failure
    from a legitimately empty list `[]`).
    """
    cfg = get_calendar_settings(conn)
    if not cfg["calendarConnected"]:
        return None
    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return None
    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return None

    cal_encoded = urllib.parse.quote(calendar_id or cfg["calendarId"], safe="")
    t_min = window_start_utc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    t_max = window_end_utc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    items: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(5):
        params: dict[str, str] = {
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeMin": t_min,
            "timeMax": t_max,
            "maxResults": "2500",
        }
        if page_token:
            params["pageToken"] = page_token
        url = (
            f"{GOOGLE_CALENDAR_API_BASE}/calendars/{cal_encoded}/events?"
            f"{urllib.parse.urlencode(params)}"
        )
        try:
            status, raw = _http_request(
                "GET",
                url,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if status != 200:
                logger.warning("Google Calendar events.list returned HTTP %d.", status)
                return None
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            logger.warning("Google Calendar events.list failed due to transport or parse error.")
            return None

        if not isinstance(payload, dict) or "items" not in payload:
            return None
        batch = payload.get("items") or []
        if isinstance(batch, list):
            items.extend(batch)
        page_token = str(payload.get("nextPageToken") or "").strip()
        if not page_token:
            break

    return items


def query_freebusy_intervals(
    conn: sqlite3.Connection,
    window_start_utc: datetime,
    window_end_utc: datetime,
    *,
    bypass_cache: bool = False,
) -> list[tuple[datetime, datetime]]:
    """Query Google Calendar FreeBusy API for busy blocks in [window_start, window_end].

    Returns [] safely when Google Calendar integration is disabled or unconfigured.
    """
    cfg = get_calendar_settings(conn)
    if not cfg["calendarConnected"]:
        return []

    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return []

    calendar_id = cfg["calendarId"]
    t_min = window_start_utc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    t_max = window_end_utc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    cache_key = (calendar_id, t_min, t_max)
    now = time.monotonic()
    if not bypass_cache:
        with _FREEBUSY_LOCK:
            cached = _FREEBUSY_CACHE.get(cache_key)
            if cached and cached[1] > now:
                return list(cached[0])

    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return []

    payload = {
        "timeMin": t_min,
        "timeMax": t_max,
        "items": [{"id": calendar_id}],
    }
    try:
        status, raw = _http_request(
            "POST",
            f"{GOOGLE_CALENDAR_API_BASE}/freeBusy",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            body=json.dumps(payload).encode("utf-8"),
        )
        if status != 200:
            logger.warning("Google Calendar freeBusy returned HTTP %d.", status)
            return []
        data = json.loads(raw.decode("utf-8"))
        cal_data = (data.get("calendars") or {}).get(calendar_id) or {}
        busy_items = cal_data.get("busy") or []
        intervals: list[tuple[datetime, datetime]] = []
        for item in busy_items:
            if item.get("start") and item.get("end"):
                intervals.append(
                    (_parse_rfc3339_utc(item["start"]), _parse_rfc3339_utc(item["end"]))
                )
        with _FREEBUSY_LOCK:
            _FREEBUSY_CACHE[cache_key] = (intervals, now + FREEBUSY_CACHE_TTL_SECONDS)
            if len(_FREEBUSY_CACHE) > 200:
                stale = [k for k, v in _FREEBUSY_CACHE.items() if v[1] <= now]
                for k in stale:
                    del _FREEBUSY_CACHE[k]
        return intervals
    except Exception:
        logger.warning("Google Calendar freeBusy query failed; falling back to local bookings.")
        return []


def create_calendar_event(
    conn: sqlite3.Connection,
    *,
    reference_code: str,
    service_name: str,
    duration_minutes: int = 50,
    fee_display: str = "",
    modality: str,
    slot_start_utc: str,
    slot_end_utc: str,
    client_name: str,
    client_email: str,
    client_timezone: str,
    payment_method: str = "",
    payment_reference: str = "",
    payment_status: str,
    practitioner_name: str,
    cancellation_notice_hours: int,
) -> dict[str, Any]:
    """Create a populated Google Calendar event with Google Meet link and client + host invites.

    Populates session type, duration, fee, client name, payment status, reference code,
    and rescheduling instructions while strictly omitting sensitive clinical intake notes.
    """
    cfg = get_calendar_settings(conn)
    fallback_url = cfg["fallbackMeetingUrl"]
    if not cfg["calendarConnected"]:
        return {
            "syncStatus": "not_configured",
            "googleEventId": "",
            "googleEventLink": "",
            "sessionLink": fallback_url if modality == "telehealth" else "",
        }

    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return {
            "syncStatus": "not_configured",
            "googleEventId": "",
            "googleEventLink": "",
            "sessionLink": fallback_url if modality == "telehealth" else "",
        }

    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return {
            "syncStatus": "sync_failed",
            "googleEventId": "",
            "googleEventLink": "",
            "sessionLink": fallback_url if modality == "telehealth" else "",
        }

    summary = f"Nymphaea Mind — {service_name} · {client_name} ({reference_code})"
    location = f"{cfg['defaultSessionPlatform']} (Online)"
    desc_lines = [
        f"Therapy Session with {practitioner_name} — Nymphaea Mind",
        f"Reference Code: {reference_code}",
        f"Client: {client_name}",
        f"Session Type: {service_name} ({duration_minutes} min)",
    ]
    if fee_display:
        desc_lines.append(f"Session Fee: {fee_display}")
    pay_line = payment_status.replace("_", " ").title()
    if payment_method:
        pay_line += f" ({payment_method.upper()})"
    if payment_reference:
        pay_line += f" · Ref: {payment_reference}"
    desc_lines.append(f"Payment Status: {pay_line}")
    desc_lines.append("")
    desc_lines.append(
        f"Rescheduling & Cancellation: Please provide at least {cancellation_notice_hours} hours' "
        "advance notice by replying to your confirmation email."
    )
    desc_lines.append("Privacy Note: This calendar invite intentionally omits clinical intake notes.")

    event_body: dict[str, Any] = {
        "summary": summary,
        "location": location,
        "description": "\n".join(desc_lines),
        "start": {"dateTime": slot_start_utc, "timeZone": "UTC"},
        "end": {"dateTime": slot_end_utc, "timeZone": "UTC"},
        "visibility": "private",
        "guestsCanSeeOtherGuests": False,
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "email", "minutes": 24 * 60},
                {"method": "popup", "minutes": 60},
            ],
        },
        "extendedProperties": {
            "private": {
                "nymphaeaReference": reference_code,
            }
        },
    }

    attendees: list[dict[str, str]] = []
    seen_emails: set[str] = set()
    if cfg["sendCalendarInvites"]:
        if client_email:
            attendees.append({"email": client_email, "displayName": client_name})
            seen_emails.add(client_email.lower())
        host_email = cfg.get("hostEmail", "").strip()
        if host_email and host_email.lower() not in seen_emails:
            attendees.append({"email": host_email, "displayName": practitioner_name})
            seen_emails.add(host_email.lower())
    if attendees:
        event_body["attendees"] = attendees

    query_params: dict[str, str] = {
        "sendUpdates": "all" if cfg["sendCalendarInvites"] else "none",
        "conferenceDataVersion": "1",
    }
    event_body["conferenceData"] = {
        "createRequest": {
            "requestId": f"nm-{reference_code}-{uuid.uuid4().hex[:8]}",
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }
    }

    cal_encoded = urllib.parse.quote(cfg["calendarId"], safe="")
    url = (
        f"{GOOGLE_CALENDAR_API_BASE}/calendars/{cal_encoded}/events?"
        f"{urllib.parse.urlencode(query_params)}"
    )

    try:
        status, raw = _http_request(
            "POST",
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            body=json.dumps(event_body).encode("utf-8"),
        )
        if status not in (200, 201):
            logger.warning("Google Calendar events.insert returned HTTP %d.", status)
            return {
                "syncStatus": "sync_failed",
                "googleEventId": "",
                "googleEventLink": "",
                "sessionLink": fallback_url,
            }
        created = json.loads(raw.decode("utf-8"))
        event_id = str(created.get("id", ""))
        html_link = str(created.get("htmlLink", ""))
        meet_link = str(created.get("hangoutLink", ""))
        if not meet_link:
            for ep in (created.get("conferenceData") or {}).get("entryPoints") or []:
                if ep.get("entryPointType") == "video" and ep.get("uri"):
                    meet_link = str(ep["uri"])
                    break
        session_link = meet_link or fallback_url
        clear_caches()
        return {
            "syncStatus": "synced",
            "googleEventId": event_id,
            "googleEventLink": html_link,
            "sessionLink": session_link,
        }
    except Exception:
        logger.warning("Google Calendar events.insert failed.")
        return {
            "syncStatus": "sync_failed",
            "googleEventId": "",
            "googleEventLink": "",
            "sessionLink": fallback_url,
        }


def update_calendar_event(
    conn: sqlite3.Connection,
    *,
    google_event_id: str,
    slot_start_utc: str,
    slot_end_utc: str,
) -> bool:
    """Update start/end times on an existing Google Calendar event after rescheduling."""
    if not google_event_id:
        return False
    cfg = get_calendar_settings(conn)
    if not cfg["calendarConnected"]:
        return False
    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return False
    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return False

    cal_encoded = urllib.parse.quote(cfg["calendarId"], safe="")
    ev_encoded = urllib.parse.quote(google_event_id, safe="")
    send_updates = "all" if cfg["sendCalendarInvites"] else "none"
    url = f"{GOOGLE_CALENDAR_API_BASE}/calendars/{cal_encoded}/events/{ev_encoded}?sendUpdates={send_updates}"
    patch_body = {
        "start": {"dateTime": slot_start_utc, "timeZone": "UTC"},
        "end": {"dateTime": slot_end_utc, "timeZone": "UTC"},
    }
    try:
        status, _ = _http_request(
            "PATCH",
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            body=json.dumps(patch_body).encode("utf-8"),
        )
        clear_caches()
        return status == 200
    except Exception:
        logger.warning("Google Calendar events.patch failed.")
        return False


def delete_calendar_event(conn: sqlite3.Connection, *, google_event_id: str) -> bool:
    """Delete a Google Calendar event when an appointment is cancelled."""
    if not google_event_id:
        return False
    cfg = get_calendar_settings(conn)
    if not cfg["calendarConnected"]:
        return False
    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return False
    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return False

    cal_encoded = urllib.parse.quote(cfg["calendarId"], safe="")
    ev_encoded = urllib.parse.quote(google_event_id, safe="")
    send_updates = "all" if cfg["sendCalendarInvites"] else "none"
    url = f"{GOOGLE_CALENDAR_API_BASE}/calendars/{cal_encoded}/events/{ev_encoded}?sendUpdates={send_updates}"
    try:
        status, _ = _http_request(
            "DELETE",
            url,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        clear_caches()
        return status in (200, 204, 410)
    except Exception:
        logger.warning("Google Calendar events.delete failed.")
        return False


def test_calendar_connection(conn: sqlite3.Connection) -> dict[str, Any]:
    """Verify Google Calendar credentials and calendar access."""
    cfg = get_calendar_settings(conn)
    if not cfg["hasCredentials"]:
        return {
            "ok": False,
            "message": "No Google Calendar credentials configured yet. Run `python3 server.py --connect-google-calendar` or set GOOGLE_CALENDAR_* environment variables.",
        }
    creds_pair = _resolve_credentials(conn)
    if not creds_pair:
        return {"ok": False, "message": "Stored credentials could not be decrypted."}

    access_token = _fetch_access_token(creds_pair[0], creds_pair[1])
    if not access_token:
        return {
            "ok": False,
            "message": "Google OAuth token exchange failed. Please verify your Client ID/Secret/Refresh Token or Service Account JSON.",
        }

    cal_encoded = urllib.parse.quote(cfg["calendarId"], safe="")
    url = f"{GOOGLE_CALENDAR_API_BASE}/calendars/{cal_encoded}"
    try:
        status, raw = _http_request(
            "GET",
            url,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if status != 200:
            return {
                "ok": False,
                "message": f"Google Calendar API returned HTTP {status}. Ensure the calendar ID exists and is accessible.",
            }
        cal_meta = json.loads(raw.decode("utf-8"))
        return {
            "ok": True,
            "calendarSummary": str(cal_meta.get("summary") or cfg["calendarId"]),
            "calendarTimeZone": str(cal_meta.get("timeZone") or ""),
            "message": "Successfully connected to Google Calendar.",
        }
    except Exception:
        return {
            "ok": False,
            "message": "Unable to reach Google Calendar API from this host.",
        }
