"""Comprehensive Functional & Security Test Suite for Nymphaea Mind."""

from __future__ import annotations

import concurrent.futures
import http.cookiejar
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Point tests at an isolated temporary database before importing server
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["NYMPHAEA_DB_PATH"] = str(Path(_TMP_DIR.name) / "test_nymphaea.db")
os.environ["NYMPHAEA_SECRET_KEY"] = "test-signing-key-with-sufficient-entropy-1234567890"
os.environ["NYMPHAEA_DATA_KEY"] = "test-data-encryption-key-with-sufficient-entropy-987654"

import server  # noqa: E402
from backend.database import get_connection  # noqa: E402


class TestClient:
    """HTTP test helper maintaining per-user cookie jar & in-memory CSRF token."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.jar),
        )
        self.csrf_token = ""

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        include_csrf: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict, dict, bytes]:
        url = self.base_url + path
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if method == "POST" and include_csrf and self.csrf_token:
            headers["X-CSRF-Token"] = self.csrf_token
        if extra_headers:
            headers.update(extra_headers)

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req) as resp:
                raw = resp.read()
                resp_headers = dict(resp.headers.items())
                parsed = (
                    json.loads(raw.decode("utf-8"))
                    if "application/json" in resp.headers.get("Content-Type", "")
                    else {}
                )
                if isinstance(parsed, dict) and parsed.get("csrfToken"):
                    self.csrf_token = parsed["csrfToken"]
                return resp.status, parsed, resp_headers, raw
        except urllib.error.HTTPError as err:
            raw = err.read()
            resp_headers = dict(err.headers.items())
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                parsed = {}
            return err.code, parsed, resp_headers, raw

    def init_csrf(self) -> dict:
        status, data, _, _ = self.request("GET", "/api/auth/csrf")
        assert status == 200, f"CSRF bootstrap failed: {status}"
        return data


class NymphaeaMindTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = server.create_server(host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        _TMP_DIR.cleanup()

    def _find_open_slot(self, client: TestClient, service_id: int = 1, tz: str = "America/New_York") -> str:
        now = datetime.now(timezone.utc)
        for offset_months in (0, 1):
            dt = now + timedelta(days=31 * offset_months)
            ym = dt.strftime("%Y-%m")
            status, mdata, _, _ = client.request(
                "GET", f"/api/availability/month?serviceId={service_id}&month={ym}&tz={tz}"
            )
            self.assertEqual(status, 200)
            days = sorted(mdata.get("availableDays", {}).keys())
            # Pick a day >= 3 days from now so rescheduling notice window is satisfied
            cutoff = (now + timedelta(days=3)).date().isoformat()
            candidates = [d for d in days if d >= cutoff] or days
            if candidates:
                status, ddata, _, _ = client.request(
                    "GET",
                    f"/api/availability/day?serviceId={service_id}&date={candidates[0]}&tz={tz}",
                )
                self.assertEqual(status, 200)
                slots = ddata.get("slots", [])
                if slots:
                    return slots[0]["startUtc"]
        raise AssertionError("No open slot found in the next 60 days.")

    def test_01_security_headers_methods_and_traversal(self) -> None:
        c = TestClient(self.base_url)
        status, _, headers, raw = c.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Nymphaea Mind", raw.decode("utf-8"))
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("camera=()", headers.get("Permissions-Policy", ""))

        # Disallowed HTTP methods rejected with 405
        for bad_method in ("PUT", "DELETE", "PATCH", "TRACE"):
            st, _, _, _ = c.request(bad_method, "/api/health")
            self.assertEqual(st, 405, f"Expected 405 for {bad_method}")

        # Path traversal blocked
        for bad_path in ("/../../etc/passwd", "/assets/..%2fserver.py", "/server.py", "/backend/security.py"):
            st, _, _, _ = c.request("GET", bad_path)
            self.assertIn(st, (400, 403, 404), f"Expected block for {bad_path}, got {st}")

        # Cross-origin request rejected
        st, _, _, _ = c.request(
            "GET", "/api/practice", extra_headers={"Origin": "https://evil.example.com"}
        )
        self.assertEqual(st, 403)

    def test_02_csrf_enforcement_and_password_policy(self) -> None:
        c = TestClient(self.base_url)
        c.init_csrf()

        # Missing CSRF header -> 403
        st, _, _, _ = c.request(
            "POST",
            "/api/auth/register",
            {"fullName": "Test User", "email": "weak@example.com", "password": "strong-passphrase-value"},
            include_csrf=False,
        )
        self.assertEqual(st, 403)

        # Short password -> 400
        st, data, _, _ = c.request(
            "POST",
            "/api/auth/register",
            {"fullName": "Test User", "email": "short@example.com", "password": "short"},
        )
        self.assertEqual(st, 400)
        self.assertIn("12", data.get("error", ""))

    def test_03_practitioner_setup_lockout_and_rbac(self) -> None:
        prac = TestClient(self.base_url)
        boot = prac.init_csrf()
        self.assertFalse(boot["practitionerInitialized"])

        st, data, _, _ = prac.request(
            "POST",
            "/api/auth/setup-practitioner",
            {
                "fullName": "Nilofer Z.",
                "email": "nilofer@nymphaeamind.test",
                "password": "calm-water-lily-practice-2026!",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(data["user"]["role"], "practitioner")

        # Repeat setup must be permanently blocked (409)
        attacker = TestClient(self.base_url)
        attacker.init_csrf()
        st2, _, _, _ = attacker.request(
            "POST",
            "/api/auth/setup-practitioner",
            {
                "fullName": "Attacker",
                "email": "attacker@example.com",
                "password": "attacker-passphrase-12345",
            },
        )
        self.assertEqual(st2, 409)

        # Practitioner dashboard works for Nilofer
        st_dash, dash, _, _ = prac.request("GET", "/api/practitioner/dashboard")
        self.assertEqual(st_dash, 200)
        self.assertIn("profile", dash)

        # Unauthenticated dashboard fails closed (401)
        st_unauth, _, _, _ = attacker.request("GET", "/api/practitioner/dashboard")
        self.assertEqual(st_unauth, 401)

    def test_04_full_booking_encryption_double_booking_and_idor(self) -> None:
        alice = TestClient(self.base_url)
        alice.init_csrf()
        slot_utc = self._find_open_slot(alice, service_id=1)

        # 1-step new client registration + booking
        secret_intake = "Navigating work burnout and setting gentler boundaries."
        secret_phone = "(555) 890-4321"
        st, data, _, _ = alice.request(
            "POST",
            "/api/appointments/book-with-account",
            {
                "fullName": "Alice Rivers",
                "email": "alice@example.com",
                "password": "still-morning-pond-therapy!",
                "serviceId": 1,
                "modality": "telehealth",
                "slotStartUtc": slot_utc,
                "clientTimezone": "America/New_York",
                "phone": secret_phone,
                "pronouns": "she/her",
                "intakeNotes": secret_intake,
                "consentAccepted": True,
            },
        )
        self.assertEqual(st, 201, f"Booking failed: {data}")
        appt = data["appointment"]
        appt_id = appt["id"]
        self.assertTrue(appt["referenceCode"].startswith("NM-"))

        # Verify sensitive fields are encrypted at rest in SQLite (not plaintext!)
        conn = get_connection()
        try:
            row = conn.execute(
                "SELECT client_phone_enc, intake_notes_enc FROM appointments WHERE id = ?",
                (appt_id,),
            ).fetchone()
            self.assertTrue(row["client_phone_enc"].startswith("enc:v1:"))
            self.assertTrue(row["intake_notes_enc"].startswith("enc:v1:"))
            self.assertNotIn("4321", row["client_phone_enc"])
            self.assertNotIn("burnout", row["intake_notes_enc"])
        finally:
            conn.close()

        # Verify Bob (second client) cannot double-book the exact same slot (409)
        bob = TestClient(self.base_url)
        bob.init_csrf()
        st_reg, _, _, _ = bob.request(
            "POST",
            "/api/auth/register",
            {
                "fullName": "Bob Stone",
                "email": "bob@example.com",
                "password": "quiet-forest-breeze-2026!",
            },
        )
        self.assertEqual(st_reg, 201)

        st_dup, _, _, _ = bob.request(
            "POST",
            "/api/appointments",
            {
                "serviceId": 1,
                "modality": "telehealth",
                "slotStartUtc": slot_utc,
                "clientTimezone": "America/New_York",
                "phone": "555-222-3333",
                "consentAccepted": True,
            },
        )
        self.assertEqual(st_dup, 409)

        # Verify IDOR protection: Bob cannot view ICS, reschedule, or cancel Alice's appointment
        st_ics_bob, _, _, _ = bob.request("GET", f"/api/client/appointments/{appt_id}/ics")
        self.assertEqual(st_ics_bob, 404)

        st_cancel_bob, _, _, _ = bob.request(
            "POST", f"/api/client/appointments/{appt_id}/cancel", {"reason": "idor attempt"}
        )
        self.assertEqual(st_cancel_bob, 404)

        # Verify RBAC: Bob cannot access practitioner endpoints (403)
        st_prac_bob, _, _, _ = bob.request("GET", "/api/practitioner/dashboard")
        self.assertEqual(st_prac_bob, 403)

        # Alice downloads her own .ics calendar invite
        st_ics_alice, _, ics_headers, ics_raw = alice.request(
            "GET", f"/api/client/appointments/{appt_id}/ics"
        )
        self.assertEqual(st_ics_alice, 200)
        self.assertIn("text/calendar", ics_headers.get("Content-Type", ""))
        self.assertIn("BEGIN:VCALENDAR", ics_raw.decode("utf-8"))
        self.assertIn(appt["referenceCode"], ics_raw.decode("utf-8"))

        # Alice reschedules to another open slot
        new_slot_utc = self._find_open_slot(alice, service_id=1)
        st_resched, resched_data, _, _ = alice.request(
            "POST",
            f"/api/client/appointments/{appt_id}/reschedule",
            {"slotStartUtc": new_slot_utc, "clientTimezone": "America/Los_Angeles"},
        )
        self.assertEqual(st_resched, 200, f"Reschedule failed: {resched_data}")
        self.assertEqual(resched_data["appointment"]["slotStartUtc"], new_slot_utc)

        # Alice cancels -> slot is released and Bob can now book it!
        st_cancel, _, _, _ = alice.request(
            "POST", f"/api/client/appointments/{appt_id}/cancel", {"reason": "Schedule changed"}
        )
        self.assertEqual(st_cancel, 200)

        st_bob_rebook, _, _, _ = bob.request(
            "POST",
            "/api/appointments",
            {
                "serviceId": 1,
                "modality": "telehealth",
                "slotStartUtc": new_slot_utc,
                "clientTimezone": "America/New_York",
                "phone": "555-222-3333",
                "consentAccepted": True,
            },
        )
        self.assertEqual(st_bob_rebook, 201)

        # Logout invalidates Alice's session completely
        st_out, _, _, _ = alice.request("POST", "/api/auth/logout", {})
        self.assertEqual(st_out, 200)
        st_after, _, _, _ = alice.request("GET", "/api/client/appointments")
        self.assertEqual(st_after, 401)

    def test_05_concurrent_double_booking_race(self) -> None:
        """Two concurrent requests for the exact same slot must yield exactly one 201 and one 409."""
        c1 = TestClient(self.base_url)
        c2 = TestClient(self.base_url)
        c1.init_csrf()
        c2.init_csrf()
        c1.request(
            "POST",
            "/api/auth/register",
            {"fullName": "Race One", "email": "race1@example.com", "password": "race-condition-pass-1!"},
        )
        c2.request(
            "POST",
            "/api/auth/register",
            {"fullName": "Race Two", "email": "race2@example.com", "password": "race-condition-pass-2!"},
        )

        slot_utc = self._find_open_slot(c1, service_id=2)
        payload = {
            "serviceId": 2,
            "modality": "telehealth",
            "slotStartUtc": slot_utc,
            "clientTimezone": "America/New_York",
            "phone": "555-777-8888",
            "consentAccepted": True,
        }

        def do_book(cli: TestClient) -> int:
            st, _, _, _ = cli.request("POST", "/api/appointments", payload)
            return st

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(do_book, c1)
            f2 = pool.submit(do_book, c2)
            statuses = sorted([f1.result(), f2.result()])

        self.assertEqual(statuses, [201, 409])

    def test_06_practitioner_profile_availability_and_blocks(self) -> None:
        prac = TestClient(self.base_url)
        prac.init_csrf()
        st, _, _, _ = prac.request(
            "POST",
            "/api/auth/login",
            {"email": "nilofer@nymphaeamind.test", "password": "calm-water-lily-practice-2026!"},
        )
        self.assertEqual(st, 200)

        # Update Nilofer's public profile
        st_prof, _, _, _ = prac.request(
            "POST",
            "/api/practitioner/profile",
            {
                "headline": "Clinical Therapist & Founder — Nymphaea Mind",
                "linkedin_url": "https://www.linkedin.com/in/nilofer-z-825605184/",
            },
        )
        self.assertEqual(st_prof, 200)

        st_pub, pub_data, _, _ = prac.request("GET", "/api/practice")
        self.assertEqual(st_pub, 200)
        self.assertEqual(
            pub_data["profile"]["headline"], "Clinical Therapist & Founder — Nymphaea Mind"
        )

        # Block a future date and verify zero open slots on that date
        block_date = (datetime.now(timezone.utc) + timedelta(days=10)).date().isoformat()
        st_blk, blk_res, _, _ = prac.request(
            "POST",
            "/api/practitioner/blocked-dates/add",
            {"startDate": block_date, "endDate": block_date, "reason": "Rest Day"},
        )
        self.assertEqual(st_blk, 201)

        st_day, day_res, _, _ = prac.request(
            "GET", f"/api/availability/day?serviceId=1&date={block_date}&tz=Asia/Kolkata"
        )
        self.assertEqual(st_day, 200)
        self.assertEqual(day_res["slots"], [])

        # Remove block
        st_rm, _, _, _ = prac.request(
            "POST", "/api/practitioner/blocked-dates/remove", {"id": blk_res["blockedDate"]["id"]}
        )
        self.assertEqual(st_rm, 200)

    def test_07_spa_routes_static_assets_and_rate_limiting(self) -> None:
        c = TestClient(self.base_url)
        for route in ("/", "/about", "/schedule", "/my-sessions", "/mindfulness", "/practitioner"):
            st, _, _, raw = c.request("GET", route)
            self.assertEqual(st, 200, f"SPA route {route} failed")
            self.assertIn("Nymphaea Mind", raw.decode("utf-8"))

        for asset in (
            "/css/styles.css",
            "/js/app.js",
            "/js/views/home.js",
            "/js/views/schedule.js",
            "/assets/emblem.jpg",
            "/assets/nilofer-portrait.jpg",
            "/assets/gpay-qr.png",
            "/assets/hero-sanctuary.jpg",
            "/assets/practice-space.jpg",
        ):
            st, _, _, raw = c.request("GET", asset)
            self.assertEqual(st, 200, f"Asset {asset} failed")
            self.assertGreater(len(raw), 100)

        st_404, _, _, raw_404 = c.request("GET", "/nonexistent-route-xyz")
        self.assertEqual(st_404, 404)
        self.assertIn("Still water", raw_404.decode("utf-8"))

        # Verify auth rate limiting triggers 429 on rapid repeated login attempts
        c.init_csrf()
        got_429 = False
        for _ in range(25):
            st_rl, _, _, _ = c.request(
                "POST",
                "/api/auth/login",
                {"email": "nobody@example.com", "password": "wrong-passphrase-value"},
            )
            if st_rl == 429:
                got_429 = True
                break
        self.assertTrue(got_429, "Expected rate limiter to return 429 on repeated auth attempts")

    def test_08_google_calendar_option_b_freebusy_sync_payment_and_requests(self) -> None:
        """Verify Option B Google Calendar FreeBusy, event sync, privacy, payment confirmation, and custom time requests."""
        from backend import google_calendar, notifications

        # Clear auth rate-limit bucket from test_07 so practitioner login succeeds cleanly
        server.RATE_LIMITER._hits.clear()

        sent_emails: list[dict] = []

        def mock_email_sender(to_email: str, subject: str, body: str, ics: str, fname: str) -> bool:
            sent_emails.append(
                {
                    "to": to_email,
                    "subject": subject,
                    "body": body,
                    "ics": ics,
                    "filename": fname,
                }
            )
            return True

        notifications.set_email_sender_for_testing(mock_email_sender)

        prac = TestClient(self.base_url)
        prac.init_csrf()
        st_in, _, _, _ = prac.request(
            "POST",
            "/api/auth/login",
            {"email": "nilofer@nymphaeamind.test", "password": "calm-water-lily-practice-2026!"},
        )
        self.assertEqual(st_in, 200)

        # Verify /api/practice exposes spec doc content (Rupees only, Google Meet only, zero international/USD) and zero secrets
        st_p, pdata, _, _ = prac.request("GET", "/api/practice")
        self.assertEqual(st_p, 200)
        self.assertEqual(pdata["profile"]["practitioner_name"], "Nilofer Zafar")
        self.assertEqual(pdata["profile"]["credentials"], "MA Psychology (Clinical)")
        self.assertEqual(len(pdata["profile"]["faqs"]), 12)
        self.assertGreaterEqual(len(pdata["services"]), 3)
        for svc in pdata["services"]:
            self.assertNotIn("$", svc["fee_display"])
            self.assertEqual(svc["allows_in_person"], 0)
        pub_dump = json.dumps(pdata)
        self.assertNotIn("credentials_enc", pub_dump)
        self.assertNotIn("international", pub_dump.lower())
        self.assertNotIn("$", pub_dump)

        # Mock Google Calendar API transport
        recorded_calls: list[tuple[str, str, dict]] = []
        busy_slot_holder: dict[str, tuple[str, str]] = {}

        def mock_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
            payload_obj = {}
            if body and headers.get("Content-Type", "").startswith("application/json"):
                payload_obj = json.loads(body.decode("utf-8"))
            recorded_calls.append((method, url, payload_obj))

            if "oauth2.googleapis.com/token" in url:
                return 200, json.dumps({"access_token": "mock-access-tok", "expires_in": 3600}).encode("utf-8")
            if url.endswith("/freeBusy"):
                busy_list = []
                if "busy" in busy_slot_holder:
                    b_start, b_end = busy_slot_holder["busy"]
                    busy_list.append({"start": b_start, "end": b_end})
                return 200, json.dumps(
                    {"calendars": {"nilofer@calendar.test": {"busy": busy_list}}}
                ).encode("utf-8")
            if method == "GET" and "/calendars/" in url:
                return 200, json.dumps(
                    {"id": "nilofer@calendar.test", "summary": "Nilofer Therapy Calendar", "timeZone": "Asia/Kolkata"}
                ).encode("utf-8")
            if method == "POST" and "/events" in url:
                return 200, json.dumps(
                    {
                        "id": "gcal_evt_12345",
                        "htmlLink": "https://calendar.google.com/calendar/event?eid=mock123",
                        "hangoutLink": "https://meet.google.com/abc-defg-hij",
                    }
                ).encode("utf-8")
            if method == "PATCH" and "/events/" in url:
                return 200, json.dumps({"id": "gcal_evt_12345"}).encode("utf-8")
            if method == "DELETE" and "/events/" in url:
                return 204, b""
            return 404, b"{}"

        google_calendar.set_http_transport_for_testing(mock_transport)
        try:
            # Configure Google Calendar via Practitioner Portal
            st_gc, gc_res, _, _ = prac.request(
                "POST",
                "/api/practitioner/google-calendar",
                {
                    "enabled": True,
                    "calendarId": "nilofer@calendar.test",
                    "hostEmail": "nilofer.host@nymphaeamind.test",
                    "appointmentScheduleUrl": "https://calendar.app.google/UC29q9EmHEpd1AXb6",
                    "authMode": "oauth2",
                    "confirmOnlyAfterPayment": True,
                    "defaultSessionPlatform": "Google Meet",
                    "sendCalendarInvites": True,
                    "oauthClientId": "test-client-id.apps.googleusercontent.com",
                    "oauthClientSecret": "super-secret-oauth-client-secret",
                    "oauthRefreshToken": "super-secret-refresh-token",
                },
            )
            self.assertEqual(st_gc, 200, f"Save Google Calendar failed: {gc_res}")
            self.assertTrue(gc_res["googleCalendar"]["calendarConnected"])

            # Verify Google credentials are AES-256-GCM encrypted in SQLite
            conn = get_connection()
            try:
                row = conn.execute("SELECT credentials_enc FROM google_calendar_config WHERE id = 1").fetchone()
                self.assertTrue(row["credentials_enc"].startswith("enc:v1:"))
                self.assertNotIn("super-secret", row["credentials_enc"])
            finally:
                conn.close()

            # Test connection button endpoint
            st_test, test_res, _, _ = prac.request("POST", "/api/practitioner/google-calendar/test", {})
            self.assertEqual(st_test, 200, f"GCal test failed: {test_res}")
            self.assertTrue(test_res["ok"])

            # Find two open slots on a future day and block the first one via Google FreeBusy
            client = TestClient(self.base_url)
            client.init_csrf()
            first_slot = self._find_open_slot(client, service_id=1, tz="Asia/Kolkata")
            first_start = datetime.fromisoformat(first_slot)
            busy_slot_holder["busy"] = (
                first_start.isoformat().replace("+00:00", "Z"),
                (first_start + timedelta(minutes=60)).isoformat().replace("+00:00", "Z"),
            )
            google_calendar.clear_caches()

            day_iso = first_start.astimezone(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
            st_day, day_res, _, _ = client.request(
                "GET", f"/api/availability/day?serviceId=1&date={day_iso}&tz=Asia/Kolkata"
            )
            self.assertEqual(st_day, 200)
            self.assertTrue(day_res["googleCalendarSynced"])
            returned_starts = [s["startUtc"] for s in day_res["slots"]]
            self.assertNotIn(first_slot, returned_starts, "Google FreeBusy slot must be hidden!")

            # Pick an unblocked slot and book WITHOUT payment ref -> Pending hold
            open_slot = returned_starts[0] if returned_starts else self._find_open_slot(client, service_id=1, tz="Asia/Kolkata")
            secret_reason = "Very sensitive panic and trauma history that must stay off Google Calendar."
            st_bk, bk_data, _, _ = client.request(
                "POST",
                "/api/appointments/book-with-account",
                {
                    "fullName": "Priya Nair",
                    "email": "priya@example.com",
                    "password": "gentle-lotus-morning-2026!",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": open_slot,
                    "clientTimezone": "Asia/Kolkata",
                    "phone": "+91 98765 43210",
                    "intakeNotes": secret_reason,
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                    "reminderOptIn": True,
                },
            )
            self.assertEqual(st_bk, 201, f"Pending booking failed: {bk_data}")
            appt = bk_data["appointment"]
            self.assertEqual(appt["status"], "pending")
            self.assertEqual(appt["paymentStatus"], "pending")
            self.assertEqual(appt["googleSyncStatus"], "pending_payment")

            # Client cannot call practitioner confirm-payment or google-calendar endpoints (403 RBAC)
            st_forbid, _, _, _ = client.request(
                "POST", f"/api/practitioner/appointments/{appt['id']}/confirm-payment", {}
            )
            self.assertEqual(st_forbid, 403)

            # Practitioner confirms payment -> status becomes confirmed + Google Calendar event + Meet link created!
            st_conf, conf_res, _, _ = prac.request(
                "POST",
                f"/api/practitioner/appointments/{appt['id']}/confirm-payment",
                {"paymentReference": "UPI-99887766"},
            )
            self.assertEqual(st_conf, 200, f"Confirm payment failed: {conf_res}")
            synced_appt = conf_res["appointment"]
            self.assertEqual(synced_appt["status"], "confirmed")
            self.assertEqual(synced_appt["paymentStatus"], "paid")
            self.assertEqual(synced_appt["googleSyncStatus"], "synced")
            self.assertEqual(synced_appt["sessionLink"], "https://meet.google.com/abc-defg-hij")

            # Privacy & completeness check: Google Calendar event has both client & host attendees, Meet link, fee, and ZERO clinical notes!
            insert_calls = [c for c in recorded_calls if c[0] == "POST" and "/events" in c[1]]
            self.assertEqual(len(insert_calls), 1)
            event_payload = insert_calls[0][2]
            event_payload_str = json.dumps(event_payload)
            self.assertNotIn("trauma", event_payload_str.lower())
            self.assertNotIn("panic", event_payload_str.lower())
            self.assertIn("hangoutsMeet", event_payload_str)
            self.assertIn("Priya Nair", event_payload["summary"])
            attendee_emails = {a["email"] for a in event_payload.get("attendees", [])}
            self.assertIn("priya@example.com", attendee_emails)
            self.assertIn("nilofer.host@nymphaeamind.test", attendee_emails)

            # Verify confirmation emails with .ics meeting invite were sent to BOTH client and host
            client_mails = [m for m in sent_emails if m["to"] == "priya@example.com"]
            host_mails = [m for m in sent_emails if m["to"] == "nilofer.host@nymphaeamind.test"]
            self.assertGreaterEqual(len(client_mails), 1)
            self.assertGreaterEqual(len(host_mails), 1)
            self.assertIn("BEGIN:VCALENDAR", client_mails[-1]["ics"])
            self.assertIn("https://meet.google.com/abc-defg-hij", client_mails[-1]["body"])
            self.assertNotIn("trauma", client_mails[-1]["body"].lower())
            self.assertIn("BEGIN:VCALENDAR", host_mails[-1]["ics"])
            self.assertIn("Priya Nair", host_mails[-1]["body"])
            self.assertIn("https://meet.google.com/abc-defg-hij", host_mails[-1]["body"])

            # Cancel appointment -> verify Google Calendar events.delete is invoked!
            st_can, can_res, _, _ = client.request(
                "POST", f"/api/client/appointments/{appt['id']}/cancel", {"reason": "Need another week"}
            )
            self.assertEqual(st_can, 200)
            self.assertTrue(can_res["appointment"]["googleEventDeleted"])
            delete_calls = [c for c in recorded_calls if c[0] == "DELETE" and "/events/gcal_evt_12345" in c[1]]
            self.assertEqual(len(delete_calls), 1)

            # Custom time request fallback
            st_req, req_res, _, _ = client.request(
                "POST",
                "/api/appointment-requests",
                {
                    "serviceId": 2,
                    "fullName": "Priya Nair",
                    "email": "priya@example.com",
                    "phone": "+91 98765 43210",
                    "clientTimezone": "Asia/Kolkata",
                    "preferredWindows": "Weekdays after 7:30 PM IST",
                    "reason": "Couples communication support",
                },
            )
            self.assertEqual(st_req, 201, f"Custom time request failed: {req_res}")

            # Verify request appears on practitioner dashboard and phone/reason are encrypted in SQLite
            conn = get_connection()
            try:
                rrow = conn.execute(
                    "SELECT phone_enc, reason_enc FROM appointment_requests WHERE id = ?",
                    (req_res["requestId"],),
                ).fetchone()
                self.assertTrue(rrow["phone_enc"].startswith("enc:v1:"))
                self.assertTrue(rrow["reason_enc"].startswith("enc:v1:"))
                self.assertNotIn("43210", rrow["phone_enc"])
                self.assertNotIn("Couples", rrow["reason_enc"])
            finally:
                conn.close()

            st_dash, dash_data, _, _ = prac.request("GET", "/api/practitioner/dashboard")
            self.assertEqual(st_dash, 200)
            self.assertGreaterEqual(len(dash_data["appointmentRequests"]), 1)
            self.assertGreaterEqual(len(dash_data["notifications"]), 1)
            # Verify no clinical notes leaked into notifications log
            notif_dump = json.dumps(dash_data["notifications"])
            self.assertNotIn("trauma", notif_dump.lower())

            # Direct single-form guest booking (no password/account needed, still CSRF + encrypted + atomic)
            guest = TestClient(self.base_url)
            guest.init_csrf()
            guest_slot = self._find_open_slot(guest, service_id=1, tz="Asia/Kolkata")
            # Missing CSRF -> 403
            st_no_csrf, _, _, _ = guest.request(
                "POST",
                "/api/appointments/book",
                {
                    "fullName": "Aarav Mehta",
                    "email": "aarav@example.com",
                    "phone": "+91 91234 56789",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": guest_slot,
                    "clientTimezone": "Asia/Kolkata",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                    "paymentReference": "UPI-GUEST-001",
                },
                include_csrf=False,
            )
            self.assertEqual(st_no_csrf, 403)

            st_guest, gdata, _, _ = guest.request(
                "POST",
                "/api/appointments/book",
                {
                    "fullName": "Aarav Mehta",
                    "email": "aarav@example.com",
                    "phone": "+91 91234 56789",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": guest_slot,
                    "clientTimezone": "Asia/Kolkata",
                    "intakeNotes": "Seeking support for anxiety and transitions.",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                    "paymentReference": "UPI-GUEST-001",
                },
            )
            self.assertEqual(st_guest, 201, f"Direct booking failed: {gdata}")
            self.assertEqual(gdata["appointment"]["status"], "confirmed")
            self.assertEqual(gdata["appointment"]["googleSyncStatus"], "synced")
            self.assertEqual(gdata["appointment"]["sessionLink"], "https://meet.google.com/abc-defg-hij")

            # Verify phone & notes are encrypted at rest for direct guest booking too
            conn = get_connection()
            try:
                grow = conn.execute(
                    "SELECT client_phone_enc, intake_notes_enc FROM appointments WHERE id = ?",
                    (gdata["appointment"]["id"],),
                ).fetchone()
                self.assertTrue(grow["client_phone_enc"].startswith("enc:v1:"))
                self.assertTrue(grow["intake_notes_enc"].startswith("enc:v1:"))
                self.assertNotIn("56789", grow["client_phone_enc"])
                self.assertNotIn("anxiety", grow["intake_notes_enc"])
            finally:
                conn.close()
            # Switch to immediate sync mode (confirmOnlyAfterPayment=False) and verify direct booking without payment ref syncs immediately!
            st_gc2, _, _, _ = prac.request(
                "POST",
                "/api/practitioner/google-calendar",
                {
                    "enabled": True,
                    "calendarId": "nilofer@calendar.test",
                    "hostEmail": "nilofer.host@nymphaeamind.test",
                    "authMode": "oauth2",
                    "confirmOnlyAfterPayment": False,
                    "defaultSessionPlatform": "Google Meet",
                    "sendCalendarInvites": True,
                },
            )
            self.assertEqual(st_gc2, 200)
            sent_emails.clear()
            guest_slot_2 = self._find_open_slot(guest, service_id=1, tz="Asia/Kolkata")
            st_guest2, gdata2, _, _ = guest.request(
                "POST",
                "/api/appointments/book",
                {
                    "fullName": "Meera Sen",
                    "email": "meera@example.com",
                    "phone": "+91 98111 22334",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": guest_slot_2,
                    "clientTimezone": "Asia/Kolkata",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                },
            )
            self.assertEqual(st_guest2, 201, f"Immediate direct booking failed: {gdata2}")
            self.assertEqual(gdata2["appointment"]["status"], "confirmed")
            self.assertEqual(gdata2["appointment"]["googleSyncStatus"], "synced")
            self.assertEqual({m["to"] for m in sent_emails}, {"meera@example.com", "nilofer.host@nymphaeamind.test"})
        finally:
            google_calendar.set_http_transport_for_testing(None)
            notifications.set_email_sender_for_testing(None)

    def test_09_automated_calendar_windows_ical_rrule_and_live_poller(self) -> None:
        """Verify automated Google Calendar iCal/API 'Available' window sync, RRULE/EXDATE, SSRF protection, and live updates."""
        from zoneinfo import ZoneInfo
        from backend import calendar_sync, google_calendar

        server.RATE_LIMITER._hits.clear()
        prac = TestClient(self.base_url)
        prac.init_csrf()
        st_in, _, _, _ = prac.request(
            "POST",
            "/api/auth/login",
            {"email": "nilofer@nymphaeamind.test", "password": "calm-water-lily-practice-2026!"},
        )
        self.assertEqual(st_in, 200)

        # 1. SSRF Protection: reject untrusted / non-Google / non-HTTPS iCal URLs
        for bad_url in (
            "http://calendar.google.com/calendar/ical/test/private-123/basic.ics",
            "https://evil.example.com/calendar/ical/test/basic.ics",
            "https://127.0.0.1/calendar/ical/test/basic.ics",
            "https://calendar.google.com/calendar/other/basic.ics",
            "https://calendar.google.com/calendar/ical/test/basic.ics?redirect=http://evil",
        ):
            st_bad, _, _, _ = prac.request(
                "POST",
                "/api/practitioner/google-calendar",
                {
                    "enabled": True,
                    "calendarId": "primary",
                    "authMode": "oauth2",
                    "availabilityMode": "calendar_windows",
                    "icalAvailabilityUrl": bad_url,
                },
            )
            self.assertEqual(st_bad, 400, f"Expected SSRF/validation rejection for {bad_url}")

        ist = ZoneInfo("Asia/Kolkata")
        today_ist = datetime.now(ist).date()
        tomorrow_ist = today_ist + timedelta(days=1)
        day_skip = today_ist + timedelta(days=5)
        day_open = today_ist + timedelta(days=6)
        day_moved = today_ist + timedelta(days=8)

        def ics_dt(d, hh, mm):
            return f"{d.strftime('%Y%m%d')}T{hh:02d}{mm:02d}00"

        ics_v1 = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "X-WR-TIMEZONE:Asia/Kolkata",
                "BEGIN:VEVENT",
                "UID:avail-series-1@google.com",
                "SUMMARY:Available for Therapy",
                f"DTSTART;TZID=Asia/Kolkata:{ics_dt(day_skip, 14, 0)}",
                f"DTEND;TZID=Asia/Kolkata:{ics_dt(day_skip, 17, 0)}",
                "RRULE:FREQ=DAILY;COUNT=2",
                f"EXDATE;TZID=Asia/Kolkata:{ics_dt(day_skip, 14, 0)}",
                "TRANSP:OPAQUE",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "UID:busy-block-1@google.com",
                "SUMMARY:Personal Meeting",
                f"DTSTART;TZID=Asia/Kolkata:{ics_dt(day_open, 14, 0)}",
                f"DTEND;TZID=Asia/Kolkata:{ics_dt(day_open, 15, 0)}",
                "TRANSP:OPAQUE",
                "END:VEVENT",
                "END:VCALENDAR",
                "",
            ]
        )

        ics_v2 = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "X-WR-TIMEZONE:Asia/Kolkata",
                "BEGIN:VEVENT",
                "UID:avail-moved-2@google.com",
                "SUMMARY:Open",
                f"DTSTART;TZID=Asia/Kolkata:{ics_dt(day_moved, 11, 0)}",
                f"DTEND;TZID=Asia/Kolkata:{ics_dt(day_moved, 13, 0)}",
                "TRANSP:TRANSPARENT",
                "END:VEVENT",
                "END:VCALENDAR",
                "",
            ]
        )

        feed_state = {"ics": ics_v1, "api_events": None}
        secret_ical_url = "https://calendar.google.com/calendar/ical/nilofer%40example.com/private-supersecret999/basic.ics"

        def mock_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
            if url == secret_ical_url:
                return 200, feed_state["ics"].encode("utf-8")
            if "oauth2.googleapis.com/token" in url:
                return 200, json.dumps({"access_token": "tok-sync", "expires_in": 3600}).encode("utf-8")
            if method == "GET" and "/events?" in url and feed_state["api_events"] is not None:
                return 200, json.dumps({"kind": "calendar#events", "items": feed_state["api_events"]}).encode("utf-8")
            if method == "POST" and "/events?" in url:
                return 200, json.dumps(
                    {
                        "id": "gcal_evt_win_1",
                        "htmlLink": "https://calendar.google.com/calendar/event?eid=win1",
                        "hangoutLink": "https://meet.google.com/win-sync-abc",
                    }
                ).encode("utf-8")
            return 404, b"{}"

        google_calendar.set_http_transport_for_testing(mock_transport)
        try:
            # 2. Save Google Calendar iCal config (strict calendar_windows mode, clear OAuth creds from test_08)
            st_sv, sv_res, _, _ = prac.request(
                "POST",
                "/api/practitioner/google-calendar",
                {
                    "enabled": True,
                    "calendarId": "primary",
                    "authMode": "oauth2",
                    "clearCredentials": True,
                    "availabilityMode": "calendar_windows",
                    "availabilityKeyword": "Available,Open,Therapy Hours",
                    "icalAvailabilityUrl": secret_ical_url,
                    "pollIntervalSeconds": 30,
                },
            )
            self.assertEqual(st_sv, 200, f"Save iCal config failed: {sv_res}")
            self.assertTrue(sv_res["googleCalendar"]["availabilitySynced"])
            self.assertTrue(sv_res["googleCalendar"]["hasIcalAvailabilityUrl"])
            self.assertEqual(sv_res["syncResult"]["windowCount"], 1)
            self.assertEqual(sv_res["syncResult"]["busyCount"], 1)
            self.assertNotIn("private-supersecret999", json.dumps(sv_res))

            # Verify secret iCal URL is encrypted at rest in SQLite
            conn = get_connection()
            try:
                row = conn.execute("SELECT ical_availability_url_enc FROM google_calendar_config WHERE id = 1").fetchone()
                self.assertTrue(row["ical_availability_url_enc"].startswith("enc:v1:"))
                self.assertNotIn("private-supersecret999", row["ical_availability_url_enc"])
            finally:
                conn.close()

            # 3. Tomorrow & EXDATE-skipped day must have ZERO slots (no stale local weekly fallback!)
            visitor = TestClient(self.base_url)
            visitor.init_csrf()
            st_tmrw, tmrw_res, _, _ = visitor.request(
                "GET", f"/api/availability/day?serviceId=1&date={tomorrow_ist.isoformat()}&tz=Asia/Kolkata"
            )
            self.assertEqual(st_tmrw, 200)
            self.assertEqual(tmrw_res["slots"], [])
            self.assertEqual(tmrw_res["availabilitySource"], "google_calendar_windows")

            st_skip, skip_res, _, _ = visitor.request(
                "GET", f"/api/availability/day?serviceId=1&date={day_skip.isoformat()}&tz=Asia/Kolkata"
            )
            self.assertEqual(st_skip, 200)
            self.assertEqual(skip_res["slots"], [])

            # 4. Next available session must jump straight to day_open at 3:00 PM IST (2:00-3:00 PM was blocked by Personal Meeting!)
            st_next, next_res, _, _ = visitor.request(
                "GET", "/api/availability/next?serviceId=1&tz=Asia/Kolkata"
            )
            self.assertEqual(st_next, 200)
            self.assertIsNotNone(next_res["nextSlot"])
            self.assertEqual(next_res["nextSlot"]["localDate"], day_open.isoformat())
            self.assertEqual(next_res["nextSlot"]["localLabel"], "3:00 PM")

            # 5. Simulate host updating Google Calendar -> moving open window to day_moved 11:00 AM IST
            feed_state["ics"] = ics_v2
            st_sync, sync_res, _, _ = prac.request("POST", "/api/practitioner/google-calendar/sync-now", {})
            self.assertEqual(st_sync, 200, f"Manual sync failed: {sync_res}")
            self.assertEqual(sync_res["syncResult"]["windowCount"], 1)
            self.assertEqual(sync_res["syncResult"]["busyCount"], 0)

            st_next2, next_res2, _, _ = visitor.request(
                "GET", "/api/availability/next?serviceId=1&tz=Asia/Kolkata"
            )
            self.assertEqual(st_next2, 200)
            self.assertEqual(next_res2["nextSlot"]["localDate"], day_moved.isoformat())
            self.assertEqual(next_res2["nextSlot"]["localLabel"], "11:00 AM")

            # Old day_open now has zero slots!
            st_old, old_res, _, _ = visitor.request(
                "GET", f"/api/availability/day?serviceId=1&date={day_open.isoformat()}&tz=Asia/Kolkata"
            )
            self.assertEqual(st_old, 200)
            self.assertEqual(old_res["slots"], [])

            # 6. Trying to book a time OUTSIDE Google Calendar's synced window fails with 409; inside succeeds with 201!
            outside_utc = datetime(
                day_open.year, day_open.month, day_open.day, 15, 0, tzinfo=ist
            ).astimezone(timezone.utc).isoformat()
            st_out, _, _, _ = visitor.request(
                "POST",
                "/api/appointments/book",
                {
                    "fullName": "Outside Slot Client",
                    "email": "outside@example.com",
                    "phone": "+91 90000 11111",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": outside_utc,
                    "clientTimezone": "Asia/Kolkata",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                },
            )
            self.assertEqual(st_out, 409)

            inside_utc = next_res2["nextSlot"]["startUtc"]
            st_ok, ok_data, _, _ = visitor.request(
                "POST",
                "/api/appointments/book",
                {
                    "fullName": "Synced Slot Client",
                    "email": "synced@example.com",
                    "phone": "+91 90000 22222",
                    "serviceId": 1,
                    "modality": "telehealth",
                    "slotStartUtc": inside_utc,
                    "clientTimezone": "Asia/Kolkata",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentMethod": "upi",
                },
            )
            self.assertEqual(st_ok, 201, f"Booking inside Google Calendar window failed: {ok_data}")

            # 7. Also verify OAuth API `events.list` window sync works identically!
            day_api = today_ist + timedelta(days=10)
            feed_state["api_events"] = [
                {
                    "id": "api-avail-1",
                    "status": "confirmed",
                    "summary": "Available",
                    "transparency": "opaque",
                    "start": {"dateTime": datetime(day_api.year, day_api.month, day_api.day, 16, 0, tzinfo=ist).isoformat()},
                    "end": {"dateTime": datetime(day_api.year, day_api.month, day_api.day, 18, 0, tzinfo=ist).isoformat()},
                }
            ]
            st_api_cfg, api_cfg_res, _, _ = prac.request(
                "POST",
                "/api/practitioner/google-calendar",
                {
                    "enabled": True,
                    "calendarId": "primary",
                    "authMode": "oauth2",
                    "clearIcalUrls": True,
                    "availabilityMode": "calendar_windows",
                    "oauthClientId": "cid",
                    "oauthClientSecret": "csec",
                    "oauthRefreshToken": "rtok",
                },
            )
            self.assertEqual(st_api_cfg, 200, f"API windows config failed: {api_cfg_res}")
            st_next3, next_res3, _, _ = visitor.request(
                "GET", "/api/availability/next?serviceId=1&tz=Asia/Kolkata"
            )
            self.assertEqual(st_next3, 200)
            self.assertEqual(next_res3["nextSlot"]["localDate"], day_api.isoformat())
            self.assertEqual(next_res3["nextSlot"]["localLabel"], "4:00 PM")

            # Verify CalendarSyncPoller starts and stops cleanly
            calendar_sync.start_sync_poller()
            calendar_sync.trigger_background_sync()
            calendar_sync.stop_sync_poller()
        finally:
            calendar_sync.stop_sync_poller()
            google_calendar.set_http_transport_for_testing(None)

    def test_10_gpay_only_payment_gate_and_google_calendar_embed(self) -> None:
        """Verify GPay-only payment configuration, CSP frame-src allow-list, and GPay payment gate before embed."""
        from backend import notifications

        server.RATE_LIMITER._hits.clear()
        sent_emails: list[dict] = []

        def mock_sender(to_email: str, subject: str, body: str, ics: str, fname: str) -> bool:
            sent_emails.append({"to": to_email, "subject": subject, "body": body})
            return True

        notifications.set_email_sender_for_testing(mock_sender)
        try:
            c = TestClient(self.base_url)
            st_home, _, headers_home, _ = c.request("GET", "/")
            self.assertEqual(st_home, 200)
            csp = headers_home.get("Content-Security-Policy", "")
            self.assertIn("frame-src https://calendar.google.com", csp)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertEqual(headers_home.get("X-Frame-Options"), "DENY")

            st_p, pdata, _, _ = c.request("GET", "/api/practice")
            self.assertEqual(st_p, 200)
            methods = pdata["profile"]["payment_methods"]
            self.assertEqual(len(methods), 1)
            self.assertEqual(methods[0]["id"], "gpay")
            self.assertIn("Google Pay", methods[0]["label"])
            pub_text = json.dumps(pdata).lower()
            self.assertNotIn("bank transfer", pub_text)
            self.assertNotIn("neft", pub_text)
            self.assertNotIn("phonepe", pub_text)
            self.assertNotIn("paytm", pub_text)
            self.assertTrue(
                pdata["googleCalendar"]["appointmentEmbedUrl"].startswith(
                    "https://calendar.google.com/calendar/appointments/schedules/"
                )
            )

            # Reject missing CSRF token
            st_nocsrf, _, _, _ = c.request(
                "POST",
                "/api/payment-submissions",
                {"serviceId": 1, "fullName": "Test", "email": "t@example.com"},
                include_csrf=False,
            )
            self.assertEqual(st_nocsrf, 403)

            c.init_csrf()
            # Reject missing/short GPay Transaction ID
            st_short, _, _, _ = c.request(
                "POST",
                "/api/payment-submissions",
                {
                    "serviceId": 1,
                    "fullName": "Riya Kapoor",
                    "email": "riya@example.com",
                    "phone": "+91 98200 12345",
                    "gpayTransactionId": "123",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentCompletedConfirmed": True,
                },
            )
            self.assertEqual(st_short, 400)

            # Reject when paymentCompletedConfirmed is False
            st_unpaid, _, _, _ = c.request(
                "POST",
                "/api/payment-submissions",
                {
                    "serviceId": 1,
                    "fullName": "Riya Kapoor",
                    "email": "riya@example.com",
                    "phone": "+91 98200 12345",
                    "gpayTransactionId": "432198765432",
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentCompletedConfirmed": False,
                },
            )
            self.assertEqual(st_unpaid, 400)

            # Valid GPay submission succeeds, encrypts PII, unlocks Google Calendar embed, and alerts client
            secret_note = "Very private anxiety context that must stay encrypted."
            st_ok, ok_res, _, _ = c.request(
                "POST",
                "/api/payment-submissions",
                {
                    "serviceId": 1,
                    "fullName": "Riya Kapoor",
                    "email": "riya@example.com",
                    "phone": "+91 98200 12345",
                    "gpayTransactionId": "432198765432",
                    "intakeNotes": secret_note,
                    "confidentialityAccepted": True,
                    "consentAccepted": True,
                    "paymentCompletedConfirmed": True,
                },
            )
            self.assertEqual(st_ok, 201, f"Valid GPay submission failed: {ok_res}")
            self.assertTrue(ok_res["paymentSubmission"]["paymentCode"].startswith("NM-GPAY-"))
            self.assertEqual(ok_res["paymentSubmission"]["paymentMethod"], "gpay")
            self.assertEqual(ok_res["paymentSubmission"]["gpayTransactionId"], "432198765432")
            self.assertTrue(ok_res["embedUrl"].startswith("https://calendar.google.com/calendar/appointments/schedules/"))

            conn = get_connection()
            try:
                row = conn.execute(
                    "SELECT phone_enc, intake_notes_enc FROM payment_submissions WHERE id = ?",
                    (ok_res["paymentSubmission"]["id"],),
                ).fetchone()
                self.assertTrue(row["phone_enc"].startswith("enc:v1:"))
                self.assertTrue(row["intake_notes_enc"].startswith("enc:v1:"))
                self.assertNotIn("12345", row["phone_enc"])
                self.assertNotIn("anxiety", row["intake_notes_enc"])
            finally:
                conn.close()

            self.assertTrue(any(m["to"] == "riya@example.com" for m in sent_emails))
            for m in sent_emails:
                self.assertNotIn("anxiety", m["body"])
        finally:
            notifications.set_email_sender_for_testing(None)


if __name__ == "__main__":
    unittest.main()
