"""Offline regression tests for verified pairs of classic eBay listings."""
import unittest
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET

import httpx
import active_ebay as sync

P, S = '257868411763', '257884173632'


def listing(key, qty, target, **extra):
    return {'item_id': key, 'sku': '48522', 'supplier_sku': '48522',
            'ean': '8720689029094', 'title': 'Philips OneBlade QP2724/23',
            'quantity': qty, 'target': target, 'tracking': 'ItemID',
            'offer_id': '', 'blocked_reason': '', 'pair_primary': P, **extra}


def pair():
    return [listing(P, 1, 5), listing(S, 4, 0)]


class PairContract(unittest.IsolatedAsyncioTestCase):
    async def simulate(self, changes, fail='', zero=True):
        calls = []
        prefs = False

        def respond(req):
            nonlocal prefs
            self.assertEqual(req.method, 'POST')
            self.assertEqual(req.url.path, '/ws/api.dll')
            self.assertNotIn(b'price', req.content.lower())
            action = req.headers['X-EBAY-API-CALL-NAME']
            root = ET.fromstring(req.content)
            if action == 'GetUserPreferences':
                prefs = True
                msg = f'<OutOfStockControlPreference>{str(zero).lower()}</OutOfStockControlPreference>'
            else:
                self.assertEqual(action, 'ReviseInventoryStatus')
                batch = []
                for item in root.findall('{*}InventoryStatus'):
                    self.assertEqual({tag.tag.rsplit('}',1)[-1] for tag in item}, {'ItemID','Quantity'})
                    key = item.findtext('{*}ItemID')
                    target = int(item.findtext('{*}Quantity'))
                    if target == 0:
                        self.assertTrue(prefs and zero)
                    batch.append((key, target))
                calls.append(batch)
                if any(key == S for key,_ in batch) and fail == 'timeout':
                    raise httpx.ReadTimeout('simulated')
                msg = ''.join(f'<InventoryStatus><ItemID>{key}</ItemID><Quantity>{3 if fail == "conflicting" and key == S else qty}</Quantity></InventoryStatus>'
                              for key,qty in batch if not (key == S and fail == 'unconfirmed'))
            return httpx.Response(200, text=f'<{action}Response xmlns="{sync.NS}"><Ack>Success</Ack>{msg}</{action}Response>')

        fake = httpx.MockTransport(respond)
        client = httpx.AsyncClient
        with patch.object(sync.ebay, '_access_token', AsyncMock(return_value='mock-token')), \
             patch.object(sync.httpx, 'AsyncClient', side_effect=lambda *a, **kw: client(transport=fake)), \
             patch.object(sync.ebay, 'api', AsyncMock(side_effect=AssertionError('unexpected Inventory call'))):
            errors = await sync.update_quantities(None, changes)
        return calls, errors

    async def test_secondary_confirmed_before_primary_independent_of_input_order(self):
        for changes in (pair(), pair()[::-1]):
            with self.subTest(order=[x['item_id'] for x in changes]):
                calls, errors = await self.simulate(changes)
                self.assertEqual(calls, [[(S, 0)], [(P, 5)]])
                self.assertFalse(errors)

    async def test_failed_or_unconfirmed_close_does_not_increase_primary(self):
        for failure in ('timeout', 'unconfirmed', 'conflicting'):
            with self.subTest(failure=failure):
                calls, errors = await self.simulate(pair(), fail=failure)
                self.assertEqual(calls, [[(S, 0)]])
                self.assertEqual(set(errors), {P, S})

    async def test_no_out_of_stock_preference_blocks_both(self):
        calls, errors = await self.simulate(pair(), zero=False)
        self.assertEqual(calls, [])
        self.assertEqual(set(errors), {P, S})

    async def test_reject_unsafe_pair_before_any_update(self):
        for patch_row in ({'item_id':'123'}, {'tracking':'SKU'}, {'offer_id':'9'},
                          {'pair_primary':S}, {'pair_primary':''}, {'target':1},
                          {'target': False}, {'blocked_reason':'variante'}):
            with self.subTest(fields=patch_row):
                changes = pair()
                changes[1].update(patch_row)
                calls, errors = await self.simulate(changes)
                self.assertEqual(calls, [])
                self.assertEqual(set(errors), {P, changes[1]['item_id']})

    async def test_third_collision_blocks_entire_sku(self):
        calls, errors = await self.simulate(pair()+[listing('123', 2, 0)])
        self.assertEqual(calls, [])
        self.assertEqual(set(errors), {P,S,'123'})

    async def test_independent_stock_not_blocked_by_failed_pair(self):
        other = listing('567', 1, 4, sku='12345', supplier_sku='12345', pair_primary='')
        calls, errors = await self.simulate(pair()+[other], fail='unconfirmed')
        self.assertEqual([item for batch in calls for item in batch if item[0]!=S], [('567',4)])
        self.assertEqual(set(errors), {P,S})


    async def test_unpaired_primary_requires_proof_for_increase(self):
        for proof in (None, False, 1, True):
            with self.subTest(proof=proof):
                changes = [listing(P, 0, 5, pair_secondary_zero=proof)]
                calls, errors = await self.simulate(changes)
                if proof is True:
                    self.assertEqual((calls, errors), ([[(P, 5)]], {}))
                else:
                    self.assertEqual((calls, set(errors)), ([], {P}))

    async def test_secondary_already_at_zero_is_not_written(self):
        rows = [listing(P, 1, 5), listing(S, 0, 0)]
        self.assertEqual(await self.simulate(rows), ([[(P, 5)]], {}))
        self.assertEqual(await self.simulate([listing(S, 0, 0)]), ([], {}))

    async def test_reductions_and_individual_members(self):
        self.assertEqual(await self.simulate([listing(P, 4, 2)]), ([[(P, 2)]], {}))
        self.assertEqual(await self.simulate([listing(S, 4, 0)]), ([[(S, 0)]], {}))
        for change in (listing(P, 4, 2, pair_primary=''), listing(S, 4, 0, pair_primary=''),
                       listing(S, 0, 1), listing(P, 1, 5, sku='99999', pair_secondary_zero=True),
                       listing(P, 1, 5, tracking='SKU', pair_secondary_zero=True)):
            with self.subTest(change=change):
                calls, errors = await self.simulate([change])
                self.assertEqual((calls, set(errors)), ([], {change['item_id']}))

    async def test_four_pairs_first_batch_all_secondaries_then_all_primaries(self):
        changes = []
        for sku, (first, second) in sync.PAIRS.items():
            opts = dict(sku=sku, supplier_sku=sku, pair_primary=first)
            changes.extend([listing(first, 1, 5, **opts), listing(second, 4, 0, **opts)])
        calls, errors = await self.simulate(changes)
        self.assertFalse(errors)
        self.assertEqual(calls, [[(s, 0) for p,s in sync.PAIRS.values()], [(p, 5) for p,s in sync.PAIRS.values()]])

    async def test_discovery_only_allows_exact_classic_pairs(self):
        for fields, permitted in (({}, True), ({'tracking':'SKU'}, False), ({'offer_id':'9'}, False),
                                  ({'item_id':'123'}, False), ({'blocked_reason':'variante'}, False)):
            with self.subTest(fields=fields):
                rows = pair()
                rows[1].update(fields)
                fake = {row['item_id']:row for row in rows}
                with patch.object(sync.ebay, '_access_token', AsyncMock(return_value='mock-token')), \
                     patch.object(sync, '_classics', AsyncMock(return_value=fake)), \
                     patch.object(sync, '_inventory', AsyncMock(return_value=({},set()))):
                    result = await sync.discover(None)
                self.assertEqual(len(result), 2)
                self.assertTrue(all(bool(row['blocked_reason']) != permitted for row in result))
                if 'blocked_reason' in fields:
                    self.assertEqual(result[1]['blocked_reason'], 'variante')

    def test_record_lot_size_without_removing_block(self):
        for source, expected in (('', 1), ('<LotSize>3</LotSize>', 3), ('<LotSize>bad</LotSize>', 0)):
            item = ET.fromstring(f'<Item><ItemID>11</ItemID><Site>Italy</Site><ListingType>FixedPriceItem</ListingType>'
                                 f'<SellingStatus><ListingStatus>Active</ListingStatus></SellingStatus>'
                                 f'<QuantityAvailable>5</QuantityAvailable>{source}</Item>')
            row = sync._read_item(item)
            self.assertEqual(row['lot_size'], expected)
            self.assertEqual(row['blocked_reason'], '' if expected == 1 else 'Lotto da verificare')
