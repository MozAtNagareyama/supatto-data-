#!/usr/bin/env python3
"""東京都中央卸売市場日報CSVから日別卸売価格を取得し、public/ に追記する."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

JST = dt.timezone(dt.timedelta(hours=9))
_HOST_PARTS = ("shijou-nippo", "metro", "tokyo", "lg", "jp")
_HOST = ".".join(_HOST_PARTS)
BASE_URLS = (
    f"https://{_HOST}/SN",
    f"http://{_HOST}/SN",
)

SEI_FILE = "Sei_K1.csv"
SUI_FILE = "Sui_K1.csv"

ITEM_MATCHERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "daikon": ("Sei", ("だいこん", "ダイコン", "大根", "青首")),
    "carrot": ("Sei", ("にんじん", "ニンジン", "人参")),
    "cabbage": ("Sei", ("キャベツ", "きゃべつ", "甘藍")),
    "lettuce": ("Sei", ("レタス", "れたす")),
    "chinese_cabbage": ("Sei", ("はくさい", "ハクサイ", "白菜")),
    "green_onion": ("Sei", ("長ねぎ", "根深ねぎ", "ながねぎ", "ねぎ", "ネギ", "葱")),
    "cucumber": ("Sei", ("きゅうり", "キュウリ", "胡瓜")),
    "tomato": ("Sei", ("トマト", "とまと")),
    "potato": ("Sei", ("ばれいしょ", "バレイショ", "じゃがいも", "ジャガイモ", "馬鈴薯")),
    "onion": ("Sei", ("たまねぎ", "タマネギ", "玉ねぎ", "玉葱")),
    "tuna": ("Sui", ("まぐろ", "マグロ", "鮪")),
    "horse_mackerel": ("Sui", ("あじ", "アジ", "鯵")),
    "mackerel": ("Sui", ("さば", "サバ", "鯖")),
    "salmon": ("Sui", ("さけ", "サケ", "鮭", "しろさけ", "ぎんざけ")),
}

MAX_DAYS_BACK = 14
RECHECK_RECENT_DAYS = 2
KEEP_DAILY_POINTS = 30
TIMEOUT_SEC = 5


def load_json_or_none(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def fetch_csv_text(url: str) -> tuple[str | None, bool]:
    """戻り値: (本文またはNone, 通信障害で打ち切るべきか)."""
    req = urllib.request.Request(url, headers={"User-Agent": "SupattoDataBot/1.3"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            if not (200 <= resp.status < 300):
                return None, False
            raw = resp.read()
    except urllib.error.HTTPError:
        return None, False
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"[DAILY] network error: {url} ({exc})", flush=True)
        return None, True

    for enc in ("cp932", "utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), False
        except UnicodeDecodeError:
            continue
    return None, False


def parse_number(cell: str) -> float | None:
    s = unicodedata.normalize("NFKC", cell).strip().replace(",", "")
    if not s or s in ("-", "―", "…"):
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if val > 0 else None


def pick_price(row: list[str], idx: dict[str, int]) -> float | None:
    if "中値" in idx and idx["中値"] < len(row):
        val = parse_number(row[idx["中値"]])
        if val is not None:
            return val
    high = parse_number(row[idx["高値"]]) if "高値" in idx and idx["高値"] < len(row) else None
    low = parse_number(row[idx["安値"]]) if "安値" in idx and idx["安値"] < len(row) else None
    if high is not None and low is not None:
        return (high + low) / 2.0
    return high or low


def parse_market_csv(text: str, kind: str) -> dict[str, float]:
    reader = csv.reader(io.StringIO(text))
    col_idx: dict[str, int] = {}
    current_name = ""
    current_method = ""
    buckets: dict[str, list[float]] = {}

    for raw_row in reader:
        row = [unicodedata.normalize("NFKC", c).strip() for c in raw_row]
        if not any(row):
            continue

        if "品名" in row and any("中値" in c for c in row):
            col_idx = {}
            for i, col in enumerate(row):
                if col == "品名":
                    col_idx["品名"] = i
                elif col == "販売方法":
                    col_idx["販売方法"] = i
                elif col == "単位":
                    col_idx["単位"] = i
                elif col.startswith("高値"):
                    col_idx["高値"] = i
                elif col.startswith("中値"):
                    col_idx["中値"] = i
                elif col.startswith("安値"):
                    col_idx["安値"] = i
            current_name = ""
            current_method = ""
            continue

        if not col_idx:
            continue

        name_i = col_idx["品名"]
        if name_i < len(row) and row[name_i]:
            current_name = row[name_i]
        if "販売方法" in col_idx and col_idx["販売方法"] < len(row) and row[col_idx["販売方法"]]:
            current_method = row[col_idx["販売方法"]]

        if not current_name:
            continue

        if current_method and current_method not in ("相対", "せり・入札"):
            continue

        price = pick_price(row, col_idx)
        if price is None:
            continue

        unit_kg = 1.0
        if kind == "Sei" and "単位" in col_idx and col_idx["単位"] < len(row):
            parsed_unit = parse_number(row[col_idx["単位"]])
            if parsed_unit is not None:
                unit_kg = parsed_unit

        per_kg = price / unit_kg

        for item_id, (target_kind, aliases) in ITEM_MATCHERS.items():
            if target_kind != kind:
                continue
            if item_id == "mackerel" and any(
                f"{prefix}{alias}" in current_name for prefix in ("塩", "干") for alias in aliases
            ):
                continue
            if any(current_name.startswith(alias) for alias in aliases):
                buckets.setdefault(item_id, []).append(per_kg)

    return {
        item_id: round(sum(vals) / len(vals), 1)
        for item_id, vals in buckets.items()
        if vals
    }


def load_prev_daily_map(prev_dir: Path) -> dict[str, dict[str, float]]:
    seed = load_json_or_none(prev_dir / "regions" / "12.json") or {}
    items = seed.get("items") or {}
    by_item: dict[str, dict[str, float]] = {}
    for item_id in ITEM_MATCHERS:
        raw_points = (items.get(item_id) or {}).get("dailyHistory") or []
        for p in raw_points:
            if (
                isinstance(p, dict)
                and isinstance(p.get("date"), str)
                and p.get("priceYen") is not None
            ):
                by_item.setdefault(item_id, {})[p["date"][:10]] = float(p["priceYen"])
    return by_item


def collect_daily_series(
    today: dt.date,
    prev_by_item: dict[str, dict[str, float]],
) -> tuple[dict[str, list[dict]], str | None]:
    by_item: dict[str, dict[str, float]] = {
        k: dict(v) for k, v in prev_by_item.items()
    }
    known_dates = {d for m in by_item.values() for d in m.keys()}
    consecutive_net_errors = 0

    for offset in range(MAX_DAYS_BACK):
        day = today - dt.timedelta(days=offset)
        iso = day.isoformat()
        if offset >= RECHECK_RECENT_DAYS and iso in known_dates:
            continue

        ym = day.strftime("%Y%m")
        ymd = day.strftime("%Y%m%d")
        print(f"[DAILY] checking {iso}...", flush=True)

        sei_text, sei_err = fetch_market_csv(ym, ymd, "Sei", SEI_FILE)
        sui_text, sui_err = fetch_market_csv(ym, ymd, "Sui", SUI_FILE)

        if sei_err and sui_err:
            consecutive_net_errors += 1
            if consecutive_net_errors >= 2:
                print("[DAILY] aborting due to consecutive network errors", flush=True)
                break
            continue
        consecutive_net_errors = 0

        if not sei_text and not sui_text:
            continue

        day_prices: dict[str, float] = {}
        if sei_text:
            day_prices.update(parse_market_csv(sei_text, "Sei"))
        if sui_text:
            day_prices.update(parse_market_csv(sui_text, "Sui"))

        for item_id, price in day_prices.items():
            by_item.setdefault(item_id, {})[iso] = price

    series: dict[str, list[dict]] = {}
    all_dates: list[str] = []
    for item_id, date_map in by_item.items():
        if not date_map:
            continue
        picked = sorted(date_map.keys())[-KEEP_DAILY_POINTS:]
        all_dates.extend(picked)
        series[item_id] = [
            {"date": d, "priceYen": date_map[d]} for d in picked
        ]

    latest_date = max(all_dates) if all_dates else None
    return series, latest_date

def fetch_market_csv(ym: str, ymd: str, kind: str, filename: str) -> tuple[str | None, bool]:
    last_err = False
    for base in BASE_URLS:
        text, is_err = fetch_csv_text(f"{base}/{ym}/{ymd}/{kind}/{filename}")
        if text is not None:
            return text, False
        if not is_err:
            # 404（休市日など）は同じホストで返ってきたので別スキームは試さない
            return None, False
        last_err = True
    return None, last_err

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

    today = dt.datetime.now(JST).date()
    prev_by_item = load_prev_daily_map(prev_dir)
    daily_series, latest_date = collect_daily_series(today, prev_by_item)
    if not daily_series:
        print("[WARN] daily market data empty; skipping merge", file=sys.stderr)
        return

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
    if meta and latest_date:
        meta.setdefault("sourcesAsOf", {})["produceDaily"] = latest_date
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(f"[DAILY] merged {len(daily_series)} items (latest={latest_date})")


if __name__ == "__main__":
    main()
