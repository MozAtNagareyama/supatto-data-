import datetime as dt
import io
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import subprocess

MAFF_VEG_PAGE = (
    "https://"
    + "www."
    + "maff.go.jp"
    + "/j/zyukyu/sodan/kouri/yasai.html"
)

VEG_SPECS = [
    ("cabbage", ("キャベツ",), 1.0),
    ("onion", ("たまねぎ", "玉ねぎ"), 0.2),
    ("carrot", ("にんじん", "人参"), 0.15),
    ("potato", ("ばれいしょ", "じゃがいも"), 0.15),
    ("tomato", ("トマト",), 0.15),
    ("cucumber", ("きゅうり",), 0.1),
    ("lettuce", ("レタス",), 0.3),
    ("chinese_cabbage", ("はくさい", "白菜"), 0.5),
    ("daikon", ("だいこん", "大根"), 1.0),
    ("green_onion", ("ねぎ", "長ねぎ", "白ねぎ"), 0.3),
]

def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]

def col_index(cell_ref: str) -> int:
    idx = 0
    for ch in cell_ref:
        if ch.isalpha():
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1

def signal_from_vs_normal(pct: float | None) -> str:
    if pct is None:
        return "normal"
    if pct <= -10.0:
        return "bargain"
    if pct >= 10.0:
        return "high"
    return "normal"

def read_all_sheets(xlsx_bytes: bytes) -> list[tuple[str, list[dict[int, str]]]]:
    result: list[tuple[str, list[dict[int, str]]]] = []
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

        for el in wb.iter():
            if local_tag(el.tag) != "sheet":
                continue
            name = el.attrib.get("name", "")
            chosen = ""
            for k, v in el.attrib.items():
                if k.endswith("}id") or k == "id":
                    chosen = targets.get(v, "")
                    break
            if not chosen:
                continue
            if not chosen.startswith("xl/"):
                chosen = "xl/" + chosen
            if chosen not in zf.namelist():
                continue

            ws = ET.fromstring(zf.read(chosen))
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
                    rows.append(item)
            result.append((name, rows))
    return result

def match_veg_spec(text: str):
    cleaned = re.sub(r"[\s\u3000・（）\(\)]+", "", text or "")
    for item_id, aliases, factor in VEG_SPECS:
        for alias in aliases:
            if alias in cleaned:
                return item_id, factor
    return None

def parse_veg_rows(
    sheets: list[tuple[str, list[dict[int, str]]]],
    as_of: str,
) -> dict[str, dict]:
    parsed: dict[str, dict] = {}
    for _, rows in sheets:
        for r in rows:
            matched = None
            label_col = -1
            for col in sorted(r.keys()):
                spec = match_veg_spec(r[col])
                if spec is not None:
                    matched = spec
                    label_col = col
                    break
            if matched is None:
                continue
            item_id, factor = matched
            if item_id in parsed:
                continue
            nums: list[float] = []
            for col in sorted(r.keys()):
                if col <= label_col:
                    continue
                raw = r[col].replace(",", "").replace("%", "").replace("％", "")
                try:
                    nums.append(float(raw))
                except ValueError:
                    continue
            kg_price = next((n for n in nums if 100.0 <= n <= 5000.0), None)
            if kg_price is None:
                continue
            ratio = next((n for n in nums if 40.0 <= n <= 250.0 and n != kg_price), None)
            vs_normal = round(ratio - 100.0, 1) if ratio is not None else None
            parsed[item_id] = {
                "category": "vegetable",
                "hasDaily": True,
                "priceYen": round(kg_price * factor),
                "vsNormalPct": vs_normal,
                "signal": signal_from_vs_normal(vs_normal),
                "asOf": as_of,
            }
    return parsed

def http_get_bytes(url: str, referer: str) -> bytes:
    cmd = [
        "curl",
        "-fsSL",
        "--max-time",
        "25",
        "-H",
        (
            "User-Agent: Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "-H",
        "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "-H",
        "Accept-Language: ja,en-US;q=0.9,en;q=0.8",
        "-H",
        "Referer: " + referer,
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, check=True)
    return res.stdout

def fetch_maff_veg_weekly() -> tuple[str | None, dict[str, dict]]:
    page = http_get_bytes(MAFF_VEG_PAGE, MAFF_VEG_PAGE).decode(
        "utf-8",
        errors="ignore",
    )
    found = re.findall(
        r'href=["\']([^"\']*\.xlsx)["\']',
        page,
        flags=re.IGNORECASE,
    )
    if not found:
        print("MAFF_VEG: no xlsx href")
        return None, {}

    xlsx_url = urllib.parse.urljoin(MAFF_VEG_PAGE, found[0])
    print("MAFF_VEG target:", xlsx_url)
    data = http_get_bytes(xlsx_url, MAFF_VEG_PAGE)
    if data[:2] != b"PK":
        print("MAFF_VEG non-zip:", xlsx_url, len(data))
        return None, {}

    sheets = read_all_sheets(data)
    print("MAFF_VEG sheets:", [name for name, _ in sheets])
    as_of = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    parsed = parse_veg_rows(sheets, as_of)
    print("MAFF_VEG count:", len(parsed), "cabbage:", parsed.get("cabbage"))
    return as_of, parsed
