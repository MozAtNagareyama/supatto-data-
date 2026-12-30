import datetime as dt
import io
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

ENECHO_PAGE = (
    "https://www.enecho.meti.go.jp"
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
    try:
        n = int(round(float(raw)))
    except ValueError:
        return None
    if 35000 <= n <= 60000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=n)).isoformat()
    return None


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_pref_rows(xlsx_bytes: bytes) -> list[dict[int, str]]:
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

        names = [
            el.attrib.get("name", "")
            for el in wb.iter()
            if local_tag(el.tag) == "sheet"
        ]
        print("ENECHO sheets:", names)
        chosen = ""
        for el in wb.iter():
            if local_tag(el.tag) != "sheet":
                continue
            if "都道府県" in el.attrib.get("name", ""):
                for k, v in el.attrib.items():
                    if k.endswith("}id") or k == "id":
                        chosen = targets.get(v, "")
                        break
                if chosen:
                    break
        if not chosen:
            return []
        if not chosen.startswith("xl/"):
            chosen = "xl/" + chosen

        ws = ET.fromstring(zf.read(chosen))
        out: list[dict[int, str]] = []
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
                        val = shared[int(ch.text)] if ctype == "s" else ch.text
                    elif tag == "is":
                        val = "".join(
                            t.text or ""
                            for t in ch.iter()
                            if local_tag(t.tag) == "t"
                        )
                if val.strip():
                    item[cidx] = val.strip()
            if item:
                out.append(item)
        return out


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

def fetch_enecho_fuel(
    pref_codes: dict[str, str],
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

    found = re.findall(
        r'href=["\']([^"\']*\.xlsx)["\']',
        page,
        flags=re.IGNORECASE,
    )
    if not found:
        print("ENECHO: no xlsx href")
        return None, {}

    xlsx_url = urllib.parse.urljoin(ENECHO_PAGE, found[0])
    print("ENECHO target:", xlsx_url)
    with urllib.request.urlopen(
        urllib.request.Request(xlsx_url, headers=hdr),
        timeout=20,
    ) as r:
        data = r.read()
    if data[:2] != b"PK":
        print("ENECHO non-zip:", xlsx_url, r.status, len(data))
        return None, {}

    rows = read_pref_rows(data)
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
    print("ENECHO regions:", len(result), "asOf:", as_of)
    print("ENECHO chiba:", result.get("12"))

    return as_of, result
