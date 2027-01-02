#!/usr/bin/env python3
"""全国食鳥新聞社 荷受相場表（東京市場・週間平均相場 円/kg）取得モジュール."""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import unicodedata
import urllib.request
from html import unescape

_HOST = ".".join(("www", "shokucho", "co", "jp"))
SOUBA_URL = f"https://{_HOST}/original4.html"
USER_AGENT = "SupattoDataBuilder/1.3"

WEEK_ROW_RE = re.compile(
    r"(\d{1,2})\s*/\s*(\d{1,2})\s*[~～〜\-]\s*(\d{1,2})\s*/\s*(\d{1,2})"
    r".{0,40}?もも肉前週比.{0,20}?(?:高|安|変わらず)\s*([0-9]+(?:\.[0-9]{1,2})?)\s*円"
    r".{0,30}?むね肉前週比.{0,20}?(?:高|安|変わらず)\s*([0-9]+(?:\.[0-9]{1,2})?)\s*円"
)
YEAR_RE = re.compile(r"(20\d{2})\s*年")


def _fetch_html() -> str:
    try:
        req = urllib.request.Request(SOUBA_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    except Exception:
        raw = subprocess.check_output(
            ["curl", "-sSL", "--max-time", "20", "-A", USER_AGENT, SOUBA_URL]
        )
    text = raw.decode("cp932", errors="ignore")
    if "円" not in text:
        text = raw.decode("utf-8", errors="replace")
    no_comments = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    stripped = unescape(re.sub(r"<[^>]+>", " ", no_comments))
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", stripped))


def _resolve_end_date(
    start_month: int,
    end_month: int,
    end_day: int,
    today: dt.date,
) -> dt.date | None:
    year = today.year
    if end_month > today.month + 1:
        year -= 1
    elif start_month == 12 and end_month == 1 and today.month == 12:
        year += 1
    try:
        candidate = dt.date(year, end_month, end_day)
    except ValueError:
        return None
    if candidate > today + dt.timedelta(days=7):
        try:
            candidate = candidate.replace(year=candidate.year - 1)
        except ValueError:
            return None
    return candidate


def fetch_chicken_weekly() -> dict[str, dict]:
    plain = _fetch_html()
    ref_today = dt.date.today()
    if m_year:
        parsed_year = int(m_year.group(1))
        if abs(parsed_year - ref_today.year) <= 1:
            ref_today = ref_today.replace(year=parsed_year)

    thigh_by_date: dict[str, float] = {}
    breast_by_date: dict[str, float] = {}

    for m in WEEK_ROW_RE.finditer(plain):
        sm, em, ed = int(m.group(1)), int(m.group(3)), int(m.group(4))
        end_dt = _resolve_end_date(sm, em, ed, ref_today)
        if end_dt is None:
            continue
        thigh = float(m.group(5))
        breast = float(m.group(6))
        if not (200.0 <= thigh <= 5000.0 and 100.0 <= breast <= 4000.0):
            continue
        if thigh < breast:
            thigh, breast = breast, thigh
        iso = end_dt.isoformat()
        thigh_by_date[iso] = round(thigh, 2)
        breast_by_date[iso] = round(breast, 2)

    results: dict[str, dict] = {}
    for item_id, by_date in (
        ("chicken_thigh", thigh_by_date),
        ("chicken_breast", breast_by_date),
    ):
        if not by_date:
            continue
        latest_iso = max(by_date.keys())
        latest_dt = dt.date.fromisoformat(latest_iso)
        recent = sorted(
            d for d in by_date
            if (latest_dt - dt.date.fromisoformat(d)).days <= 90
        )
        points = [{"date": d, "priceYen": by_date[d]} for d in recent]
        results[item_id] = {
            "asOf": latest_iso,
            "priceYen": by_date[latest_iso],
            "points": points,
        }
    return results
