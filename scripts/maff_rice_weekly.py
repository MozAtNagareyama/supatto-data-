#!/usr/bin/env python3
"""農林水産省 KSP-POS 週次PDF（全国・5kg平均販売価格）取得モジュール."""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import urllib.request

_MAFF_HOST = ".".join(("www", "maff", "go", "jp"))
KSPPOS_PDF_URL = f"https://{_MAFF_HOST}/j/nousan/kokumotu/ksppos.pdf"
USER_AGENT = "SupattoDataBuilder/1.3"

WEEK_RANGE_RE = re.compile(
    r"令和\s*(元|\d+)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*[~～〜\-]\s*"
    r"(?:令和\s*(?:元|\d+)\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
PRICE_YEN_RE = re.compile(r"([1-9][0-9]{0,1},?[0-9]{3})\s*円")


def _find_pdftotext() -> str | None:
    candidates = [
        shutil.which("pdftotext"),
        "/opt/homebrew/bin/pdftotext",
        "/usr/local/bin/pdftotext",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _fetch_pdf_bytes() -> bytes:
    try:
        req = urllib.request.Request(
            KSPPOS_PDF_URL,
            headers={"User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.read()
    except Exception:
        return subprocess.check_output(
            ["curl", "-sSL", "--max-time", "25", "-A", USER_AGENT, KSPPOS_PDF_URL]
        )


def _pdf_to_text(pdf_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
        tmp.write(pdf_bytes)
        tmp.flush()
        bin_path = _find_pdftotext()
        if bin_path:
            proc = subprocess.run(
                [bin_path, "-layout", tmp.name, "-"],
                check=True,
                capture_output=True,
            )
            stdout = proc.stdout.decode("utf-8", errors="replace")
        else:
            jxa = (
                'ObjC.import("PDFKit");'
                f'const d = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath({tmp.name!r}));'
                'd && d.string ? d.string.js : "";'
            )
            proc = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", jxa],
                check=True,
                capture_output=True,
            )
            stdout = proc.stdout.decode("utf-8", errors="replace")
    raw = unicodedata.normalize("NFKC", stdout)
    return re.sub(r"\s+", " ", raw)


def fetch_rice_weekly() -> dict | None:
    text = _pdf_to_text(_fetch_pdf_bytes())
    by_date: dict[str, float] = {}

    for m in WEEK_RANGE_RE.finditer(text):
        tail = text[m.end() : m.end() + 80]
        pm = PRICE_YEN_RE.search(tail)
        if not pm:
            continue
        start_year = 2019 if m.group(1) == "元" else 2018 + int(m.group(1))
        start_month = int(m.group(2))
        end_month = int(m.group(4))
        end_day = int(m.group(5))
        end_year = start_year + 1 if (start_month == 12 and end_month == 1) else start_year
        try:
            end_dt = dt.date(end_year, end_month, end_day)
        except ValueError:
            continue
        price = float(pm.group(1).replace(",", ""))
        if 1000.0 <= price <= 15000.0:
            by_date[end_dt.isoformat()] = round(price, 1)

    if not by_date:
        return None

    latest_iso = max(by_date.keys())
    latest_dt = dt.date.fromisoformat(latest_iso)
    recent_dates = sorted(
        d for d in by_date
        if (latest_dt - dt.date.fromisoformat(d)).days <= 90
    )
    points = [{"date": d, "priceYen": by_date[d]} for d in recent_dates]
    return {
        "asOf": latest_iso,
        "priceYen": by_date[latest_iso],
        "points": points,
    }
