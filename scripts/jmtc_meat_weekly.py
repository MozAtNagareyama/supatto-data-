#!/usr/bin/env python3
"""日本食肉流通センター（JMTC）部分肉 週間相場（首都圏）取得モジュール."""

from __future__ import annotations

import re
import subprocess
import unicodedata
import urllib.request
from html import unescape

_JMTC_HOST = ".".join(("www", "jmtc", "or", "jp"))
USER_AGENT = "SupattoDataBuilder/1.3"

ITEM_PATTERNS: dict[str, tuple[int, str]] = {
    "pork_domestic": (21, "ロース"),
    "beef_domestic": (87, "かたロース"),
    "beef_imported": (63, "ショートプレート"),
    "pork_imported": (71, "US.Cロイン"),
}

PERIOD_END_RE = re.compile(
    r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日.{0,30}?から\s*"
    r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)


def _fetch_html(pattern_id: int) -> str:
    url = f"https://{_JMTC_HOST}/KohyoDaySvl?root=souba&CENCD=1&patternID={pattern_id}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    except Exception:
        raw = subprocess.check_output(
            ["curl", "-sSL", "--max-time", "20", "-A", USER_AGENT, url]
        )
    text = raw.decode("cp932", errors="ignore")
    if "円" not in text:
        text = raw.decode("utf-8", errors="replace")
    no_comments = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    stripped = unescape(re.sub(r"<[^>]+>", " ", no_comments))
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", stripped))


def fetch_meat_weekly() -> dict[str, dict]:
    results: dict[str, dict] = {}
    for item_id, (pattern_id, cut_name) in ITEM_PATTERNS.items():
        plain = _fetch_html(pattern_id)
        m_period = PERIOD_END_RE.search(plain)
        if not m_period:
            idx = plain.find("年")
            snippet = plain[max(0, idx - 20) : idx + 100] if idx != -1 else plain[:160]
            print(f"[WARN] jmtc period not matched for {item_id}: {snippet}")
            continue
        as_of = (
            f"{int(m_period.group(4)):04d}-"
            f"{int(m_period.group(5)):02d}-"
            f"{int(m_period.group(6)):02d}"
        )
        m_cut = re.search(
            rf"{re.escape(cut_name)}\s+"
            r"([0-9,]+)\s*円\s+([0-9,]+)\s*円\s+([0-9,]+)\s*円\s+([0-9,]+)\s*円",
            plain,
        )
        if not m_cut:
            idx = plain.find(cut_name)
            snippet = plain[max(0, idx - 10) : idx + 100] if idx != -1 else plain[:160]
            print(f"[WARN] jmtc cut not matched for {item_id}: {snippet}")
            continue
        trimmed_avg = float(m_cut.group(4).replace(",", ""))
        if 100.0 <= trimmed_avg <= 20000.0:
            results[item_id] = {
                "asOf": as_of,
                "priceYen": round(trimmed_avg, 1),
            }
    return results
