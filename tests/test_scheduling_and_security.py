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
            "GET", f"/api/availability/day?serviceId=1&date={block_date}&tz=America/New_York"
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

        for asset in ("/css/styles.css", "/js/app.js", "/assets/emblem.jpg", "/assets/hero-sanctuary.jpg", "/assets/practice-space.jpg"):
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


if __name__ == "__main__":
    unittest.main()
