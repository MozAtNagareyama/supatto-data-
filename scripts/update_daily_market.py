#!/usr/bin/env python3
"""大田市場(13310)の市況速報JSONから野菜10品目の日別価格を取得し、public/ に追記する."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

JST = dt.timezone(dt.timedelta(hours=9))
_HOST = ".".join(("agrine", "jp"))
API_URL = f"https://{_HOST}/api/api-wholesale.php"
MARKET_CODE = "13310"

VEG_MATCHERS: dict[str, tuple[str, ...]] = {
    "daikon": ("だいこん", "ダイコン", "大根"),
    "carrot": ("にんじん", "ニンジン", "人参"),
    "cabbage": ("キャベツ", "きゃべつ"),
    "lettuce": ("レタス", "れたす"),
    "chinese_cabbage": ("はくさい", "ハクサイ", "白菜"),
    "green_onion": ("ねぎ", "ネギ", "長ねぎ", "根深ねぎ", "葱"),
    "cucumber": ("きゅうり", "キュウリ", "胡瓜"),
    "tomato": ("トマト", "とまと"),
    "potato": ("ばれいしょ", "バレイショ", "じゃがいも", "ジャガイモ"),
    "onion": ("たまねぎ", "タマネギ", "玉ねぎ"),
}

FISH_IDS = ("tuna", "horse_mackerel", "mackerel", "salmon")

MAX_DAYS_BACK = 45
RECHECK_RECENT_DAYS = 3
KEEP_DAILY_POINTS = 30
TIMEOUT_SEC = 15

def load_json_or_none(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None

def parse_pos_float(raw) -> float | None:
    if raw is None:
        return None
    s = unicodedata.normalize("NFKC", str(raw)).strip().replace(",", "")
    if not s or s in ("-", "―", "…"):
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if val > 0 else None
def fetch_day_records(day: dt.date) -> list[dict]:
    ymd = day.strftime("%Y%m%d")
    payload = urllib.parse.urlencode(
        {"market_code": MARKET_CODE, "date": ymd}
    ).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=payload,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36"
            ),
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"https://{_HOST}/wholesale.php?mrk={MARKET_CODE}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            if not (200 <= resp.status < 300):
                return []
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
        return []

    if body.get("error_no") not in (0, "0", None):
        return []
    recs = body.get("records")
    if isinstance(recs, list):
        return [r for r in recs if isinstance(r, dict)]
    if isinstance(recs, dict):
        return [r for r in recs.values() if isinstance(r, dict)]
    return []

def aggregate_day_prices(records: list[dict]) -> dict[str, float]:
    buckets: dict[str, list[float]] = {}
    for rec in records:
        name = unicodedata.normalize(
            "NFKC",
            str(rec.get("item_name") or rec.get("crop_display") or ""),
        ).strip()
        if not name:
            continue

        price = parse_pos_float(rec.get("middle_price"))
        if price is None:
            high = parse_pos_float(rec.get("high_price"))
            low = parse_pos_float(rec.get("low_price"))
            if high is not None and low is not None:
                price = (high + low) / 2.0
            else:
                price = high or low
        if price is None:
            continue

        qty_kg = parse_pos_float(rec.get("quantity_kg")) or 1.0
        per_kg = price / qty_kg

        for item_id, aliases in VEG_MATCHERS.items():
            if any(name.startswith(a) for a in aliases):
                buckets.setdefault(item_id, []).append(per_kg)
                break

    return {
        item_id: round(sum(vals) / len(vals), 1)
        for item_id, vals in buckets.items()
        if vals
    }
def load_prev_daily_map(prev_dir: Path) -> dict[str, dict[str, float]]:
    seed = load_json_or_none(prev_dir / "regions" / "12.json") or {}
    items = seed.get("items") or {}
    by_item: dict[str, dict[str, float]] = {}
    for item_id in (*VEG_MATCHERS.keys(), *FISH_IDS):
        for p in (items.get(item_id) or {}).get("dailyHistory") or []:
            if (
                isinstance(p, dict)
                and isinstance(p.get("date"), str)
                and p.get("priceYen") is not None
            ):
                by_item.setdefault(item_id, {})[p["date"][:10]] = float(p["priceYen"])
    return by_item

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prev-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    prev_dir = Path(args.prev_dir)
    out_dir = Path(args.out_dir)
    regions_dir = out_dir / "regions"
    if not regions_dir.exists():
        print(f"[WARN] regions dir not found: {regions_dir}", file=sys.stderr)
        return

    by_item = load_prev_daily_map(prev_dir)
    known_veg_dates = {
        d for k in VEG_MATCHERS for d in by_item.get(k, {}).keys()
    }
    today = dt.datetime.now(JST).date()
    collected_days = 0

    for offset in range(MAX_DAYS_BACK):
        day = today - dt.timedelta(days=offset)
        iso = day.isoformat()
        # 既にある11月以前のデータと混ざらないよう、12月以降かつ未取得日を中心に埋める
        if offset >= RECHECK_RECENT_DAYS and iso in known_veg_dates:
            continue
        recs = fetch_day_records(day)
        if not recs:
            continue
        day_prices = aggregate_day_prices(recs)
        if not day_prices:
            continue
        collected_days += 1
        for item_id, val in day_prices.items():
            by_item.setdefault(item_id, {})[iso] = val
        if collected_days >= KEEP_DAILY_POINTS and offset >= RECHECK_RECENT_DAYS:
            break

    daily_series: dict[str, list[dict]] = {}
    veg_dates: list[str] = []
    for item_id, date_map in by_item.items():
        if not date_map:
            continue
        picked = sorted(date_map.keys())[-KEEP_DAILY_POINTS:]
        if item_id in VEG_MATCHERS:
            veg_dates.extend(picked)
        daily_series[item_id] = [
            {"date": d, "priceYen": date_map[d]} for d in picked
        ]

    if not daily_series:
        print("[WARN] daily market data empty; skipping merge", file=sys.stderr)
        return

    latest_date = max(veg_dates) if veg_dates else max(
        p["date"] for pts in daily_series.values() for p in pts
    )
    for path in sorted(regions_dir.glob("*.json")):
        data = load_json_or_none(path)
        if not data:
            continue
        items = data.get("items") or {}
        changed = False
        for item_id, points in daily_series.items():
            if item_id in items and isinstance(items[item_id], dict):
                items[item_id]["dailyHistory"] = points
                changed = True
        if changed:
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    meta_path = out_dir / "meta.json"
    meta = load_json_or_none(meta_path)
    if meta:
        meta.setdefault("sourcesAsOf", {})["produceDaily"] = latest_date
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(
        f"[DAILY] agrine merged {len(daily_series)} items "
        f"(fetched_days={collected_days}, latest={latest_date})",
        flush=True,
    )

if __name__ == "__main__":
    main()
