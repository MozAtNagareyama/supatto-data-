#!/usr/bin/env python3
"""東京都オープンデータカタログから卸売市場日報CSVを取得し、public/ に追記する."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

JST = dt.timezone(dt.timedelta(hours=9))
_CKAN_HOST = ".".join(("catalog", "data", "metro", "tokyo", "lg", "jp"))
CKAN_SEARCH_URL = f"https://{_CKAN_HOST}/api/3/action/package_search"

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

KEEP_DAILY_POINTS = 30
TIMEOUT_SEC = 20
USER_AGENT = "SupattoDataBot/1.3"
DATE_RE = re.compile(r"(20\d{2})[./年_-]?(\d{1,2})[./月_-]?(\d{1,2})")


def load_json_or_none(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def http_get_bytes(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            if 200 <= resp.status < 300:
                return resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        print(f"[DAILY] fetch error: {url} ({exc})", flush=True)
    return None


def decode_csv(raw: bytes) -> str | None:
    for enc in ("cp932", "utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def parse_number(cell: str) -> float | None:
    s = unicodedata.normalize("NFKC", cell).strip().replace(",", "")
    if not s or s in ("-", "―", "…"):
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if val > 0 else None


def parse_iso_date(cell: str) -> str | None:
    s = unicodedata.normalize("NFKC", cell).strip()
    m = DATE_RE.search(s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if 2020 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return None
def discover_csv_resources() -> list[tuple[str, str, str]]:
    """戻り値: [(種別 'Sei'|'Sui', resource_url, fallback_date), ...]."""
    params = urllib.parse.urlencode(
        {
            "q": "日報",
            "fq": "organization:t000013",
            "rows": "30",
            "sort": "metadata_modified desc",
        }
    )
    raw = http_get_bytes(f"{CKAN_SEARCH_URL}?{params}")
    if not raw:
        return []

    payload = json.loads(raw.decode("utf-8", errors="replace"))
    datasets = (payload.get("result") or {}).get("results") or []
    print(f"[DAILY] ckan datasets found: {len(datasets)}", flush=True)

    picked: list[tuple[str, str, str]] = []
    seen_urls: set[str] = set()
    for ds in datasets:
        ds_title = str(ds.get("title") or "")
        for res in ds.get("resources") or []:
            fmt = str(res.get("format") or "").upper()
            url = str(res.get("url") or "").strip()
            name = str(res.get("name") or "")
            if not url or url in seen_urls:
                continue
            if fmt != "CSV" and not url.lower().endswith(".csv"):
                continue
            combined = f"{ds_title} {name} {url}"
            if (
                "価格" not in combined
                and "result_price" not in combined
                and "販売結果" not in combined
            ):
                continue
            if "水産" in combined or "suisan" in combined.lower() or "sui" in name.lower():
                kind = "Sui"
            else:
                kind = "Sei"
            mod = str(res.get("last_modified") or ds.get("metadata_modified") or "")
            fallback_date = parse_iso_date(mod) or dt.datetime.now(JST).date().isoformat()
            seen_urls.add(url)
            picked.append((kind, url, fallback_date))

    print(f"[DAILY] candidate CSV resources: {len(picked)}", flush=True)
    for k, u, d in picked[:6]:
        print(f"[DAILY]   {k} ({d}): {u}", flush=True)
    return picked[:6]


def pick_price(row: list[str], idx: dict[str, int]) -> float | None:
    for key in ("中値", "価格", "単価"):
        if key in idx and idx[key] < len(row):
            val = parse_number(row[idx[key]])
            if val is not None:
                return val
    high = parse_number(row[idx["高値"]]) if "高値" in idx and idx["高値"] < len(row) else None
    low = parse_number(row[idx["安値"]]) if "安値" in idx and idx["安値"] < len(row) else None
    if high is not None and low is not None:
        return (high + low) / 2.0
    return high or low


def parse_csv_into(
    text: str,
    kind: str,
    fallback_date: str,
    buckets: dict[tuple[str, str], list[float]],
) -> None:
    reader = csv.reader(io.StringIO(text))
    col_idx: dict[str, int] = {}
    current_name = ""
    current_method = ""
    current_date = fallback_date

    for raw_row in reader:
        row = [unicodedata.normalize("NFKC", c).strip() for c in raw_row]
        if not any(row):
            continue

        if any("品名" in c for c in row) and any(
            k in c for c in row for k in ("中値", "高値", "価格", "単価")
        ):
            col_idx = {}
            for i, col in enumerate(row):
                if "品名" in col and "品名" not in col_idx:
                    col_idx["品名"] = i
                elif "販売方法" in col and "販売方法" not in col_idx:
                    col_idx["販売方法"] = i
                elif col == "単位" and "単位" not in col_idx:
                    col_idx["単位"] = i
                elif (
                    ("日付" in col or "年月日" in col or "開市日" in col)
                    and "日付" not in col_idx
                ):
                    col_idx["日付"] = i
                elif "高値" in col and "高値" not in col_idx:
                    col_idx["高値"] = i
                elif "中値" in col and "中値" not in col_idx:
                    col_idx["中値"] = i
                elif "安値" in col and "安値" not in col_idx:
                    col_idx["安値"] = i
                elif "価格" in col and "価格" not in col_idx:
                    col_idx["価格"] = i
                elif "単価" in col and "単価" not in col_idx:
                    col_idx["単価"] = i
            current_name = ""
            current_method = ""
            continue

        if not col_idx:
            continue

        if "日付" in col_idx and col_idx["日付"] < len(row):
            parsed_d = parse_iso_date(row[col_idx["日付"]])
            if parsed_d:
                current_date = parsed_d

        name_i = col_idx["品名"]
        if name_i < len(row) and row[name_i]:
            current_name = row[name_i]
        if (
            "販売方法" in col_idx
            and col_idx["販売方法"] < len(row)
            and row[col_idx["販売方法"]]
        ):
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
                f"{prefix}{alias}" in current_name
                for prefix in ("塩", "干")
                for alias in aliases
            ):
                continue
            if any(current_name.startswith(alias) for alias in aliases):
                buckets.setdefault((item_id, current_date), []).append(per_kg)
def load_prev_daily_map(prev_dir: Path) -> dict[str, dict[str, float]]:
    seed = load_json_or_none(prev_dir / "regions" / "12.json") or {}
    items = seed.get("items") or {}
    by_item: dict[str, dict[str, float]] = {}
    for item_id in ITEM_MATCHERS:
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
    buckets: dict[tuple[str, str], list[float]] = {}

    for kind, url, fallback_date in discover_csv_resources():
        raw = http_get_bytes(url)
        if not raw:
            continue
        text = decode_csv(raw)
        if text:
            parse_csv_into(text, kind, fallback_date, buckets)

    for (item_id, iso_date), vals in buckets.items():
        if vals:
            by_item.setdefault(item_id, {})[iso_date] = round(sum(vals) / len(vals), 1)

    daily_series: dict[str, list[dict]] = {}
    all_dates: list[str] = []
    for item_id, date_map in by_item.items():
        if not date_map:
            continue
        picked = sorted(date_map.keys())[-KEEP_DAILY_POINTS:]
        all_dates.extend(picked)
        daily_series[item_id] = [
            {"date": d, "priceYen": date_map[d]} for d in picked
        ]

    if not daily_series:
        print("[WARN] daily market data empty; skipping merge", file=sys.stderr)
        return

    latest_date = max(all_dates)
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
        f"[DAILY] merged {len(daily_series)} items (latest={latest_date})",
        flush=True,
    )


if __name__ == "__main__":
    main()
