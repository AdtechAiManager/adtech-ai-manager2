import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import APIRouter, Depends, FastAPI, HTTPException
import httpx

from bulk_publication import build_bulk_publication
import ebay


def product(pid, **overrides):
    return {"id": pid, "title": f"Prodotto {pid}", "sku": f"SKU-{pid}", "price": 18.9, "cost_price": 10,
            "quantity": 3, "source_id": "csv", "image": "https://example.test/a.jpg", **overrides}


def collection(rows):
    def find(query, projection):
        ids = query.get("id", {})
        data = [row.copy() for row in rows
                if ("$in" not in ids or row["id"] in ids["$in"]) and row.get("id") not in ids.get("$nin", [])]
        return SimpleNamespace(to_list=AsyncMock(return_value=data))
    return SimpleNamespace(find=Mock(side_effect=find), find_one=AsyncMock(return_value=None))


class BulkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # No network access: category lookups and all subsequent eBay calls are mocked.
        self.official = self.enterContext(patch("listing_taxonomy.lookup_official", return_value={"status": "no_match", "url": ""}))
        self.categories = self.enterContext(patch.object(ebay, "best_categories", return_value=[
            {"id": "123", "name": "Articoli"}
        ]))
        self.attrs = self.enterContext(patch.object(ebay, "aspects_cached", return_value=[]))
        self.suggestions = self.enterContext(patch.object(ebay, "suggest_categories", return_value=[]))
        self.products = [product("1"), product("2")]
        self.history = []
        self.rule = {"id": "csv", "markup_pct": 80, "rounding": ".90"}
        self.db = SimpleNamespace(products=collection(self.products), listings=collection(self.history),
                                  csv_sources=collection([self.rule]))
        self.db.csv_sources.find_one.return_value = self.rule

        def claim(query, update, projection):
            p = next(p for p in self.products if p["id"] == query["id"])
            if p.get("bulk_pending") or ("published" in query and p.get("published")):
                return None
            old = p.copy()
            p.update(update["$set"])
            return old

        def release(query, update):
            next(p for p in self.products if p["id"] == query["id"]).pop("bulk_pending")

        self.db.products.find_one_and_update = AsyncMock(side_effect=claim)
        self.db.products.update_one = AsyncMock(side_effect=release)
        self.settings = {"condition": "NEW", "merchant_location_key": "Cava", "payment_policy_id": "private"}
        self.context = AsyncMock(return_value=("live", self.settings))
        self.publish = AsyncMock(return_value=SimpleNamespace(ebay_item_id="item-1"))
        self.mark_error, self.log = AsyncMock(), AsyncMock()
        self.signed_in = True

        async def auth():
            if not self.signed_in:
                raise HTTPException(401)

        app = FastAPI()
        self.read_rows = AsyncMock(side_effect=lambda products: ({p["id"]: p.copy() for p in products}, {}))
        router = APIRouter(prefix="/api", dependencies=[Depends(auth)])
        self.matches = {}
        self.snapshot_id = 'snapshot-1'
        self.check = AsyncMock(side_effect=lambda products: {
            'status': 'ready', 'snapshot_id': self.snapshot_id,
            'items': [{'id': p['id'], **self.matches.get(p['id'], {'status': 'absent'})} for p in products],
        })
        self.identity = AsyncMock(side_effect=lambda: self.snapshot_id)
        bulk_router, self.classic = build_bulk_publication(
            self.db, self.context, self.publish, self.mark_error, self.log,
            lambda cost, markup, rounding: int(cost * (1 + markup / 100)) + .90, ["https://example.test/mock"],
            self.read_rows, check_products=self.check, current_snapshot_identity=self.identity,
        )
        router.include_router(bulk_router)
        app.include_router(router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/products/")
        self.addAsyncCleanup(self.client.aclose)

    async def review(self, *ids):
        response = await self.client.post("bulk-preview", json={"product_ids": ids})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("private", response.text)
        self.assertEqual(response.json()["merchant_location_key"], "Cava")
        return response.json()["items"]

    async def submit(self, items):
        payload = [{"id": row["id"], "snapshot": row["snapshot"]} for row in items]
        response = await self.client.post("bulk-publish-new", json={"items": payload})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["results"]

    async def test_authenticated_live_only_bounded_endpoints(self):
        for path, key, value, limit in [("bulk-preview", "product_ids", "1", 2000),
                                        ("bulk-publish-new", "items", {"id": "1", "snapshot": "x"}, 5)]:
            self.signed_in = False
            self.assertEqual((await self.client.post(path, json={key: [value]})).status_code, 401)
            self.signed_in = True
            self.assertEqual((await self.client.post(path, json={key: [value] * (limit + 1)})).status_code, 422)
            self.context.return_value = ("mock", self.settings)
            self.assertEqual((await self.client.post(path, json={key: [value]})).status_code, 409)
            self.context.side_effect = HTTPException(400, "Manca magazzino")
            self.assertEqual((await self.client.post(path, json={key: [value]})).status_code, 400)
            self.context.side_effect = None
        self.publish.assert_not_awaited()

    async def test_read_only_review_preserves_order_and_checks_other_filters(self):
        self.products.extend([product("3", quantity=0), product("4", price=0), product("5", price=19.9),
                              product("6", image=""), product("7", image="https://example.test/mock"),
                              product("8", published=True), product("9", title="Telefono Ricondizionato"),
                              product("10", sku="sku-2"), product("11", title="A" * 80 + "1"),
                              product("12", title="a" * 80 + "2"), product("13", price=float("nan"))])
        ids = ["1", "missing", "1", "2", "3", "4", "5", "6", "7", "8", "9", "11", "13"]
        rows = await self.review(*ids)
        self.assertEqual([r["id"] for r in rows], ids)
        self.assertTrue(rows[0]["snapshot"] and not rows[0]["reason"])
        self.assertTrue(all(r["reason"] and not r["snapshot"] for r in rows[1:]))
        self.assertEqual(self.db.products.find.call_count, 2)
        self.db.products.find_one_and_update.assert_not_awaited()
        self.db.products.update_one.assert_not_awaited()
        self.publish.assert_not_awaited()
        self.log.assert_not_awaited()

    async def test_long_charger_variants_keep_distinct_codes_and_colours(self):
        prefix = "CARICABATTERIA DA RETE SAMSUNG SUPER FAST CHARGING 25W USB-C + CAVO TYPE-C "
        self.products[0].update(title=prefix + "EP-T2510XWEGEU WHITE", brand="SAMSUNG", mpn="EP-T2510XWEGEU")
        self.products[1].update(title=prefix + "EP-T2510XBEGEU BLACK", brand="SAMSUNG", mpn="EP-T2510XBEGEU")
        self.assertEqual(self.products[0]["title"][:80], self.products[1]["title"][:80])
        first, second = await self.review("1", "2")
        self.assertIn("EP-T2510XWEGEU White", first["title"])
        self.assertIn("EP-T2510XBEGEU Black", second["title"])
        self.assertTrue(first["snapshot"] and second["snapshot"])
        self.assertEqual((await self.review("2"))[0]["snapshot"], second["snapshot"])
        # A duplicate outside the selection is still unsafe, including after shortening.
        self.products.append(product("3", title=self.products[1]["title"], brand="SAMSUNG", mpn="EP-T2510XBEGEU"))
        self.assertFalse((await self.review("2"))[0]["snapshot"])
        self.publish.assert_not_awaited()

    async def test_history_excludes_ended_failed_and_same_sku_or_title(self):
        for status, mode in [("ACTIVE", "live"), ("ENDED", "live"), ("ERROR", "live")]:
            self.history[:] = [dict(product("1"), product_id="1", status=status, mode=mode)]
            self.assertTrue((await self.review("1"))[0]["reason"])
        self.history[:] = [dict(product("old", sku="SKU-1", title="Prodotto 2"), product_id="old")]
        self.assertTrue(all(r["reason"] for r in await self.review("1", "2")))

    async def test_review_and_submission_each_check_the_selected_products_once(self):
        rows = await self.review("1", "2")
        self.matches = {"1": {"status": "present", "reason": "SKU attivo su eBay (variante 50441)"},
                        "2": {"status": "ambiguous", "reason": "Più inserzioni corrispondenti"}}
        results = await self.submit(rows)
        self.assertEqual(self.check.await_count, 2)
        self.assertEqual([r["status"] for r in results], ["skipped", "skipped"])
        self.assertIn("50441", results[0]["reason"])
        self.assertIn("Più inserzioni", results[1]["reason"])
        self.db.products.find_one_and_update.assert_not_awaited()
        self.publish.assert_not_awaited()

    async def test_stale_missing_or_inconclusive_check_cannot_authorize_publication(self):
        rows = await self.review("1")
        self.matches = {"1": {"status": "unknown", "reason": "Non identificabile"}}
        self.assertEqual((await self.submit(rows))[0]["reason"], "Non identificabile")
        self.check.side_effect = HTTPException(409, "Controllo scaduto")
        self.assertEqual((await self.submit(rows))[0]["reason"], "Controllo scaduto")
        self.check.side_effect = None
        self.check.return_value = {"status": "ready", "snapshot_id": "snapshot-1", "items": []}
        incomplete = await self.submit(rows)
        self.assertEqual(incomplete[0]["status"], "skipped")
        self.publish.assert_not_awaited()
        self.mark_error.assert_not_awaited()

    async def test_changed_account_or_expiry_during_batch_releases_claim(self):
        rows = await self.review("1", "2")
        self.identity.side_effect = ["new-grant-snapshot", HTTPException(409, "Controllo scaduto")]
        results = await self.submit(rows)
        self.assertEqual([r['status'] for r in results], ['skipped', 'skipped'])
        self.assertIn('cambiato', results[0]['reason'])
        self.assertIn('scaduto', results[1]['reason'])
        self.assertFalse(any("bulk_pending" in p for p in self.products))
        self.publish.assert_not_awaited()

    async def test_duplicate_valid_ean_blocks_independently_titled_catalog_products(self):
        for p in self.products:
            p["ean"] = '4006381333931'
        self.assertIn('EAN', (await self.review('1'))[0]['reason'])
        outcomes = (await self.classic(['1', '2']))['results']
        self.assertTrue(all(r['status'] == 'skipped' for r in outcomes))
        self.publish.assert_not_awaited()

    async def test_classic_entry_point_shares_the_bulk_claim_and_remote_guard(self):
        self.matches = {'2': {'status': 'present', 'reason': 'Presente su eBay'}}
        rows = await self.review('1')
        entered, finish = asyncio.Event(), asyncio.Event()
        async def hold(*args):
            entered.set()
            await finish.wait()
            return SimpleNamespace(ebay_item_id='item-1')
        self.publish.side_effect = hold
        classic = asyncio.create_task(self.classic(['1', '2']))
        await asyncio.wait_for(entered.wait(), 2)
        try:
            self.assertEqual((await self.submit(rows))[0]['status'], 'skipped')
        finally:
            finish.set()
        published, already_active = (await classic)['results']
        self.assertEqual(published['status'], 'published')
        self.assertEqual(already_active['reason'], 'Presente su eBay')
        self.publish.assert_awaited_once()

    async def test_old_simulation_can_be_promoted_only_after_a_verified_absence(self):
        simulated = dict(product("1"), product_id="1", status="ACTIVE", mode="mock")
        self.history.append(simulated)
        self.db.listings.find_one.return_value = simulated
        self.products[0]['published'] = True
        self.matches = {"1": {"status": "present", "reason": "Già presente su eBay"}}
        self.assertFalse((await self.review("1"))[0]['snapshot'])
        self.matches.clear()
        rows = await self.review("1")
        self.assertTrue(rows[0]['snapshot'])
        self.assertEqual((await self.submit(rows))[0]['status'], 'published')
        self.publish.assert_awaited_once()

    async def test_abbreviated_supplier_category_does_not_sell_refurbished_as_new(self):
        self.products[0]["category"] = "325-CELLULARI RICOND"
        self.assertIn("ricondizionato", (await self.review("1"))[0]["reason"])
        self.settings["condition"] = "SELLER_REFURBISHED"
        self.assertTrue((await self.review("1"))[0]["snapshot"])

    async def test_changed_stock_price_settings_or_rule_skip_publication(self):
        for target, changes in [(self.products[0], {"quantity": 1}), (self.products[0], {"price": 25}),
                                (self.settings, {"payment_policy_id": "new"}), (self.rule, {"markup_pct": 85})]:
            rows = await self.review("1")
            original = target.copy()
            target.update(changes)
            self.assertEqual((await self.submit(rows))[0]["status"], "skipped")
            target.update(original)
        self.publish.assert_not_awaited()

    async def test_mixed_results_and_no_duplicate_attempt(self):
        rows = await self.review("2", "1")
        self.publish.side_effect = [ebay.EbayError("Categoria mancante"), SimpleNamespace(ebay_item_id="item-1")]
        results = await self.submit([*rows, rows[1]])
        self.assertEqual([r["status"] for r in results], ["error", "published", "skipped"])
        self.assertEqual(results[1]["item_id"], "item-1")
        self.assertEqual(self.publish.await_count, 2)
        self.mark_error.assert_awaited_once()
        self.log.assert_awaited_once()
        self.assertFalse(any("bulk_pending" in p for p in self.products))

    async def test_rechecks_during_the_batch(self):
        rows = await self.review("1", "2")
        async def publish(*args):
            self.products[1]["quantity"] = 0
            return SimpleNamespace(ebay_item_id="ok")
        self.publish.side_effect = publish
        self.assertEqual([r["status"] for r in await self.submit(rows)], ["published", "skipped"])
        self.publish.assert_awaited_once()

    async def test_overlapping_submissions_are_blocked(self):
        rows = await self.review("1")
        entered, finish = asyncio.Event(), asyncio.Event()
        async def publish(*args):
            entered.set()
            await finish.wait()
            return SimpleNamespace(ebay_item_id="ok")
        self.publish.side_effect = publish
        first = asyncio.create_task(self.submit(rows))
        await asyncio.wait_for(entered.wait(), 2)
        try:
            self.assertEqual((await self.submit(rows))[0]["status"], "skipped")
        finally:
            finish.set()
        self.assertEqual((await first)[0]["status"], "published")
        self.publish.assert_awaited_once()


    async def test_offer_is_the_exact_draft_through_inventory_and_ebay(self):
        self.products[0].update(title="SMARTPHONE SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA",
                                brand="SAMSUNG", ebay_category_id="9355", description="<script>BAD</script>",
                                mpn="SM-A176", ean="1234567890123")
        self.attrs.return_value = [{"name": "Colore", "required": True, "values": ["Grigio"]}]
        rows = await self.review("1")
        draft = rows[0]["draft"]
        self.assertIn("Ad-tech store", draft["description"])
        self.assertNotIn("BAD", draft["description"])
        self.assertEqual(draft["aspects"]["Colore"], ["Grigio"])
        self.assertLessEqual(len(draft["title"]), 80)
        self.publish.assert_not_awaited()
        self.assertEqual((await self.submit(rows))[0]["status"], "published")
        sent = self.publish.await_args.args[0]
        self.assertNotEqual(self.products[0]["title"], sent["title"])
        self.assertEqual(self.products[0]["description"], "<script>BAD</script>")
        config = {**self.settings, "fulfillment_policy_id": "f", "return_policy_id": "r"}
        with patch.object(ebay, "api", side_effect=[{}, {"offerId": "o"}, {"listingId": "l"}]) as api:
            await ebay.publish(self.db, sent, config)
        inv = api.await_args_list[0].args[3]["product"]
        offer = api.await_args_list[1].args[3]
        self.assertEqual(inv["title"], draft["title"])
        self.assertEqual(inv["aspects"], draft["aspects"])
        self.assertEqual(inv["imageUrls"], [draft["image"]])
        self.assertNotIn("ean", inv)
        self.assertEqual(offer["listingDescription"], draft["description"])
        self.assertEqual(offer["categoryId"], draft["category_id"])
        self.assertEqual(offer["merchantLocationKey"], "Cava")
        self.assertEqual(offer["availableQuantity"], self.products[0]["quantity"])

    async def test_unknown_required_field_blocks_only_its_own_draft(self):
        self.attrs.return_value = [{"name": "Tipo", "required": True, "values": []}]
        self.products[1]["extra_aspects"] = {"Tipo": ["Manuale"]}
        first, second = await self.review("1", "2")
        self.assertFalse(first["snapshot"])
        self.assertEqual(first["draft"]["missing"], ["Tipo"])
        self.assertIn("Tipo", first["reason"])
        self.assertTrue(second["snapshot"])
        self.assertTrue(first["draft"]["description"])
        self.assertFalse(self.publish.called)

    async def test_stale_taxonomy_and_changed_text_cannot_publish(self):
        rows = await self.review("1")
        self.categories.return_value = [{"id": "456", "name": "Modificata"}]
        self.assertEqual((await self.submit(rows))[0]["status"], "skipped")
        rows = await self.review("2")
        self.products[1]["description"] = "Una nuova descrizione."
        self.assertEqual((await self.submit(rows))[0]["status"], "skipped")
        self.publish.assert_not_awaited()

    async def test_changed_official_spec_requires_a_new_review_but_demand_is_informational(self):
        self.attrs.return_value = [{"name": "Materiale", "required": False, "search_count": 45}]
        self.official.return_value = {"status": "found", "url": "https://example.test/a",
                                      "facts": {"Materiale": ["Acciaio"]}}
        rows = await self.review("1")
        self.assertEqual(rows[0]["draft"]["aspects"]["Materiale"], ["Acciaio"])
        self.attrs.return_value[0]["search_count"] = 48
        self.assertEqual((await self.review("1"))[0]["snapshot"], rows[0]["snapshot"])
        self.official.return_value["facts"]["Materiale"] = ["Legno"]
        self.assertEqual((await self.submit(rows))[0]["status"], "skipped")
        self.publish.assert_not_awaited()

    async def test_fresh_csv_lookups_are_isolated_and_never_appear_in_browser_payload(self):
        row = dict(self.products[0], csv_digest="private-digest", csv_fields={"Interno": "PRIVATE"},
                   title="Nuovo modello", quantity=8, price=36.9, cost_price=20)
        self.read_rows.side_effect = lambda _: ({"1": row.copy()}, {"2": "SKU assente"})
        first, second = await self.review("1", "2")
        self.assertEqual((first["title"], first["quantity"], first["price"]), ("Nuovo modello", 8, 36.9))
        for value in ("private-digest", "PRIVATE", "csv_row", "csv_fields"):
            self.assertNotIn(value, str(first))
        self.assertFalse(second["snapshot"])
        self.assertNotIn("draft", second)
        row["csv_digest"] = "file-changed"
        self.assertEqual((await self.submit([first]))[0]["status"], "skipped")
        self.publish.assert_not_awaited()
        reviewed = await self.review("1")
        self.assertEqual((await self.submit(reviewed))[0]["status"], "published")
        self.assertEqual(self.read_rows.await_count, 4)
        self.assertEqual(self.publish.await_args.args[0]["quantity"], 8)
        self.assertEqual(self.publish.await_args.args[0]["price"], 36.9)

    async def test_out_of_stock_single_can_read_specs_without_a_publication_snapshot(self):
        self.attrs.return_value = [{"name": "Peso", "required": False}]
        self.products[0].update(quantity=0, csv_fields={"Peso": "180 g"})
        response = await self.client.post("bulk-preview", json={"product_ids": ["1"], "single": True})
        row = response.json()["items"][0]
        self.assertEqual(row["reason"], "Esaurito")
        self.assertFalse(row["snapshot"])
        self.assertEqual(row["draft"]["aspects"]["Peso"], ["180 g"])
        self.official.assert_not_awaited()
        self.publish.assert_not_awaited()

    async def test_taxonomy_error_does_not_expose_details_or_allow_submission(self):
        self.categories.side_effect = ebay.EbayError("secret token")
        item, = await self.review("1")
        self.assertNotIn("secret", str(item))
        self.assertFalse(item["snapshot"])
        self.assertIn("non disponibile", item["reason"])
        self.mark_error.assert_not_awaited()
        self.publish.assert_not_awaited()

    async def test_only_single_can_retry_a_certain_validation_failure_after_correction(self):
        failed = dict(product("1"), product_id="1", mode="live", status="ERROR",
                      error="Mancano caratteristiche obbligatorie per la categoria")
        self.history.append(failed)
        self.db.listings.find_one.return_value = failed
        self.assertFalse((await self.review("1"))[0]["snapshot"])
        body = {"product_ids": ["1"], "single": True}
        draft = (await self.client.post("bulk-preview", json=body)).json()["items"][0]
        self.assertTrue(draft["snapshot"])
        result = await self.client.post("bulk-publish-new", json={
            "items": [{"id": "1", "snapshot": draft["snapshot"]}], "single": True,
        })
        self.assertEqual(result.json()["results"][0]["status"], "published")
        self.publish.assert_awaited_once()
        failed["error"] = "Connessione interrotta"
        refused = (await self.client.post("bulk-preview", json=body)).json()["items"][0]
        self.assertFalse(refused["snapshot"])
        self.assertEqual((await self.client.post("bulk-preview", json={**body, "product_ids": ["1", "2"]})).status_code, 422)
