import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request

import ebay
from active_listings import build_active_listings_router


RUN_ID = 'f7d8ff72-ca58-43aa-a027-b1b63cc1dc38'
SAMSUNG = {'listing_id': '281111111111', 'title': 'Samsung 43', 'sku': '50441', 'variations': []}


class ActiveSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.active = {'import_id': 'old', 'batches': ['old-batch'], 'total_entries': 1,
                       'imported_at': '2026-12-15T12:00:00+00:00', 'connected_at': 'existing-grant'}
        self.pending = {'import_id': RUN_ID, 'batches': ['new-batch'], 'count': 200, 'total_entries': 201,
                        'total_pages': 2, 'next_page': 2, 'connected_at': 'existing-grant'}
        self.state = AsyncMock()
        self.state.find_one.return_value = {'active': self.active, 'pending': self.pending}
        self.rows = Mock()
        self.rows.insert_many = AsyncMock()
        self.rows.update_many = AsyncMock()
        self.rows.find_one = AsyncMock(return_value=None)
        self.rows.count_documents = AsyncMock(return_value=1)
        self.rows.delete_many = AsyncMock()
        self.rows.find.return_value.sort.return_value.skip.return_value.limit.return_value.to_list = AsyncMock(
            return_value=[{'item': SAMSUNG}])
        # Only the two observation collections exist: using managed products, listings or publishing fails the test.
        db = SimpleNamespace(ebay_active_state=self.state, ebay_active_rows=self.rows)
        self.status = AsyncMock(return_value={'configured': True, 'connected': True, 'connected_at': 'existing-grant'})
        self.read = AsyncMock()
        for name, mock in [('status', self.status), ('active_listings_page', self.read)]:
            patcher = patch.object(ebay, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

        async def auth(request: Request):
            if request.cookies.get('session') != 'test':
                raise HTTPException(401)

        private_api = APIRouter(prefix='/api', dependencies=[Depends(auth)])
        private_api.include_router(build_active_listings_router(db))
        app = FastAPI()
        app.include_router(private_api)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                        base_url='https://test',
                                        cookies={'session': 'test'})
        self.addAsyncCleanup(self.client.aclose)

    async def import_second_page(self):
        return await self.client.post('/api/ebay/active-listings/import', json={'import_id': RUN_ID, 'page': 2})

    async def test_private_routes_and_disconnected_import_never_access_listings(self):
        self.client.cookies.clear()
        self.assertEqual((await self.client.get('/api/ebay/active-listings')).status_code, 401)
        self.assertEqual((await self.import_second_page()).status_code, 401)
        self.status.assert_not_awaited()
        self.client.cookies.set('session', 'test')
        self.status.return_value['connected'] = False
        self.assertEqual((await self.import_second_page()).status_code, 409)
        self.read.assert_not_awaited()
        self.state.update_one.assert_not_awaited()

    async def test_failed_or_repeated_later_page_keeps_existing_snapshot_searchable(self):
        for failure, expected in [(ebay.EbayError('pagina 2 non disponibile'), 502), (None, 409)]:
            with self.subTest(failure=failure):
                self.read.side_effect = failure
                self.read.return_value = {'items': [SAMSUNG], 'total_entries': 201, 'total_pages': 2}
                self.rows.find_one.return_value = {'_id': 'duplicate'}
                self.assertEqual((await self.import_second_page()).status_code, expected)
                self.state.update_one.assert_not_awaited()
                self.rows.insert_many.assert_not_awaited()
                result = await self.client.get('/api/ebay/active-listings', params={'q': '50441'})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()['items'], [SAMSUNG])
                query = self.rows.find.call_args.args[0]
                self.assertEqual(query['batch_id'], {'$in': ['old-batch']})
                self.assertIn({'item.sku': '50441'}, query['$or'])
                self.assertIn({'item.variations.sku': '50441'}, query['$or'])

    async def test_new_or_disconnected_account_cannot_read_the_previous_accounts_snapshot(self):
        for connected in [True, False]:
            with self.subTest(connected=connected):
                self.status.return_value.update(connected=connected, connected_at='new-grant')
                response = await self.client.get('/api/ebay/active-listings')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['items'], [])
                self.assertIsNone(response.json()['imported_at'])
                self.rows.find.assert_not_called()
                self.read.assert_not_awaited()

    async def test_first_page_stages_changes_until_remaining_pages_succeed(self):
        self.state.find_one_and_update.return_value = {'active': self.active}
        self.state.update_one.return_value = SimpleNamespace(matched_count=1)
        self.read.return_value = {'items': [dict(SAMSUNG, listing_id=str(i)) for i in range(200)],
                                  'total_entries': 201, 'total_pages': 2}
        response = await self.client.post('/api/ebay/active-listings/import')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['next_page'], 2)
        self.assertIsNone(response.json()['imported_at'])
        self.assertEqual(set(self.state.update_one.await_args.args[1]['$set']), {'pending'})
        self.assertEqual(len(self.rows.insert_many.await_args.args[0]), 200)
        self.assertEqual(self.read.await_args.kwargs, {'page': 1, 'page_size': 200})

    async def test_complete_run_promotes_once_and_retry_skips_ebay(self):
        self.read.return_value = {'items': [SAMSUNG], 'total_entries': 201, 'total_pages': 2}
        self.state.update_one.return_value = SimpleNamespace(matched_count=1)
        response = await self.import_second_page()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()['next_page'])
        criteria, update = self.state.update_one.await_args.args
        self.assertEqual(criteria['pending.import_id'], RUN_ID)
        self.assertEqual(criteria['pending.next_page'], 2)
        active = update['$set']['active']
        staged, = self.rows.insert_many.await_args.args[0]
        self.assertEqual(active['batches'], ['new-batch', staged['batch_id']])
        self.assertEqual(staged['item'], SAMSUNG)
        self.state.find_one.return_value = {'active': active}
        self.assertEqual((await self.import_second_page()).json(), response.json())
        self.read.assert_awaited_once()
        self.rows.insert_many.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
