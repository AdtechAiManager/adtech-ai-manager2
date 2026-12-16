import unittest
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET

import httpx

import ebay


NS = 'urn:ebay:apis:eBLBaseComponents'
ITEM_XML = '''
<Item>
    <ItemID>281111111111</ItemID><Title>Samsung TV 43</Title><SKU>50441</SKU>
    <Quantity>5</Quantity><QuantityAvailable>2</QuantityAvailable>
    <SellingStatus><CurrentPrice currencyID="EUR">299.90</CurrentPrice></SellingStatus>
    <Variations><Variation>
        <SKU>50441-BLU</SKU><Quantity>4</Quantity>
        <SellingStatus><QuantitySold>3</QuantitySold><CurrentPrice currencyID="EUR">299.90</CurrentPrice></SellingStatus>
        <StartPrice currencyID="EUR">301.25</StartPrice>
        <VariationSpecifics><NameValueList><Name>Colore</Name><Value>Blu</Value></NameValueList></VariationSpecifics>
    </Variation></Variations>
</Item>'''


def selling_response(body, ack='Success'):
    return f'<GetMyeBaySellingResponse xmlns="{NS}"><Ack>{ack}</Ack>{body}</GetMyeBaySellingResponse>'.encode()


def active_response(items, total, pages):
    return selling_response(f'<ActiveList><ItemArray>{items}</ItemArray><PaginationResult>'
                            f'<TotalNumberOfEntries>{total}</TotalNumberOfEntries>'
                            f'<TotalNumberOfPages>{pages}</TotalNumberOfPages>'
                            '</PaginationResult></ActiveList>')


class ActiveListingsClientTests(unittest.IsolatedAsyncioTestCase):
    async def read_page(self, payload, **kwargs):
        calls = []

        def reply(request):
            calls.append(request)
            self.assertEqual(request.method, 'POST')
            self.assertEqual(request.url.path, '/ws/api.dll')
            self.assertEqual(request.headers['X-EBAY-API-CALL-NAME'], 'GetMyeBaySelling')
            self.assertEqual(request.headers['X-EBAY-API-SITEID'], '101')
            self.assertEqual(request.headers['X-EBAY-API-IAF-TOKEN'], 'test-token')
            return httpx.Response(200, content=payload)

        client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        with patch.object(ebay, '_access_token', AsyncMock(return_value='test-token')), \
             patch.object(httpx, 'AsyncClient', return_value=client):
            result = await ebay.active_listings_page(object(), **kwargs)
        self.assertEqual(len(calls), 1)
        return result, ET.fromstring(calls[0].content)

    async def test_paged_request_reads_legacy_listings_and_preserves_variant_details(self):
        result, request = await self.read_page(active_response(ITEM_XML, 2, 2), page=2, page_size=1)
        self.assertEqual(request.tag, '{%s}GetMyeBaySellingRequest' % NS)
        self.assertEqual(request.findtext('{*}ActiveList/{*}Pagination/{*}PageNumber'), '2')
        self.assertEqual(request.findtext('{*}ActiveList/{*}Pagination/{*}EntriesPerPage'), '1')
        self.assertNotEqual(request.findtext('{*}HideVariations'), 'true')
        self.assertEqual((result['page'], result['total_pages'], result['total_entries']), (2, 2, 2))
        item, = result['items']
        self.assertEqual((item['listing_id'], item['sku'], item['quantity']), ('281111111111', '50441', 2))
        self.assertEqual((item['price'], item['currency']), ('299.90', 'EUR'))
        variant, = item['variations']
        self.assertEqual((variant['sku'], variant['quantity'], variant['price']), ('50441-BLU', 1, '301.25'))
        self.assertEqual(variant['specifics'], [{'name': 'Colore', 'values': ['Blu']}])

    async def test_first_page_can_describe_an_empty_store(self):
        result, _ = await self.read_page(active_response('', 0, 0), page=1, page_size=200)
        self.assertEqual((result['items'], result['total_entries']), ([], 0))

    async def test_error_or_invalid_xml_cannot_be_mistaken_for_an_empty_store(self):
        error = '<Errors><ErrorCode>10007</ErrorCode><LongMessage>System error</LongMessage></Errors>'
        for response in [selling_response(error, ack='Failure'), b'<unclosed>']:
            with self.subTest(response=response), self.assertRaises(ebay.EbayError):
                await self.read_page(response, page=1, page_size=200)


if __name__ == '__main__':
    unittest.main()
