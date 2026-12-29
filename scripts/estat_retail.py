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

    req_params = {
        "appId": app_id,
        "lang": "J",
        "statsDataId": stats_id,
        "cdTime": ",".join(time_codes[-3:]),
        "limit": "10000",
    }
    if item_param_key:
        req_params[to_cd_param(item_param_key)] = ",".join(matched_item_codes[:80])
    if area_param_key and matched_area_codes:
        req_params[to_cd_param(area_param_key)] = ",".join(matched_area_codes[:60])

    data_res = estat_get_json("getStatsData", req_params)
    stat_data = data_res.get("GET_STATS_DATA", {}).get("STATISTICAL_DATA", {})
    values = as_list(stat_data.get("DATA_INF", {}).get("VALUE"))
    print("ESTAT_RETAIL values:", len(values))

    latest_by_key: dict[tuple[str, str], tuple[str, dict]] = {}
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
            key = (area_code, item_id)
            prev = latest_by_key.get(key)
            if prev is None or time_code >= prev[0]:
                latest_by_key[key] = (time_code, {
                    "category": category,
                    "hasDaily": has_daily,
                    "priceYen": round(num * factor, 1) if factor != 1.0 else round(num),
                    "signal": "normal",
                    "trend": "flat",
                    "forecastPct": 0.0 if has_daily else None,
                    "arrivalSurge": False,
                    "asOf": time_label or time_code,
                })

    by_region: dict[str, dict[str, dict]] = {}
    for (area_code, item_id), (_, entry) in latest_by_key.items():
        by_region.setdefault(area_code, {})[item_id] = entry

    print("ESTAT_RETAIL regions:", len(by_region), "chiba_items:", len(by_region.get("12", {})))
    return (latest_time or None), by_region
