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
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

BASE_HOST = "https://www.shijou.metro.tokyo.lg.jp"
YASAI_INDEX_URL = f"{BASE_HOST}/torihiki/week/yasai"
SUISAN_INDEX_URL = f"{BASE_HOST}/torihiki/week/suisan"

USER_AGENT = "SupattoDataBot/1.3 (+https://mozatnagareyama.github.io/supatto-data-)"
TIMEOUT_SEC = 30

FORECAST_CLAMP_PCT = 25.0
ARRIVAL_SURGE_INDEX = 120.0

# 野菜10品目（itemId -> 行マッチ候補）
VEGETABLE_PATTERNS: dict[str, tuple[str, ...]] = {
    "daikon": ("だいこん", "大根"),
    "carrot": ("にんじん", "人参"),
    "cabbage": ("キャベツ", "きゃべつ"),
    "lettuce": ("レタス", "れたす"),
    "chinese_cabbage": ("はくさい", "白菜"),
    "green_onion": ("ねぎ", "葱", "長ねぎ", "根深ねぎ"),
    "cucumber": ("きゅうり", "胡瓜"),
    "tomato": ("トマト", "とまと"),
    "potato": ("じゃがいも", "ばれいしょ", "馬鈴薯"),
    "onion": ("たまねぎ", "玉ねぎ", "玉葱"),
}

# 魚4品目（itemId -> 行マッチ候補）
FISH_PATTERNS: dict[str, tuple[str, ...]] = {
    "tuna": ("マグロ", "まぐろ", "鮪"),
    "horse_mackerel": ("アジ", "あじ", "鯵"),
    "mackerel": ("サバ", "さば", "鯖"),
    "salmon": ("塩サケ", "塩さけ", "塩鮭", "サケ", "さけ"),
}

DOC_HREF_RE = re.compile(r"^/documents/d/shijou/[A-Za-z0-9._-]+")
DATE_FROM_URL_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})")
DATE_FROM_TEXT_RE = re.compile(
    r"(?:令和\s*(\d+)\s*年|(20\d{2})\s*年)\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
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
        href = dict(attrs).get("href") or ""
        if DOC_HREF_RE.match(href):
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


def _sort_key_for_link(link: LinkCandidate) -> tuple[int, int, str]:
    """最新年・最新日付を優先して並べるキー."""
    m_url = DATE_FROM_URL_RE.search(link.href)
    if m_url:
        ymd = int(f"{m_url.group(1)}{m_url.group(2)}{m_url.group(3)}")
        return (1, ymd, link.href)
    m_txt = DATE_FROM_TEXT_RE.search(link.text)
    if m_txt:
        if m_txt.group(1):
            year = 2018 + int(m_txt.group(1))
        else:
            year = int(m_txt.group(2))
        ymd = year * 10000 + int(m_txt.group(3)) * 100 + int(m_txt.group(4))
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

    dated = [lk for lk in pool if _sort_key_for_link(lk)[0] == 1]
    chosen = max(dated, key=_sort_key_for_link) if dated else pool[0]
    return f"{BASE_HOST}{chosen.href}", chosen.text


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
        year = (2018 + int(m.group(1))) if m.group(1) else int(m.group(2))
        month = int(m.group(3))
        day = int(m.group(4))
        if 2020 <= year <= 2035 and 1 <= month <= 12 and 1 <= day <= 31:
            dates.append(f"{year:04d}-{month:02d}-{day:02d}")
    if dates:
        return max(dates)
    m_url = DATE_FROM_URL_RE.search(pdf_url)
    if m_url:
        return f"{m_url.group(1)}-{m_url.group(2)}-{m_url.group(3)}"
    return None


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
    """行内の数値から (price_index, volume_index) を推定抽出する."""
    cleaned = line.replace(",", "")
    nums = [float(tok) for tok in NUM_TOKEN_RE.findall(cleaned)]
    # 前週比指数として現実的なレンジ（40〜250）の末尾2値を採用
    candidates = [v for v in nums if 40.0 <= v <= 250.0]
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
        for ln in lines:
            compact = re.sub(r"\s+", "", ln)
            if any(alias in compact for alias in aliases):
                pair = _extract_index_pair(ln, price_before_volume=price_before_volume)
                if pair is not None:
                    matched_line = ln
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
        if debug:
            print(f"[DEBUG] {item_id}: {matched_line or 'NOT_MATCHED'}", file=sys.stderr)

    return results


def fetch_tokyo_weekly(*, debug: bool = False) -> dict[str, Any]:
    yasai_url, yasai_label = pick_latest_pdf_url(YASAI_INDEX_URL, prefer_simple=True)
    yasai_text = pdf_bytes_to_layout_text(_http_get(yasai_url))
    yasai_as_of = infer_as_of(yasai_text, yasai_url)
    # 野菜【簡易版】: 取引価格 前週比(指数) -> 入荷量 前週比(指数)
    yasai_items = parse_category_table(
        yasai_text,
        VEGETABLE_PATTERNS,
        price_before_volume=True,
        as_of=yasai_as_of,
        source_url=yasai_url,
        debug=debug,
    )

    suisan_url, suisan_label = pick_latest_pdf_url(SUISAN_INDEX_URL, prefer_simple=False)
    suisan_text = pdf_bytes_to_layout_text(_http_get(suisan_url))
    suisan_as_of = infer_as_of(suisan_text, suisan_url)
    # 水産: 一日平均取扱数量 前週比 -> 卸売価格中値 前週比
    suisan_items = parse_category_table(
        suisan_text,
        FISH_PATTERNS,
        price_before_volume=False,
        as_of=suisan_as_of,
        source_url=suisan_url,
        debug=debug,
    )

    return {
        "asOf": {
            "yasai": yasai_as_of,
            "suisan": suisan_as_of,
        },
        "sources": {
            "yasai": {"url": yasai_url, "label": yasai_label, "count": len(yasai_items)},
            "suisan": {"url": suisan_url, "label": suisan_label, "count": len(suisan_items)},
        },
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
