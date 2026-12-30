import datetime as dt
import io
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

ENECHO_HOST = ".".join(["www", "enecho", "meti", "go", "jp"])
ENECHO_PAGE = (
    f"https://{ENECHO_HOST}"
    "/statistics/petroleum_and_lpgas/pl007/results.html"
)


def normalize_pref(text: str, pref_codes: dict[str, str]) -> str:
    s = re.sub(r"[\s\u30000-9０-９\.．・※＊\(\)（）]+", "", text or "")
    if not s:
        return ""
    if "全国" in s:
        return "00"
    if s in pref_codes:
        return pref_codes[s]
    for suffix in ("都", "府", "県"):
        if (s + suffix) in pref_codes:
            return pref_codes[s + suffix]
    for label, code in pref_codes.items():
        if code == "00":
            continue
        short = label[:-1] if label != "北海道" else "北海道"
        if short and s.startswith(short):
            return code
    return ""


def fuel_trend(diff_per_liter: float) -> str:
    if diff_per_liter >= 2.0:
        return "up"
    if diff_per_liter >= 0.5:
        return "up_slight"
    if diff_per_liter <= -2.0:
        return "down"
    if diff_per_liter <= -0.5:
        return "down_slight"
    return "flat"


def col_index(cell_ref: str) -> int:
    idx = 0
    for ch in cell_ref:
        if ch.isalpha():
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def serial_to_iso(raw: str) -> str | None:
    s = (raw or "").strip()
    m = re.fullmatch(r"(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})日?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1985 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    try:
        n = int(round(float(s)))
    except ValueError:
        return None
    if 32000 <= n <= 60000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=n)).isoformat()
    return None


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_workbook_sheets(
    xlsx_bytes: bytes,
) -> list[tuple[str, list[dict[int, str]]]]:
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.iter():
                if local_tag(si.tag) == "si":
                    parts = [
                        t.text or ""
                        for t in si.iter()
                        if local_tag(t.tag) == "t"
                    ]
                    shared.append("".join(parts))

        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        targets = {
            r.attrib["Id"]: r.attrib["Target"].lstrip("/")
            for r in rels
            if "Id" in r.attrib and "Target" in r.attrib
        }

        sheets: list[tuple[str, list[dict[int, str]]]] = []
        for el in wb.iter():
            if local_tag(el.tag) != "sheet":
                continue
            sheet_name = el.attrib.get("name", "")
            target = ""
            for k, v in el.attrib.items():
                if k.endswith("}id") or k == "id":
                    target = targets.get(v, "")
                    break
            if not target:
                continue
            if not target.startswith("xl/"):
                target = "xl/" + target
            if target not in zf.namelist():
                continue

            ws = ET.fromstring(zf.read(target))
            rows: list[dict[int, str]] = []
            for row in ws.iter():
                if local_tag(row.tag) != "row":
                    continue
                item: dict[int, str] = {}
                for cell in row:
                    if local_tag(cell.tag) != "c":
                        continue
                    ref = cell.attrib.get("r", "")
                    cidx = col_index(ref) if ref else len(item)
                    ctype = cell.attrib.get("t", "")
                    val = ""
                    for ch in cell:
                        tag = local_tag(ch.tag)
                        if tag == "v" and ch.text:
                            val = (
                                shared[int(ch.text)]
                                if ctype == "s"
                                else ch.text
                            )
                        elif tag == "is":
                            val = "".join(
                                t.text or ""
                                for t in ch.iter()
                                if local_tag(t.tag) == "t"
                            )
                    if val.strip():
                        item[cidx] = val.strip()
                if item:
                    rows.append(item)
            sheets.append((sheet_name, rows))
        return sheets

def detect_fuel_id(text: str) -> str | None:
    s = re.sub(r"\s+", "", text or "")
    if "ハイオク" in s:
        return "high_octane"
    if "レギュラー" in s:
        return "regular_gas"
    if "軽油" in s:
        return "diesel"
    if "灯油" in s:
        return "kerosene"
    return None


def make_item(
    prev_v: float,
    curr_v: float,
    div_l: float,
    cat: str,
    as_of: str,
    unit: str,
) -> dict:
    diff_l = round((curr_v - prev_v) / div_l, 2)
    return {
        "category": cat,
        "hasDaily": False,
        "unit": unit,
        "priceYen": round(curr_v, 1),
        "diffPerLiterYen": diff_l,
        "signal": "normal",
        "trend": fuel_trend(diff_l),
        "forecastPct": None,
        "arrivalSurge": False,
        "asOf": as_of,
    }


def extract_weekly_history(
    xlsx_bytes: bytes,
    pref_codes: dict[str, str],
) -> dict[str, dict[str, dict[str, tuple[str, float]]]]:
    history_map: dict[str, dict[str, dict[str, tuple[str, float]]]] = {}
    sheets = read_workbook_sheets(xlsx_bytes)
    print("ENECHO weekly sheets:", [name for name, _ in sheets])

    for sheet_name, rows in sheets:
        if len(rows) < 5:
            continue
        sheet_fuel = detect_fuel_id(sheet_name)
        header_text = " ".join(v for r in rows[:8] for v in r.values())
        default_fuel = sheet_fuel or detect_fuel_id(header_text)

        col_targets: dict[int, tuple[str, str]] = {}
        for r in rows[:12]:
            for col, text in r.items():
                fuel_id = detect_fuel_id(text) or default_fuel
                pref = normalize_pref(text, pref_codes)
                if fuel_id and pref:
                    col_targets[col] = (pref, fuel_id)
                elif fuel_id and not pref and col not in col_targets:
                    col_targets[col] = ("00", fuel_id)

        if not col_targets:
            continue

        for r in rows:
            iso = None
            date_col = None
            for col in sorted(r.keys())[:4]:
                cand = serial_to_iso(r[col])
                if cand:
                    iso = cand
                    date_col = col
                    break
            if not iso or date_col is None:
                continue
            ym = iso[:7]
            for col, (code, fuel_id) in col_targets.items():
                if col == date_col or col not in r:
                    continue
                try:
                    val = round(float(r[col].replace(",", "")), 1)
                except ValueError:
                    continue
                if fuel_id == "kerosene":
                    if not (300.0 <= val <= 8000.0):
                        continue
                else:
                    if not (50.0 <= val <= 500.0):
                        continue
                bucket = (
                    history_map.setdefault(code, {})
                    .setdefault(fuel_id, {})
                )
                prev = bucket.get(ym)
                if prev is None or iso >= prev[0]:
                    bucket[ym] = (iso, val)

    return history_map

def fetch_enecho_fuel(
    pref_codes: dict[str, str],
    history_limit: int = 36,
) -> tuple[str | None, dict[str, dict[str, dict]]]:
    hdr = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
        "Referer": ENECHO_PAGE,
    }
    req = urllib.request.Request(ENECHO_PAGE, headers=hdr)
    with urllib.request.urlopen(req, timeout=20) as resp:
        page = resp.read().decode("utf-8", errors="ignore")

    found = list(
        dict.fromkeys(
            re.findall(
                r'href=["\']([^"\']*\.xlsx)["\']',
                page,
                flags=re.IGNORECASE,
            )
        )
    )
    if not found:
        print("ENECHO: no xlsx href")
        return None, {}

    latest_url = urllib.parse.urljoin(ENECHO_PAGE, found[0])
    print("ENECHO target:", latest_url)
    with urllib.request.urlopen(
        urllib.request.Request(latest_url, headers=hdr),
        timeout=20,
    ) as r:
        data = r.read()
    if data[:2] != b"PK":
        print("ENECHO non-zip:", latest_url, len(data))
        return None, {}

    sheets = read_workbook_sheets(data)
    print("ENECHO sheets:", [name for name, _ in sheets])
    rows: list[dict[int, str]] = []
    for name, s_rows in sheets:
        if "都道府県" in name:
            rows = s_rows
            break
    if not rows:
        print("ENECHO: empty rows")
        return None, {}

    as_of = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    for r in rows[:12]:
        dates = [serial_to_iso(v) for v in r.values() if serial_to_iso(v)]
        if dates:
            as_of = max(dates)

    result: dict[str, dict[str, dict]] = {}
    for r in rows:
        label_col = None
        code = ""
        for col in sorted(r.keys()):
            cand = normalize_pref(r.get(col, ""), pref_codes)
            if cand:
                label_col = col
                code = cand
                break
        if label_col is None or not code:
            continue
        nums: list[float] = []
        for col in sorted(r.keys()):
            if col <= label_col:
                continue
            try:
                nums.append(float(r[col].replace(",", "")))
            except ValueError:
                continue
        if len(nums) < 8:
            continue
        result[code] = {
            "high_octane": make_item(nums[0], nums[1], 1.0, "fuel", as_of, "1L"),
            "regular_gas": make_item(nums[2], nums[3], 1.0, "fuel", as_of, "1L"),
            "diesel": make_item(nums[4], nums[5], 1.0, "fuel", as_of, "1L"),
            "kerosene": make_item(nums[6], nums[7], 18.0, "kerosene", as_of, "18L"),
        }

    history_map: dict[str, dict[str, dict[str, tuple[str, float]]]] = {}
    for href in found[1:3]:
        hist_url = urllib.parse.urljoin(ENECHO_PAGE, href)
        try:
            with urllib.request.urlopen(
                urllib.request.Request(hist_url, headers=hdr),
                timeout=30,
            ) as hr:
                hdata = hr.read()
            if hdata[:2] == b"PK":
                print("ENECHO weekly target:", hist_url, "bytes:", len(hdata))
                history_map = extract_weekly_history(hdata, pref_codes)
                if history_map:
                    break
        except Exception as exc:
            print("ENECHO weekly skipped:", hist_url, exc)

    curr_ym = as_of[:7]
    curr_mm = curr_ym[5:7]
    curr_yyyy = curr_ym[:4]
    for code, items in result.items():
        for item_id, item_obj in items.items():
            month_bucket = dict(
                history_map.get(code, {}).get(item_id)
                or history_map.get("00", {}).get(item_id)
                or {}
            )
            curr_price = item_obj.get("priceYen")
            if curr_price is not None:
                month_bucket[curr_ym] = (as_of, curr_price)
            hist_list = [
                {"date": ym, "priceYen": month_bucket[ym][1]}
                for ym in sorted(month_bucket.keys())[-history_limit:]
            ]
            item_obj["history"] = hist_list

            # 過去年の同月平均に対する比（estat_retail.py と同じ定義）
            same_month_past = [
                p["priceYen"]
                for p in hist_list
                if p["date"][5:7] == curr_mm and p["date"][:4] < curr_yyyy
            ]
            if curr_price is not None and same_month_past:
                normal_avg = sum(same_month_past) / len(same_month_past)
                if normal_avg > 0:
                    item_obj["vsNormalPct"] = round(
                        ((curr_price - normal_avg) / normal_avg) * 100.0,
                        1,
                    )

            # 直近の前月比を -25.0〜+25.0 に収めて設定
            if len(hist_list) >= 2 and hist_list[-2]["priceYen"] > 0:
                mom = (
                    (hist_list[-1]["priceYen"] - hist_list[-2]["priceYen"])
                    / hist_list[-2]["priceYen"]
                ) * 100.0
                item_obj["forecastPct"] = round(max(-25.0, min(25.0, mom)), 1)

    print(
        "ENECHO regions:",
        len(result),
        "asOf:",
        as_of,
        "chiba_history_len:",
        len(result.get("12", {}).get("regular_gas", {}).get("history", [])),
    )
    return as_of, result
