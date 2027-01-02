import argparse
import datetime as dt
import html
import json
import os
import re
import urllib.request
from pathlib import Path

from enecho_fuel import fetch_enecho_fuel
from estat_retail import fetch_estat_retail
from jmtc_meat_weekly import fetch_meat_weekly
from jz_tamago_egg import fetch_egg_market
from maff_rice_weekly import fetch_rice_weekly
from shokucho_chicken_weekly import fetch_chicken_weekly
from tokyo_market_weekly import fetch_tokyo_weekly


KANTO_REGION_CODES = {"08", "09", "10", "11", "12", "13", "14"}
JST = dt.timezone(dt.timedelta(hours=9))
BOJ_FX_RECENT_URL = "https://www.boj.or.jp/statistics/market/forex/fxdaily/index.htm"
BOJ_FX_DAILY_URL = "https://www.stat-search.boj.or.jp/ssi/mtshtml/fm08_d_1.html"


def produce_market_label(region_code: str) -> str:
    if region_code in KANTO_REGION_CODES:
        return "東京（大田・豊洲）"
    return "全国指標（東京・大田／豊洲）"


def load_tokyo_weekly_safe() -> dict | None:
    try:
        data = fetch_tokyo_weekly()
        if data.get("items"):
            return data
    except Exception as exc:
        print(f"[WARN] tokyo_market_weekly failed, keeping previous values: {exc}")
    return None


WEEKLY_OVERLAY_CATEGORIES = {"vegetable", "fish"}


def merge_entry(prev_entry: dict | None, new_entry: dict) -> dict:
    merged = dict(prev_entry or {})
    for k, v in new_entry.items():
        if v is not None or k not in merged:
            merged[k] = v
    return merged


def _pick_weekly_as_of(default_as_of, category: str | None) -> str | None:
    if isinstance(default_as_of, str) and default_as_of:
        return default_as_of
    if isinstance(default_as_of, dict):
        key = "yasai" if category == "vegetable" else "suisan"
        val = default_as_of.get(key)
        if isinstance(val, str) and val:
            return val
        vals = [v for v in default_as_of.values() if isinstance(v, str) and v]
        return max(vals) if vals else None
    return None


def apply_tokyo_weekly_overlay(
    region_payload: dict,
    weekly: dict | None,
    prev_region_payload: dict | None = None,
) -> None:
    region_code = str(region_payload["regionCode"]).zfill(2)
    region_payload.setdefault("areaMapping", {})["produceMarket"] = produce_market_label(
        region_code
    )

    weekly_items = (weekly or {}).get("items", {})
    weekly_default_as_of = (weekly or {}).get("asOf")
    prev_items = (prev_region_payload or {}).get("items", {})
    items_obj = region_payload.get("items")
    iterable = items_obj.values() if isinstance(items_obj, dict) else (items_obj or [])

    for item in iterable:
        if not isinstance(item, dict):
            continue
        category = item.get("category")
        if category not in WEEKLY_OVERLAY_CATEGORIES:
            continue
        item_id = item.get("id") or item.get("itemId")
        prev_item = (
            prev_items.get(item_id)
            if isinstance(prev_items.get(item_id), dict)
            else None
        )
        w = weekly_items.get(item_id)
        if isinstance(w, dict):
            for key in ("trend", "forecastPct", "arrivalSurge"):
                if key in w and w[key] is not None:
                    item[key] = w[key]
            as_of = w.get("asOf") or _pick_weekly_as_of(weekly_default_as_of, category)
            if isinstance(as_of, str) and as_of:
                item["weeklyAsOf"] = as_of
            if category == "fish":
                weekly_history = merge_weekly_history(
                    prev_item,
                    as_of,
                    w.get("priceIndex"),
                )
                if weekly_history:
                    item["weeklyHistory"] = weekly_history
        elif prev_item is not None:
            for key in (
                "trend",
                "forecastPct",
                "arrivalSurge",
                "weeklyAsOf",
                "weeklyHistory",
            ):
                if key in prev_item:
                    item[key] = prev_item[key]
                    
PREFECTURES = [
    ("00", "全国"),
    ("01", "北海道"), ("02", "青森県"), ("03", "岩手県"), ("04", "宮城県"),
    ("05", "秋田県"), ("06", "山形県"), ("07", "福島県"), ("08", "茨城県"),
    ("09", "栃木県"), ("10", "群馬県"), ("11", "埼玉県"), ("12", "千葉県"),
    ("13", "東京都"), ("14", "神奈川県"), ("15", "新潟県"), ("16", "富山県"),
    ("17", "石川県"), ("18", "福井県"), ("19", "山梨県"), ("20", "長野県"),
    ("21", "岐阜県"), ("22", "静岡県"), ("23", "愛知県"), ("24", "三重県"),
    ("25", "滋賀県"), ("26", "京都府"), ("27", "大阪府"), ("28", "兵庫県"),
    ("29", "奈良県"), ("30", "和歌山県"), ("31", "鳥取県"), ("32", "島根県"),
    ("33", "岡山県"), ("34", "広島県"), ("35", "山口県"), ("36", "徳島県"),
    ("37", "香川県"), ("38", "愛媛県"), ("39", "高知県"), ("40", "福岡県"),
    ("41", "佐賀県"), ("42", "長崎県"), ("43", "熊本県"), ("44", "大分県"),
    ("45", "宮崎県"), ("46", "鹿児島県"), ("47", "沖縄県"),
]

MARKET_BY_PREF = {
    "00": "全国",
    "01": "札幌市中央",
    "02": "仙台市中央", "03": "仙台市中央", "04": "仙台市中央",
    "05": "仙台市中央", "06": "仙台市中央", "07": "仙台市中央",
    "08": "東京（豊洲等）", "09": "東京（豊洲等）", "10": "東京（豊洲等）",
    "11": "東京（豊洲等）", "12": "東京（豊洲等）", "13": "東京（豊洲等）",
    "19": "東京（豊洲等）",
    "14": "横浜本場", "22": "横浜本場",
    "15": "金沢市中央", "16": "金沢市中央", "17": "金沢市中央", "18": "金沢市中央",
    "20": "名古屋", "21": "名古屋", "23": "名古屋", "24": "名古屋",
    "25": "京都市中央", "26": "京都市中央",
    "27": "大阪", "29": "大阪", "30": "大阪",
    "28": "神戸本場",
    "31": "広島中央", "32": "広島中央", "33": "広島中央",
    "34": "広島中央", "35": "広島中央",
    "36": "高松市中央", "37": "高松市中央", "38": "高松市中央", "39": "高松市中央",
    "44": "北九州市中央",
    "40": "福岡市中央", "41": "福岡市中央", "42": "福岡市中央",
    "43": "福岡市中央", "45": "福岡市中央", "46": "福岡市中央",
    "47": "沖縄県中央",
}

ITEMS = [
    ("cabbage", "vegetable", True),
    ("onion", "vegetable", True),
    ("carrot", "vegetable", True),
    ("potato", "vegetable", True),
    ("tomato", "vegetable", True),
    ("cucumber", "vegetable", True),
    ("lettuce", "vegetable", True),
    ("chinese_cabbage", "vegetable", True),
    ("daikon", "vegetable", True),
    ("green_onion", "vegetable", True),
    ("beef_domestic", "meat", True),
    ("beef_imported", "meat", True),
    ("pork_domestic", "meat", True),
    ("pork_imported", "meat", True),
    ("chicken_thigh", "meat", True),
    ("chicken_breast", "meat", True),
    ("salmon", "fish", False),
    ("mackerel", "fish", False),
    ("tuna", "fish", False),
    ("horse_mackerel", "fish", False),
    ("rice", "rice", False),
    ("egg", "egg", True),
    ("regular_gas", "fuel", False),
    ("high_octane", "fuel", False),
    ("diesel", "fuel", False),
    ("kerosene", "kerosene", False),
]

def clamp_forecast_pct(pct: float) -> float:
    return round(max(-25.0, min(25.0, pct)), 2)


def fx_trend_from_pct(pct: float) -> str:
    if pct >= 1.0:
        return "up"
    if pct >= 0.3:
        return "up_slight"
    if pct <= -1.0:
        return "down"
    if pct <= -0.3:
        return "down_slight"
    return "flat"


def load_json_or_none(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def decode_html(raw: bytes) -> str:
    head = raw[:2048].decode("ascii", errors="ignore")
    m = re.search(r"charset\s*=\s*['\"]?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
    candidates = []
    if m:
        cs = m.group(1).lower()
        if cs in ("shift_jis", "shift-jis", "sjis", "x-sjis"):
            candidates.append("cp932")
        else:
            candidates.append(cs)
    candidates.extend(["cp932", "utf-8", "shift_jis"])
    for enc in dict.fromkeys(candidates):
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("cp932", errors="ignore")


def parse_fx_rows(text: str) -> list[tuple[str, float]]:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.IGNORECASE | re.DOTALL)
    by_date: dict[str, float] = {}
    for row in rows:
        cells = [
            html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(
                r"<t[dh][^>]*>(.*?)</t[dh]>",
                row,
                flags=re.IGNORECASE | re.DOTALL,
            )
        ]
        if len(cells) < 2:
            continue
        m = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", cells[0])
        if not m:
            continue
        iso = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        cleaned = cells[1].replace(",", "")
        if re.fullmatch(r"\d{2,3}(?:\.\d+)?", cleaned):
            val = float(cleaned)
            if 50.0 <= val <= 300.0:
                by_date[iso] = val
    return sorted(by_date.items())

def build_monthly_history(series: list[tuple[str, float]], limit: int = 36) -> list[dict]:
    by_month: dict[str, float] = {}
    for iso_date, rate in series:
        by_month[iso_date[:7]] = round(rate, 2)
    return [
        {"date": ym, "priceYen": by_month[ym]}
        for ym in sorted(by_month.keys())[-limit:]
    ]
    
def build_daily_history(series: list[tuple[str, float]], limit: int = 30) -> list[dict]:
    return [
        {"date": iso_date, "priceYen": round(rate, 2)}
        for iso_date, rate in series[-limit:]
    ]


def merge_monthly_history(
    prev_item: dict | None,
    as_of: str | None,
    price_yen: float | None,
    new_history: list[dict] | None = None,
    limit: int = 36,
) -> list[dict]:
    by_month: dict[str, float] = {}
    for source in ((prev_item or {}).get("history") or [], new_history or []):
        for point in source:
            if (
                isinstance(point, dict)
                and point.get("date")
                and point.get("priceYen") is not None
            ):
                by_month[str(point["date"])[:7]] = point["priceYen"]
    if as_of and price_yen is not None and re.match(r"^\d{4}-\d{2}", str(as_of)):
        by_month[str(as_of)[:7]] = price_yen
    return [
        {"date": ym, "priceYen": by_month[ym]}
        for ym in sorted(by_month.keys())[-limit:]
    ]

def merge_weekly_history(
    prev_item: dict | None,
    date_str: str | None,
    price_yen: float | int | None,
    limit: int = 12,
) -> list[dict]:
    by_date: dict[str, float] = {}

    for point in (prev_item or {}).get("weeklyHistory") or []:
        if (
            isinstance(point, dict)
            and isinstance(point.get("date"), str)
            and len(point["date"]) >= 10
            and isinstance(point.get("priceYen"), (int, float))
        ):
            by_date[point["date"][:10]] = round(float(point["priceYen"]), 2)

    if (
        isinstance(date_str, str)
        and len(date_str) >= 10
        and isinstance(price_yen, (int, float))
    ):
        by_date[date_str[:10]] = round(float(price_yen), 2)

    return [
        {"date": d, "priceYen": by_date[d]}
        for d in sorted(by_date.keys())[-limit:]
    ]

def normalize_retail_as_of(val: str) -> str:
    m = re.match(r"^(\d{4})00(\d{2})", val)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return val


def fetch_boj_fx_usd_jpy() -> dict | None:
    headers = {"User-Agent": "SupattoDataBuilder/1.3 (+https://github.com)"}
    try:
        req = urllib.request.Request(BOJ_FX_DAILY_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
        series = parse_fx_rows(raw.decode("cp932", errors="ignore"))
        print(f"BOJ source FM08'FXERD04: {len(series)} rows")
        if len(series) >= 5:
            latest_date, latest_rate = series[-1]
            avg5 = sum(r for _, r in series[-5:]) / 5.0
            change_pct = clamp_forecast_pct(((latest_rate - avg5) / avg5) * 100.0)
            return {
                "seriesCode": "FM08'FXERD04",
                "rate": round(latest_rate, 2),
                "avg5d": round(avg5, 2),
                "change5dPct": change_pct,
                "trend": fx_trend_from_pct(change_pct),
                "asOf": latest_date,
                "history": build_daily_history(series, 30),
            }
    except Exception as exc:
        print(f"BOJ source FM08'FXERD04 error: {exc}")
    return None

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prev-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    prev_dir = Path(args.prev_dir)
    out_dir = Path(args.out_dir)
    regions_out = out_dir / "regions"
    regions_out.mkdir(parents=True, exist_ok=True)

    now = dt.datetime.now(JST)
    today = now.date().isoformat()
    has_estat_key = bool(os.environ.get("ESTAT_APP_ID"))

    prev_meta = load_json_or_none(prev_dir / "meta.json") or {}
    sources_as_of = dict(
        prev_meta.get(
            "sourcesAsOf",
            {
                "produceDaily": today,
                "meatDaily": today,
                "poultryEggDaily": today,
                "vegetableWeekly": today,
                "riceWeekly": today,
                "fuelWeekly": today,
                "retailStats": today[:7],
                "householdSurvey": today[:7],
                "fxDaily": today,
            },
        )
    )

    fx_data = fetch_boj_fx_usd_jpy()
    if fx_data is not None:
        sources_as_of["fxDaily"] = fx_data["asOf"]
    else:
        fx_data = prev_meta.get(
            "fxUsdJpy",
            {
                "seriesCode": "FM08'FXERD04",
                "rate": None,
                "avg5d": None,
                "change5dPct": 0.0,
                "trend": "flat",
                "asOf": today,
            },
        )

    pref_codes = {label: code for code, label in PREFECTURES}
    fuel_as_of = None
    fuel_by_region = {}
    try:
        fuel_as_of, fuel_by_region = fetch_enecho_fuel(pref_codes)
    except Exception as exc:
        print("ENECHO skipped:", exc)
    if fuel_as_of and fuel_by_region:
        sources_as_of["fuelWeekly"] = fuel_as_of

    retail_as_of = None
    retail_by_region = {}
    try:
        retail_as_of, retail_by_region = fetch_estat_retail()
    except Exception as exc:
        print("ESTAT_RETAIL skipped:", exc)
    if retail_as_of and retail_by_region:
        sources_as_of["retailStats"] = normalize_retail_as_of(str(retail_as_of))

    weekly_data = load_tokyo_weekly_safe()

    egg_market = None
    try:
        egg_market = fetch_egg_market()
    except Exception as exc:
        print("[WARN] jz_tamago_egg failed, keeping previous values:", exc)
    if egg_market and egg_market.get("asOf"):
        sources_as_of["poultryEggDaily"] = egg_market["asOf"]

    if weekly_data and weekly_data.get("asOf"):
        resolved_weekly_as_of = _pick_weekly_as_of(weekly_data["asOf"], "vegetable")
        if resolved_weekly_as_of:
            sources_as_of["vegetableWeekly"] = resolved_weekly_as_of

    rice_weekly = None
    try:
        rice_weekly = fetch_rice_weekly()
    except Exception as exc:
        print("[WARN] maff_rice_weekly failed, keeping previous values:", exc)
    if rice_weekly and rice_weekly.get("asOf"):
        sources_as_of["riceWeekly"] = rice_weekly["asOf"]

    meat_weekly: dict = {}
    try:
        meat_weekly = fetch_meat_weekly()
    except Exception as exc:
        print("[WARN] jmtc_meat_weekly failed, keeping previous values:", exc)
    try:
        chicken_weekly = fetch_chicken_weekly()
        if chicken_weekly:
            meat_weekly.update(chicken_weekly)
    except Exception as exc:
        print("[WARN] shokucho_chicken_weekly failed, keeping previous values:", exc)
    if meat_weekly:
        latest_meat = max(
            v["asOf"] for v in meat_weekly.values() if isinstance(v.get("asOf"), str)
        )
        sources_as_of["meatDaily"] = latest_meat
    
    meta = {
        "schemaVersion": "1.3",
        "generatedAt": now.isoformat(timespec="seconds"),
        "estatKeyConfigured": has_estat_key,
        "itemCount": len(ITEMS),
        "sourcesAsOf": sources_as_of,
        "fxUsdJpy": fx_data,
    }
    (out_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    for code, label in PREFECTURES:
        prev_region = load_json_or_none(prev_dir / "regions" / f"{code}.json") or {}
        prev_items = prev_region.get("items", {})
        region_fuel = fuel_by_region.get(code, {})
        region_retail = dict(retail_by_region.get("00", {}))
        region_retail.update(retail_by_region.get(code, {}))

        items_payload = {}
        for item_id, category, has_daily in ITEMS:
            if item_id in region_fuel:
                entry = dict(region_fuel[item_id])
                entry["history"] = merge_monthly_history(
                    prev_items.get(item_id),
                    entry.get("asOf"),
                    entry.get("priceYen"),
                    entry.get("history"),
                )
                weekly_history = merge_weekly_history(
                    prev_items.get(item_id),
                    entry.get("asOf"),
                    entry.get("priceYen"),
                )
                if weekly_history:
                    entry["weeklyHistory"] = weekly_history
            elif item_id in region_retail:
                entry = dict(region_retail[item_id])
                entry["history"] = merge_monthly_history(
                    prev_items.get(item_id),
                    entry.get("asOf"),
                    entry.get("priceYen"),
                    entry.get("history"),
                )
            elif item_id in prev_items:
                entry = dict(prev_items[item_id])
            else:
                entry = {
                    "category": category,
                    "hasDaily": has_daily,
                    "priceYen": None,
                    "signal": "normal",
                    "trend": "flat",
                    "forecastPct": 0.0 if has_daily else None,
                    "arrivalSurge": False,
                    "asOf": today,
                }
            entry.setdefault("id", item_id)
            entry.setdefault("category", category)
            entry.setdefault("hasDaily", has_daily)

            prev_entry = prev_items.get(item_id)
            if (
                not entry.get("dailyHistory")
                and isinstance(prev_entry, dict)
                and prev_entry.get("dailyHistory")
            ):
                entry["dailyHistory"] = prev_entry["dailyHistory"]

            if item_id == "egg":
                prev_egg = prev_items.get("egg") if isinstance(prev_items.get("egg"), dict) else None
                egg_as_of = (egg_market or {}).get("asOf") or (prev_egg or {}).get("weeklyAsOf")
                egg_price = (egg_market or {}).get("priceYen")
                if isinstance(egg_as_of, str) and egg_as_of:
                    entry["weeklyAsOf"] = egg_as_of
                egg_weekly_history = merge_weekly_history(prev_egg, egg_as_of, egg_price)
                if egg_weekly_history:
                    entry["weeklyHistory"] = egg_weekly_history

            if item_id == "rice":
                prev_rice = prev_items.get("rice") if isinstance(prev_items.get("rice"), dict) else None
                rice_points = (rice_weekly or {}).get("points") or []
                rice_as_of = (rice_weekly or {}).get("asOf") or (prev_rice or {}).get("weeklyAsOf")
                if isinstance(rice_as_of, str) and rice_as_of:
                    entry["weeklyAsOf"] = rice_as_of
                if rice_points:
                    merged_rice = prev_rice
                    for pt in rice_points:
                        hist = merge_weekly_history(merged_rice, pt["date"], pt["priceYen"])
                        merged_rice = {"weeklyHistory": hist}
                    entry["weeklyHistory"] = merged_rice["weeklyHistory"]
                elif prev_rice and prev_rice.get("weeklyHistory"):
                    entry["weeklyHistory"] = prev_rice["weeklyHistory"]

            if item_id in meat_weekly or (
                category == "meat"
                and isinstance(prev_items.get(item_id), dict)
                and prev_items[item_id].get("weeklyHistory")
            ):
                prev_meat = (
                    prev_items.get(item_id)
                    if isinstance(prev_items.get(item_id), dict)
                    else None
                )
                mw = meat_weekly.get(item_id) or {}
                meat_as_of = mw.get("asOf") or (prev_meat or {}).get("weeklyAsOf")
                if isinstance(meat_as_of, str) and meat_as_of:
                    entry["weeklyAsOf"] = meat_as_of
                meat_points = mw.get("points") or []
                if meat_points:
                    merged_meat = prev_meat
                    for pt in meat_points:
                        hist = merge_weekly_history(merged_meat, pt["date"], pt["priceYen"])
                        merged_meat = {"weeklyHistory": hist}
                    entry["weeklyHistory"] = merged_meat["weeklyHistory"]
                else:
                    meat_hist = merge_weekly_history(prev_meat, meat_as_of, mw.get("priceYen"))
                    if meat_hist:
                        entry["weeklyHistory"] = meat_hist
            
            items_payload[item_id] = entry

        region_doc = {
            "regionCode": code,
            "regionLabel": label,
            "areaMapping": {
                "fuel": label,
                "produceMarket": produce_market_label(code),
            },
            "items": items_payload,
        }
        apply_tokyo_weekly_overlay(region_doc, weekly_data, prev_region)

        (regions_out / f"{code}.json").write_text(
            json.dumps(region_doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
