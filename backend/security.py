"""Security utilities for Nymphaea Mind.

Implements:
- Multi-tiered secret resolution (env -> local 0600 file -> ephemeral CSPRNG + warning)
- AES-256-GCM authenticated encryption at rest for sensitive therapy intake & contact fields
- Memory-hard scrypt password hashing with per-user OS random salts
- Password strength validation (12-128 chars, allows all chars, rejects weak/common phrases)
- Cryptographic session token generation & SHA-256 hashing
- HMAC-SHA256 pre-auth & session-bound CSRF token verification
- Thread-safe sliding-window IP rate limiter
- Strict allow-list input validators & PII masking helpers
"""

from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

logger = logging.getLogger("nymphaea.security")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Common weak passwords / phrases to reject alongside length check.
# TODO(security): Integrate HaveIBeenPwned k-anonymity leaked password check in production.
COMMON_WEAK_PASSWORDS = frozenset(
    {
        "password1234",
        "password12345",
        "123456789012",
        "qwertyuiop12",
        "letmein12345",
        "welcome12345",
        "nymphaeamind1",
        "nymphaeamind12",
        "therapy12345",
        "admin1234567",
        "changeme1234",
        "iloveyou1234",
        "aaaaaaaaaaaa",
        "000000000000",
    }
)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,24}$")
PHONE_RE = re.compile(r"^[0-9+().\-\s]{7,24}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

_SECRET_CACHE: dict[str, bytes] = {}
_SECRET_LOCK = threading.Lock()


def _resolve_secret(env_var: str, filename: str) -> bytes:
    """Resolve a 32-byte secret using Environment -> Local 0600 file -> Ephemeral CSPRNG.

    Never uses hardcoded literal secrets or fallback strings.
    TODO(security): In production, provision secrets from a managed KMS / Secret Manager
    rather than local disk files.
    """
    with _SECRET_LOCK:
        if env_var in _SECRET_CACHE:
            return _SECRET_CACHE[env_var]

        env_val = os.getenv(env_var, "").strip()
        if env_val:
            if len(env_val) < 32:
                raise RuntimeError(f"{env_var} must be at least 32 characters long.")
            raw = hashlib.sha256(env_val.encode("utf-8")).digest()
            _SECRET_CACHE[env_var] = raw
            return raw

        if os.getenv("NYMPHAEA_ENV", "development").lower() == "production":
            raise RuntimeError(
                f"Required secret {env_var} is missing in production environment."
            )

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(DATA_DIR, 0o700)
        except OSError:
            pass

        secret_path = DATA_DIR / filename
        if secret_path.exists():
            stored = secret_path.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                raw = hashlib.sha256(stored.encode("utf-8")).digest()
                _SECRET_CACHE[env_var] = raw
                return raw

        generated = secrets.token_hex(32)
        try:
            fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(generated)
            logger.warning(
                "Initialized local development secret for %s (instance-isolated; use KMS/env in production).",
                env_var,
            )
        except OSError:
            logger.warning(
                "Generating ephemeral in-memory secret for %s. Instance-isolated; horizontal scaling unsupported.",
                env_var,
            )

        raw = hashlib.sha256(generated.encode("utf-8")).digest()
        _SECRET_CACHE[env_var] = raw
        return raw


def get_signing_key() -> bytes:
    """Return 32-byte HMAC signing key for CSRF tokens."""
    return _resolve_secret("NYMPHAEA_SECRET_KEY", ".nymphaea_secret")


def get_encryption_key() -> bytes:
    """Return 32-byte AES-256-GCM key derived via HKDF-SHA256."""
    master = _resolve_secret("NYMPHAEA_DATA_KEY", ".nymphaea_data_key")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"nymphaea-mind-aes256gcm-v1",
    )
    return hkdf.derive(master)


def encrypt_field(plaintext: str | None) -> str:
    """Encrypt sensitive text using authenticated AES-256-GCM. Returns base64 token."""
    if not plaintext:
        return ""
    aesgcm = AESGCM(get_encryption_key())
    nonce = os.urandom(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), b"nymphaea-field-v1")
    return "enc:v1:" + base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_field(token: str | None) -> str:
    """Decrypt an AES-256-GCM encrypted field. Fails closed to empty string on tamper."""
    if not token:
        return ""
    if not token.startswith("enc:v1:"):
        return ""
    try:
        blob = base64.urlsafe_b64decode(token[7:].encode("ascii"))
        if len(blob) < 28:
            return ""
        nonce, ciphertext = blob[:12], blob[12:]
        aesgcm = AESGCM(get_encryption_key())
        plain = aesgcm.decrypt(nonce, ciphertext, b"nymphaea-field-v1")
        return plain.decode("utf-8")
    except Exception:
        logger.error("Failed to decrypt protected field (integrity or key mismatch).")
        return ""


def validate_password_strength(password: Any, email: str = "") -> tuple[bool, str]:
    """Enforce strong password rules (12-128 chars, all characters allowed)."""
    if not isinstance(password, str):
        return False, "Password must be text."
    if len(password) < 12:
        return False, "Please use a passphrase of at least 12 characters."
    if len(password) > 128:
        return False, "Password must be 128 characters or fewer."
    if len(set(password)) < 4:
        return False, "Please choose a less repetitive passphrase."
    normalized = password.strip().lower()
    if normalized in COMMON_WEAK_PASSWORDS:
        return False, "That passphrase is too common. Please choose a more unique phrase."
    if email:
        local_part = email.split("@")[0].strip().lower()
        if len(local_part) >= 4 and local_part in normalized:
            return False, "Please avoid using your email address inside your passphrase."
    return True, ""


def hash_password(password: str) -> tuple[str, str]:
    """Hash password with memory-hard scrypt and a unique 16-byte OS random salt."""
    salt = os.urandom(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return (
        base64.urlsafe_b64encode(derived).decode("ascii"),
        base64.urlsafe_b64encode(salt).decode("ascii"),
    )


def verify_password(password: str, stored_hash: str, stored_salt: str) -> bool:
    """Verify password in constant time using scrypt."""
    if not password or not stored_hash or not stored_salt:
        return False
    try:
        salt = base64.urlsafe_b64decode(stored_salt.encode("ascii"))
        expected = base64.urlsafe_b64decode(stored_hash.encode("ascii"))
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=16384,
            r=8,
            p=1,
            dklen=32,
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def generate_session_token() -> str:
    """Generate a 256-bit cryptographically random session identifier."""
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    """Store only SHA-256 hashes of session tokens in the database."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """Generate an HMAC-signed CSRF token (valid for double-submit & synchronizer validation)."""
    nonce = secrets.token_urlsafe(24)
    ts = str(int(time.time()))
    payload = f"{nonce}.{ts}"
    sig = hmac.new(get_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_signed_csrf_token(token: str, max_age_seconds: int = 28800) -> bool:
    """Verify integrity and age of a signed CSRF token."""
    if not isinstance(token, str) or token.count(".") != 2:
        return False
    nonce, ts_str, sig = token.split(".", 2)
    if not nonce or not ts_str.isdigit() or len(sig) != 64:
        return False
    payload = f"{nonce}.{ts_str}"
    expected_sig = hmac.new(
        get_signing_key(), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    age = int(time.time()) - int(ts_str)
    return -60 <= age <= max_age_seconds


def is_https_mode() -> bool:
    """Determine if HTTPS cookie hardening (__Host- + Secure) is enabled.

    TODO(security): Always run behind TLS 1.2+ in production with NYMPHAEA_HTTPS=1 so
    session and CSRF cookies carry both the __Host- prefix and the Secure flag.
    """
    return os.getenv("NYMPHAEA_HTTPS", "0") == "1"


def session_cookie_name() -> str:
    return "__Host-nymphaea_session" if is_https_mode() else "nymphaea_session"


def csrf_cookie_name() -> str:
    return "__Host-nymphaea_csrf" if is_https_mode() else "nymphaea_csrf"


class RateLimiter:
    """Thread-safe sliding-window rate limiter keyed by (bucket, ip)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], collections.deque[float]] = collections.defaultdict(
            collections.deque
        )

    def allow(self, bucket: str, ip: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (bucket, ip or "unknown")
        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_seconds - now) + 1)
                return False, retry_after
            dq.append(now)
            # Periodic cleanup to prevent unbounded growth
            if len(self._hits) > 5000:
                stale = [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._hits[k]
            return True, 0


# ---- Allow-List Input Validators ----

def validate_email(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip().lower()
    if len(cleaned) > 254 or not EMAIL_RE.match(cleaned):
        return None
    return cleaned


def validate_name(val: Any, min_len: int = 2, max_len: int = 100) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = " ".join(val.strip().split())
    if not (min_len <= len(cleaned) <= max_len):
        return None
    # Disallow control chars
    if any(ord(ch) < 32 for ch in cleaned):
        return None
    return cleaned


def validate_phone(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    digits = sum(ch.isdigit() for ch in cleaned)
    if not PHONE_RE.match(cleaned) or digits < 7 or digits > 15:
        return None
    return cleaned


def validate_text(val: Any, max_len: int = 1500, allow_empty: bool = True) -> str | None:
    if val is None:
        return "" if allow_empty else None
    if not isinstance(val, str):
        return None
    cleaned = val.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned and not allow_empty:
        return None
    if len(cleaned) > max_len:
        return None
    # Strip ASCII control characters except newline and tab
    cleaned = "".join(ch for ch in cleaned if ch in ("\n", "\t") or ord(ch) >= 32)
    return cleaned


def validate_iso_date(val: Any) -> date | None:
    if not isinstance(val, str) or not DATE_RE.match(val.strip()):
        return None
    try:
        return date.fromisoformat(val.strip())
    except ValueError:
        return None


def validate_month_str(val: Any) -> tuple[int, int] | None:
    if not isinstance(val, str) or not MONTH_RE.match(val.strip()):
        return None
    year_s, month_s = val.strip().split("-")
    year, month = int(year_s), int(month_s)
    if 2020 <= year <= 2100 and 1 <= month <= 12:
        return year, month
    return None


def validate_time_hhmm(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not TIME_RE.match(cleaned):
        return None
    return cleaned


def validate_timezone(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned or len(cleaned) > 64:
        return None
    try:
        ZoneInfo(cleaned)
        return cleaned
    except ZoneInfoNotFoundError:
        return None


def validate_https_url(val: Any, max_len: int = 300) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned or len(cleaned) > max_len:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return cleaned


# ---- PII Masking ----

def mask_email(email: str) -> str:
    """Mask email for safe UI summary display (e.g. n***r@example.com)."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "***"
    else:
        masked_local = f"{local[0]}***{local[-1]}"
    return f"{masked_local}@{domain}"


def mask_phone(phone: str) -> str:
    """Mask phone number showing only last 4 digits (e.g. ***-***-4821)."""
    digits = [ch for ch in (phone or "") if ch.isdigit()]
    if len(digits) < 4:
        return "***-***-****"
    return f"***-***-{''.join(digits[-4:])}"
