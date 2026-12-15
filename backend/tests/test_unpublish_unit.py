import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from fastapi import HTTPException
import ebay


def load_function(name, namespace):
    tree = ast.parse((Path(__file__).parents[1] / 'server.py').read_text())
    node = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'server.py', 'exec'), namespace)
    return namespace[name]


class UnpublishTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.listing = {'id': 'listing-1', 'product_id': 'product-1', 'mode': 'live', 'offer_id': 'offer-1', 'status': 'ACTIVE'}
        self.db = SimpleNamespace(
            listings=SimpleNamespace(find_one=AsyncMock(return_value=self.listing), update_one=AsyncMock()),
            products=SimpleNamespace(update_one=AsyncMock()),
        )
        self.withdraw = AsyncMock()
        self.log = AsyncMock()
        self.end = load_function('unpublish', {'db': self.db, 'ebay': SimpleNamespace(withdraw=self.withdraw, EbayError=ebay.EbayError),
                                             'HTTPException': HTTPException, 'now_iso': lambda: 'now', 'log_event': self.log})

    async def test_live_listing_is_withdrawn_before_local_state_changes(self):
        async def withdraw(*args):
            self.db.listings.update_one.assert_not_awaited()
            self.db.products.update_one.assert_not_awaited()
        self.withdraw.side_effect = withdraw
        self.assertEqual(await self.end('product-1'), {'ok': True})
        self.withdraw.assert_awaited_once_with(self.db, 'offer-1')
        self.assertEqual(self.db.listings.update_one.await_args.args[1]['$set']['status'], 'ENDED')
        self.assertIsNone(self.db.listings.update_one.await_args.args[1]['$set']['error'])
        self.db.products.update_one.assert_awaited_once_with({'id': 'product-1'}, {'$set': {'published': False}})

    async def test_ebay_error_keeps_local_listing_and_product_unchanged(self):
        self.withdraw.side_effect = ebay.EbayError('eBay rifiuta la chiusura')
        with self.assertRaises(HTTPException) as error:
            await self.end('product-1')
        self.assertEqual(error.exception.status_code, 502)
        self.db.listings.update_one.assert_not_awaited()
        self.db.products.update_one.assert_not_awaited()

    async def test_live_listing_without_offer_reference_is_not_marked_ended(self):
        self.listing.pop('offer_id')
        with self.assertRaises(HTTPException) as error:
            await self.end('product-1')
        self.assertEqual(error.exception.status_code, 409)
        self.withdraw.assert_not_awaited()
        self.db.listings.update_one.assert_not_awaited()

    async def test_missing_listing_returns_not_found(self):
        self.db.listings.find_one.return_value = None
        with self.assertRaises(HTTPException) as error:
            await self.end('missing')
        self.assertEqual(error.exception.status_code, 404)
        self.db.products.update_one.assert_not_awaited()

    async def test_ended_listing_is_idempotent(self):
        self.listing['status'] = 'ENDED'
        self.assertEqual(await self.end('product-1'), {'ok': True})
        self.withdraw.assert_not_awaited()
        self.db.listings.update_one.assert_not_awaited()

    async def test_mock_listing_does_not_contact_ebay(self):
        self.listing['mode'] = 'mock'
        await self.end('product-1')
        self.withdraw.assert_not_awaited()
        self.db.listings.update_one.assert_awaited_once()


class SyncTerminationTests(unittest.IsolatedAsyncioTestCase):
    async def test_in_flight_sync_cannot_restore_an_ended_listing(self):
        row = {'id': 'listing-1', 'product_id': 'product-1', 'mode': 'live', 'offer_id': 'offer-1', 'status': 'ACTIVE'}

        class Listings:
            def find(self, *args):
                async def rows():
                    yield row.copy()
                return rows()

            async def update_one(self, query, update):
                self.last_query = query
                if query.get('status') == {'$ne': 'ENDED'} and row['status'] == 'ENDED':
                    return
                row.update(update['$set'])

        async def update_stock(*args):
            row['status'] = 'ENDED'
            return {'responses': []}

        listings = Listings()
        db = SimpleNamespace(listings=listings, products=SimpleNamespace(find_one=AsyncMock(return_value={'sku': 'SKU-1', 'quantity': 1, 'price': 9.9})))
        sync = load_function('_sync_listings', {'db': db, 'ebay': SimpleNamespace(update_price_quantity=update_stock, EbayError=ebay.EbayError),
                                              'now_iso': lambda: 'now', 'log_event': AsyncMock(), '_stock_status': lambda quantity: 'ACTIVE'})
        await sync()
        self.assertEqual(row['status'], 'ENDED')
        self.assertEqual(listings.last_query['status'], {'$ne': 'ENDED'})
