"""Automated Google Calendar availability sync engine & background poller for Nymphaea Mind.

Continuously keeps the website's open appointment slots synchronized with Google Calendar
using two official, privacy-conscious channels (usable individually or together):
1. Google Calendar iCal (.ics) Secret/Public feed URL(s) — zero Google Cloud setup needed
   for live availability reading (supports recurring RRULEs, EXDATEs, RECURRENCE-IDs, and
   timezone-aware DST handling via stdlib `zoneinfo`).
2. Google Calendar API v3 (`events.list` with `singleEvents=true` + `freeBusy` fallback)
   via OAuth 2.0 or Service Account credentials.

Availability semantics:
- Single calendar mode: events whose title matches `availability_keyword` (default:
  "Available", "Open", "Therapy Hours") define open booking windows (and never block
  themselves even if marked Busy), while all other opaque events act as busy blocks.
- Dedicated availability calendar mode: every non-cancelled event on the availability
  calendar defines an open booking window, while busy events on the primary calendar
  automatically subtract from those windows.
- FreeBusy-only fallback mode: when no availability calendar/iCal or "Available" events
  exist in `auto` mode (or when `freebusy_only` is selected), subtracts Google Calendar
  busy blocks from the practice's weekly schedule.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from backend.database import get_connection, get_scheduling_settings, utc_now_iso
from backend.google_calendar import (
    fetch_google_ical_feed,
    get_cache_epoch,
    get_calendar_settings,
    list_calendar_events,
    query_freebusy_intervals,
    resolve_ical_urls,
)

logger = logging.getLogger("nymphaea.calendar_sync")

_SYNC_RUN_LOCK = threading.Lock()
_LAST_SYNC_EPOCH = -1
MAX_RRULE_OCCURRENCES = 2000

_WEEKDAY_MAP = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

_DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def _safe_zoneinfo(tz_name: str, fallback: ZoneInfo) -> ZoneInfo:
    if not tz_name:
        return fallback
    cleaned = tz_name.strip().strip('"').strip("'")
    try:
        return ZoneInfo(cleaned)
    except Exception:
        return fallback


def _unfold_ical_lines(ics_text: str) -> list[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by single space or tab)."""
    normalized = ics_text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for raw_line in normalized.split("\n"):
        if raw_line.startswith((" ", "\t")) and out:
            out[-1] += raw_line[1:]
        else:
            out.append(raw_line)
    return out


def _unescape_ical_text(text: str) -> str:
    return (
        text.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _parse_ical_prop(line: str) -> tuple[str, dict[str, str], str] | None:
    """Split an iCal property line into (NAME_UPPER, params_dict, value)."""
    if ":" not in line:
        return None
    # Split on first ':' outside quotes
    in_quotes = False
    colon_idx = -1
    for i, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = i
            break
    if colon_idx <= 0:
        return None

    head = line[:colon_idx]
    value = line[colon_idx + 1 :]
    parts = head.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def _parse_ical_datetime(
    raw_val: str,
    params: dict[str, str],
    default_tz: ZoneInfo,
) -> tuple[datetime, ZoneInfo, bool] | None:
    """Parse an iCal DATE or DATE-TIME value -> (aware_datetime, event_tz, is_all_day)."""
    val = raw_val.strip()
    is_date_only = params.get("VALUE", "").upper() == "DATE" or (len(val) == 8 and val.isdigit())
    tz = _safe_zoneinfo(params.get("TZID", ""), default_tz)

    if is_date_only:
        if len(val) < 8 or not val[:8].isdigit():
            return None
        d = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
        return datetime.combine(d, dt_time(0, 0), tzinfo=tz), tz, True

    if val.endswith("Z"):
        digits = val[:-1]
        if len(digits) == 15 and digits[8] == "T":
            dt = datetime(
                int(digits[0:4]),
                int(digits[4:6]),
                int(digits[6:8]),
                int(digits[9:11]),
                int(digits[11:13]),
                int(digits[13:15]),
                tzinfo=timezone.utc,
            )
            return dt, timezone.utc, False
        return None

    if len(val) == 15 and val[8] == "T":
        dt = datetime(
            int(val[0:4]),
            int(val[4:6]),
            int(val[6:8]),
            int(val[9:11]),
            int(val[11:13]),
            int(val[13:15]),
            tzinfo=tz,
        )
        return dt, tz, False

    return None


def _parse_ical_duration(raw_dur: str) -> timedelta | None:
    m = _DURATION_RE.match((raw_dur or "").strip())
    if not m:
        return None
    delta = timedelta(
        weeks=int(m.group("weeks") or 0),
        days=int(m.group("days") or 0),
        hours=int(m.group("hours") or 0),
        minutes=int(m.group("minutes") or 0),
        seconds=int(m.group("seconds") or 0),
    )
    if m.group("sign") == "-":
        return -delta
    return delta


def _parse_rrule_until(raw_until: str, event_tz: ZoneInfo) -> datetime | None:
    parsed = _parse_ical_datetime(raw_until, {}, event_tz)
    if not parsed:
        return None
    dt, _, is_all_day = parsed
    if is_all_day:
        dt = dt + timedelta(days=1) - timedelta(seconds=1)
    return dt.astimezone(timezone.utc)


def _expand_rrule(
    dtstart_local: datetime,
    event_tz: ZoneInfo,
    duration: timedelta,
    rrule_str: str,
    window_start_utc: datetime,
    window_end_utc: datetime,
) -> list[tuple[datetime, datetime]]:
    """Expand common RFC 5545 RRULEs (DAILY, WEEKLY, MONTHLY) in event_tz preserving wall-clock time."""
    parts: dict[str, str] = {}
    for token in (rrule_str or "").split(";"):
        if "=" in token:
            k, v = token.split("=", 1)
            parts[k.strip().upper()] = v.strip().upper()

    freq = parts.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY"):
        s_utc = dtstart_local.astimezone(timezone.utc)
        return [(s_utc, s_utc + duration)]

    try:
        interval = max(1, int(parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    count_limit: int | None = None
    if "COUNT" in parts:
        try:
            count_limit = max(1, min(MAX_RRULE_OCCURRENCES, int(parts["COUNT"])))
        except ValueError:
            count_limit = None

    until_utc: datetime | None = None
    if "UNTIL" in parts:
        until_utc = _parse_rrule_until(parts["UNTIL"], event_tz)

    effective_end_utc = window_end_utc
    if until_utc is not None and until_utc < effective_end_utc:
        effective_end_utc = until_utc

    start_wall_time = dtstart_local.timetz().replace(tzinfo=None)
    occurrences: list[tuple[datetime, datetime]] = []
    emitted_count = 0

    def _emit_local_date(d: date) -> bool:
        nonlocal emitted_count
        cand_local = datetime.combine(d, start_wall_time, tzinfo=event_tz)
        cand_utc = cand_local.astimezone(timezone.utc)
        if cand_utc < dtstart_local.astimezone(timezone.utc):
            return True
        if until_utc is not None and cand_utc > until_utc:
            return False
        if cand_utc > window_end_utc:
            return False
        emitted_count += 1
        end_utc = (cand_local + duration).astimezone(timezone.utc)
        if end_utc > window_start_utc and cand_utc < window_end_utc:
            occurrences.append((cand_utc, end_utc))
        if count_limit is not None and emitted_count >= count_limit:
            return False
        if emitted_count >= MAX_RRULE_OCCURRENCES:
            return False
        return True

    if freq == "DAILY":
        cur_date = dtstart_local.date()
        # Fast-forward when no COUNT limit is present and event starts far before window
        if count_limit is None:
            win_start_local_date = window_start_utc.astimezone(event_tz).date() - timedelta(days=2)
            if cur_date < win_start_local_date:
                skip_days = (win_start_local_date - cur_date).days
                steps = skip_days // interval
                cur_date += timedelta(days=steps * interval)
        while True:
            if not _emit_local_date(cur_date):
                break
            cur_date += timedelta(days=interval)

    elif freq == "WEEKLY":
        byday_raw = parts.get("BYDAY", "")
        target_weekdays: list[int] = []
        if byday_raw:
            for code in byday_raw.split(","):
                wd = _WEEKDAY_MAP.get(code.strip()[-2:])
                if wd is not None and wd not in target_weekdays:
                    target_weekdays.append(wd)
            target_weekdays.sort()
        if not target_weekdays:
            target_weekdays = [dtstart_local.weekday()]

        # Anchor on Monday of the start week
        week_monday = dtstart_local.date() - timedelta(days=dtstart_local.weekday())
        if count_limit is None:
            win_start_monday = (
                window_start_utc.astimezone(event_tz).date() - timedelta(days=7)
            )
            win_start_monday -= timedelta(days=win_start_monday.weekday())
            if week_monday < win_start_monday:
                skip_weeks = (win_start_monday - week_monday).days // 7
                steps = skip_weeks // interval
                week_monday += timedelta(weeks=steps * interval)

        keep_going = True
        while keep_going:
            for wd in target_weekdays:
                cand_date = week_monday + timedelta(days=wd)
                if cand_date < dtstart_local.date():
                    continue
                if not _emit_local_date(cand_date):
                    keep_going = False
                    break
            week_monday += timedelta(weeks=interval)
            if datetime.combine(week_monday, dt_time(0, 0), tzinfo=event_tz).astimezone(timezone.utc) > effective_end_utc + timedelta(days=7):
                break

    elif freq == "MONTHLY":
        year = dtstart_local.year
        month = dtstart_local.month
        bymonthday = dtstart_local.day
        if "BYMONTHDAY" in parts:
            try:
                bymonthday = int(parts["BYMONTHDAY"].split(",")[0])
            except ValueError:
                bymonthday = dtstart_local.day

        for _ in range(MAX_RRULE_OCCURRENCES):
            try:
                cand_date = date(year, month, bymonthday)
            except ValueError:
                cand_date = None
            if cand_date is not None and cand_date >= dtstart_local.date():
                if not _emit_local_date(cand_date):
                    break
            month += interval
            while month > 12:
                month -= 12
                year += 1
            if datetime(year, month, 1, tzinfo=event_tz).astimezone(timezone.utc) > effective_end_utc + timedelta(days=31):
                break

    return occurrences


def parse_ical_events(
    ics_text: str,
    window_start_utc: datetime,
    window_end_utc: datetime,
    default_tz_name: str = "Asia/Kolkata",
) -> list[dict[str, Any]]:
    """Parse an iCal (.ics) feed into expanded, normalized UTC event records within a window."""
    default_tz = _safe_zoneinfo(default_tz_name, timezone.utc)
    cal_tz = default_tz
    lines = _unfold_ical_lines(ics_text)

    raw_events: list[dict[str, Any]] = []
    in_event = False
    in_alarm = False
    current: dict[str, Any] = {}

    for line in lines:
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            in_alarm = False
            current = {"exdates": []}
            continue
        if upper == "END:VEVENT":
            if in_event:
                raw_events.append(current)
            in_event = False
            in_alarm = False
            current = {}
            continue
        if in_event and upper == "BEGIN:VALARM":
            in_alarm = True
            continue
        if in_event and upper == "END:VALARM":
            in_alarm = False
            continue
        if in_alarm:
            continue

        parsed_prop = _parse_ical_prop(line)
        if not parsed_prop:
            continue
        name, params, val = parsed_prop

        if not in_event:
            if name == "X-WR-TIMEZONE":
                cal_tz = _safe_zoneinfo(val, default_tz)
            continue

        if name == "UID":
            current["uid"] = val.strip()
        elif name == "SUMMARY":
            current["summary"] = _unescape_ical_text(val.strip())
        elif name == "STATUS":
            current["status"] = val.strip().upper()
        elif name == "TRANSP":
            current["transp"] = val.strip().upper()
        elif name == "DTSTART":
            current["dtstart"] = (val, params)
        elif name == "DTEND":
            current["dtend"] = (val, params)
        elif name == "DURATION":
            current["duration"] = val.strip()
        elif name == "RRULE":
            current["rrule"] = val.strip()
        elif name == "RECURRENCE-ID":
            current["recurrence_id"] = (val, params)
        elif name == "EXDATE":
            for part in val.split(","):
                if part.strip():
                    current["exdates"].append((part.strip(), params))

    # Index RECURRENCE-ID overrides by UID so master series suppress overridden instances
    overrides_by_uid: dict[str, set[datetime]] = {}
    for ev in raw_events:
        if "recurrence_id" in ev and ev.get("uid"):
            rec_parsed = _parse_ical_datetime(ev["recurrence_id"][0], ev["recurrence_id"][1], cal_tz)
            if rec_parsed:
                overrides_by_uid.setdefault(ev["uid"], set()).add(
                    rec_parsed[0].astimezone(timezone.utc).replace(microsecond=0)
                )

    expanded: list[dict[str, Any]] = []
    for ev in raw_events:
        if ev.get("status") == "CANCELLED":
            continue
        if "dtstart" not in ev:
            continue

        start_parsed = _parse_ical_datetime(ev["dtstart"][0], ev["dtstart"][1], cal_tz)
        if not start_parsed:
            continue
        dtstart_local, event_tz, is_all_day = start_parsed

        duration: timedelta | None = None
        if "dtend" in ev:
            end_parsed = _parse_ical_datetime(ev["dtend"][0], ev["dtend"][1], cal_tz)
            if end_parsed:
                duration = end_parsed[0].astimezone(timezone.utc) - dtstart_local.astimezone(timezone.utc)
        if duration is None and "duration" in ev:
            duration = _parse_ical_duration(ev["duration"])
        if duration is None or duration <= timedelta(0):
            duration = timedelta(days=1) if is_all_day else timedelta(hours=1)

        excluded_utc: set[datetime] = set()
        for ex_val, ex_params in ev.get("exdates") or []:
            ex_parsed = _parse_ical_datetime(ex_val, ex_params, cal_tz)
            if ex_parsed:
                excluded_utc.add(ex_parsed[0].astimezone(timezone.utc).replace(microsecond=0))

        uid = ev.get("uid", "")
        if "rrule" in ev and "recurrence_id" not in ev:
            excluded_utc |= overrides_by_uid.get(uid, set())
            pairs = _expand_rrule(
                dtstart_local,
                event_tz,
                duration,
                ev["rrule"],
                window_start_utc,
                window_end_utc,
            )
        else:
            s_utc = dtstart_local.astimezone(timezone.utc).replace(microsecond=0)
            e_utc = (s_utc + duration).replace(microsecond=0)
            pairs = [(s_utc, e_utc)] if (e_utc > window_start_utc and s_utc < window_end_utc) else []

        transparency = "transparent" if ev.get("transp") == "TRANSPARENT" else "opaque"
        summary = ev.get("summary", "")

        for s_utc, e_utc in pairs:
            s_norm = s_utc.replace(microsecond=0)
            e_norm = e_utc.replace(microsecond=0)
            if s_norm in excluded_utc:
                continue
            if e_norm <= s_norm:
                continue
            expanded.append(
                {
                    "uid": uid,
                    "summary": summary,
                    "start_utc": s_norm,
                    "end_utc": e_norm,
                    "transparency": transparency,
                }
            )

    return expanded


def parse_google_api_events(
    items: list[dict[str, Any]],
    default_tz_name: str = "Asia/Kolkata",
) -> list[dict[str, Any]]:
    """Normalize Google Calendar API v3 `events.list` items into UTC event records."""
    default_tz = _safe_zoneinfo(default_tz_name, timezone.utc)
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("status", "")).lower() == "cancelled":
            continue
        start_obj = item.get("start") or {}
        end_obj = item.get("end") or {}

        start_utc: datetime | None = None
        end_utc: datetime | None = None
        if start_obj.get("dateTime") and end_obj.get("dateTime"):
            try:
                s_raw = str(start_obj["dateTime"]).replace("Z", "+00:00")
                e_raw = str(end_obj["dateTime"]).replace("Z", "+00:00")
                s_dt = datetime.fromisoformat(s_raw)
                e_dt = datetime.fromisoformat(e_raw)
                if s_dt.tzinfo is None:
                    s_dt = s_dt.replace(tzinfo=default_tz)
                if e_dt.tzinfo is None:
                    e_dt = e_dt.replace(tzinfo=default_tz)
                start_utc = s_dt.astimezone(timezone.utc).replace(microsecond=0)
                end_utc = e_dt.astimezone(timezone.utc).replace(microsecond=0)
            except ValueError:
                continue
        elif start_obj.get("date") and end_obj.get("date"):
            try:
                sd = date.fromisoformat(str(start_obj["date"]))
                ed = date.fromisoformat(str(end_obj["date"]))
                start_utc = datetime.combine(sd, dt_time(0, 0), tzinfo=default_tz).astimezone(timezone.utc)
                end_utc = datetime.combine(ed, dt_time(0, 0), tzinfo=default_tz).astimezone(timezone.utc)
            except ValueError:
                continue

        if start_utc is None or end_utc is None or end_utc <= start_utc:
            continue

        normalized.append(
            {
                "uid": str(item.get("id") or ""),
                "summary": str(item.get("summary") or ""),
                "start_utc": start_utc,
                "end_utc": end_utc,
                "transparency": str(item.get("transparency") or "opaque").lower(),
            }
        )
    return normalized


def _parse_keywords(raw_keywords: str) -> list[str]:
    return [tok.strip().lower() for tok in (raw_keywords or "").split(",") if tok.strip()]


def _matches_availability_keyword(summary: str, keywords: list[str]) -> bool:
    if not summary or not keywords:
        return False
    low = summary.strip().lower()
    return any(kw in low for kw in keywords)


def classify_calendar_events(
    events: list[dict[str, Any]],
    *,
    keywords: list[str],
    is_dedicated_availability: bool = False,
    is_dedicated_busy: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split normalized events into (open_windows, busy_blocks)."""
    open_windows: list[dict[str, Any]] = []
    busy_blocks: list[dict[str, Any]] = []

    for ev in events:
        if is_dedicated_availability:
            open_windows.append(ev)
        elif is_dedicated_busy:
            if ev.get("transparency") != "transparent":
                busy_blocks.append(ev)
        else:
            if _matches_availability_keyword(ev.get("summary", ""), keywords):
                open_windows.append(ev)
            elif ev.get("transparency") != "transparent":
                busy_blocks.append(ev)
    return open_windows, busy_blocks


def merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Merge overlapping or contiguous UTC intervals into sorted disjoint ranges."""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[datetime, datetime]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def sync_calendar_now(
    conn: sqlite3.Connection,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Fetch live Google Calendar open windows & busy blocks and atomically cache them in SQLite.

    All outbound HTTP fetches happen outside any SQLite transaction.
    """
    with _SYNC_RUN_LOCK:
        cfg = get_calendar_settings(conn)
        now = now_utc or datetime.now(timezone.utc)
        synced_at = utc_now_iso()

        if not cfg["availabilitySynced"]:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        """
                        UPDATE google_calendar_config
                        SET last_sync_status = 'not_configured', last_sync_error = ''
                        WHERE id = 1
                        """
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            return {
                "ok": False,
                "status": "not_configured",
                "windowCount": 0,
                "busyCount": 0,
                "syncedAt": synced_at,
                "message": "Google Calendar availability sync is not configured yet.",
            }

        sched_settings = get_scheduling_settings(conn)
        default_tz_name = sched_settings.get("timezone", "Asia/Kolkata")
        max_days = max(14, int(sched_settings.get("max_advance_days", 60)))
        win_start = (now - timedelta(days=1)).replace(microsecond=0)
        win_end = (now + timedelta(days=max_days + 2)).replace(microsecond=0)

        keywords = _parse_keywords(cfg.get("availabilityKeyword", ""))
        ical_avail_url, ical_busy_url = resolve_ical_urls(conn)

        collected_windows: list[tuple[str, str, str, datetime, datetime]] = []
        collected_busy: list[tuple[str, str, datetime, datetime]] = []
        any_source_succeeded = False
        errors: list[str] = []

        # 1. Google Calendar API v3 (OAuth2 / Service Account)
        if cfg["calendarConnected"]:
            avail_cal_id = (cfg.get("availabilityCalendarId") or "").strip()
            main_cal_id = cfg["calendarId"]

            if avail_cal_id and avail_cal_id != main_cal_id:
                avail_items = list_calendar_events(conn, avail_cal_id, win_start, win_end)
                if avail_items is not None:
                    any_source_succeeded = True
                    parsed = parse_google_api_events(avail_items, default_tz_name)
                    wins, _ = classify_calendar_events(
                        parsed, keywords=keywords, is_dedicated_availability=True
                    )
                    for w in wins:
                        collected_windows.append(
                            ("google_api", w["uid"], w["summary"], w["start_utc"], w["end_utc"])
                        )
                else:
                    errors.append("Availability calendar API fetch failed.")

                main_items = list_calendar_events(conn, main_cal_id, win_start, win_end)
                if main_items is not None:
                    any_source_succeeded = True
                    parsed_main = parse_google_api_events(main_items, default_tz_name)
                    _, busy = classify_calendar_events(
                        parsed_main, keywords=keywords, is_dedicated_busy=True
                    )
                    for b in busy:
                        collected_busy.append(("google_api", b["uid"], b["start_utc"], b["end_utc"]))
                else:
                    fb = query_freebusy_intervals(conn, win_start, win_end, bypass_cache=True)
                    if fb:
                        any_source_succeeded = True
                        for s_dt, e_dt in fb:
                            collected_busy.append(("google_freebusy", "", s_dt, e_dt))
            else:
                main_items = list_calendar_events(conn, main_cal_id, win_start, win_end)
                if main_items is not None:
                    any_source_succeeded = True
                    parsed_main = parse_google_api_events(main_items, default_tz_name)
                    wins, busy = classify_calendar_events(
                        parsed_main, keywords=keywords, is_dedicated_availability=False
                    )
                    for w in wins:
                        collected_windows.append(
                            ("google_api", w["uid"], w["summary"], w["start_utc"], w["end_utc"])
                        )
                    for b in busy:
                        collected_busy.append(("google_api", b["uid"], b["start_utc"], b["end_utc"]))
                else:
                    # Fallback to FreeBusy when only freeBusy scope/mock is available
                    fb = query_freebusy_intervals(conn, win_start, win_end, bypass_cache=True)
                    any_source_succeeded = True
                    for s_dt, e_dt in fb:
                        collected_busy.append(("google_freebusy", "", s_dt, e_dt))

        # 2. Google Calendar iCal (.ics) Feed(s)
        if ical_avail_url:
            try:
                ics_text = fetch_google_ical_feed(ical_avail_url)
                parsed_ics = parse_ical_events(ics_text, win_start, win_end, default_tz_name)
                any_source_succeeded = True
                if ical_busy_url:
                    wins, _ = classify_calendar_events(
                        parsed_ics, keywords=keywords, is_dedicated_availability=True
                    )
                    for w in wins:
                        collected_windows.append(
                            ("ical", w["uid"], w["summary"], w["start_utc"], w["end_utc"])
                        )
                else:
                    wins, busy = classify_calendar_events(
                        parsed_ics, keywords=keywords, is_dedicated_availability=False
                    )
                    for w in wins:
                        collected_windows.append(
                            ("ical", w["uid"], w["summary"], w["start_utc"], w["end_utc"])
                        )
                    for b in busy:
                        collected_busy.append(("ical", b["uid"], b["start_utc"], b["end_utc"]))
            except Exception:
                logger.warning("Failed to fetch or parse Google Calendar availability iCal feed.")
                errors.append("Availability iCal feed could not be fetched.")

        if ical_busy_url:
            try:
                ics_busy_text = fetch_google_ical_feed(ical_busy_url)
                parsed_busy_ics = parse_ical_events(ics_busy_text, win_start, win_end, default_tz_name)
                any_source_succeeded = True
                _, busy = classify_calendar_events(
                    parsed_busy_ics, keywords=keywords, is_dedicated_busy=True
                )
                for b in busy:
                    collected_busy.append(("ical_busy", b["uid"], b["start_utc"], b["end_utc"]))
            except Exception:
                logger.warning("Failed to fetch or parse Google Calendar busy iCal feed.")
                errors.append("Busy iCal feed could not be fetched.")

        # Deduplicate exact (start, end) duplicates across sources
        dedup_windows: dict[tuple[str, str], tuple[str, str, str, str, str]] = {}
        for src, uid, summary, s_dt, e_dt in collected_windows:
            s_iso = s_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            e_iso = e_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            key = (s_iso, e_iso)
            if key not in dedup_windows:
                dedup_windows[key] = (src, uid[:180], summary[:180], s_iso, e_iso)

        dedup_busy: dict[tuple[str, str], tuple[str, str, str, str]] = {}
        for src, uid, s_dt, e_dt in collected_busy:
            s_iso = s_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            e_iso = e_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            key = (s_iso, e_iso)
            if key not in dedup_busy:
                dedup_busy[key] = (src, uid[:180], s_iso, e_iso)

        status_label = "ok" if any_source_succeeded else "error"
        safe_err = "; ".join(errors)[:240] if errors and not any_source_succeeded else ""

        own_tx = not conn.in_transaction
        if own_tx:
            conn.execute("BEGIN IMMEDIATE;")
        try:
            if any_source_succeeded:
                conn.execute("DELETE FROM calendar_sync_windows")
                if dedup_windows:
                    conn.executemany(
                        """
                        INSERT INTO calendar_sync_windows (source, external_event_id, summary, start_utc, end_utc, synced_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        [(src, uid, summary, s_iso, e_iso, synced_at) for src, uid, summary, s_iso, e_iso in dedup_windows.values()],
                    )
                conn.execute("DELETE FROM calendar_sync_busy")
                if dedup_busy:
                    conn.executemany(
                        """
                        INSERT INTO calendar_sync_busy (source, external_event_id, start_utc, end_utc, synced_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        [(src, uid, s_iso, e_iso, synced_at) for src, uid, s_iso, e_iso in dedup_busy.values()],
                    )
                conn.execute(
                    """
                    UPDATE google_calendar_config
                    SET last_sync_at = ?, last_sync_status = 'ok', last_sync_error = '',
                        synced_window_count = ?, synced_busy_count = ?
                    WHERE id = 1
                    """,
                    (synced_at, len(dedup_windows), len(dedup_busy)),
                )
            else:
                conn.execute(
                    """
                    UPDATE google_calendar_config
                    SET last_sync_status = 'error', last_sync_error = ?
                    WHERE id = 1
                    """,
                    (safe_err or "Sync failed.",),
                )
            if own_tx:
                conn.execute("COMMIT;")
        except Exception:
            if own_tx and conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        if any_source_succeeded:
            global _LAST_SYNC_EPOCH
            _LAST_SYNC_EPOCH = get_cache_epoch()

        return {
            "ok": any_source_succeeded,
            "status": status_label,
            "windowCount": len(dedup_windows),
            "busyCount": len(dedup_busy),
            "syncedAt": synced_at,
            "error": safe_err,
        }


def _is_sync_stale(last_sync_at: str, poll_interval_seconds: int, now_utc: datetime) -> bool:
    if _LAST_SYNC_EPOCH != get_cache_epoch():
        return True
    if not last_sync_at:
        return True
    try:
        prev = datetime.fromisoformat(last_sync_at.replace("Z", "+00:00"))
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=timezone.utc)
        return (now_utc - prev.astimezone(timezone.utc)).total_seconds() >= poll_interval_seconds
    except ValueError:
        return True


def get_synced_availability(
    conn: sqlite3.Connection,
    window_start_utc: datetime,
    window_end_utc: datetime,
    *,
    force_refresh: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Return synced open windows and busy blocks for a UTC time window.

    Automatically refreshes from Google Calendar if cache is stale (outside SQLite transactions).
    """
    cfg = get_calendar_settings(conn)
    if not cfg["availabilitySynced"]:
        return {
            "synced": False,
            "useCalendarWindows": False,
            "windows": [],
            "busy": [],
            "source": "local_schedule",
            "lastSyncAt": "",
        }

    now = now_utc or datetime.now(timezone.utc)
    if not conn.in_transaction and (
        force_refresh or _is_sync_stale(cfg["lastSyncAt"], cfg["pollIntervalSeconds"], now)
    ):
        sync_calendar_now(conn, now_utc=now)
        cfg = get_calendar_settings(conn)

    pad_start = (window_start_utc - timedelta(hours=2)).astimezone(timezone.utc).isoformat()
    pad_end = (window_end_utc + timedelta(hours=2)).astimezone(timezone.utc).isoformat()

    win_rows = conn.execute(
        """
        SELECT start_utc, end_utc
        FROM calendar_sync_windows
        WHERE end_utc > ? AND start_utc < ?
        ORDER BY start_utc ASC
        """,
        (pad_start, pad_end),
    ).fetchall()
    busy_rows = conn.execute(
        """
        SELECT start_utc, end_utc
        FROM calendar_sync_busy
        WHERE end_utc > ? AND start_utc < ?
        ORDER BY start_utc ASC
        """,
        (pad_start, pad_end),
    ).fetchall()

    windows = merge_intervals(
        [(datetime.fromisoformat(r["start_utc"]), datetime.fromisoformat(r["end_utc"])) for r in win_rows]
    )
    busy = [
        (datetime.fromisoformat(r["start_utc"]), datetime.fromisoformat(r["end_utc"]))
        for r in busy_rows
    ]

    mode = cfg["availabilityMode"]
    if mode == "calendar_windows":
        use_windows = True
    elif mode == "freebusy_only":
        use_windows = False
    else:
        # Auto mode: switch to exact Google Calendar windows whenever an availability source
        # (dedicated availability calendar, iCal availability feed, or "Available" events) exists.
        use_windows = bool(
            cfg["availabilityCalendarId"]
            or cfg["hasIcalAvailabilityUrl"]
            or cfg["syncedWindowCount"] > 0
        )

    return {
        "synced": True,
        "useCalendarWindows": use_windows,
        "windows": windows,
        "busy": busy,
        "source": "google_calendar_windows" if use_windows else "google_calendar_freebusy",
        "lastSyncAt": cfg["lastSyncAt"],
    }


class CalendarSyncPoller:
    """Background daemon that automatically polls Google Calendar for availability updates."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="nymphaea-calendar-sync",
                daemon=True,
            )
            self._thread.start()

    def trigger_now(self) -> None:
        """Wake the background poller immediately (e.g., after a booking or config save)."""
        self._wake_event.set()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._stop_event.set()
            self._wake_event.set()
            t = self._thread
            self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            poll_seconds = 60
            conn = None
            try:
                conn = get_connection()
                cfg = get_calendar_settings(conn)
                poll_seconds = max(15, min(3600, int(cfg.get("pollIntervalSeconds") or 60)))
                if cfg["availabilitySynced"]:
                    res = sync_calendar_now(conn)
                    logger.info(
                        "Automated Google Calendar sync completed: status=%s windows=%d busy=%d",
                        res["status"],
                        res["windowCount"],
                        res["busyCount"],
                    )
            except Exception:
                logger.warning("Automated Google Calendar background sync iteration encountered an error.")
            finally:
                if conn is not None:
                    conn.close()

            self._wake_event.wait(timeout=poll_seconds)
            self._wake_event.clear()


_GLOBAL_POLLER = CalendarSyncPoller()


def start_sync_poller() -> None:
    _GLOBAL_POLLER.start()


def trigger_background_sync() -> None:
    _GLOBAL_POLLER.trigger_now()


def stop_sync_poller() -> None:
    _GLOBAL_POLLER.stop()
