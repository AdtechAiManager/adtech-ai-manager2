import json
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import AsyncMock, patch

import httpx

import ebay
import ebay_catalog_update as update

NS = ebay._NS


def xml(call, contents):
    return httpx.Response(200, content=(f'<{call}Response xmlns="{ebay._TRADING_NAMESPACE}">'
                                        f'<Ack>Success</Ack>{contents}</{call}Response>').encode())


class CatalogUpdateClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stock = 5
        self.price = '15.00'
        self.offers = []
        self.writes = []
        self.variant = False
        self.market = 'Italy'
        self.owner = 'seller'
        self.global_stock = 5
        self.zero_allowed = False
        self.omit_offer_confirmation = False
        self.consume_write_without_reply = False
        self.apply_updates = True
        self.allocations = []
        self.token = patch('ebay._access_token', AsyncMock(return_value='offline'))
        self.token.start()
        self.addCleanup(self.token.stop)

    def offer(self, offer_id='44', listing='123', marketplace='EBAY_IT'):
        return {'sku': 'one', 'offerId': offer_id, 'listing': {'listingId': listing}, 'format': 'FIXED_PRICE',
                'status': 'PUBLISHED', 'marketplaceId': marketplace}

    def handle(self, request):
        call = request.headers.get('X-EBAY-API-CALL-NAME')
        if call == 'GetUser':
            return xml(call, '<User><UserID>seller</UserID></User>')
        if call == 'GetItem':
            self.assertEqual(ET.fromstring(request.content).findtext('ItemID', namespaces=NS), '123')
            values = (f'<SKU>one</SKU><Quantity>{self.stock + 2}</Quantity>'
                      f'<SellingStatus><QuantitySold>2</QuantitySold><ListingStatus>Active</ListingStatus>'
                      f'<CurrentPrice currencyID="EUR">{self.price}</CurrentPrice></SellingStatus>')
            row = values
            if self.variant:
                row = ('<SellingStatus><ListingStatus>Active</ListingStatus></SellingStatus><Variations><Variation>'
                       '<VariationSpecifics><NameValueList><Name>Size</Name><Value>M</Value></NameValueList></VariationSpecifics>'
                       f'<StartPrice currencyID="EUR">{self.price}</StartPrice>{values}</Variation></Variations>')
            return xml(call, f'<Item><ItemID>123</ItemID><ListingType>FixedPriceItem</ListingType><Site>{self.market}</Site>'
                       f'<Seller><UserID>{self.owner}</UserID></Seller><ListingDuration>GTC</ListingDuration>{row}</Item>')
        if call == 'GetUserPreferences':
            return xml(call, f'<OutOfStockControlPreference>{str(self.zero_allowed).lower()}</OutOfStockControlPreference>')
        if call == 'ReviseInventoryStatus':
            data = ET.fromstring(request.content).find('InventoryStatus', NS)
            self.writes.append({c.tag.split('}')[-1]: c.text for c in data})
            if self.apply_updates:
                self.stock = int(data.findtext('Quantity', str(self.stock), NS))
                self.price = data.findtext('StartPrice', self.price, NS)
            if self.consume_write_without_reply:
                raise httpx.ReadTimeout('no response', request=request)
            return xml(call, '<InventoryStatus><ItemID>123</ItemID><SKU>one</SKU></InventoryStatus>')
        if request.method == 'GET' and request.url.path.endswith('/offer'):
            self.assertNotIn('marketplace_id', request.url.params)
            self.assertEqual(request.url.params['sku'], 'one')
            if not self.offers:
                return httpx.Response(404, json={'errors': [{'errorId': 25713}]})
            return httpx.Response(200, json={'total': len(self.offers), 'offers': self.offers})
        if request.method == 'GET' and request.url.path.endswith('/inventory_item/one'):
            stock = {'quantity': self.global_stock, 'availabilityDistributions': self.allocations}
            return httpx.Response(200, json={'sku': 'one', 'availability': {'shipToLocationAvailability': stock}})
        self.assertEqual(request.url.path, '/sell/inventory/v1/bulk_update_price_quantity')
        change, = json.loads(request.content)['requests']
        self.writes.append(change)
        target, = change['offers']
        if self.apply_updates:
            self.stock = target.get('availableQuantity', self.stock)
            self.price = target.get('price', {}).get('value', self.price)
        responses = [{'statusCode': 200, 'sku': 'one'}]
        if not self.omit_offer_confirmation:
            responses.append({'statusCode': 200, 'offerId': target['offerId']})
        return httpx.Response(200, json={'responses': responses})

    async def apply(self, **args):
        parameters = {'listing_id': '123', 'sku': 'one', 'expected_price': '15.0', 'expected_quantity': 5,
                      'price': None, 'quantity': None, **args}
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        with patch.object(update.httpx, 'AsyncClient', return_value=client):
            return await update.apply_catalog_update(None, **parameters)

    async def test_variant_target_and_price_only(self):
        self.variant = True
        after = await self.apply(variation_specifics=[{'name': 'Size', 'values': ['M']}], price='18.90')
        self.assertEqual(self.writes, [{'ItemID': '123', 'SKU': 'one', 'StartPrice': '18.90'}])
        self.assertEqual(after['price'], '18.90')
        self.assertEqual(after['quantity'], 5)

    async def test_stale_price_wrong_seller_site_and_variation(self):
        with self.assertRaises(update.Conflict):
            await self.apply(expected_price='14.99', quantity=1)
        self.owner = 'other'
        with self.assertRaises(update.Conflict):
            await self.apply(price='14.99')
        self.owner, self.market = 'seller', 'France'
        with self.assertRaises(update.Conflict):
            await self.apply(price='14.99')
        self.market, self.variant = 'Italy', True
        with self.assertRaises(update.Conflict):
            await self.apply(price='14.99', variation_specifics=[{'name': 'Size', 'values': ['S']}])
        self.assertEqual(self.writes, [])

    async def test_zero_checks_out_of_stock_preference(self):
        with self.assertRaises(update.Conflict):
            await self.apply(quantity=0)
        self.zero_allowed = True
        after = await self.apply(quantity=0)
        self.assertEqual(after['quantity'], 0)
        self.assertEqual(self.writes, [{'ItemID': '123', 'Quantity': '0'}])

    async def test_timing_out_or_unconfirmed_never_resubmits(self):
        self.consume_write_without_reply = True
        with self.assertRaises(update.OutcomeUnknown):
            await self.apply(quantity=1)
        self.consume_write_without_reply = False
        self.apply_updates = False
        with self.assertRaises(update.OutcomeUnknown):
            await self.apply(expected_quantity=1, quantity=2)
        self.assertEqual(len(self.writes), 2)

    async def test_shared_sku_revises_only_one_offer_within_stock_pool(self):
        self.offers = [self.offer(), self.offer('22', '211', 'EBAY_DE')]
        await self.apply(offer_id='44', quantity=3)
        self.assertEqual(self.writes, [{'sku': 'one', 'offers': [{'offerId': '44', 'availableQuantity': 3}]}])
        with self.assertRaises(update.Conflict):
            await self.apply(offer_id='44', expected_quantity=3, quantity=8)
        self.assertEqual(len(self.writes), 1)

    async def test_single_offer_single_stock_pool_can_increase(self):
        self.offers = [self.offer()]
        await self.apply(offer_id='44', quantity=12, price='11')
        self.assertEqual(self.writes, [{'sku': 'one', 'shipToLocationAvailability': {'quantity': 12},
                                       'offers': [{'offerId': '44', 'availableQuantity': 12,
                                                   'price': {'currency': 'EUR', 'value': '11.00'}}]}])

    async def test_changed_offer_missing_ack_and_distributed_stock(self):
        self.offers = [self.offer()]
        with self.assertRaises(update.Conflict):
            await self.apply(offer_id='22', quantity=2)
        self.allocations = [{'merchantLocationKey': 'cava', 'quantity': 5}]
        with self.assertRaises(update.Conflict):
            await self.apply(offer_id='44', quantity=20)
        self.omit_offer_confirmation = True
        with self.assertRaises(update.OutcomeUnknown):
            await self.apply(offer_id='44', price='12.30')
        self.assertEqual(len(self.writes), 1)

    async def test_publish_checks_current_offers_including_foreign_and_unpublished(self):
        async def check(ended=None):
            client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
            with patch.object(update.httpx, 'AsyncClient', return_value=client):
                await update.check_publish_sku(None, 'one', ended_offer_id=ended)

        await check()
        with self.assertRaises(update.Conflict):
            await check('44')
        self.offers = [self.offer()]
        with self.assertRaises(update.Conflict):
            await check('44')
        self.offers[0].update(status='UNPUBLISHED', listing={})
        with self.assertRaises(update.Conflict):
            await check()
        await check('44')
        self.offers.append(self.offer('22', '211', 'EBAY_DE'))
        with self.assertRaises(update.Conflict):
            await check('44')
        self.assertEqual(self.writes, [])

