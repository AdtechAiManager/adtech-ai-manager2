"""Read active Italian fixed-price listings and change stock without publishing.

GetSellerList is also able to see Inventory-model listings. Always reconcile
by the actual listing ID, never by title or by an assumed common SKU.
"""
import asyncio
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree as ET

import httpx

import ebay

log = logging.getLogger(__name__)
TRADING_URL = "https://api.ebay.com/ws/api.dll"
NS = "urn:ebay:apis:eBLBaseComponents"
VARIATION = "Varianti da verificare individualmente"
AMBIGUOUS = "Identificativi eBay non univoci"
UNCERTAIN = "Aggiornamento non confermato da eBay"
ZERO_BLOCKED = "Opzione Esaurito non verificata o disattivata"
# Only these exact pairs may share a seller SKU. The first ID owns all stock.
PAIRS = {
    "48522": ("257868411763", "257884173632"),
    "49451": ("257875248532", "257884173639"),
    "49855": ("257868411759", "257868323313"),
    "50076": ("257868411778", "257868323310"),
}
_PAIR_SKU = {item_id: sku for sku, pair in PAIRS.items() for item_id in pair}
# GetSellerList and ReviseInventoryStatus retire 2027-06-30. These two
# operations are isolated from the Inventory API implementation below.
TRADE_VERSION = "1489"


def _number(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    return None


def _ean(values):
    codes = {s for s in values if isinstance(s, str) and re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", s)}
    return next(iter(codes)) if len(codes) == 1 else ""


def _message(reason):
    # A missing source is not equivalent to a seller with an empty catalogue.
    return dict(item_id="", offer_id="", sku="", ean="", title="", quantity=0,
                discovery_error=True, blocked_reason=reason)


def _log_failure(operation, code=None):
    # Never include the request, HTTP body, token, SKU or exception message.
    numeric = _number(code)
    if numeric is None:
        log.warning("%s", operation)
    else:
        log.warning("%s %d", operation, numeric)


async def _rest(operation, *args, **kwargs):
    try:
        return await ebay.api(*args, **kwargs)
    except ebay.EbayError as exc:
        # ebay.api wraps non-2xx as "eBay <HTTP status>: <untrusted body>".
        status = re.match(r"^eBay ([45][0-9]{2}):", str(exc))
        _log_failure(operation, status[1] if status else None)
        raise
    except (httpx.HTTPError, ValueError):
        _log_failure(operation)
        raise


def _xml(call, **fields):
    root = ET.Element(call + "Request", xmlns=NS)
    for name, value in fields.items():
        ET.SubElement(root, name).text = value
    return root


async def _trade(client, token, body):
    call = body.tag.removesuffix("Request")
    data = b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(body, encoding="utf-8")
    try:
        reply = await client.post(
            TRADING_URL, content=data,
            headers={"X-EBAY-API-IAF-TOKEN": token, "X-EBAY-API-SITEID": "101",
                     "X-EBAY-API-CALL-NAME": call, "X-EBAY-API-COMPATIBILITY-LEVEL": TRADE_VERSION,
                     "Content-Type": "text/xml", "Accept": "text/xml"})
    except httpx.HTTPError:
        _log_failure(call)
        raise
    if reply.status_code != 200 or b"<!DOCTYPE" in reply.content:
        _log_failure(call, reply.status_code)
        raise ebay.EbayError("Risposta Trading API non valida")
    try:
        root = ET.fromstring(reply.content)
    except ET.ParseError:
        _log_failure(call, reply.status_code)
        raise
    for node in root.iter():
        node.tag = node.tag.removeprefix("{" + NS + "}")
    ack = root.findtext("Ack")
    if root.tag != call + "Response" or ack not in {"Success", "Warning"}:
        codes = {_number(e.text) for e in root.findall("Errors/ErrorCode")}
        for code in codes - {None} or {reply.status_code}:
            _log_failure(call, code)
        if 5 in codes:
            msg = root.findtext("Errors/LongMessage", "").lower()
            hints = [w for w in ("xml", "prolog", "encoding", "exception", "character", "sax",
                     "unexpected", "version", "expected", "namespace", "tag", "utf", "iaf", "token",
                     "security", "invalid", "element", "prefix", "premature", "parse", "content",
                     "start", "end", "request", "header", "missing", "null", "unauthorized") if w in msg]
            print("powertech-check xml", hints, flush=True)
    if root.tag != call + "Response" or ack not in {"Success", "Warning", "PartialFailure"}:
        raise ebay.EbayError("Richiesta Trading API rifiutata")
    if call != "ReviseInventoryStatus" and ack == "PartialFailure":
        raise ebay.EbayError("Lettura eBay incompleta")
    return root


def _active_it(item):
    return (item.findtext("Site") == "Italy" and item.findtext("ListingType") == "FixedPriceItem"
            and item.findtext("SellingStatus/ListingStatus") == "Active")


async def enrich_gtins(db, candidates):
    """Resolve at most eight preselected classic listings, without changing identity."""
    selected = []
    seen = set()
    for row in candidates:
        key = row.get("item_id")
        if (row.get("ean") or row.get("offer_id") or row.get("blocked_reason")
                or row.get("discovery_error") or not (row.get("sku") or "").strip()
                or not re.fullmatch(r"[0-9]+", key or "") or key in seen):
            continue
        selected.append(row)
        seen.add(key)
        if len(selected) == 8:
            break
    if not selected:
        return
    try:
        token = await ebay._access_token(db)
    except (ebay.EbayError, httpx.HTTPError):
        _log_failure("GetItem")
        return

    async def verify(client, row):
        request = _xml("GetItem", ItemID=row["item_id"], DetailLevel="ReturnAll", IncludeItemSpecifics="true")
        try:
            reply = await _trade(client, token, request)
        except (ebay.EbayError, httpx.HTTPError, ET.ParseError):
            return
        items = reply.findall("Item")
        if len(items) != 1:
            return
        item = items[0]
        if (item.findtext("ItemID") != row["item_id"] or item.findtext("SKU") != row["sku"]
                or not _active_it(item) or item.find("Variations") is not None
                or item.findtext("LotSize", "1") != "1"):
            return
        codes = [n.text for n in item.findall("ProductListingDetails/EAN")]
        for pair in item.findall("ItemSpecifics/NameValueList"):
            if pair.findtext("Name", "").strip().upper() == "EAN":
                codes.extend(v.text for v in pair.findall("Value"))
        code = _ean(codes)
        if code:
            row["ean"] = code

    async with httpx.AsyncClient(timeout=15) as client:
        await asyncio.gather(*(verify(client, r) for r in selected))


def _read_item(item):
    if not _active_it(item):
        return None
    item_id = item.findtext("ItemID", "")
    if not item_id.isascii() or not item_id.isdigit():
        raise ebay.EbayError("Inserzione senza identificativo")
    total = _number(item.findtext("Quantity"))
    sold = _number(item.findtext("SellingStatus/QuantitySold"))
    available = _number(item.findtext("QuantityAvailable"))
    if available is None and None not in (total, sold) and total >= sold:
        available = total - sold
    start = item.findtext("ListingDetails/StartTime")
    lot_size = _number(item.findtext("LotSize", "1")) or 0
    reason = ""
    if item.find("Variations") is not None:
        reason = VARIATION
    elif available is None:
        reason = "Quantità eBay non verificabile"
    elif start and datetime.fromisoformat(start.replace("Z", "+00:00")) > datetime.now(timezone.utc):
        reason = "Inserzione programmata"
    elif lot_size != 1:
        reason = "Lotto da verificare"
    return dict(item_id=item_id, sku=item.findtext("SKU", ""), title=item.findtext("Title", ""),
                ean=_ean([item.findtext("ProductListingDetails/EAN")]), quantity=available or 0,
                offer_id="", tracking=item.findtext("InventoryTrackingMethod", "ItemID"),
                blocked_reason=reason, lot_size=lot_size)


async def _classics(client, token):
    # End times of Good 'Til Cancelled items roll over monthly. Use a single
    # stable window under eBay's 120-day limit across the entire page walk.
    now = datetime.now(timezone.utc)
    rows = {}
    for page in range(1, 1001):
        req = _xml("GetSellerList", DetailLevel="ReturnAll", IncludeVariations="true",
                   EndTimeFrom=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   EndTimeTo=(now + timedelta(days=32)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        pagination = ET.SubElement(req, "Pagination")
        ET.SubElement(pagination, "EntriesPerPage").text = "50"
        ET.SubElement(pagination, "PageNumber").text = str(page)
        data = await _trade(client, token, req)
        for item in data.findall("ItemArray/Item"):
            row = _read_item(item)
            if row:
                if row["item_id"] in rows:
                    row["blocked_reason"] = AMBIGUOUS
                rows[row["item_id"]] = row
        pages = _number(data.findtext("PaginationResult/TotalNumberOfPages"))
        if pages is None and data.find("HasMoreItems") is None:
            raise ebay.EbayError("Paginazione eBay mancante")
        if data.findtext("HasMoreItems") != "true" and page >= (pages or 0):
            return rows
    raise ebay.EbayError("Troppe pagine eBay")


async def _pages(db, client, token, path, key, **params):
    offset, count, seen = 0, 0, set()
    while offset not in seen and len(seen) < 1000:
        seen.add(offset)
        query = urlencode({**params, "limit": 100, "offset": offset})
        operation = "getOffers" if path == "offer" else "getInventoryItems"
        data = await _rest(operation, db, "GET", f"{ebay.INVENTORY_API}/{path}?{query}",
                           client=client, token=token)
        items = data.get(key, [])
        if not isinstance(items, list) or (key not in data and _number(data.get("total")) != 0):
            _log_failure(operation)
            raise ebay.EbayError("Catalogo eBay incompleto")
        for item in items:
            yield item
        count += len(items)
        # Rebuild a trusted URL. Never send the bearer token to a next-link.
        if data.get("next"):
            offset = _number(parse_qs(urlsplit(data["next"]).query).get("offset", [""])[0])
            if offset is None:
                break
        elif count < (_number(data.get("total")) or 0):
            offset += 1
        else:
            return
        if not items:
            break
    raise ebay.EbayError("Paginazione Inventory API non valida")


async def _offers(db, client, token, item):
    sku = item["sku"]
    offers = [o async for o in _pages(db, client, token, "offer", "offers", sku=sku)
              if o.get("status") == "PUBLISHED" and (o.get("listing") or {}).get("listingStatus") == "ACTIVE"]
    rows = []
    for offer in offers:
        listing = offer["listing"]
        if offer.get("marketplaceId") != ebay.MARKETPLACE or offer.get("format") != "FIXED_PRICE":
            continue
        if not listing.get("listingId") or not offer.get("offerId") or offer.get("sku") != sku:
            raise ebay.EbayError("Identificativi Inventory non verificabili")
        product = item.get("product") or {}
        stock = (item.get("availability") or {}).get("shipToLocationAvailability") or {}
        total = _number(stock.get("quantity"))
        qty = _number(offer.get("availableQuantity", total))
        reason = ""
        if item.get("inventoryItemGroupKeys") or item.get("groupIds") or offer.get("inventoryItemGroupKey"):
            reason = VARIATION
        elif len(offers) != 1 or stock.get("availabilityDistributions"):
            reason = "Stock condiviso con altre offerte o magazzini"
        elif listing.get("listingOnHold") or _number(offer.get("lotSize", 1)) != 1:
            reason = "Offerta sospesa o lotto"
        elif total is None or qty is None:
            reason = "Quantità Inventory non verificabile"
        rows.append(dict(item_id=str(listing["listingId"]), offer_id=str(offer["offerId"]),
                         sku=sku, title=product.get("title") or "", ean=_ean(product.get("ean") or []),
                         quantity=min(total or 0, qty or 0), blocked_reason=reason))
    return rows


async def _inventory(db, client, token, eligible=None):
    products = [item async for item in _pages(db, client, token, "inventory_item", "inventoryItems")]
    if eligible:
        products = [p for p in products if eligible(p)]
    rows, unresolved = {}, set()
    # getOffers is SKU-based. Bound parallel calls and retain successful
    # offers if any single SKU lookup is unavailable.
    for start in range(0, len(products), 8):
        batch = products[start:start + 8]
        replies = await asyncio.gather(*(_offers(db, client, token, p) for p in batch), return_exceptions=True)
        for product, result in zip(batch, replies):
            if isinstance(result, Exception):
                unresolved.add(product["sku"])
                continue
            for row in result:
                if row["item_id"] in rows:
                    row["blocked_reason"] = AMBIGUOUS
                rows[row["item_id"]] = row
    return rows, unresolved


def _unsafe(row):
    if row.get("blocked_reason"):
        return row["blocked_reason"]
    if not row.get("title"):
        return "Titolo assente"
    if not re.fullmatch("[0-9]+", row.get("item_id", "")):
        return "Identificativo eBay non valido"
    if row.get("tracking", "ItemID") not in {"ItemID", "SKU"}:
        return "Metodo di gestione eBay sconosciuto"
    if (row.get("offer_id") or row.get("tracking") == "SKU") and not row.get("sku", "").strip():
        return "SKU eBay mancante"
    return ""


def _pair_member(row, sku):
    return (row.get("sku") == sku and _PAIR_SKU.get(row.get("item_id")) == sku
            and row.get("tracking") == "ItemID" and not row.get("offer_id")
            and row.get("lot_size", 1) == 1 and not _unsafe(row))


async def discover(db, eligible=None) -> list[dict]:
    token = await ebay._access_token(db)
    async with httpx.AsyncClient(timeout=25) as client:
        classics, inventory = await asyncio.gather(
            _classics(client, token), _inventory(db, client, token, eligible), return_exceptions=True)
        issues = []
        if isinstance(classics, Exception):
            print("powertech-check Trading error", type(classics).__name__, flush=True)
            issues.append(_message("Lettura inserzioni classiche fallita. Verifica la connessione eBay e le autorizzazioni."))
            classics = {}
        if isinstance(inventory, Exception):
            print("powertech-check Inventory error", type(inventory).__name__, flush=True)
            issues.append(_message("Catalogo Inventory non verificabile. Sincronizzazione sospesa."))
            # A mistaken fallback to Trading for an Inventory listing is unsafe.
            return issues
        inventory, unresolved = inventory
        print(f"powertech-check classic={len(classics)} inventory={len(inventory)} unresolved={len(unresolved)}", flush=True)
        if unresolved:
            issues.append(_message("Alcune offerte Inventory non sono verificabili."))
        for item_id, row in inventory.items():
            previous = classics.get(item_id)
            if previous:
                if previous["sku"] and previous["sku"] != row["sku"]:
                    row["blocked_reason"] = AMBIGUOUS
                elif previous["ean"] and row["ean"] and previous["ean"] != row["ean"]:
                    row["blocked_reason"] = AMBIGUOUS
                else:
                    row["blocked_reason"] = previous["blocked_reason"] or row["blocked_reason"]
                    row["title"] = previous["title"] or row["title"]
                    row["ean"] = previous["ean"] or row["ean"]
                    row["quantity"] = previous["quantity"]
            classics[item_id] = row
        groups = defaultdict(list)
        for row in classics.values():
            row["blocked_reason"] = _unsafe(row)
            if row["sku"]:
                groups[row["sku"]].append(row)
        for sku, group in groups.items():
            if (sku in unresolved or (len(group) > 1 and not (
                    sku in PAIRS and len(group) == 2 and
                    all(_pair_member(row, sku) for row in group)))):
                for row in group:
                    row["blocked_reason"] = row["blocked_reason"] or AMBIGUOUS
        return list(classics.values()) + issues


async def _revise(client, token, rows):
    req = _xml("ReviseInventoryStatus")
    for row in rows:
        status = ET.SubElement(req, "InventoryStatus")
        if row.get("tracking") == "SKU":
            ET.SubElement(status, "SKU").text = row["sku"]
        else:
            ET.SubElement(status, "ItemID").text = row["item_id"]
        ET.SubElement(status, "Quantity").text = str(row["target"])
    reply = await _trade(client, token, req)
    # Do not release paired stock on a conflicting secondary acknowledgement.
    secondary = {r["item_id"] for r in rows if r.get("pair_primary") and r["item_id"] != r["pair_primary"]}
    ok = {node.findtext("ItemID") for node in reply.findall("InventoryStatus")
          if node.findtext("ItemID") not in secondary or _number(node.findtext("Quantity", "0")) == 0}
    return {r["item_id"]: UNCERTAIN for r in rows if r["item_id"] not in ok}


async def _bulk(db, client, token, rows):
    payload = {"requests": [
        {"sku": r["sku"], "shipToLocationAvailability": {"quantity": r["target"]},
         "offers": [{"offerId": r["offer_id"], "availableQuantity": r["target"]}]}
        for r in rows
    ]}
    data = await _rest("bulkUpdatePriceQuantity", db, "POST", ebay.INVENTORY_API + "/bulk_update_price_quantity",
                       payload, client=client, token=token)
    errors = {}
    for row in rows:
        results = [r for r in data.get("responses", []) if r.get("sku") == row["sku"]]
        if (not any(str(r.get("offerId")) == row["offer_id"] for r in results)
                or any(r.get("errors") or r.get("statusCode") != 200 for r in results)):
            for result in results or [{}]:
                if result.get("errors") or result.get("statusCode") != 200:
                    codes = {_number(e.get("errorId")) for e in result.get("errors") or []}
                    for code in codes - {None} or {result.get("statusCode")}:
                        _log_failure("bulkUpdatePriceQuantity", code)
            errors[row["item_id"]] = UNCERTAIN
    return errors


def _valid_pair_change(sku, group, id_counts):
    """Validate both members together even when only one needs a write."""
    primary, secondary = PAIRS[sku]
    for row in group:
        if (not _pair_member(row, sku) or id_counts[row["item_id"]] != 1
                or row.get("pair_primary") != primary or row.get("supplier_sku", sku) != sku
                or type(row.get("target")) is not int or row["target"] < 0
                or type(row.get("quantity")) is not int or row["quantity"] < 0):
            return False
        if row["item_id"] == secondary and row["target"] != 0:
            return False
        if (row["item_id"] == primary and len(group) == 1 and row["target"] > row["quantity"]
                and row.get("pair_secondary_zero") is not True):
            return False
    return True


async def update_quantities(db, changes: list[dict]) -> dict[str, str]:
    """Only writes absolute quantities for eligible rows from discover()."""
    errors, secondaries, traditional, inventory = {}, [], [], []
    ids = Counter(r["item_id"] for r in changes)
    offers = Counter(r["offer_id"] for r in changes if r.get("offer_id"))
    groups = defaultdict(list)
    for row in changes:
        if row.get("sku"):
            groups[row["sku"]].append(row)
    for sku, group in groups.items():
        if sku in PAIRS:
            allowed = _valid_pair_change(sku, group, ids)
        else:
            allowed = len(group) == 1
        if not allowed:
            errors.update({r["item_id"]: AMBIGUOUS for r in group})
    for row in changes:
        key = row["item_id"]
        issue = _unsafe(row)
        if (ids[key] > 1 or offers[row.get("offer_id")] > 1 or key in errors
                or ((key in _PAIR_SKU or row.get("pair_primary")) and row.get("sku") not in PAIRS)):
            issue = AMBIGUOUS
        if type(row.get("target")) is not int or row["target"] < 0:
            issue = "Quantità richiesta non valida"
        if issue:
            errors[key] = issue
        elif row["target"] != row["quantity"]:
            if row.get("pair_primary") and key != row["pair_primary"]:
                secondaries.append(row)
            else:
                (inventory if row.get("offer_id") else traditional).append(row)
    if not secondaries and not traditional and not inventory:
        return errors
    token = await ebay._access_token(db)
    async with httpx.AsyncClient(timeout=25) as client:
        if secondaries or any(r["target"] == 0 for r in traditional + inventory):
            try:
                req = _xml("GetUserPreferences", ShowOutOfStockControlPreference="true")
                prefs = await _trade(client, token, req)
                enabled = prefs.findtext("OutOfStockControlPreference") == "true"
            except (ebay.EbayError, httpx.HTTPError, ET.ParseError):
                enabled = False
            if not enabled:
                errors.update({r["item_id"]: ZERO_BLOCKED for r in secondaries + traditional + inventory
                               if r["target"] == 0})
        # Never put both IDs of one pair in the same request. Await each zero first.
        for group, size in ((secondaries, 4), (traditional, 4), (inventory, 25)):
            if group is traditional:
                for row in traditional:
                    if (row.get("pair_primary") and row["target"] > row["quantity"]
                            and PAIRS[row["sku"]][1] in errors):
                        errors[row["item_id"]] = "Azzeramento della seconda inserzione non confermato"
            rows = [r for r in group if r["item_id"] not in errors]
            for i in range(0, len(rows), size):
                batch = rows[i:i + size]
                try:
                    if group is not inventory:
                        errors.update(await _revise(client, token, batch))
                    else:
                        errors.update(await _bulk(db, client, token, batch))
                except (ebay.EbayError, httpx.HTTPError, ValueError, TypeError, AttributeError, ET.ParseError):
                    # An interrupted batch may already have changed server state.
                    # Never retry writes blindly or copy API payloads to logs.
                    errors.update({r["item_id"]: UNCERTAIN for r in batch})
    return errors
