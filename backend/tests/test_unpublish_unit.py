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
        import powertech_stock as pt
        listing = {"item_id": "123", "target": 5}
        terminal = {"status": "ACTIVE", "price": 49.90}

        async def change(*args):
            terminal["status"] = "ENDED"
            return {}

        async def write(ops, **kwargs):
            self.assertEqual(len(ops), 1)
            query = ops[0]._filter
            self.assertEqual(query["status"], {"$ne": "ENDED"})
            self.assertEqual(query["ebay_item_id"], "123")
            self.assertNotIn("price", ops[0]._doc["$set"])
            if terminal["status"] != query["status"]["$ne"]:
                terminal.update(ops[0]._doc["$set"])

        from unittest.mock import patch
        db = SimpleNamespace(listings=SimpleNamespace(bulk_write=AsyncMock(side_effect=write)))
        with patch.object(pt.ebay, "status", AsyncMock(return_value={"connected_at": "grant"})), \
                patch.object(pt.active_ebay, "update_quantities", side_effect=change):
            await pt.apply_snapshot(db, {"errors": 0, "matched": 1}, {"connected_at": "grant"},
                                    [], {}, [listing], [listing])
        db.listings.bulk_write.assert_awaited_once()
        self.assertEqual(terminal, {"status": "ENDED", "price": 49.90})
