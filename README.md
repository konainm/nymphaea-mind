# Nymphaea Mind — Nilofer's Private Mental Health Practice & Scheduling System

A serene, full-stack private therapy practice website and complete end-to-end appointment scheduling platform built for **Nilofer's mental health practice**, featuring:

- **Home (`/`)**: Introduces what **Nymphaea Mind** is, its water-lily therapeutic philosophy, live "Next Open Session" indicator, therapy offerings, and how online booking works.
- **Meet Nilofer (`/about`)**: Dedicated introduction page for Nilofer Z. with her welcome letter, therapeutic approach, areas of focus, transparent fee note, direct link to her LinkedIn (`https://www.linkedin.com/in/nilofer-z-825605184/`), and live-editable bio managed from the Practitioner Portal.
- **Full Therapy Scheduling System (`/schedule`)**:
  - Multi-step booking workflow: Service & Modality (Telehealth / In-Person) → Timezone-aware interactive monthly calendar & live slot picker → 1-step Client Portal registration or sign-in → Confirmed booking with **RFC 5545 `.ics` calendar download** and Google Calendar export.
  - Real SQLite database (`data/nymphaea_mind.db`) with atomic `BEGIN IMMEDIATE` transactions and partial `UNIQUE` constraints preventing double-booking under concurrency.
- **Client Portal — My Sessions (`/my-sessions`)**: Clients securely view upcoming/past sessions, download `.ics` invites, reschedule into any open live slot, or cancel (immediately releasing the slot).
- **Practitioner Portal (`/practitioner`)**: RBAC-protected console for Nilofer featuring one-time secure account initialization (zero hardcoded passwords), booking status & encrypted private clinical notes, weekly Mon–Sun working hours & buffer policies, blocked dates / time off, service management, and live profile/bio editing.
- **Mindfulness Extras (`/mindfulness`)**: Optional between-session support tools including the Guided Breathing Studio (Box, 4–7–8, Coherent + Web Audio singing bowl), 5–4–3–2–1 Sensory Grounding, and device-local pre-session reflections.

## Security Highlights
- **Authentication & Sessions**: Memory-hard `scrypt` password hashing with unique per-user salts, 12–128 char passphrase strength validation, SHA-256 hashed server-side sessions, `HttpOnly` + `SameSite=Lax` cookies (`__Host-` + `Secure` when `NYMPHAEA_HTTPS=1`), and full session invalidation on logout.
- **CSRF & Method Hardening**: Synchronizer + HMAC double-submit CSRF tokens required on all `POST` endpoints; HTTP method allow-list (`GET`, `POST`, `HEAD`, `OPTIONS` only); same-origin CORS check; per-IP sliding-window rate limiting.
- **Encryption at Rest & XSS Prevention**: AES-256-GCM authenticated encryption for client phone numbers, intake notes, and private clinical notes; strict CSP with zero `unsafe-inline`/`unsafe-eval`; strictly safe DOM construction (`createElement`/`textContent`) with zero `innerHTML`.

## Quick Start

```bash
# Start the local server (binds strictly to 127.0.0.1:8080)
python3 server.py
# Or via npm script:
npm start
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080).

### Setting Up Nilofer's Practitioner Account
Either:
1. Open [http://127.0.0.1:8080/practitioner](http://127.0.0.1:8080/practitioner) on first launch and complete the **First-Time Practitioner Setup** wizard (automatically locked after creation), **or**
2. Run from your terminal:
   ```bash
   python3 server.py --init-practitioner
   ```

## Run Tests

```bash
python3 -m unittest discover -s tests -v
```

## Production Deployment Notes
When deploying behind TLS 1.2+ (reverse proxy such as Nginx, Caddy, or Fly.io/Render):
- Set `NYMPHAEA_ENV=production`
- Set `NYMPHAEA_HTTPS=1` (enables `__Host-` cookie prefix, `Secure` flag, and `Strict-Transport-Security`)
- Provide 32+ character high-entropy `NYMPHAEA_SECRET_KEY` and `NYMPHAEA_DATA_KEY` from your platform's secret manager / KMS.
