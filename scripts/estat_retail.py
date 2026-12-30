import json
import os
import re
import urllib.parse
import urllib.request

ESTAT_BASE = (
    "https://"
    + "api."
    + "e-stat.go.jp"
    + "/rest/3.0/app/json/"
)

CAPITAL_CITY_BY_PREF = {
    "00": ("全国",),
    "01": ("札幌市",),
    "02": ("青森市",),
    "03": ("盛岡市",),
    "04": ("仙台市",),
    "05": ("秋田市",),
    "06": ("山形市",),
    "07": ("福島市",),
    "08": ("水戸市",),
    "09": ("宇都宮市",),
    "10": ("前橋市",),
    "11": ("さいたま市",),
    "12": ("千葉市",),
    "13": ("東京都区部", "区部"),
    "14": ("横浜市",),
    "15": ("新潟市",),
    "16": ("富山市",),
    "17": ("金沢市",),
    "18": ("福井市",),
    "19": ("甲府市",),
    "20": ("長野市",),
    "21": ("岐阜市",),
    "22": ("静岡市",),
    "23": ("名古屋市",),
    "24": ("津市",),
    "25": ("大津市",),
    "26": ("京都市",),
    "27": ("大阪市",),
    "28": ("神戸市",),
    "29": ("奈良市",),
    "30": ("和歌山市",),
    "31": ("鳥取市",),
    "32": ("松江市",),
    "33": ("岡山市",),
    "34": ("広島市",),
    "35": ("山口市",),
    "36": ("徳島市",),
    "37": ("高松市",),
    "38": ("松山市",),
    "39": ("高知市",),
    "40": ("福岡市",),
    "41": ("佐賀市",),
    "42": ("長崎市",),
    "43": ("熊本市",),
    "44": ("大分市",),
    "45": ("宮崎市",),
    "46": ("鹿児島市",),
    "47": ("那覇市",),
}

RETAIL_SPECS = [
    ("cabbage", "vegetable", True, ("キャベツ",), 1.0),
    ("onion", "vegetable", True, ("たまねぎ",), 0.2),
    ("carrot", "vegetable", True, ("にんじん",), 0.15),
    ("potato", "vegetable", True, ("ばれいしょ", "じゃがいも"), 0.15),
    ("tomato", "vegetable", True, ("トマト",), 0.15),
    ("cucumber", "vegetable", True, ("きゅうり",), 0.1),
    ("lettuce", "vegetable", True, ("レタス",), 0.3),
    ("chinese_cabbage", "vegetable", True, ("はくさい",), 0.5),
    ("daikon", "vegetable", True, ("だいこん",), 1.0),
    ("green_onion", "vegetable", True, ("ねぎ",), 0.3),
    ("beef_domestic", "meat", True, ("牛肉国産", "牛肉(国産", "牛肉（国産"), 1.0),
    ("beef_imported", "meat", True, ("牛肉輸入", "牛肉(輸入", "牛肉（輸入"), 1.0),
    ("pork_domestic", "meat", True, ("豚肉国産", "豚肉(国産", "豚肉（国産"), 1.0),
    ("pork_imported", "meat", True, ("豚肉輸入", "豚肉(輸入", "豚肉（輸入"), 1.0),
    ("chicken_thigh", "meat", True, ("鶏肉", "鶏もも肉"), 1.0),
    ("chicken_breast", "meat", True, ("鶏肉", "鶏むね肉"), 0.65),
    ("salmon", "fish", False, ("さけ", "塩さけ"), 1.0),
    ("mackerel", "fish", False, ("さば",), 1.0),
    ("tuna", "fish", False, ("まぐろ",), 1.0),
    ("horse_mackerel", "fish", False, ("あじ",), 1.0),
    ("rice", "rice", False, ("うるち米",), 1.0),
    ("egg", "egg", True, ("鶏卵",), 1.0),
]

EXCLUDE_WORDS = ("調査終了", "切干", "切り干し", "漬", "缶詰", "冷凍", "ジュース", "ケチャップ", "カレー")

ITEM_UNITS = {
    "cabbage": "1kg",
    "onion": "約200g",
    "carrot": "約150g",
    "potato": "約150g",
    "tomato": "約150g",
    "cucumber": "約100g",
    "lettuce": "約300g",
    "chinese_cabbage": "約500g",
    "daikon": "1kg",
    "green_onion": "約300g",
    "beef_domestic": "100g",
    "beef_imported": "100g",
    "pork_domestic": "100g",
    "pork_imported": "100g",
    "chicken_thigh": "100g",
    "chicken_breast": "100g(換算)",
    "salmon": "100g",
    "mackerel": "100g",
    "tuna": "100g",
    "horse_mackerel": "100g",
    "rice": "5kg",
    "egg": "1パック(10個)",
}

def estat_get_json(endpoint: str, params: dict[str, str]) -> dict:
    url = ESTAT_BASE + endpoint + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "SupattoDataBuilder/1.3"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))

def as_list(obj) -> list:
    if obj is None:
        return []
    return obj if isinstance(obj, list) else [obj]

def normalize_label(text: str) -> str:
    return re.sub(r"[\s\u3000・]+", "", text or "")

def match_area_code(area_name: str) -> str:
    s = normalize_label(area_name)
    for code, aliases in CAPITAL_CITY_BY_PREF.items():
        for alias in aliases:
            if alias in s:
                return code
    return ""

def match_item_specs(item_name: str) -> list[tuple[str, str, bool, float]]:
    raw = item_name or ""
    if any(w in raw for w in EXCLUDE_WORDS):
        return []
    s = normalize_label(raw)
    hits: list[tuple[str, str, bool, float]] = []
    for item_id, category, has_daily, aliases, factor in RETAIL_SPECS:
        for alias in aliases:
            if normalize_label(alias) in s:
                hits.append((item_id, category, has_daily, factor))
                break
    return hits
    
def fetch_estat_retail() -> tuple[str | None, dict[str, dict[str, dict]]]:
    app_id = os.environ.get("ESTAT_APP_ID", "").strip()
    if not app_id:
        print("ESTAT_RETAIL: appId not set")
        return None, {}

    list_res = estat_get_json("getStatsList", {
        "appId": app_id,
        "lang": "J",
        "statsCode": "00200571",
        "searchWord": "小売価格",
        "limit": "30",
    })
    tables = as_list(
        list_res.get("GET_STATS_LIST", {})
        .get("DATALIST_INF", {})
        .get("TABLE_INF")
    )
    if not tables:
        print("ESTAT_RETAIL: no table found")
        return None, {}

    def title_text(t: dict) -> str:
        title = t.get("TITLE", "")
        if isinstance(title, dict):
            return str(title.get("$", ""))
        return str(title)

    for t in tables[:12]:
        print("ESTAT_CAND:", t.get("@id"), t.get("UPDATED_DATE"), title_text(t)[:60])

    tables.sort(
        key=lambda t: (
            1 if "主要品目" in title_text(t) else 0,
            str(t.get("UPDATED_DATE", "")),
        ),
        reverse=True,
    )
    stats_id = str(tables[0].get("@id", ""))
    print("ESTAT_RETAIL table:", stats_id, title_text(tables[0])[:60])

    meta_res = estat_get_json("getMetaInfo", {
        "appId": app_id,
        "lang": "J",
        "statsDataId": stats_id,
    })
    meta_inf = meta_res.get("GET_META_INFO", {}).get("METADATA_INF", {})
    class_objs = as_list(meta_inf.get("CLASS_INF", {}).get("CLASS_OBJ"))

    code_names: dict[str, dict[str, str]] = {}
    time_codes: list[str] = []
    item_param_key = ""
    matched_item_codes: list[str] = []
    area_param_key = ""
    matched_area_codes: list[str] = []

    for cobj in class_objs:
        cid = str(cobj.get("@id", ""))
        cname = str(cobj.get("@name", ""))
        classes = as_list(cobj.get("CLASS"))
        mapping = {str(c.get("@code", "")): str(c.get("@name", "")) for c in classes}
        code_names[cid] = mapping
        print("ESTAT_CLS:", cid, cname, len(mapping), list(mapping.values())[:3])
        if cid == "time":
            time_codes = sorted(mapping.keys())
            continue
        item_hits = [code for code, name in mapping.items() if match_item_specs(name)]
        if len(item_hits) > len(matched_item_codes):
            item_param_key = cid
            matched_item_codes = item_hits
        area_hits = [code for code, name in mapping.items() if match_area_code(name)]
        if len(area_hits) > len(matched_area_codes):
            area_param_key = cid
            matched_area_codes = area_hits

    print(
        "ESTAT_RETAIL meta:",
        "times=", len(time_codes),
        "latest_time=", time_codes[-1] if time_codes else "",
        "item_key=", item_param_key, len(matched_item_codes),
        "area_key=", area_param_key, len(matched_area_codes),
    )

    if not time_codes or not matched_item_codes:
        return None, {}

    def to_cd_param(cid: str) -> str:
        return "cd" + cid[0].upper() + cid[1:]

    def to_cd_param(cid: str) -> str:
        return "cd" + cid[0].upper() + cid[1:]

    def time_to_ym(code: str) -> tuple[int, int] | None:
        m = re.match(r"^(\d{4})\d{2}(\d{2})", str(code))
        if not m:
            return None
        year, month = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12:
            return year, month
        return None

    def signal_from_vs_normal(pct: float | None) -> str:
        if pct is None:
            return "normal"
        if pct <= -10.0:
            return "bargain"
        if pct >= 10.0:
            return "high"
        return "normal"

    def trend_from_pct(pct: float | None) -> str:
        if pct is None:
            return "flat"
        if pct >= 5.0:
            return "up"
        if pct >= 1.5:
            return "up_slight"
        if pct <= -5.0:
            return "down"
        if pct <= -1.5:
            return "down_slight"
        return "flat"

    monthly_times = [tc for tc in time_codes if time_to_ym(tc) is not None]
    target_times = monthly_times[-60:] if monthly_times else time_codes[-60:]

    req_params = {
        "appId": app_id,
        "lang": "J",
        "statsDataId": stats_id,
        "cdTime": ",".join(target_times),
        "limit": "100000",
    }
    if item_param_key:
        req_params[to_cd_param(item_param_key)] = ",".join(matched_item_codes[:80])
    if area_param_key and matched_area_codes:
        req_params[to_cd_param(area_param_key)] = ",".join(matched_area_codes[:60])

    data_res = estat_get_json("getStatsData", req_params)
    stat_data = data_res.get("GET_STATS_DATA", {}).get("STATISTICAL_DATA", {})
    values = as_list(stat_data.get("DATA_INF", {}).get("VALUE"))
    print("ESTAT_RETAIL values:", len(values))

    series_map: dict[tuple[str, str], dict[str, tuple[str, float]]] = {}
    meta_map: dict[tuple[str, str], tuple[str, bool]] = {}
    latest_time = ""

    for v in values:
        raw_val = str(v.get("$", "")).replace(",", "").strip()
        try:
            num = float(raw_val)
        except ValueError:
            continue
        if num <= 0:
            continue

        area_code = match_area_code(
            code_names.get(area_param_key, {}).get(str(v.get("@" + area_param_key, "")), "")
        ) if area_param_key else ""
        item_hits = match_item_specs(
            code_names.get(item_param_key, {}).get(str(v.get("@" + item_param_key, "")), "")
        ) if item_param_key else []
        if not area_code or not item_hits:
            continue

        time_code = str(v.get("@time", ""))
        time_label = code_names.get("time", {}).get(time_code, time_code)
        if time_code > latest_time:
            latest_time = time_code

        for item_id, category, has_daily, factor in item_hits:
            price = round(num * factor, 1) if factor != 1.0 else round(num)
            key = (area_code, item_id)
            meta_map[key] = (category, has_daily)
            bucket = series_map.setdefault(key, {})
            if time_code not in bucket:
                bucket[time_code] = (time_label or time_code, price)

    by_region: dict[str, dict[str, dict]] = {}
    for key, points_by_tc in series_map.items():
        area_code, item_id = key
        category, has_daily = meta_map[key]
        ordered = sorted(points_by_tc.items(), key=lambda pair: pair[0])
        if not ordered:
            continue

        latest_tc, (latest_label, latest_price) = ordered[-1]
        latest_ym = time_to_ym(latest_tc)

        same_month_past: list[float] = []
        if latest_ym is not None:
            l_year, l_month = latest_ym
            for tc, (_, p) in ordered[:-1]:
                ym = time_to_ym(tc)
                if ym is not None and ym[1] == l_month and ym[0] < l_year:
                    same_month_past.append(p)

        vs_normal: float | None = None
        if same_month_past:
            normal_avg = sum(same_month_past) / len(same_month_past)
            if normal_avg > 0:
                vs_normal = round(((latest_price - normal_avg) / normal_avg) * 100.0, 1)

        mom_pct: float | None = None
        if len(ordered) >= 2:
            prev_price = ordered[-2][1][1]
            if prev_price > 0:
                mom_pct = round(((latest_price - prev_price) / prev_price) * 100.0, 2)

        clamped_pct = (
            round(max(-25.0, min(25.0, mom_pct)), 2)
            if (has_daily and mom_pct is not None)
            else (0.0 if has_daily else None)
        )

        history = []
        for tc, (t_label, p) in ordered[-36:]:
            ym = time_to_ym(tc)
            date_str = f"{ym[0]:04d}-{ym[1]:02d}" if ym is not None else t_label
            history.append({"date": date_str, "priceYen": p})

        by_region.setdefault(area_code, {})[item_id] = {
            "category": category,
            "hasDaily": has_daily,
            "unit": ITEM_UNITS.get(item_id, ""),
            "priceYen": latest_price,
            "vsNormalPct": vs_normal,
            "signal": signal_from_vs_normal(vs_normal),
            "trend": trend_from_pct(mom_pct),
            "forecastPct": clamped_pct,
            "arrivalSurge": False,
            "asOf": latest_label,
            "history": history,
        }

    print(
        "ESTAT_RETAIL regions:",
        len(by_region),
        "chiba_cabbage:",
        {
            k: v
            for k, v in by_region.get("12", {}).get("cabbage", {}).items()
            if k != "history"
        },
    )
    return (latest_time or None), by_region
