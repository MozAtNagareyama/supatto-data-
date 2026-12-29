#!/usr/bin/env python3
"""東京都中央卸売市場 週間市況（野菜【簡易版】・水産）テキストPDF抽出モジュール."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_HOST_PARTS = ("www", "shijou", "metro", "tokyo", "lg", "jp")
BASE_HOST = "https://" + ".".join(_HOST_PARTS)
YASAI_INDEX_URL = f"{BASE_HOST}/torihiki/week/yasai"
SUISAN_INDEX_URL = f"{BASE_HOST}/torihiki/week/suisan"

USER_AGENT = "SupattoDataBot/1.3"
TIMEOUT_SEC = 30

FORECAST_CLAMP_PCT = 25.0
ARRIVAL_SURGE_INDEX = 120.0

VEGETABLE_PATTERNS: dict[str, tuple[str, ...]] = {
    "daikon": ("だいこん", "ダイコン", "大根", "青首"),
    "carrot": ("にんじん", "ニンジン", "人参"),
    "cabbage": ("キャベツ", "きゃべつ", "甘藍"),
    "lettuce": ("レタス", "れたす"),
    "chinese_cabbage": ("はくさい", "ハクサイ", "白菜"),
    "green_onion": ("長ねぎ", "根深ねぎ", "ながねぎ", "ねぎ", "ネギ", "葱"),
    "cucumber": ("きゅうり", "キュウリ", "胡瓜"),
    "tomato": ("トマト", "とまと"),
    "potato": ("じゃがいも", "ジャガイモ", "ばれいしょ", "バレイショ", "馬鈴薯"),
    "onion": ("たまねぎ", "タマネギ", "玉ねぎ", "玉葱"),
}

FISH_PATTERNS: dict[str, tuple[str, ...]] = {
    "tuna": ("マグロ", "まぐろ", "鮪"),
    "horse_mackerel": ("アジ", "あじ", "鯵"),
    "mackerel": ("サバ", "さば", "鯖"),
    "salmon": ("塩サケ", "塩さけ", "塩鮭"),
}

DOC_HREF_RE = re.compile(r"(?:/documents/d/shijou/[A-Za-z0-9._-]+|\.pdf(?:\?.*)?$)", re.I)
DATE_FROM_URL_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})")
DATE_FROM_TEXT_RE = re.compile(
    r"(?:令和\s*(元|\d+)\s*年|R\s*(\d+)\s*[./年-]|(20\d{2})\s*[./年-])\s*(\d{1,2})\s*[./月-]\s*(\d{1,2})\s*日?(?!\s*週)"
)
NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?")

@dataclass(frozen=True)
class LinkCandidate:
    href: str
    text: str


class _DocumentLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._current_href: str | None = None
        self._text_parts: list[str] = []
        self.links: list[LinkCandidate] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        href = (dict(attrs).get("href") or "").strip()
        if href and DOC_HREF_RE.search(href):
            self._current_href = href.split("?", 1)[0]
            self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current_href is not None:
            label = unicodedata.normalize("NFKC", "".join(self._text_parts)).strip()
            label = re.sub(r"\s+", " ", label)
            self.links.append(LinkCandidate(href=self._current_href, text=label))
            self._current_href = None
            self._text_parts = []


def _http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
        return resp.read()


def _parse_era_year(reiwa_tok: str | None, r_tok: str | None, ad_tok: str | None) -> int:
    if reiwa_tok:
        return 2019 if reiwa_tok == "元" else 2018 + int(reiwa_tok)
    if r_tok:
        return 2018 + int(r_tok)
    return int(ad_tok or "0")


def _extract_links(index_html: str) -> list[LinkCandidate]:
    parser = _DocumentLinkParser()
    parser.feed(index_html)
    seen: set[str] = set()
    unique: list[LinkCandidate] = []
    for item in parser.links:
        if item.href not in seen:
            seen.add(item.href)
            unique.append(item)
    return unique


WEEK_FROM_TEXT_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*週")
WEEK_FROM_URL_RE = re.compile(r"(20\d{2})(\d{2})(\d)(?!\d)")
MONTH_DAY_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def _sort_key_for_link(link: LinkCandidate) -> tuple[int, int, str]:
    m_url = DATE_FROM_URL_RE.search(link.href)
    if m_url:
        ymd = int(f"{m_url.group(1)}{m_url.group(2)}{m_url.group(3)}")
        return (2, ymd, link.href)
    m_wtxt = WEEK_FROM_TEXT_RE.search(link.text)
    if m_wtxt:
        ymw = int(m_wtxt.group(1)) * 10000 + int(m_wtxt.group(2)) * 100 + int(m_wtxt.group(3))
        return (2, ymw, link.href)
    m_wurl = WEEK_FROM_URL_RE.search(link.href)
    if m_wurl:
        ymw = int(m_wurl.group(1)) * 10000 + int(m_wurl.group(2)) * 100 + int(m_wurl.group(3))
        return (2, ymw, link.href)
    m_txt = DATE_FROM_TEXT_RE.search(link.text)
    if m_txt:
        year = _parse_era_year(m_txt.group(1), m_txt.group(2), m_txt.group(3))
        ymd = year * 10000 + int(m_txt.group(4)) * 100 + int(m_txt.group(5))
        return (1, ymd, link.href)
    return (0, 0, link.href)

def pick_latest_pdf_url(index_url: str, *, prefer_simple: bool) -> tuple[str, str]:
    html = _http_get(index_url).decode("utf-8", errors="replace")
    links = _extract_links(html)
    if not links:
        raise RuntimeError(f"PDFリンクが見つかりません: {index_url}")

    pool = links
    if prefer_simple:
        simple = [lk for lk in links if "簡易版" in lk.text or "簡易" in lk.text]
        if simple:
            pool = simple

    dated = [lk for lk in pool if _sort_key_for_link(lk)[0] >= 1]
    chosen = max(dated, key=_sort_key_for_link) if dated else pool[0]
    full_url = urllib.parse.urljoin(index_url, chosen.href)
    return full_url, chosen.text


def pdf_bytes_to_layout_text(pdf_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
        tmp.write(pdf_bytes)
        tmp.flush()
        proc = subprocess.run(
            ["pdftotext", "-layout", tmp.name, "-"],
            check=True,
            capture_output=True,
        )
    return unicodedata.normalize("NFKC", proc.stdout.decode("utf-8", errors="replace"))

def infer_as_of(text: str, pdf_url: str) -> str | None:
    dates: list[str] = []
    for m in DATE_FROM_TEXT_RE.finditer(text):
        year = _parse_era_year(m.group(1), m.group(2), m.group(3))
        month = int(m.group(4))
        day = int(m.group(5))
        if 2020 <= year <= 2035 and 1 <= month <= 12 and 1 <= day <= 31:
            dates.append(f"{year:04d}-{month:02d}-{day:02d}")
    if dates:
        return max(dates)
    m_week = WEEK_FROM_TEXT_RE.search(text)
    if m_week:
        year = int(m_week.group(1))
        md_list = [
            f"{year:04d}-{int(md.group(1)):02d}-{int(md.group(2)):02d}"
            for md in MONTH_DAY_RE.finditer(text[:300])
            if 1 <= int(md.group(1)) <= 12 and 1 <= int(md.group(2)) <= 31
        ]
        if md_list:
            return max(md_list)
    m_url = DATE_FROM_URL_RE.search(pdf_url)
    if m_url:
        return f"{m_url.group(1)}-{m_url.group(2)}-{m_url.group(3)}"
    return None
    
def clamp_forecast_pct(price_index: float) -> float:
    diff = round(price_index - 100.0, 1)
    return max(-FORECAST_CLAMP_PCT, min(FORECAST_CLAMP_PCT, diff))


def _extract_index_pair(line: str, *, price_before_volume: bool) -> tuple[float, float] | None:
    cleaned = line.replace(",", "")
    tokens = NUM_TOKEN_RE.findall(cleaned)
    nums = [float(t) for t in tokens]
    if price_before_volume:
        cands = [v for v in nums if 20.0 <= v <= 400.0]
        return (cands[-2], cands[-1]) if len(cands) >= 2 else None

    vol_idx: float | None = None
    for i in range(len(tokens) - 1):
        if "." in tokens[i] and nums[i] < 300.0 and "." not in tokens[i + 1] and 20.0 <= nums[i + 1] <= 400.0:
            vol_idx = nums[i + 1]
            break

    price_idx: float | None = None
    big_pos = [i for i, v in enumerate(nums) if v >= 400.0]
    if big_pos:
        after = [
            nums[j]
            for j in range(big_pos[-1] + 1, len(tokens))
            if "." not in tokens[j] and 20.0 <= nums[j] <= 400.0
        ]
        if after:
            price_idx = after[0]

    if vol_idx is None or price_idx is None:
        return None
    return (price_idx, vol_idx)

def index_to_trend(price_index: float) -> str:
    diff = price_index - 100.0
    if diff <= -5.0:
        return "down"
    if diff <= -1.5:
        return "down_slight"
    if diff < 1.5:
        return "flat"
    if diff < 5.0:
        return "up_slight"
    return "up"

def clamp_forecast_pct(price_index: float) -> float:
    diff = round(price_index - 100.0, 1)
    return max(-FORECAST_CLAMP_PCT, min(FORECAST_CLAMP_PCT, diff))

def _extract_index_pair(line: str, *, price_before_volume: bool) -> tuple[float, float] | None:
    cleaned = line.replace(",", "")
    nums = [float(tok) for tok in NUM_TOKEN_RE.findall(cleaned)]
    candidates = [v for v in nums if 20.0 <= v <= 400.0]
    if len(candidates) < 2:
        return None
    a, b = candidates[-2], candidates[-1]
    return (a, b) if price_before_volume else (b, a)

def parse_category_table(
    layout_text: str,
    patterns: dict[str, tuple[str, ...]],
    *,
    price_before_volume: bool,
    as_of: str | None,
    source_url: str,
    debug: bool = False,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in layout_text.splitlines() if ln.strip()]

    for item_id, aliases in patterns.items():
        matched_line: str | None = None
        for idx, ln in enumerate(lines):
            compact = re.sub(r"\s+", "", ln)
            if not any(alias in compact for alias in aliases):
                continue
            pair = _extract_index_pair(ln, price_before_volume=price_before_volume)
            window_text = ln
            if pair is None:
                start = max(0, idx - 1)
                end = min(len(lines), idx + 2)
                window_text = " ".join(lines[start:end])
                pair = _extract_index_pair(window_text, price_before_volume=price_before_volume)
            if pair is not None:
                matched_line = window_text
                price_idx, vol_idx = pair
                results[item_id] = {
                    "trend": index_to_trend(price_idx),
                    "forecastPct": clamp_forecast_pct(price_idx),
                    "arrivalSurge": vol_idx >= ARRIVAL_SURGE_INDEX,
                    "priceIndex": round(price_idx, 1),
                    "volumeIndex": round(vol_idx, 1),
                    "asOf": as_of,
                    "sourceUrl": source_url,
                }
                break
        if debug or matched_line is None:
            print(f"[TOKYO] {item_id}: {matched_line or 'NOT_MATCHED'}", file=sys.stderr)

    return results

def _load_one_category(
    label_key: str,
    index_url: str,
    patterns: dict[str, tuple[str, ...]],
    *,
    prefer_simple: bool,
    price_before_volume: bool,
    debug: bool,
) -> tuple[str | None, dict[str, Any], dict[str, dict[str, Any]]]:
    try:
        pdf_url, label = pick_latest_pdf_url(index_url, prefer_simple=prefer_simple)
        text = pdf_bytes_to_layout_text(_http_get(pdf_url))
        as_of = infer_as_of(text, pdf_url)
        items = parse_category_table(
            text,
            patterns,
            price_before_volume=price_before_volume,
            as_of=as_of,
            source_url=pdf_url,
            debug=debug,
        )
        print(f"[TOKYO] {label_key}: ok count={len(items)} asOf={as_of} url={pdf_url}", file=sys.stderr)
        return as_of, {"url": pdf_url, "label": label, "count": len(items)}, items
    except Exception as exc:
        print(f"[TOKYO] {label_key}: failed error={exc}", file=sys.stderr)
        return None, {"url": None, "label": None, "count": 0, "error": str(exc)}, {}


def fetch_tokyo_weekly(*, debug: bool = False) -> dict[str, Any]:
    yasai_as_of, yasai_meta, yasai_items = _load_one_category(
        "yasai",
        YASAI_INDEX_URL,
        VEGETABLE_PATTERNS,
        prefer_simple=True,
        price_before_volume=True,
        debug=debug,
    )
    suisan_as_of, suisan_meta, suisan_items = _load_one_category(
        "suisan",
        SUISAN_INDEX_URL,
        FISH_PATTERNS,
        prefer_simple=False,
        price_before_volume=False,
        debug=debug,
    )
    return {
        "asOf": {"yasai": yasai_as_of, "suisan": suisan_as_of},
        "sources": {"yasai": yasai_meta, "suisan": suisan_meta},
        "items": {**yasai_items, **suisan_items},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true", help="マッチ行をstderrへ出力")
    ap.add_argument("--out", type=Path, default=None, help="JSON保存先")
    args = ap.parse_args()

    payload = fetch_tokyo_weekly(debug=args.debug)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
