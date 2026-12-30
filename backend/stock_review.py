"""Read-only reconciliation between the supplier SKU count and actual stock matches."""
import asyncio
import re
from xml.etree import ElementTree as ET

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


# ID and SKU pairs are scoped to this shop. A GTIN alias is not a global equivalence.
# Require the supplier GTIN, the listing's verified GetItem model, and the original SKU.
# Alternate retail pack codes appear in the eBay catalog for ePIDs 25026649241,
# 28027172752, 14031193851, 2302244619 and 11031844905, and in HP's T6N02AE sheet.
# CH562EE is the original single-colour supplier record. Guard against the combo pack.
RULES = {
    # supplier SKU: (IDs, GTIN from Power Tech, allowed alternative, product model, units)
    "44790": (("257868411754",), "08004399327924", "00803092157399", "EN80.B", 1),
    "46949": (("257868411773",), "08004399327931", "00983407236374", "EN80.CW", 1),
    "35322": (("257868411772",), "06935364071295", "05054242203069", "RE200", 1),
    "42153": (("257868411775",), "04960999974491", "03663341718224", "8286B001", 1),
    "38565": (("257868411837",), "00190780571033", "00190780571026", "T6N02AE", 1),
    "43925": (("257875248534",), "08710103887119", "08710103897606", "BHC010/10", 1),
    "18058": (("257875248566",), "00884962894507", "00806808752611", "CH562EE", 1),
    "48522": (active_ebay.PAIRS["48522"], "08720689029094", "", "QP2724/23", 1),
    "49451": (active_ebay.PAIRS["49451"], "04008496652822", "00763384966552", "S6500", 1),
    "49855": (active_ebay.PAIRS["49855"], "00740617351804", "", "DTDEG2/256GB", 1),
    "50076": (active_ebay.PAIRS["50076"], "00740617353785", "", "DTXG2/256GB", 1),
    "47934": (("257913130492",), "04960999980034", "", "RP-108", 5),
    "18858": (("257913130494",), "05099206021860", "", "910-001793", 10),
    "19016": (("257909722414",), "06935364050696", "", "TL-WN823N", 3),
    "50404": (("257855344656",), "07657082297250", "", "50Z1-SLSV26", 1),
    "50496": (("257850756451",), "08806097977872", "", "UE65U8092HUXXH", 1),
}
BY_ID = {key: sku for sku, rule in RULES.items() for key in rule[0]}


def norm(value):
    return re.sub("[^A-Z0-9]", "", (value or "").upper())


def review(item, sku, ref, units, observed):
    """Return a verified product mapping or None. Do not edit listing identifiers."""
    key = item["item_id"]
    if BY_ID.get(key) != sku:
        return None
    _, expected, alias, model, count = RULES[sku]
    detail = item.get("detail")
    if not detail or item.get("tracking") != "ItemID" or item.get("offer_id"):
        return None
    if item.get("blocked_reason") and not (count > 1 and item["blocked_reason"] == "Lotto da verificare"):
        return None
    if units != count or item.get("lot_size") != count or detail["lot"] != count:
        return None
    label = ("PT-" if sku in {"50404","50496"} else "") + sku + (f"-X{count}" if count>1 else "")
    if item.get("sku") != label or ref["ean"] != expected:
        return None
    if any(code not in {expected, alias} for code in observed | set(detail["codes"])):
        return None
    if not detail["codes"] and count == 1 and key != "257868323313":
        return None
    if norm(model) not in norm(ref["name"] + " " + ref["mpn"]):
        return None
    models = {norm(m) for m in detail["parts"]}
    title = item["title"].upper()
    if not title or (count == 1 and re.search(r"\b(MULTIPACK|BUNDLE|LOTTO|SET DA|KIT DA|PACK OF)\b", title)):
        return None
    if sku == "18058" and (not re.search(r"CH562EE\b", title)
            or "COLOR" not in title or re.search(r"\b(NERO|BLACK|CH561EE|COMBO|XL)\b",title)):
        return None
    if sku == "44790" and not re.search(r"\bEN\s*80\.B\b",title):
        return None
    if sku == "46949" and not re.search(r"\bEN\s*80\.CW\b",title):
        return None
    if sku in {"50076","49855"} and "256GB" not in norm(title):
        return None
    hold = ""
    if sku == "50404" and "50Z1SLVS26" in models:
        hold = "Schaub Lorenz, verificare la sigla SLSV26 o SLVS26 sull’imballo"
    elif norm(model) not in models:
        return None
    weight = ref.get("weight","").replace(",",".")
    if sku == "50496" and (not re.fullmatch(r"\d{1,4}(?:\.\d+)?", weight) or not 0 < float(weight) <= 20):
        hold = "Samsung 65″, confermare il peso imballato e il limite del corriere"
    if sku == "18058" and "CH561EE" in models:
        hold = "HP 301, verificare la specifica del nero CH561EE sulla scheda a colori"
    return {"reviewed": True, "hold":hold, "blocked_reason":""}


async def fetch_details(db, active, *, verify_quantity=False):
    """Recheck only the reviewed IDs on every run. Never infer identity from a title alone."""
    selected = [r for r in active if r.get("item_id") in BY_ID and not r.get("offer_id")
                and r.get("tracking") == "ItemID" and r.get("blocked_reason") in ("", "Lotto da verificare")]
    if not selected:
        return
    token = await ebay._access_token(db)
    limit = asyncio.Semaphore(5)

    async def read(client, row):
        key = row["item_id"]
        row.pop("detail", None)
        try:
            async with limit:
                req = active_ebay._xml("GetItem", ItemID=key, DetailLevel="ReturnAll", IncludeItemSpecifics="true")
                reply = await active_ebay._trade(client, token, req)
            nodes = reply.findall("Item")
            if len(nodes) != 1:
                return
            node = nodes[0]
            if (node.findtext("ItemID") != key or node.findtext("SKU") != row.get("sku")
                    or node.findtext("InventoryTrackingMethod", "ItemID") != "ItemID"
                    or node.find("Variations") is not None or not active_ebay._active_it(node)):
                return
            if verify_quantity:
                live = active_ebay._read_item(node)
                if (live and live.get("blocked_reason") in ("", "Lotto da verificare")
                        and live.get("lot_size") == row.get("lot_size")):
                    row["observed_quantity"] = live["quantity"]
                return
            codes, parts = identifiers(node)
            row["detail"] = {"codes":codes, "parts":parts,
                             "lot":active_ebay._number(node.findtext("LotSize","1"))}
        except (ebay.EbayError, httpx.HTTPError, ET.ParseError):
            return

    async with httpx.AsyncClient(timeout=15) as client:
        await asyncio.gather(*(read(client, r) for r in selected))
