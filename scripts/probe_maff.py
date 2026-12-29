import os
from estat_retail import as_list, estat_get_json

WORDS = ("青果物卸売市場", "食肉流通", "食品価格動向")

def title_text(table: dict) -> str:
    title = table.get("TITLE", "")
    if isinstance(title, dict):
        return str(title.get("$", ""))
    return str(title)

def probe_maff_via_estat() -> None:
    app_id = os.environ.get("ESTAT_APP_ID", "").strip()
    if not app_id:
        print("MAFF_ESTAT: appId not set")
        return

    for word in WORDS:
        res = estat_get_json("getStatsList", {
            "appId": app_id,
            "lang": "J",
            "searchWord": word,
            "limit": "10",
        })
        tables = as_list(
            res.get("GET_STATS_LIST", {})
            .get("DATALIST_INF", {})
            .get("TABLE_INF")
        )
        tables.sort(key=lambda t: str(t.get("UPDATED_DATE", "")), reverse=True)
        print("MAFF_ESTAT:", word, "hits:", len(tables))
        for t in tables[:4]:
            print(
                "MAFF_ESTAT_TBL:",
                t.get("@id"),
                t.get("UPDATED_DATE"),
                title_text(t)[:65],
            )
