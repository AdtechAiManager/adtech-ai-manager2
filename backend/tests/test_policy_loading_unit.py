import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

import ebay


def response_data(path):
    if path.endswith('/payment_policy'):
        return {'paymentPolicies': [{'paymentPolicyId': 'payment', 'name': 'Pagamento'}]}
    if path.endswith('/fulfillment_policy'):
        return {'fulfillmentPolicies': [{'fulfillmentPolicyId': 'shipping', 'name': 'BRT'}]}
    if path.endswith('/return_policy'):
        return {'returnPolicies': [{'returnPolicyId': 'returns', 'name': 'Reso 30 giorni'}]}
    return {'locations': [{'merchantLocationKey': 'cava', 'name': 'Cava'}, {'merchantLocationKey': 'china', 'name': 'Cina'}]}


class PolicyLoadingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SimpleNamespace(app_config=SimpleNamespace(find_one=AsyncMock(return_value={'value': ['cava']})))
        self.token = AsyncMock(return_value='token')
        self.token_patch = patch('ebay._access_token', self.token)
        self.token_patch.start()

    async def asyncTearDown(self):
        self.token_patch.stop()

    async def load_with_transport(self, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch('ebay.httpx.AsyncClient', return_value=client):
            data = await ebay.list_policies(self.db)
        self.assertTrue(client.is_closed)
        return data

    async def test_all_four_requests_start_before_any_finishes(self):
        started = 0
        all_started = asyncio.Event()

        async def handler(request):
            nonlocal started
            started += 1
            if started == 4:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), timeout=2)
            self.assertEqual(request.headers['authorization'], 'Bearer token')
            return httpx.Response(200, json=response_data(request.url.path))

        data = await self.load_with_transport(handler)
        self.assertEqual(started, 4)
        self.token.assert_awaited_once_with(self.db)
        self.assertEqual(data['locations'], [{'id': 'cava', 'name': 'Cava'}])
        self.assertEqual(data['payment_policy'], [{'id': 'payment', 'name': 'Pagamento'}])
        self.assertEqual(data['errors'], {})

    async def test_section_failure_preserves_other_sections_and_opt_in_hint(self):
        async def handler(request):
            if request.url.path.endswith('/return_policy'):
                return httpx.Response(403, json={'errors': [{'errorId': 20403, 'message': 'not eligible for Business Policy'}]})
            return httpx.Response(200, json=response_data(request.url.path))

        data = await self.load_with_transport(handler)
        self.assertEqual(data['return_policy'], [])
        self.assertIn('return_policy', data['errors'])
        self.assertTrue(data['payment_policy'])
        self.assertTrue(data['locations'])
        self.assertTrue(data['needs_policy_opt_in'])

    async def test_timeout_remains_isolated_to_affected_section(self):
        async def handler(request):
            if request.url.path.endswith('/location'):
                raise httpx.ReadTimeout('Timed out', request=request)
            return httpx.Response(200, json=response_data(request.url.path))

        data = await self.load_with_transport(handler)
        self.assertEqual(data['locations'], [])
        self.assertEqual(set(data['errors']), {'locations'})
        self.assertTrue(data['fulfillment_policy'])

    async def test_expired_token_still_refreshes_and_retries(self):
        requests = []

        async def handler(request):
            requests.append(request.headers['authorization'])
            return httpx.Response(401 if len(requests) == 1 else 200, json={})

        self.token.side_effect = ['old', 'new']
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await ebay.api(self.db, 'GET', ebay.ACCOUNT_API + '/payment_policy', client=client)
        self.assertEqual(requests, ['Bearer old', 'Bearer new'])
        self.token.assert_awaited_with(self.db, force_refresh=True)

    async def test_existing_callers_still_receive_the_response(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(204)))
        with patch('ebay.httpx.AsyncClient', return_value=client):
            result = await ebay.api(self.db, 'POST', ebay.INVENTORY_API + '/location/test', {'name': 'test'})
        self.assertEqual(result, {})
        self.assertTrue(client.is_closed)


if __name__ == '__main__':
    unittest.main()
