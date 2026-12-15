import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException, Request

import ebay
from location_management import build_location_management_router, inventory_locations


class Collection:
    def __init__(self):
        self.docs = {}

    async def find_one(self, query):
        return self.docs.get(query['key'])

    async def update_one(self, query, update, upsert=False):
        self.docs[query['key']] = {'key': query['key'], **update['$set']}


class Database:
    def __init__(self):
        self.app_config = Collection()


LOCATIONS = [
    {'merchantLocationKey': 'lecce', 'name': 'Lecce'},
    {'merchantLocationKey': 'cava', 'name': 'Cava'},
    {'merchantLocationKey': 'pl', 'name': 'Polonia'},
    {'merchantLocationKey': 'cn', 'name': '<script>Cina</script>'},
]


class LocationManagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()

        async def auth(request: Request):
            if request.cookies.get('session') != 'test':
                raise HTTPException(401, 'Accesso richiesto')

        app = FastAPI()
        app.include_router(build_location_management_router(self.db, auth))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://test', cookies={'session': 'test'})
        self.api = patch('ebay.api', new=AsyncMock(return_value={'locations': LOCATIONS, 'total': 4}))
        self.calls = self.api.start()
        self.token = patch('ebay._access_token', new=AsyncMock(return_value='test-token'))
        self.token.start()

    async def asyncTearDown(self):
        self.api.stop()
        self.token.stop()
        await self.client.aclose()

    async def test_pages_and_data_require_authentication(self):
        self.client.cookies.clear()
        for path in ['', '/data']:
            response = await self.client.get('/api/ebay/location-manager' + path)
            self.assertEqual(response.status_code, 401)
        self.calls.assert_not_awaited()

    async def test_visibility_hides_only_application_options(self):
        response = await self.client.post('/api/ebay/location-manager/visibility', json={'keys': ['lecce', 'cava', 'pl']})
        self.assertEqual(response.status_code, 200)
        data = (await self.client.get('/api/ebay/location-manager/data')).json()
        self.assertEqual(len(data['locations']), 4)
        self.assertEqual(data['visible_keys'], ['lecce', 'cava', 'pl'])
        self.assertTrue(all(call.args[1] == 'GET' for call in self.calls.await_args_list))

    async def test_invalid_or_empty_selection_is_rejected(self):
        for keys, expected in [([], 422), (['unknown'], 400)]:
            response = await self.client.post('/api/ebay/location-manager/visibility', json={'keys': keys})
            self.assertEqual(response.status_code, expected)
        self.assertNotIn('ebay_location_visibility', self.db.app_config.docs)

    async def test_selected_publishing_location_cannot_be_hidden(self):
        self.db.app_config.docs['ebay_settings'] = {'value': {'merchant_location_key': 'cn'}}
        response = await self.client.post('/api/ebay/location-manager/visibility', json={'keys': ['lecce']})
        self.assertEqual(response.status_code, 409)

    async def test_ebay_failure_does_not_save_selection(self):
        self.calls.side_effect = ebay.EbayError('eBay non disponibile')
        response = await self.client.post('/api/ebay/location-manager/visibility', json={'keys': ['lecce']})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('ebay_location_visibility', self.db.app_config.docs)

    async def test_location_pagination(self):
        self.calls.side_effect = [{'locations': LOCATIONS[:2], 'total': 4}, {'locations': LOCATIONS[2:], 'total': 4}]
        self.assertEqual(len(await inventory_locations(self.db)), 4)
        self.assertIn('offset=2', self.calls.await_args_list[-1].args[2])

    async def test_policies_respect_saved_visibility(self):
        self.db.app_config.docs['ebay_location_visibility'] = {'value': ['lecce', 'cava', 'pl']}
        result = await ebay.list_policies(self.db)
        self.assertEqual([loc['name'] for loc in result['locations']], ['Lecce', 'Cava', 'Polonia'])

    async def test_without_visibility_setting_all_locations_remain_available(self):
        result = await ebay.list_policies(self.db)
        self.assertEqual(len(result['locations']), 4)


if __name__ == '__main__':
    unittest.main()
