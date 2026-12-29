import os
from estat_retail import as_list, estat_get_json

def title_text(table: dict) -> str:
    title = table.get("TITLE", "")
    if isinstance(title, dict):
        return str(title.get("$", ""))
    return str(title)

def probe_estat_junbetsu() -> list[dict]:
    app_id = os.environ.get("ESTAT_APP_ID", "").strip()
    if not app_id:
        print("ESTAT_JUN: appId not set")
        return []

    all_res = estat_get_json("getStatsList", {
        "appId": app_id,
        "lang": "J",
        "statsCode": "00200571",
        "limit": "50",
    })
    all_tables = as_list(
        all_res.get("GET_STATS_LIST", {})
        .get("DATALIST_INF", {})
        .get("TABLE_INF")
    )
    print("ESTAT_00200571 total:", len(all_tables))
    for t in all_tables:
        print("ESTAT_TBL:", t.get("@id"), t.get("UPDATED_DATE"), title_text(t)[:70])

    cpi_res = estat_get_json("getStatsList", {
        "appId": app_id,
        "lang": "J",
        "statsCode": "00200573",
        "searchWord": "旬",
        "limit": "20",
    })
    cpi_tables = as_list(
        cpi_res.get("GET_STATS_LIST", {})
        .get("DATALIST_INF", {})
        .get("TABLE_INF")
    )
    print("ESTAT_00200573 jun hits:", len(cpi_tables))
    for t in cpi_tables[:10]:
        print("ESTAT_CPI_JUN:", t.get("@id"), t.get("UPDATED_DATE"), title_text(t)[:70])

    return all_tables
