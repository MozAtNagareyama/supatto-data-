import datetime as dt
import json
from pathlib import Path
import sys

EXPECTED_ITEMS = [
    "cabbage", "onion", "carrot", "potato", "tomato",
    "cucumber", "lettuce", "chinese_cabbage", "daikon", "green_onion",
    "beef_domestic", "beef_imported", "pork_domestic", "pork_imported",
    "chicken_thigh", "chicken_breast",
    "salmon", "mackerel", "tuna", "horse_mackerel",
    "rice", "egg",
    "regular_gas", "high_octane", "diesel", "kerosene",
]


def parse_iso_date(raw: str | None) -> dt.date | None:
    if not raw or len(raw) < 10:
        return None
    try:
        return dt.date.fromisoformat(raw[:10])
    except ValueError:
        return None


def main() -> int:
    public_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public")
    meta_path = public_dir / "meta.json"
    chiba_path = public_dir / "regions" / "12.json"
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    errors: list[str] = []

    if not meta_path.exists():
        print(f"meta.json が見つかりません: {meta_path}")
        return 1
    if not chiba_path.exists():
        print(f"regions/12.json が見つかりません: {chiba_path}")
        return 1

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    region = json.loads(chiba_path.read_text(encoding="utf-8"))

    fx = meta.get("fxUsdJpy") or {}
    if fx.get("rate") is None:
        errors.append("fxUsdJpy.rate が null です")
    fx_date = parse_iso_date(fx.get("asOf"))
    if fx_date is None or (today - fx_date).days > 14:
        errors.append(f"fxUsdJpy.asOf が古いまたは不正です: {fx.get('asOf')}")

    sources = meta.get("sourcesAsOf") or {}
    for key, max_age in (("vegetableWeekly", 21), ("fuelWeekly", 21)):
        d = parse_iso_date(sources.get(key))
        if d is None or (today - d).days > max_age:
            errors.append(
                f"sourcesAsOf.{key} が {max_age} 日以上更新されていません: {sources.get(key)}"
            )

    items = region.get("items") or {}
    for item_id in EXPECTED_ITEMS:
        obj = items.get(item_id)
        if not isinstance(obj, dict):
            errors.append(f"品目欠落: {item_id}")
            continue
        if obj.get("priceYen") is None:
            errors.append(f"priceYen が null: {item_id}")
        if not obj.get("unit"):
            errors.append(f"unit が空: {item_id}")
        hist = obj.get("history") or []
        if len(hist) < 2:
            errors.append(f"history が 2 件未満 ({len(hist)}件): {item_id}")

    if errors:
        for line in errors:
            print(f"- {line}")
        return 1

    print(f"OK: {len(EXPECTED_ITEMS)} items and meta.json verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
