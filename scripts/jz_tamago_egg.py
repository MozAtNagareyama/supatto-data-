#!/usr/bin/env python3
"""JA全農たまご 相場情報から東京Mサイズ基準値（円/kg）を取得するモジュール."""

from __future__ import annotations

import re
import subprocess
import urllib.request
from html import unescape

SOUBA_URL = "https://www.jz-tamago.co.jp/business/souba/"
USER_AGENT = "SupattoDataBuilder/1.3"


def _fetch_html() -> str:
    try:
        req = urllib.request.Request(SOUBA_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception:
        return subprocess.check_output(
            ["curl", "-sSL", "--max-time", "15", "-A", USER_AGENT, SOUBA_URL],
            text=True,
            errors="replace",
        )


def fetch_egg_market() -> dict | None:
    raw_html = _fetch_html()
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", raw_html)))

    m_date = re.search(
        r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日[^0-9]{0,10}09:00\s*発表",
        text,
    )
    m_tokyo = re.search(r"東\s*京(.*?)大\s*阪", text)
    if not m_date or not m_tokyo:
        return None

    m_m = re.search(
        r"\bM\s+(\d{2,3})\s+(\d{2,3})\s+([±+\-△▲]?\s*\d+)\s+(\d{2,3})",
        m_tokyo.group(1),
    )
    if not m_m:
        return None

    as_of = f"{int(m_date.group(1)):04d}-{int(m_date.group(2)):02d}-{int(m_date.group(3)):02d}"
    return {
        "asOf": as_of,
        "priceYen": float(m_m.group(2)),
    }
