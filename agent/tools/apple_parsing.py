"""Pure-Python parsing & formatting helpers for Apple Notes, Reminders, and Calendar.

Zero macOS IPC or side effects — directly unit-testable offline.
"""

import calendar as _calendar
import datetime as _dt
import html as _html
import re

_WEEKDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _parse_time_fragment(rest):
    """Parse an EN/ZH/JA time fragment such as '15:30', '3pm', 'at 9:30 am', '下午3点半', '午後3時', '15時30分'."""
    s = (rest or "").strip()
    if not s:
        return None
    pm_hint = bool(re.search(r"下午|晚上|傍晚|午後|夜|\bpm\b|(?<=\d)pm\b", s, re.I))
    am_hint = bool(re.search(r"上午|早上|清晨|午前|朝|\bam\b|(?<=\d)am\b", s, re.I))

    tm = re.search(
        r"(\d{1,2})\s*(?:[:：](\d{2})(?:[:：]\d{2})?|[点點時]\s*(半|(\d{1,2})分?)?)",
        s,
    )
    if tm:
        hh = int(tm.group(1))
        if tm.group(2) is not None:
            mm = int(tm.group(2))
        elif tm.group(3) == "半":
            mm = 30
        elif tm.group(4) is not None:
            mm = int(tm.group(4))
        else:
            mm = 0
    else:
        am_pm = re.search(r"\b(\d{1,2})\s*(am|pm)\b", s, re.I)
        if not am_pm:
            return None
        hh = int(am_pm.group(1))
        mm = 0
        if am_pm.group(2).lower() == "pm":
            pm_hint = True
        else:
            am_hint = True

    if pm_hint and 1 <= hh <= 11:
        hh += 12
    elif am_hint and hh == 12:
        hh = 0
    return hh, mm


def _parse_datetime_spec(raw, now=None, default_hour=9, default_minute=0):
    """Parse flexible ISO or EN/ZH/JA relative datetime strings into local datetime + metadata.

    Supported examples:
      - '2026-12-08', '2026-12-08 15:30', '2026-12-08T15:30:00', '2026年12月8日 15時30分'
      - 'today 9am', 'tomorrow at 3pm', 'tomorrow 14:00', '明天下午3点半', '明日の午後3時半', '+3d'
      - '15:30' / '3pm' (today)
    Returns dict {dt, has_time, parts: [y, m, d, H, M]} or raises ValueError.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("日期时间不能为空")
    now = now or _dt.datetime.now()
    base_date = now.date()

    # 1) Full ISO / slash / CJK date with optional flexible time tail
    m = re.match(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?:[T\s]+(.*))?$", text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        tail = (m.group(4) or "").strip()
        if not tail:
            dt = _dt.datetime(y, mo, d, default_hour, default_minute, 0)
            return {"dt": dt, "has_time": False, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}
        parsed_t = _parse_time_fragment(tail)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(y, mo, d, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    # 2) Bare time today: '15:30', '9:00', '3pm'
    if re.match(r"^(?:\d{1,2}[:：]\d{2}|\d{1,2}\s*(?:am|pm))$", text, re.I):
        parsed_t = _parse_time_fragment(text)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(base_date.year, base_date.month, base_date.day, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    # 3) Relative date prefix + optional time expression (EN / ZH / JA)
    day_offset = None
    rest = text
    rel_patterns = [
        (r"^(?:day\s+after\s+tomorrow|后天|後天|明後日|あさって)\s*(?:at\s+|的|の)?", 2),
        (r"^(?:tomorrow|明天|明日|あした)\s*(?:at\s+|的|の)?", 1),
        (r"^(?:today|今天|今日|きょう)\s*(?:at\s+|的|の)?", 0),
        (r"^(?:yesterday|昨天|昨日|きのう)\s*(?:at\s+|的|の)?", -1),
        (r"^\+(\d+)\s*(?:d|days?|天|日)\s*(?:at\s+|的|の)?", None),
    ]
    for pat, off in rel_patterns:
        rm = re.match(pat, text, re.I)
        if rm:
            day_offset = int(rm.group(1)) if off is None else off
            rest = text[rm.end():].strip()
            break

    if day_offset is not None:
        target_date = base_date + _dt.timedelta(days=day_offset)
        if not rest:
            dt = _dt.datetime(target_date.year, target_date.month, target_date.day, default_hour, default_minute, 0)
            return {"dt": dt, "has_time": False, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}
        parsed_t = _parse_time_fragment(rest)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(target_date.year, target_date.month, target_date.day, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    raise ValueError(
        f"无法解析日期时间：{raw}（推荐格式如 '2026-12-08 15:00'、'tomorrow at 3pm'、'明天下午3点'、'明日の午後3時'）"
    )


def _format_notes_html(title, body):
    """Build clean, escaped HTML body for Apple Notes (first <h1> becomes the note title)."""
    safe_title = _html.escape((title or "").strip())
    body_lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts = []
    if safe_title:
        parts.append(f"<h1>{safe_title}</h1>")
    for line in body_lines:
        if line.strip():
            parts.append(f"<div>{_html.escape(line)}</div>")
        elif parts:
            parts.append("<div><br></div>")
    return "".join(parts) or "<div></div>"


def _add_months(dt, months):
    total_m = (dt.month - 1) + months
    year = dt.year + total_m // 12
    month = total_m % 12 + 1
    last_day = _calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, last_day))


def _expand_rrule_occurrences(ev, range_start, range_end, max_instances=64):
    """Expand common RFC 5545 RRULEs (DAILY/WEEKLY/MONTHLY/YEARLY) within [range_start, range_end)."""
    try:
        ev_start = _dt.datetime.strptime(ev["start"], "%Y-%m-%d %H:%M")
        ev_end = _dt.datetime.strptime(ev["end"], "%Y-%m-%d %H:%M") if ev.get("end") else ev_start
    except (ValueError, KeyError, TypeError):
        return []
    duration = max(ev_end - ev_start, _dt.timedelta(0))
    rrule = (ev.get("recurrence") or "").strip()

    if not rrule or "FREQ=" not in rrule.upper():
        if ev_start < range_end and ev_end > range_start:
            return [{
                "uid": ev.get("uid", ""),
                "title": ev.get("title", ""),
                "calendar": ev.get("calendar", ""),
                "start": ev_start.strftime("%Y-%m-%d %H:%M"),
                "end": ev_end.strftime("%Y-%m-%d %H:%M"),
                "all_day": bool(ev.get("all_day")),
                "location": ev.get("location", ""),
                "notes": ev.get("notes", ""),
                "recurring": False,
            }]
        return []

    rule_parts = {}
    for seg in rrule.split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            rule_parts[k.strip().upper()] = v.strip().upper()

    freq = rule_parts.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return []
    try:
        interval = max(1, int(rule_parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1
    count_limit = None
    if "COUNT" in rule_parts:
        try:
            count_limit = max(1, int(rule_parts["COUNT"]))
        except ValueError:
            count_limit = None
    until_dt = None
    if "UNTIL" in rule_parts:
        u = rule_parts["UNTIL"].rstrip("Z")
        for fmt in ("%Y%m%dT%H%M%S", "%Y%m%d"):
            try:
                until_dt = _dt.datetime.strptime(u, fmt)
                if fmt == "%Y%m%d":
                    until_dt = until_dt.replace(hour=23, minute=59, second=59)
                break
            except ValueError:
                continue

    excluded = set()
    for ex in (ev.get("excluded_dates") or ()):
        if isinstance(ex, str) and len(ex) >= 10:
            excluded.add(ex[:10])

    byday_nums = []
    if "BYDAY" in rule_parts:
        for tok in rule_parts["BYDAY"].split(","):
            code = tok[-2:]
            if code in _WEEKDAY_MAP:
                byday_nums.append(_WEEKDAY_MAP[code])
        byday_nums = sorted(set(byday_nums))

    effective_end = min(range_end, until_dt + _dt.timedelta(seconds=1)) if until_dt else range_end
    if ev_start >= effective_end:
        return []

    out = []
    produced_total = 0

    def _emit(occ_start):
        nonlocal produced_total
        if until_dt and occ_start > until_dt:
            return False
        produced_total += 1
        if count_limit is not None and produced_total > count_limit:
            return False
        occ_end = occ_start + duration
        if occ_start < range_end and occ_end > range_start:
            if occ_start.strftime("%Y-%m-%d") not in excluded:
                out.append({
                    "uid": ev.get("uid", ""),
                    "title": ev.get("title", ""),
                    "calendar": ev.get("calendar", ""),
                    "start": occ_start.strftime("%Y-%m-%d %H:%M"),
                    "end": occ_end.strftime("%Y-%m-%d %H:%M"),
                    "all_day": bool(ev.get("all_day")),
                    "location": ev.get("location", ""),
                    "notes": ev.get("notes", ""),
                    "recurring": True,
                })
        return occ_start < effective_end and len(out) < max_instances

    if freq == "WEEKLY" and byday_nums:
        week_monday = ev_start - _dt.timedelta(days=ev_start.weekday())
        step = 0
        if count_limit is None and range_start > ev_start:
            gap_weeks = (range_start - week_monday).days // 7
            step = max(0, (gap_weeks // interval - 1) * interval)
        for _ in range(5000):
            cur_monday = week_monday + _dt.timedelta(weeks=step)
            if cur_monday >= effective_end:
                break
            stop = False
            for wd in byday_nums:
                occ = cur_monday + _dt.timedelta(days=wd)
                if occ < ev_start:
                    continue
                if not _emit(occ):
                    stop = True
                    break
            if stop:
                break
            step += interval
    else:
        cur = ev_start
        if count_limit is None and range_start > ev_start:
            if freq == "DAILY":
                gap_days = (range_start - ev_start).days
                jumps = max(0, gap_days // interval - 1)
                cur = ev_start + _dt.timedelta(days=jumps * interval)
            elif freq == "WEEKLY":
                gap_weeks = (range_start - ev_start).days // 7
                jumps = max(0, gap_weeks // interval - 1)
                cur = ev_start + _dt.timedelta(weeks=jumps * interval)
        for _ in range(5000):
            if not _emit(cur):
                break
            if freq == "DAILY":
                cur = cur + _dt.timedelta(days=interval)
            elif freq == "WEEKLY":
                cur = cur + _dt.timedelta(weeks=interval)
            elif freq == "MONTHLY":
                cur = _add_months(cur, interval)
            elif freq == "YEARLY":
                cur = _add_months(cur, 12 * interval)

    return out
