"""Read-only reconciliation between the supplier SKU count and actual stock matches."""
import asyncio
import json
import re

import httpx

import active_ebay
import ebay


def reconciliation(active, rows, matched, label):
    included = {m["item_id"] for m in matched}
    coded = {}
    for item in active:
        key = label.fullmatch((item.get("sku") or "").strip())
        if key and key[1] in rows and item.get("item_id"):
            coded[item["item_id"]] = (item, key[1])
    missing = {key: pair for key, pair in coded.items() if key not in included}
    return missing, sorted(included - coded.keys())


def _plain(value, limit=90):
    # Only public product fields. No raw eBay responses, URLs, credentials or customer data.
    value = str(value or "")
    if re.search(r"@|://|[?&]|password|token|secret|€|\bEUR\b", value, re.I):
        return ""
    return " ".join(value.split())[:limit]


def identifiers(item):
    codes = set()
    parts = set()
    for path in ("ProductListingDetails/EAN", "ProductListingDetails/UPC"):
        codes.update(n.text for n in item.findall(path))
    parts.add(item.findtext("ProductListingDetails/BrandMPN/MPN"))
    for pair in item.findall("ItemSpecifics/NameValueList"):
        name = pair.findtext("Name","").strip().upper()
        if name in {"EAN","UPC","GTIN"}:
            codes.update(n.text for n in pair.findall("Value"))
        if name in {"MPN","MODELLO","CODICE PRODUTTORE","MODEL"}:
            parts.update(n.text for n in pair.findall("Value"))
    return (sorted({c.zfill(14) for c in codes if c and re.fullmatch(r"\d{8}|\d{12,14}",c) and int(c)}),
            sorted({_plain(p, 40) for p in parts if _plain(p, 40)})[:4])


async def inspect_exceptions(db, missing, rows):
    """Used only by the one-time release audit. Never revise or relist an item."""
    if not missing:
        return
    token = await ebay._access_token(db)
    limit = asyncio.Semaphore(5)

    async def read(client, item_id, pair):
        item, code = pair
        if not re.fullmatch(r"[0-9]{1,18}", item_id):
            return
        ref = rows[code]
        audit = {"id":item_id, "sku":_plain(item["sku"],25), "reason":_plain(item.get("blocked_reason")),
                 "method":item.get("tracking") if item.get("tracking") in ("SKU","ItemID") else "-",
                 "inventory":bool(item.get("offer_id")), "qty":item.get("quantity"),
                 "title":_plain(item.get("title")), "pt":_plain(ref["name"]),
                 "mpn":_plain(ref["mpn"],36), "gtin":ref["ean"], "units":ref["stock"]}
        try:
            async with limit:
                req = active_ebay._xml("GetItem", ItemID=item_id, DetailLevel="ReturnAll", IncludeItemSpecifics="true")
                reply = await active_ebay._trade(client, token, req)
            node = reply.find("Item")
            if node is not None and node.findtext("ItemID")==item_id and active_ebay._active_it(node):
                codes, parts = identifiers(node)
                alternatives = [k for k,r in rows.items() if r["ean"] in codes and re.fullmatch(r"\d{5}",k)]
                audit.update(ean=codes,model=parts,lot=_plain(node.findtext("LotSize","1"),3),
                             variants=len(node.findall("Variations/Variation")), alt=alternatives[:6],
                             same_label=(node.findtext("SKU","")==item.get("sku")))
        except Exception as exc:
            audit.update(error=type(exc).__name__)
        print("pt-review " + json.dumps(audit, ensure_ascii=False),flush=True)

    async with httpx.AsyncClient(timeout=12) as client:
        await asyncio.gather(*(read(client, k, v) for k,v in list(missing.items())[:32]))
