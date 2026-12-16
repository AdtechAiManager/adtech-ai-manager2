"""eBay Production Sell Inventory API client (OAuth Authorization Code)."""
import asyncio
import base64
import os
import re
import secrets
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet

AUTH_URL = "https://auth.ebay.com/oauth2/authorize"
TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
INVENTORY_API = "https://api.ebay.com/sell/inventory/v1"
ACCOUNT_API = "https://api.ebay.com/sell/account/v1"
TAXONOMY_API = "https://api.ebay.com/commerce/taxonomy/v1"
APP_SCOPE = "https://api.ebay.com/oauth/api_scope"
SCOPES = [
    "https://api.ebay.com/oauth/api_scope/sell.inventory",
    "https://api.ebay.com/oauth/api_scope/sell.account",
]
MARKETPLACE = "EBAY_IT"
TOKEN_DOC_ID = "default"


class EbayError(Exception):
    pass


class _InvalidGrant(EbayError):
    pass


def _cfg() -> dict:
    return {
        "client_id": os.environ.get("EBAY_CLIENT_ID", ""),
        "client_secret": os.environ.get("EBAY_CLIENT_SECRET", ""),
        "runame": os.environ.get("EBAY_RUNAME", ""),
    }


def is_configured() -> bool:
    c = _cfg()
    return bool(c["client_id"] and c["client_secret"] and c["runame"])


async def _fernet(db) -> Fernet:
    doc = await db.app_config.find_one({"key": "token_encryption_key"})
    if not doc:
        key = Fernet.generate_key().decode()
        await db.app_config.update_one(
            {"key": "token_encryption_key"}, {"$setOnInsert": {"value": key}}, upsert=True
        )
        doc = await db.app_config.find_one({"key": "token_encryption_key"})
    return Fernet(doc["value"].encode())


def _basic_headers() -> dict:
    c = _cfg()
    raw = base64.b64encode(f"{c['client_id']}:{c['client_secret']}".encode()).decode()
    return {"Authorization": f"Basic {raw}", "Content-Type": "application/x-www-form-urlencoded"}


async def build_connect_url(db) -> str:
    if not is_configured():
        raise EbayError("Credenziali eBay non configurate")
    state = secrets.token_urlsafe(32)
    await db.ebay_states.insert_one({"state": state, "created_at": datetime.now(timezone.utc).isoformat()})
    q = urlencode({
        "client_id": _cfg()["client_id"],
        "response_type": "code",
        "redirect_uri": _cfg()["runame"],
        "scope": " ".join(SCOPES),
        "state": state,
        "locale": "it-IT",
    })
    return f"{AUTH_URL}?{q}"


async def _token_request(data: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(TOKEN_URL, headers=_basic_headers(), data=data)
    except httpx.RequestError as exc:
        raise EbayError("Il servizio di autorizzazione eBay non è raggiungibile.") from exc
    if r.status_code >= 400:
        try:
            error = r.json().get("error")
        except (ValueError, AttributeError):
            error = None
        if error == "invalid_grant":
            raise _InvalidGrant("Autorizzazione eBay non valida o scaduta.")
        raise EbayError(f"Errore del servizio di autorizzazione eBay (HTTP {r.status_code}).")
    return r.json()


async def handle_callback(db, code: str, state: str) -> None:
    s = await db.ebay_states.find_one_and_delete({"state": state})
    if not s:
        raise EbayError("State OAuth non valido o scaduto")
    data = await _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": _cfg()["runame"]})
    f = await _fernet(db)
    now = int(time.time())
    await db.ebay_tokens.update_one(
        {"id": TOKEN_DOC_ID},
        {"$set": {
            "id": TOKEN_DOC_ID,
            "access_token": f.encrypt(data["access_token"].encode()).decode(),
            "refresh_token": f.encrypt(data["refresh_token"].encode()).decode(),
            "access_expires_at": now + int(data.get("expires_in", 7200)),
            "refresh_expires_at": now + int(data.get("refresh_token_expires_in", 0)),
            "connected_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )


async def status(db) -> dict:
    doc = await db.ebay_tokens.find_one({"id": TOKEN_DOC_ID}, {"_id": 0})
    return {
        "configured": is_configured(),
        "connected": bool(doc),
        "connected_at": doc.get("connected_at") if doc else None,
        "refresh_expires_at": doc.get("refresh_expires_at") if doc else None,
        "marketplace": MARKETPLACE,
    }


async def disconnect(db) -> None:
    await db.ebay_tokens.delete_one({"id": TOKEN_DOC_ID})


async def _access_token(db, force_refresh: bool = False) -> str:
    doc = await db.ebay_tokens.find_one({"id": TOKEN_DOC_ID})
    if not doc:
        raise EbayError("Account eBay non collegato")
    f = await _fernet(db)
    if force_refresh or int(time.time()) >= doc["access_expires_at"] - 60:
        try:
            data = await _token_request({
                "grant_type": "refresh_token",
                "refresh_token": f.decrypt(doc["refresh_token"].encode()).decode(),
                "scope": " ".join(SCOPES),
            })
        except _InvalidGrant as exc:
            await db.ebay_tokens.delete_one({"id": TOKEN_DOC_ID, "refresh_token": doc["refresh_token"]})
            raise EbayError("Autorizzazione eBay scaduta: ricollega l'account") from exc
        upd = {
            "access_token": f.encrypt(data["access_token"].encode()).decode(),
            "access_expires_at": int(time.time()) + int(data.get("expires_in", 7200)),
        }
        updated = await db.ebay_tokens.update_one(
            {"id": TOKEN_DOC_ID, "refresh_token": doc["refresh_token"]}, {"$set": upd}
        )
        if not updated.matched_count:
            raise EbayError("Il collegamento eBay è cambiato durante il rinnovo del token.")
        return data["access_token"]
    return f.decrypt(doc["access_token"].encode()).decode()


async def api(db, method: str, url: str, json: Optional[dict] = None, *, client=None, token=None) -> dict:
    if client is None:
        async with httpx.AsyncClient(timeout=30) as shared_client:
            return await api(db, method, url, json, client=shared_client, token=token)
    token = token or await _access_token(db)
    headers = {"Content-Type": "application/json", "Content-Language": "it-IT", "Accept-Language": "it-IT"}
    try:
        r = await client.request(method, url, json=json, headers={**headers, "Authorization": f"Bearer {token}"})
        if r.status_code == 401:
            token = await _access_token(db, force_refresh=True)
            r = await client.request(method, url, json=json, headers={**headers, "Authorization": f"Bearer {token}"})
    except httpx.RequestError as exc:
        raise EbayError("Connessione a eBay non riuscita. Riprova il caricamento.") from exc
    if r.status_code >= 400:
        raise EbayError(_readable_error(r))
    return r.json() if r.content else {}


def _readable_error(r: httpx.Response) -> str:
    try:
        errs = r.json().get("errors") or []
    except ValueError:
        errs = []
    msgs = []
    for e in errs[:5]:
        msg = e.get("longMessage") or e.get("message") or ""
        params = ", ".join(p.get("value", "") for p in e.get("parameters", [])[:3] if p.get("value"))
        msgs.append(f"[{e.get('errorId', '?')}] {msg}" + (f" ({params})" if params else ""))
    return f"eBay {r.status_code}: " + (" | ".join(msgs) if msgs else r.text[:400])


_TRADING_NAMESPACE = "urn:ebay:apis:eBLBaseComponents"
_NS = {"": _TRADING_NAMESPACE}


class _TradingTokenError(EbayError):
    pass


def _quantity(node: ET.Element, path: str) -> Optional[int]:
    value = node.findtext(path, namespaces=_NS)
    if value is None:
        return None
    try:
        number = int(value)
    except ValueError as exc:
        raise EbayError("eBay ha restituito una quantità non valida.") from exc
    if number < 0:
        raise EbayError("eBay ha restituito una quantità negativa.")
    return number


def _selling_fields(node: ET.Element, *, variation: bool) -> dict:
    # StartPrice is the fixed price for this variant; CurrentPrice may be the listing minimum.
    price = node.find("StartPrice" if variation else "SellingStatus/CurrentPrice", _NS)
    available = _quantity(node, "QuantityAvailable")
    if available is None:
        total = _quantity(node, "Quantity")
        sold = _quantity(node, "SellingStatus/QuantitySold")
        if total is not None and sold is not None:
            available = max(total - sold, 0)
    return {
        "sku": node.findtext("SKU", "", _NS),
        "quantity": available,
        "price": price.text if price is not None else None,
        "currency": price.get("currencyID") if price is not None else None,
    }


def _active_item(item: ET.Element) -> dict:
    listing_id = item.findtext("ItemID", "", _NS).strip()
    if not listing_id:
        raise EbayError("Risposta eBay incompleta: manca l'ID di un'inserzione.")
    variations = []
    for variant in item.findall("Variations/Variation", _NS):
        specifics = [
            {"name": pair.findtext("Name", "", _NS),
             "values": [v.text for v in pair.findall("Value", _NS) if v.text is not None]}
            for pair in variant.findall("VariationSpecifics/NameValueList", _NS)
        ]
        variations.append({**_selling_fields(variant, variation=True), "specifics": specifics})
    return {
        "listing_id": listing_id,
        "title": item.findtext("Title", "", _NS),
        **_selling_fields(item, variation=False),
        "variations": variations,
    }


def _parse_active_listings(xml: bytes, page: int = 1, page_size: int = 200) -> dict:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise EbayError("Impossibile leggere la risposta XML di eBay.") from exc
    if root.tag != f"{{{_TRADING_NAMESPACE}}}GetMyeBaySellingResponse":
        raise EbayError("Risposta inattesa alla richiesta di inserzioni attive.")
    ack = root.findtext("Ack", "", _NS)
    if ack not in {"Success", "Warning"}:
        codes = [e.findtext("ErrorCode", "", _NS) for e in root.findall("Errors", _NS)]
        if {"931", "932"}.intersection(codes):
            raise _TradingTokenError("eBay ha rifiutato il token venditore.")
        numeric_codes = ", ".join(code for code in codes[:5] if code.isdecimal())
        detail = f" (codice {numeric_codes})" if numeric_codes else ""
        raise EbayError(f"eBay non ha completato la lettura delle inserzioni{detail}.")
    active = root.find("ActiveList", _NS)
    result = {"page": page, "page_size": page_size, "total_pages": 0, "total_entries": 0, "items": []}
    if active is None and page == 1 and ack == "Success":
        # eBay omits the requested list when the seller has no active listings.
        return result
    if active is None:
        raise EbayError("Risposta eBay incompleta: manca la pagina di inserzioni attive.")
    total_pages = _quantity(active, "PaginationResult/TotalNumberOfPages")
    total_entries = _quantity(active, "PaginationResult/TotalNumberOfEntries")
    if total_pages is None or total_entries is None:
        raise EbayError("Risposta eBay incompleta: mancano i totali della paginazione.")
    if total_entries >= 25000 or total_pages > 125:
        raise EbayError("Raggiunto il limite di lettura eBay. Impossibile verificare l'intero elenco.")
    result.update(total_pages=total_pages, total_entries=total_entries,
                  items=[_active_item(item) for item in active.findall("ItemArray/Item", _NS)])
    return result


async def active_listings_page(db, page: int = 1, page_size: int = 200) -> dict:
    """Read the seller's active My eBay listings, including listings created outside Inventory API."""
    if type(page) is not int or type(page_size) is not int or not (1 <= page <= 125 and 1 <= page_size <= 200):
        raise EbayError("Pagina o dimensione della pagina eBay non valida.")
    body = (
        f'<GetMyeBaySellingRequest xmlns="{_TRADING_NAMESPACE}">'
        '<ActiveList><Include>true</Include><Pagination>'
        f'<EntriesPerPage>{page_size}</EntriesPerPage><PageNumber>{page}</PageNumber>'
        '</Pagination></ActiveList><HideVariations>false</HideVariations></GetMyeBaySellingRequest>'
    )
    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "X-EBAY-API-CALL-NAME": "GetMyeBaySelling",
        "X-EBAY-API-COMPATIBILITY-LEVEL": "1489",
        "X-EBAY-API-SITEID": "101",
    }
    async with httpx.AsyncClient(timeout=30) as client:
        for retry in (False, True):
            headers["X-EBAY-API-IAF-TOKEN"] = await _access_token(db, force_refresh=retry)
            try:
                response = await client.post("https://api.ebay.com/ws/api.dll", headers=headers, content=body)
            except httpx.RequestError as exc:
                raise EbayError("Connessione a eBay non riuscita. Riprova l'importazione.") from exc
            if response.status_code == 401 and not retry:
                continue
            if response.status_code != 200:
                raise EbayError(f"Lettura delle inserzioni rifiutata da eBay (HTTP {response.status_code}).")
            try:
                return _parse_active_listings(response.content, page, page_size)
            except _TradingTokenError:
                if retry:
                    raise


async def list_policies(db) -> dict:
    """Load independent sections concurrently with one client and token lookup."""
    out: dict = {"errors": {}}
    token = await _access_token(db)

    async def load_policy(client, kind, key):
        id_key = {"payment_policy": "paymentPolicyId", "fulfillment_policy": "fulfillmentPolicyId", "return_policy": "returnPolicyId"}[kind]
        try:
            data = await api(db, "GET", f"{ACCOUNT_API}/{kind}?marketplace_id={MARKETPLACE}", client=client, token=token)
            out[kind] = [{"id": p[id_key], "name": p.get("name", p[id_key])} for p in data.get(key, [])]
        except EbayError as exc:
            out[kind] = []
            out["errors"][kind] = str(exc)
    async def load_locations(client):
        try:
            locs = await api(db, "GET", f"{INVENTORY_API}/location?limit=100", client=client, token=token)
            out["locations"] = [{"id": loc["merchantLocationKey"], "name": loc.get("name") or loc["merchantLocationKey"]} for loc in locs.get("locations", [])]
            visibility = await db.app_config.find_one({"key": "ebay_location_visibility"})
            if visibility is not None:
                allowed = set(visibility.get("value", []))
                out["locations"] = [loc for loc in out["locations"] if loc["id"] in allowed]
        except EbayError as exc:
            out["locations"] = []
            out["errors"]["locations"] = str(exc)

    async with httpx.AsyncClient(timeout=30) as client:
        await asyncio.gather(
            load_policy(client, "payment_policy", "paymentPolicies"),
            load_policy(client, "fulfillment_policy", "fulfillmentPolicies"),
            load_policy(client, "return_policy", "returnPolicies"),
            load_locations(client),
        )
    # 20403 = seller not opted in to Business Policies
    out["needs_policy_opt_in"] = any("20403" in e or "not eligible for Business Policy" in e for e in out["errors"].values())
    return out


async def opt_in_business_policies(db) -> None:
    await api(db, "POST", f"{ACCOUNT_API}/program/opt_in", {"programType": "SELLING_POLICY_MANAGEMENT"})


async def create_location(db, key: str, name: str, address: dict) -> None:
    body = {
        "location": {"address": {**address, "country": "IT"}},
        "locationTypes": ["WAREHOUSE"],
        "name": name,
        "merchantLocationStatus": "ENABLED",
    }
    await api(db, "POST", f"{INVENTORY_API}/location/{key}", body)


def _inventory_item(product: dict, condition: str) -> dict:
    product_block = {"title": product["title"][:80], "description": product.get("description") or product["title"]}
    img = product.get("image", "")
    if img.startswith("http://"):
        img = "https://" + img[len("http://"):]  # eBay only accepts https picture URLs
    if img.startswith("https://"):
        product_block["imageUrls"] = [img]
    if product.get("brand"):
        product_block["brand"] = product["brand"][:65]
    if product.get("mpn"):
        product_block["mpn"] = product["mpn"][:65]
    ean = (product.get("ean") or "").strip()
    if ean.isdigit() and 8 <= len(ean) <= 14:
        product_block["ean"] = [ean]
    if product.get("aspects"):
        product_block["aspects"] = product["aspects"]
    return {
        "availability": {"shipToLocationAvailability": {"quantity": product["quantity"]}},
        "condition": condition,
        "product": product_block,
    }


async def publish(db, product: dict, settings: dict, existing_offer_id: Optional[str] = None) -> dict:
    """Create/replace inventory item, create offer (if new), publish. Returns offer_id + listing_id."""
    sku = product["sku"]
    category_id = resolve_category(product, settings)
    if not category_id:
        raise EbayError(f"Manca la categoria eBay per la categoria fornitore \u00ab{product.get('category') or 'senza categoria'}\u00bb: sceglila in Fonti CSV \u2192 Mapping \u2192 Categorie eBay.")
    missing = [n for n in await required_aspects(category_id) if not product.get("aspects", {}).get(n)]
    if missing:
        raise EbayError(f"Mancano caratteristiche obbligatorie per la categoria {category_id}: {', '.join(missing)}. Compilale nel Catalogo: pulsante Compila nella colonna Categoria eBay.")
    await api(db, "PUT", f"{INVENTORY_API}/inventory_item/{quote(sku, safe='')}", _inventory_item(product, settings.get("condition") or "NEW"))
    offer = {
        "sku": sku,
        "marketplaceId": MARKETPLACE,
        "format": "FIXED_PRICE",
        "availableQuantity": product["quantity"],
        "categoryId": category_id,
        "listingDescription": product.get("description") or product["title"],
        "listingDuration": "GTC",
        "merchantLocationKey": settings["merchant_location_key"],
        "pricingSummary": {"price": {"value": f"{product['price']:.2f}", "currency": "EUR"}},
        "listingPolicies": {
            "paymentPolicyId": settings["payment_policy_id"],
            "fulfillmentPolicyId": settings["fulfillment_policy_id"],
            "returnPolicyId": settings["return_policy_id"],
        },
    }
    offer_id = existing_offer_id
    if offer_id:
        await api(db, "PUT", f"{INVENTORY_API}/offer/{offer_id}", offer)
    else:
        created = await api(db, "POST", f"{INVENTORY_API}/offer", offer)
        offer_id = created["offerId"]
    published = await api(db, "POST", f"{INVENTORY_API}/offer/{offer_id}/publish")
    return {"offer_id": offer_id, "listing_id": published.get("listingId")}


async def update_price_quantity(db, items: list[dict]) -> dict:
    """items: [{sku, offer_id, quantity, price}] — max 25 per call."""
    results = []
    for i in range(0, len(items), 25):
        chunk = items[i:i + 25]
        payload = {"requests": [{
            "sku": it["sku"],
            "shipToLocationAvailability": {"quantity": it["quantity"]},
            "offers": [{
                "offerId": it["offer_id"],
                "availableQuantity": it["quantity"],
                "price": {"value": f"{it['price']:.2f}", "currency": "EUR"},
            }],
        } for it in chunk]}
        data = await api(db, "POST", f"{INVENTORY_API}/bulk_update_price_quantity", payload)
        results.extend(data.get("responses", []))
    return {"responses": results}


async def withdraw(db, offer_id: str) -> None:
    await api(db, "POST", f"{INVENTORY_API}/offer/{offer_id}/withdraw")


_app_token_cache: dict = {}


async def _app_token() -> str:
    """Application token (client credentials) for public Taxonomy calls; no seller consent needed."""
    if not is_configured():
        raise EbayError("Credenziali eBay non configurate")
    if _app_token_cache.get("exp", 0) > time.time() + 60:
        return _app_token_cache["token"]
    data = await _token_request({"grant_type": "client_credentials", "scope": APP_SCOPE})
    _app_token_cache.update(token=data["access_token"], exp=time.time() + int(data.get("expires_in", 7200)))
    return data["access_token"]


async def _taxonomy(path: str) -> dict:
    token = await _app_token()
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{TAXONOMY_API}{path}", headers={"Authorization": f"Bearer {token}", "Accept-Language": "it-IT"})
    if r.status_code >= 400:
        raise EbayError(_readable_error(r))
    return r.json()


_aspects_cache: dict = {}


async def aspects_cached(category_id: str) -> list[dict]:
    hit = _aspects_cache.get(category_id)
    if hit and hit[0] > time.time():
        return hit[1]
    data = await category_aspects(category_id)
    if category_id not in _aspects_cache and len(_aspects_cache) >= 64:
        _aspects_cache.pop(next(iter(_aspects_cache)))
    _aspects_cache[category_id] = (time.time() + 6 * 3600, data)
    return data


async def required_aspects(category_id: str) -> list[str]:
    return [a["name"] for a in await aspects_cached(category_id) if a["required"]]


def match_value_from_title(values: list[str], title: str) -> Optional[str]:
    """Pick the longest eBay-allowed value that appears in the title as a whole token ("256GB" matches "256 GB")."""
    low = title.lower()
    for v in sorted(values, key=len, reverse=True):
        if len(v.strip()) < 2:
            continue
        pattern = r"(?<![a-z0-9])" + r"\s*".join(re.escape(part) for part in v.lower().split()) + r"(?![a-z0-9])"
        if re.search(pattern, low):
            return v
    return None


def resolve_category(product: dict, settings: dict) -> str:
    if str(product.get("category", "")).isdigit():
        return product["category"]
    return product.get("ebay_category_id") or settings.get("category_id", "")


async def _tree_id() -> str:
    if "tree_id" not in _app_token_cache:
        data = await _taxonomy(f"/get_default_category_tree_id?marketplace_id={MARKETPLACE}")
        _app_token_cache["tree_id"] = data["categoryTreeId"]
    return _app_token_cache["tree_id"]


async def suggest_categories(query: str) -> list[dict]:
    tree = await _tree_id()
    data = await _taxonomy(f"/category_tree/{tree}/get_category_suggestions?{urlencode({'q': query})}")
    out = []
    for s in data.get("categorySuggestions", []):
        cat = s["category"]
        path = " > ".join(a["categoryName"] for a in reversed(s.get("categoryTreeNodeAncestors", [])))
        out.append({"id": cat["categoryId"], "name": cat["categoryName"], "path": path})
    return out


_STOPWORDS = {"per", "di", "da", "con", "e", "il", "la", "lo", "le", "in", "the", "for", "and", "universale", "originale"}


def _title_keywords(title: str, brand: str = "") -> list[str]:
    t = title.lower()
    if brand:
        t = t.replace(brand.lower(), " ")
    t = re.sub(r"\b[a-z]*\d[\w./-]*\b", " ", t)  # drop codes, sizes, model numbers
    t = re.sub(r"[^a-zà-ù ]", " ", t)
    return [w for w in t.split() if w not in _STOPWORDS and len(w) > 1]


async def best_categories(title: str, brand: str = "") -> list[dict]:
    """Specific eBay categories for a product title; generic 'Altro…' ones only as last resort."""
    words = _title_keywords(title, brand)
    queries = list(dict.fromkeys(q for q in (" ".join(words), " ".join(words[:3]), " ".join(words[:2]), title[:80]) if q.strip()))
    specific, generic = [], []
    for q in queries:
        for s in await suggest_categories(q):
            bucket = generic if s["name"].lower().startswith("altro") else specific
            if all(x["id"] != s["id"] for x in specific + generic):
                bucket.append(s)
        if len(specific) >= 3:
            break
    return (specific + generic)[:5]


async def category_aspects(category_id: str) -> list[dict]:
    tree = await _tree_id()
    data = await _taxonomy(f"/category_tree/{tree}/get_item_aspects_for_category?category_id={category_id}")
    out = []
    for a in data.get("aspects", []):
        c = a.get("aspectConstraint", {})
        # eBay grants Buyer Demand Data separately. Missing data is not zero
        # searches and RECOMMENDED alone is not a measure of demand.
        count = (a.get("relevanceIndicator") or {}).get("searchCount")
        allowed, dependencies = [], {}
        for raw in a.get("aspectValues", []):
            value = raw["localizedValue"]
            allowed.append(value)
            if raw.get("valueConstraints"):
                dependencies[value] = [
                    (rule["applicableForLocalizedAspectName"], rule["applicableForLocalizedAspectValues"])
                    for rule in raw["valueConstraints"]
                ]
        out.append({
            "name": a["localizedAspectName"],
            "required": bool(c.get("aspectRequired")),
            "usage": c.get("aspectUsage", "OPTIONAL"),
            "mode": c.get("aspectMode", "FREE_TEXT"),
            "search_count": count if type(count) is int and count >= 0 else None,
            "cardinality": c.get("itemToAspectCardinality", "SINGLE"),
            "max_length": c.get("aspectMaxLength") or 65,
            "data_type": c.get("aspectDataType", "STRING"),
            "values": allowed,
            "dependencies": dependencies,
        })
    out.sort(key=lambda x: (not x["required"], -(x["search_count"] or 0), x["usage"] != "RECOMMENDED"))
    return out
