"""Read and narrowly revise one confirmed eBay listing or one of its variations."""
import asyncio
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx

import ebay


class Conflict(ebay.EbayError):
    """The selected target no longer matches, or cannot be revised safely."""


class OutcomeUnknown(ebay.EbayError):
    """A submitted change may have taken effect; do not retry automatically."""


def _money(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0 or number != number.quantize(Decimal('0.01')):
            raise InvalidOperation
        return format(number, '.2f')
    except (InvalidOperation, ValueError) as exc:
        raise Conflict('Prezzo non verificabile in EUR.') from exc


def _xml_request(call, fields):
    req = ET.Element(call + 'Request', xmlns=ebay._TRADING_NAMESPACE)
    for key, value in fields:
        ET.SubElement(req, key).text = value
    return req


async def _trading(client, token, call, req, *, write=False):
    error_type = OutcomeUnknown if write else ebay.EbayError
    headers = {'X-EBAY-API-CALL-NAME': call, 'X-EBAY-API-COMPATIBILITY-LEVEL': '1489',
               'X-EBAY-API-SITEID': '101', 'X-EBAY-API-IAF-TOKEN': token, 'Content-Type': 'text/xml'}
    try:
        r = await client.post('https://api.ebay.com/ws/api.dll', headers=headers, content=ET.tostring(req, encoding='utf-8'))
        if write and r.status_code in {401, 403, 404, 405, 410}:
            raise Conflict(f'eBay non consente {call} per questo account o questa API (HTTP {r.status_code}).')
        if r.status_code != 200:
            raise error_type(f'Chiamata eBay {call}: HTTP {r.status_code}.')
        root = ET.fromstring(r.content)
    except (httpx.RequestError, ET.ParseError) as exc:
        raise error_type(f'Risposta non disponibile per {call}.') from exc
    ns = ebay._NS
    if root.tag != f'{{{ebay._TRADING_NAMESPACE}}}{call}Response':
        raise error_type(f'Risposta inattesa per {call}.')
    ack = root.findtext('Ack', namespaces=ns)
    if ack not in {'Success', 'Warning'}:
        error_codes = [e.text for e in root.findall('Errors/ErrorCode', ns) if e.text and e.text.isdecimal()]
        code = ', '.join(error_codes[:5]) or 'non disponibile'
        errors = root.findall('Errors', ns)
        if ack == 'Failure' and errors and all(e.findtext('ErrorClassification', namespaces=ns) == 'RequestError' for e in errors):
            raise Conflict(f'eBay ha rifiutato {call} (codice {code}).')
        raise error_type(f'{call} non confermata da eBay (codice {code}).')
    return root


def _rest_headers(token):
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json', 'Content-Language': 'it-IT'}


async def _offers(client, token, sku):
    if not sku:
        return []
    rows = []
    while True:
        try:
            response = await client.get(ebay.INVENTORY_API + '/offer', headers=_rest_headers(token),
                                        params={'sku': sku, 'limit': 25, 'offset': len(rows)})
            body = response.json()
        except (httpx.RequestError, ValueError) as exc:
            raise ebay.EbayError('Lettura delle offerte Inventory non riuscita.') from exc
        if not isinstance(body, dict):
            raise ebay.EbayError('Risposta Inventory non riconosciuta.')
        if response.status_code in {400, 404} and not rows and {e.get('errorId') for e in body.get('errors', [])} == {25713}:
            return []
        if response.status_code != 200:
            raise ebay.EbayError(f'Offerte Inventory non verificabili (HTTP {response.status_code}).')
        batch, total = body.get('offers', []), body.get('total')
        if (not isinstance(batch, list) or type(total) is not int
                or any(not isinstance(o, dict) or o.get('sku') != sku or not o.get('offerId') for o in batch)):
            raise Conflict('Elenco offerte Inventory incompleto.')
        rows.extend(batch)
        if len({o.get('offerId') for o in rows}) != len(rows) or len(rows) > total:
            raise Conflict('Elenco offerte Inventory incoerente. Ripeti la verifica.')
        if len(rows) == total:
            return rows
        if not batch:
            raise Conflict('Paginazione delle offerte Inventory incompleta.')


def _traits(specifics):
    return sorted((entry['name'], tuple(sorted(entry['values']))) for entry in specifics)


async def check_publish_sku(db, sku, *, ended_offer_id=None):
    """Immediately before publication, check every offer sharing the SKU across marketplaces."""
    if not isinstance(sku, str) or not sku.strip():
        raise Conflict('SKU mancante. Impossibile verificare le offerte esistenti.')
    token = await ebay._access_token(db)
    async with httpx.AsyncClient(timeout=20) as client:
        offers = await _offers(client, token, sku)
    if not offers and ended_offer_id is None:
        return
    if ended_offer_id and len(offers) == 1:
        offer = offers[0]
        listing = offer.get('listing') or {}
        if (offer['offerId'] == ended_offer_id and offer.get('marketplaceId') == ebay.MARKETPLACE
                and offer.get('format') == 'FIXED_PRICE' and offer.get('status') == 'UNPUBLISHED'
                and (not listing or listing.get('listingStatus') == 'ENDED')):
            return
    raise Conflict('Pubblicazione sospesa: le offerte già presenti su eBay per questo SKU sono cambiate o in uso.')


async def _probe(client, token, listing_id, sku, variation_specifics, offer_id):
    if not isinstance(listing_id, str) or not re.fullmatch(r'[0-9]+', listing_id):
        raise Conflict('ID inserzione eBay non valido.')
    fields = ['ItemID', 'Title', 'SKU', 'Seller.UserID', 'ListingType', 'ListingDuration', 'Site', 'Quantity',
              'SellingStatus', 'StartPrice', 'Variations', 'InventoryTrackingMethod']
    request = _xml_request('GetItem', [('ItemID', listing_id)] + [('OutputSelector', 'Item.' + field) for field in fields])
    result, account, offers = await asyncio.gather(
        _trading(client, token, 'GetItem', request),
        _trading(client, token, 'GetUser', _xml_request('GetUser', [('DetailLevel', 'ReturnSummary')])),
        _offers(client, token, sku),
    )
    ns = ebay._NS
    item = result.find('Item', ns)
    seller = account.findtext('User/UserID', '', ns)
    if item is None or item.findtext('ItemID', '', ns) != listing_id or not seller or item.findtext('Seller/UserID', '', ns).casefold() != seller.casefold():
        raise Conflict('Proprietà o identità dell’inserzione non confermata da eBay.')
    if (item.findtext('Site', '', ns) != 'Italy' or item.findtext('ListingType', '', ns) not in {'FixedPriceItem', 'StoresFixedPrice'}
            or item.findtext('SellingStatus/ListingStatus', '', ns) != 'Active'):
        raise Conflict('L’inserzione deve essere attiva, a prezzo fisso e pubblicata su eBay Italia.')
    parsed = ebay._active_item(item)
    sold = None
    if variation_specifics is not None:
        matches = [v for v in parsed['variations'] if v['sku'] == sku]
        if not sku or len(matches) != 1 or _traits(matches[0]['specifics']) != _traits(variation_specifics):
            raise Conflict('SKU o caratteristiche della variante non corrispondenti.')
        row = matches[0]
        variation = next(v for v in item.findall('Variations/Variation', ns) if v.findtext('SKU', '', ns) == sku)
        sold = ebay._quantity(variation, 'SellingStatus/QuantitySold')
    else:
        if parsed['variations'] or parsed['sku'] != sku:
            raise Conflict('SKU o struttura delle varianti cambiati su eBay.')
        row = parsed
    if row['currency'] != 'EUR' or type(row['quantity']) is not int:
        raise Conflict('Prezzo in EUR o disponibilità effettiva non verificabili.')
    candidates = [o for o in offers if (o.get('listing') or {}).get('listingId') == listing_id]
    actual_offer = None
    if candidates:
        if len(candidates) != 1:
            raise Conflict('Più offerte Inventory corrispondono alla stessa inserzione.')
        offer = candidates[0]
        if offer.get('status') != 'PUBLISHED' or offer.get('format') != 'FIXED_PRICE' or offer.get('marketplaceId') != ebay.MARKETPLACE or not offer.get('offerId'):
            raise Conflict('Offerta Inventory non pubblicata o marketplace non corrispondente.')
        actual_offer = offer['offerId']
    if offer_id is not None and actual_offer != offer_id:
        raise Conflict('Offerta Inventory diversa da quella selezionata.')
    data = {'title': parsed['title'], 'price': _money(row['price']), 'currency': 'EUR', 'quantity': row['quantity'],
            'offer_id': actual_offer, 'kind': 'inventory' if actual_offer else 'trading'}
    return data, {'offer_count': len(offers), 'duration': item.findtext('ListingDuration', '', ns), 'variant_sold': sold,
                  'tracking_by_sku': item.findtext('InventoryTrackingMethod', '', ns) == 'SKU'}


async def probe_catalog_update(db, *, listing_id, sku, variation_specifics=None, offer_id=None):
    token = await ebay._access_token(db)
    async with httpx.AsyncClient(timeout=20) as client:
        data, _ = await _probe(client, token, listing_id, sku or '', variation_specifics, offer_id)
        return data


async def _inventory_write(client, token, sku, offer_id, offer_count, price, quantity):
    offer = {'offerId': offer_id}
    change = {'sku': sku, 'offers': [offer]}
    if price is not None:
        offer['price'] = {'currency': 'EUR', 'value': price}
    if quantity is not None:
        inventory = await client.get(ebay.INVENTORY_API + '/inventory_item/' + quote(sku, safe=''), headers=_rest_headers(token))
        if inventory.status_code != 200:
            raise Conflict('Giacenza complessiva dello SKU Inventory non verificabile.')
        detail = inventory.json()
        stock = detail.get('availability', {}).get('shipToLocationAvailability', {})
        global_qty = stock.get('quantity')
        if detail.get('sku') != sku or type(global_qty) is not int:
            raise Conflict('Giacenza complessiva dello SKU Inventory non verificabile.')
        # An offer cap can be changed without touching the common stock pool. Only grow the
        # pool if this is its sole offer and eBay does not allocate stock by location.
        if quantity > global_qty:
            if offer_count != 1 or stock.get('availabilityDistributions') or detail['availability'].get('pickupAtLocationAvailability'):
                raise Conflict('La quantità supera lo stock condiviso con altri magazzini o offerte.')
            change['shipToLocationAvailability'] = {'quantity': quantity}
        offer['availableQuantity'] = quantity
    try:
        response = await client.post(ebay.INVENTORY_API + '/bulk_update_price_quantity', headers=_rest_headers(token),
                                     json={'requests': [change]})
        if response.status_code in {401, 403, 404, 405, 410}:
            raise Conflict(f'eBay non consente la modifica Inventory (HTTP {response.status_code}).')
        body = response.json()
    except (httpx.RequestError, ValueError) as exc:
        raise OutcomeUnknown('Invio a Inventory effettuato, risposta non verificabile.') from exc
    rows = body.get('responses', []) if isinstance(body, dict) else []
    if not response.is_success or not rows or not all(isinstance(r, dict) and r.get('statusCode') == 200 and not r.get('errors') and
              r.get('offerId') in (None, offer_id) and r.get('sku') in (None, sku) for r in rows):
        raise OutcomeUnknown('Inventory non ha confermato tutti i valori inviati. Controlla l’inserzione.')
    if not any(r.get('offerId') == offer_id for r in rows):
        raise OutcomeUnknown('Conferma eBay priva dell’ID offerta richiesto.')


async def apply_catalog_update(db, *, listing_id, sku, expected_price, expected_quantity, price, quantity, variation_specifics=None, offer_id=None):
    sku = sku or ''
    if quantity is not None and (type(quantity) is not int or quantity < 0):
        raise Conflict('Disponibilità non valida.')
    if price is not None:
        price = _money(price)
    token = await ebay._access_token(db)
    async with httpx.AsyncClient(timeout=20) as client:
        before, metadata = await _probe(client, token, listing_id, sku, variation_specifics, offer_id)
        if before['price'] != _money(expected_price) or before['quantity'] != expected_quantity or before['offer_id'] != offer_id:
            raise Conflict('Inserzione diversa dall’anteprima. Aggiorna il confronto prima di procedere.')
        if price == before['price']:
            price = None
        if quantity == before['quantity']:
            quantity = None
        if price is None and quantity is None:
            return before
        if quantity == 0:
            prefs = await _trading(client, token, 'GetUserPreferences', _xml_request('GetUserPreferences', [('ShowOutOfStockControlPreference', 'true')]))
            if prefs.findtext('OutOfStockControlPreference', namespaces=ebay._NS) != 'true' or metadata['duration'] != 'GTC':
                raise Conflict('Azzeramento sospeso: l’opzione eBay Esaurito deve essere attiva su un’inserzione senza scadenza.')
            if before['kind'] == 'trading' and variation_specifics is not None and not metadata['variant_sold']:
                raise Conflict('Azzeramento sospeso: eBay potrebbe rimuovere questa variante senza vendite.')
        if before['kind'] == 'inventory':
            try:
                await _inventory_write(client, token, sku, offer_id, metadata['offer_count'], price, quantity)
            except (httpx.RequestError, ValueError) as exc:
                raise ebay.EbayError('Impossibile verificare lo stock Inventory prima dell’invio.') from exc
        else:
            # Target existing legacy listings by immutable ItemID, adding the exact variation SKU when required.
            req = _xml_request('ReviseInventoryStatus', [])
            change = ET.SubElement(req, 'InventoryStatus')
            ET.SubElement(change, 'ItemID').text = listing_id
            if sku and (variation_specifics is not None or metadata['tracking_by_sku']):
                ET.SubElement(change, 'SKU').text = sku
            if price is not None:
                ET.SubElement(change, 'StartPrice', currencyID='EUR').text = price
            if quantity is not None:
                ET.SubElement(change, 'Quantity').text = str(quantity)
            response = await _trading(client, token, 'ReviseInventoryStatus', req, write=True)
            confirmed = response.findall('InventoryStatus', ebay._NS)
            if (len(confirmed) != 1 or confirmed[0].findtext('ItemID', '', ebay._NS) != listing_id
                    or confirmed[0].findtext('SKU', '', ebay._NS) != sku):
                raise OutcomeUnknown('eBay non ha confermato l’inserzione e lo SKU richiesti.')
        try:
            after, _ = await _probe(client, token, listing_id, sku, variation_specifics, offer_id)
        except Exception as exc:
            raise OutcomeUnknown('Aggiornamento inviato. Impossibile rileggere i valori su eBay.') from exc
        if (after['offer_id'] != before['offer_id'] or after['price'] != (price or before['price'])
                or after['quantity'] != (before['quantity'] if quantity is None else quantity)):
            raise OutcomeUnknown('I valori riletti da eBay differiscono dalla modifica approvata. Verifica prima di ripetere.')
        return after
