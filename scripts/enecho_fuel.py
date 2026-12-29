import datetime as dt
import io
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

ENECHO_PAGE = (
    "https://"
    + "www.enecho"
    + ".meti.go.jp"
    + "/statistics/petroleum_and_lpgas/pl007/results.html"
)
MAIN_NS = (
    "http://"
    + "schemas.open"
    + "xmlformats.org"
    + "/spreadsheetml/2006/main"
)
REL_NS = (
    "http://"
    + "schemas.open"
    + "xmlformats.org"
    + "/officeDocument/2006/relationships"
)

def normalize_pref(text: str, pref_codes: dict[str, str]) -> str:
    s = re.sub(r"\s+", "", text or "")
    if s in ("全国", "全国平均"):
        return "00"
    if s in pref_codes:
        return pref_codes[s]
    for suffix in ("都", "府", "県"):
        if (s + suffix) in pref_codes:
            return pref_codes[s + suffix]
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


def read_pref_rows(xlsx_bytes: bytes) -> list[dict[int, str]]:
    ns = {"m": MAIN_NS}
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall("m:si", ns):
                parts = [t.text or "" for t in si.iterfind(".//m:t", ns)]
                shared.append("".join(parts))

        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        targets = {r.attrib["Id"]: r.attrib["Target"].lstrip("/") for r in rels}

        chosen = ""
        print("ENECHO sheets:", [sh.attrib.get("name", "") for sh in wb.findall(".//m:sheet", ns)])
        for sh in wb.findall(".//m:sheet", ns):
            if "都道府県" in sh.attrib.get("name", ""):
                rid = sh.attrib.get("{" + REL_NS + "}id", "")
                chosen = targets.get(rid, "")
                break
        if not chosen:
            return []
        if not chosen.startswith("xl/"):
            chosen = "xl/" + chosen

        ws = ET.fromstring(zf.read(chosen))
        out: list[dict[int, str]] = []
        for row in ws.findall(".//m:sheetData/m:row", ns):
            item: dict[int, str] = {}
            for cell in row.findall("m:c", ns):
                ref = cell.attrib.get("r", "")
                cidx = col_index(ref) if ref else len(item)
                ctype = cell.attrib.get("t", "")
                vel = cell.find("m:v", ns)
                if ctype == "s" and vel is not None and vel.text:
                    item[cidx] = shared[int(vel.text)].strip()
                elif vel is not None and vel.text:
                    item[cidx] = vel.text.strip()
            if item:
                out.append(item)
        return out


def make_item(prev_v: float, curr_v: float, div_l: float, cat: str, as_of: str) -> dict:
    diff_l = round((curr_v - prev_v) / div_l, 2)
    return {
        "category": cat,
        "hasDaily": False,
        "priceYen": round(curr_v, 1),
        "diffPerLiterYen": diff_l,
        "signal": "normal",
        "trend": fuel_trend(diff_l),
        "forecastPct": None,
        "arrivalSurge": False,
        "asOf": as_of,
    }


def fetch_enecho_fuel(pref_codes: dict[str, str]) -> tuple[str | None, dict[str, dict[str, dict]]]:
    hdr = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
        "Referer": ENECHO_PAGE,
    }
    req = urllib.request.Request(ENECHO_PAGE, headers=hdr)
    with urllib.request.urlopen(req, timeout=20) as resp:
        page = resp.read().decode("utf-8", errors="ignore")

    page_norm = page.translate(
        str.maketrans("０１２３４５６７８９", "0123456789")
    )
    candidates: list[tuple[str, str]] = []
    for m in re.finditer(
        r"([A-Za-z0-9_./-]*(\d{6})\.xlsx)",
        page_norm,
        flags=re.IGNORECASE,
    ):
        candidates.append((m.group(2), urllib.parse.urljoin(ENECHO_PAGE, m.group(1))))

    base_dir = ENECHO_PAGE.rsplit("/", 1)[0] + "/xlsx/"
    today_jst = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    for offset in range(0, 21):
        d = today_jst - dt.timedelta(days=offset)
        stamp = d.strftime("%y%m%d")
        candidates.append((stamp, base_dir + stamp + ".xlsx"))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    seen_urls: set[str] = set()
    xlsx_bytes = None
    yymmdd = ""
    xlsx_url = ""
    for stamp, url in candidates:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        try:
            req_try = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req_try, timeout=15) as r_try:
                data = r_try.read()
                if data[:4] != b"PK\x03\x04":
                    continue
                xlsx_bytes = data
                yymmdd = stamp
                xlsx_url = url
                break
        except Exception:
            continue

    if not xlsx_bytes:
        print("ENECHO: no reachable xlsx")
        return None, {}
    print("ENECHO url:", xlsx_url)
    rows = read_pref_rows(xlsx_bytes)

    req_x = urllib.request.Request(xlsx_url, headers=hdr)
    with urllib.request.urlopen(req_x, timeout=25) as resp:
        rows = read_pref_rows(resp.read())
    if not rows:
        print("ENECHO: empty rows")
        return None, {}

    as_of = "20" + yymmdd[0:2] + "-" + yymmdd[2:4] + "-" + yymmdd[4:6]
    for r in rows[:12]:
        dates = [serial_to_iso(v) for v in r.values() if serial_to_iso(v)]
        if dates:
            as_of = max(dates)
            
    print("ENECHO sample:", rows[:6])
    result: dict[str, dict[str, dict]] = {}
    for r in rows:
        first_col = min(r.keys())
        code = normalize_pref(r.get(first_col, ""), pref_codes)
        if not code:
            continue
        nums: list[float] = []
        for col in sorted(r.keys()):
            if col <= first_col:
                continue
            try:
                nums.append(float(r[col].replace(",", "")))
            except ValueError:
                continue
        if len(nums) < 8:
            continue
        result[code] = {
            "high_octane": make_item(nums[0], nums[1], 1.0, "fuel", as_of),
            "regular_gas": make_item(nums[2], nums[3], 1.0, "fuel", as_of),
            "diesel": make_item(nums[4], nums[5], 1.0, "fuel", as_of),
            "kerosene": make_item(nums[6], nums[7], 18.0, "kerosene", as_of),
        }
    print("ENECHO regions:", len(result), "asOf:", as_of)
    return as_of, result
