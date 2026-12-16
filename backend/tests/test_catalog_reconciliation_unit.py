import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

import catalog_reconciliation as reconcile


class ReconcileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.body = {"product_id": "prod", "sku": "A1", "listing_id": "123", "fields": ["quantity"]}
        self.current = {"id": "prod", "source_id": "src", "sku": "A1", "title": "TV", "price": 28.50,
                        "quantity": 0, "csv_digest": "csv", "invalid_sale_fields": []}
        self.product = {k: self.current[k] for k in ("id", "source_id", "sku")}
        self.load = AsyncMock(return_value=({"prod": self.current}, {}))
        self.match = {"listing_id": "123", "sku": "A1", "offer_id": None,
                      "variation_specifics": [{"name": "Colore", "values": ["Blu"]}]}
        self.checked = {"items": [{"status": "present", "match": self.match}], "snapshot_id": "snapshot"}
        self.live = {"price": "36.00", "quantity": 2, "currency": "EUR", "kind": "inventory", "offer_id": "offer-1"}
        self.confirmed = {**self.live, "quantity": 0}
        self.jobs = AsyncMock()
        self.jobs.update_one.return_value = SimpleNamespace(matched_count=1)
        self.db = SimpleNamespace(products=AsyncMock(), listings=AsyncMock(), catalog_reconciliations=self.jobs)
        self.db.products.find_one.return_value = self.product
        self.check = self.replace(reconcile, "check_products", self.checked)
        self.invalidate = self.replace(reconcile, "invalidate_snapshot", None)
        self.replace(reconcile.ebay, "status", {"configured": True, "connected": True, "connected_at": "grant"})
        self.probe = self.replace(reconcile.live, "probe_catalog_update", self.live)
        self.submit = self.replace(reconcile.live, "apply_catalog_update", self.confirmed)
        app = FastAPI()
        app.include_router(reconcile.build_catalog_reconciliation_router(self.db, self.load))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test")
        self.addAsyncCleanup(self.client.aclose)

    def replace(self, module, attr, result):
        return self.enterContext(patch.object(module, attr, AsyncMock(return_value=result)))

    async def post(self, path, body):
        return await self.client.post(f"/catalog/reconciliation/{path}", json=body)

    async def preview(self):
        r = await self.post("preview", self.body)
        self.assertEqual(r.status_code, 200, r.text)
        self.jobs.find_one.return_value = dict(self.jobs.update_one.await_args.args[1]["$set"])
        return r.json()

    async def apply(self, plan, **overrides):
        return await self.post("apply", {**self.body, "fingerprint": plan["fingerprint"], **overrides})

    async def test_stock_only_keeps_manual_price_and_uses_verified_offer_and_variant(self):
        plan = await self.preview()
        self.assertEqual(plan["before"], {"price": "36.00", "quantity": 2})
        self.assertEqual(plan["after"], {"price": "36.00", "quantity": 0})
        r = await self.apply(plan)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["applied"])
        kw = self.submit.await_args.kwargs
        self.assertEqual(kw["listing_id"], "123")
        self.assertEqual(kw["offer_id"], "offer-1")
        self.assertEqual(kw["variation_specifics"], self.match["variation_specifics"])
        self.assertEqual((kw["price"], kw["quantity"], kw["expected_quantity"]), (None, 0, 2))
        self.invalidate.assert_awaited_once_with(self.db, "snapshot")
        # A transport-level retry after the confirmed write returns the stored receipt.
        self.jobs.find_one.return_value.update(state="applied", result=r.json())
        self.assertEqual((await self.apply(plan)).json(), r.json())
        self.submit.assert_awaited_once()

    async def test_apply_requires_original_fields_and_one_atomic_claim(self):
        plan = await self.preview()
        r = await self.apply(plan, fields=["price"])
        self.assertEqual(r.status_code, 409)
        self.jobs.update_one.return_value = SimpleNamespace(matched_count=0)
        r = await self.apply(plan)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.jobs.update_one.await_args.args[0]["state"], "ready")
        self.submit.assert_not_awaited()

    async def test_csv_changed_or_target_replaced_after_preview_requires_another_preview(self):
        for changed in ("csv", "offer", "quantity", "snapshot"):
            with self.subTest(changed=changed):
                plan = await self.preview()
                if changed == "csv":
                    self.current["csv_digest"] += "x"
                elif changed == "offer":
                    self.live["offer_id"] += "x"
                elif changed == "quantity":
                    self.live["quantity"] += 1
                else:
                    self.checked["snapshot_id"] += "x"
                self.assertEqual((await self.apply(plan)).status_code, 409)
                self.submit.assert_not_awaited()

    async def test_ambiguous_match_never_probes_or_submits(self):
        self.checked["items"][0].update(status="ambiguous", match=None)
        r = await self.post("preview", self.body)
        self.assertEqual(r.status_code, 409)
        self.probe.assert_not_awaited()
        self.submit.assert_not_awaited()

    async def test_missing_supplier_quantity_is_not_zero_and_does_not_prevent_price_only(self):
        self.current["invalid_sale_fields"] = ["quantity"]
        self.assertEqual((await self.post("preview", self.body)).status_code, 409)
        self.body["fields"] = ["price"]
        plan = await self.preview()
        self.assertEqual(plan["after"], {"price": "28.50", "quantity": 2})
        self.confirmed.update(price="28.50", quantity=2)
        self.assertEqual((await self.apply(plan)).status_code, 200)
        self.assertIsNone(self.submit.await_args.kwargs["quantity"])

    async def test_unknown_remote_outcome_invalidates_cache_and_consumes_approval(self):
        plan = await self.preview()
        self.submit.side_effect = reconcile.live.OutcomeUnknown("esito incerto")
        self.assertEqual((await self.apply(plan)).status_code, 502)
        self.assertEqual(self.jobs.update_one.await_args.args[1]["$set"]["state"], "unknown")
        self.invalidate.assert_awaited_once()
        self.db.listings.update_one.assert_not_awaited()

    async def test_noop_does_not_submit_and_client_cannot_inject_values(self):
        self.current["quantity"] = 2
        plan = await self.preview()
        self.assertEqual(plan["changed_fields"], [])
        self.assertEqual((await self.apply(plan)).status_code, 409)
        self.assertEqual((await self.apply(plan, quantity=99)).status_code, 422)
        self.submit.assert_not_awaited()
