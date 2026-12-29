import os
from estat_retail import as_list, estat_get_json

SEARCH_WORDS = ("旬別", "上旬", "生鮮食料品")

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

    seen: dict[str, dict] = {}
    for word in SEARCH_WORDS:
        res = estat_get_json("getStatsList", {
            "appId": app_id,
            "lang": "J",
            "statsCode": "00200571",
            "searchWord": word,
            "limit": "30",
        })
        tables = as_list(
            res.get("GET_STATS_LIST", {})
            .get("DATALIST_INF", {})
            .get("TABLE_INF")
        )
        print("ESTAT_JUN search:", word, "hits:", len(tables))
        for t in tables:
            tid = str(t.get("@id", ""))
            if tid and tid not in seen:
                seen[tid] = t

    ranked = sorted(
        seen.values(),
        key=lambda t: (
            1 if any(k in title_text(t) for k in ("旬", "上旬", "中旬")) else 0,
            str(t.get("UPDATED_DATE", "")),
        ),
        reverse=True,
    )

    for t in ranked[:15]:
        print(
            "ESTAT_JUN_CAND:",
            t.get("@id"),
            t.get("UPDATED_DATE"),
            title_text(t)[:70],
        )

    if ranked:
        top_id = str(ranked[0].get("@id", ""))
        meta_res = estat_get_json("getMetaInfo", {
            "appId": app_id,
            "lang": "J",
            "statsDataId": top_id,
        })
        meta_inf = meta_res.get("GET_META_INFO", {}).get("METADATA_INF", {})
        class_objs = as_list(meta_inf.get("CLASS_INF", {}).get("CLASS_OBJ"))
        for cobj in class_objs:
            cid = str(cobj.get("@id", ""))
            cname = str(cobj.get("@name", ""))
            classes = as_list(cobj.get("CLASS"))
            sample = [str(c.get("@name", "")) for c in classes[:4]]
            print("ESTAT_JUN_CLS:", cid, cname, len(classes), sample)

    return ranked
