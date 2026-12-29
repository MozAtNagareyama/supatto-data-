import datetime as dt
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request

MARKET_BASE = (
    "https://"
    + "www.shijou.metro."
    + "tokyo.lg.jp"
    + "/torihiki/week/"
)

VEG_MAP = [
    ("daikon", ("だいこん",)),
    ("carrot", ("にんじん",)),
    ("cabbage", ("キャベツ",)),
    ("lettuce", ("レタス",)),
    ("chinese_cabbage", ("はくさい",)),
    ("green_onion", ("ねぎ",)),
    ("cucumber", ("きゅうり",)),
    ("tomato", ("トマト",)),
    ("potato", ("じゃがいも",)),
    ("onion", ("たまねぎ",)),
]

FISH_MAP = [
    ("tuna", ("マグロ",)),
    ("horse_mackerel", ("アジ",)),
    ("mackerel", ("サバ",)),
    ("salmon", ("塩サケ", "サケ")),
]

KANTO_CODES = {"08", "09", "10", "11", "12", "13", "19"}


def market_label_for_region(region_code: str) -> str:
    if region_code in KANTO_CODES:
        return "東京（大田・豊洲）"
    return "全国指標（東京・大田／豊洲）"


def trend_from_pct(pct: float) -> str:
    if pct >= 5.0:
        return "up"
    if pct >= 1.5:
        return "up_slight"
    if pct <= -5.0:
        return "down"
    if pct <= -1.5:
        return "down_slight"
    return "flat"


def fetch_bytes(url: str, referer: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
            "Referer": referer,
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read()


def pdf_to_layout_text(pdf_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
        tmp.write(pdf_bytes)
        tmp.flush()
        res = subprocess.run(
            ["pdftotext", "-layout", tmp.name, "-"],
            capture_output=True,
            check=True,
        )
    return res.stdout.decode("utf-8", errors="ignore")


def pick_latest_week_url(page_html: str, page_url: str, prefer_simple: bool) -> tuple[str, str]:
    pattern = re.compile(
        r"(20\d{2})年|【(通常版|簡易版)】|href=[\"']([^\"']*/documents/d/shijou/[^\"']+)[\"'][^>]*>(.*?)</a>",
        flags=re.S,
    )
    cur_year = 0
    cur_mode = ""
    candidates: list[tuple[int, int, int, int, str, str]] = []
    seq = 0
    for m in pattern.finditer(page_html):
        if m.group(1):
            cur_year = int(m.group(1))
            cur_mode = ""
            continue
        if m.group(2):
            cur_mode = m.group(2)
            continue
        href = m.group(3)
        raw_label = re.sub(r"<[^>]+>", "", m.group(4) or "")
        label = re.sub(r"[\s\u3000]+", "", raw_label)
        wm = re.search(r"第(\d+)週", label)
        if not wm or cur_year < 2020:
            continue
        week_no = int(wm.group(1))
        mode_score = 1 if (prefer_simple and cur_mode == "簡易版") else 0
        seq += 1
        full_url = urllib.parse.urljoin(page_url, href)
        tag = f"{cur_year}年 第{week_no}週"
        candidates.append((cur_year, mode_score, seq, week_no, full_url, tag))

    if not candidates:
        return "", ""

    if prefer_simple and any(c[1] == 1 for c in candidates):
        candidates = [c for c in candidates if c[1] == 1]

    max_year = max(c[0] for c in candidates)
    same_year = [c for c in candidates if c[0] == max_year]
    best = same_year[-1]
    return best[4], best[5]


def parse_veg_simple_text(text: str, as_of: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for line in text.splitlines():
        compact = re.sub(r"[\s\u3000]+", " ", line).strip()
        if not compact:
            continue
        for item_id, aliases in VEG_MAP:
            if item_id in out:
                continue
            if not any(compact.startswith(a) for a in aliases):
                continue
            nums = [int(x) for x in re.findall(r"\b(\d{2,3})\b", compact)]
            valid = [n for n in nums if 30 <= n <= 400]
            if not valid:
                continue
            price_idx = valid[0]
            arrival_idx = valid[1] if len(valid) >= 2 else None
            pct = round(float(price_idx - 100), 2)
            out[item_id] = {
                "trend": trend_from_pct(pct),
                "forecastPct": round(max(-25.0, min(25.0, pct)), 2),
                "arrivalSurge": bool(arrival_idx is not None and arrival_idx >= 120),
                "weeklyAsOf": as_of,
            }
    return out


def parse_fish_text(text: str, as_of: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        normalized = re.sub(r"[\s\u3000]+", "", line)
        matched_id = ""
        for item_id, aliases in FISH_MAP:
            if item_id in out:
                continue
            if any(normalized.startswith(a) for a in aliases):
                matched_id = item_id
                break
        if not matched_id:
            continue

        block = " ".join(lines[i : i + 2])
        tokens = re.findall(r"\b(\d+(?:\.\d+)?)\b", block)
        ints = [int(t) for t in tokens if "." not in t and 20 <= int(t) <= 500]
        if not ints:
            continue
        arrival_idx = ints[0]
        price_idx = ints[-1] if len(ints) >= 2 else None
        if price_idx is None:
            continue
        pct = round(float(price_idx - 100), 2)
        out[matched_id] = {
            "trend": trend_from_pct(pct),
            "forecastPct": None,
            "arrivalSurge": bool(arrival_idx >= 120),
            "weeklyAsOf": as_of,
        }
    return out


def fetch_tokyo_market_weekly() -> tuple[str | None, dict[str, dict]]:
    merged: dict[str, dict] = {}
    tags: list[str] = []

    for kind, prefer_simple, parser in (
        ("yasai", True, parse_veg_simple_text),
        ("suisan", False, parse_fish_text),
    ):
        page_url = MARKET_BASE + kind
        html = fetch_bytes(page_url, page_url).decode("utf-8", errors="ignore")
        pdf_url, week_tag = pick_latest_week_url(html, page_url, prefer_simple)
        if not pdf_url:
            print(f"TOKYO_MKT {kind}: no pdf link")
            continue
        pdf_bytes = fetch_bytes(pdf_url, page_url)
        if pdf_bytes[:4] != b"%PDF":
            print(f"TOKYO_MKT {kind}: non-pdf len={len(pdf_bytes)}")
            continue
        text = pdf_to_layout_text(pdf_bytes)
        parsed = parser(text, week_tag)
        print(f"TOKYO_MKT {kind}: {week_tag} items={len(parsed)} url={pdf_url}")
        merged.update(parsed)
        if week_tag:
            tags.append(week_tag)

    as_of = tags[0] if tags else dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    print("TOKYO_MKT total:", len(merged), "cabbage:", merged.get("cabbage"), "salmon:", merged.get("salmon"))
    return (as_of if merged else None), merged
