import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import active_listings
import catalog_matches as matches


NOW = datetime.now(timezone.utc)
PRODUCT = {"id": "p1", "sku": "50441", "title": "Samsung 43 pollici", "brand": "Samsung",
           "mpn": "UE43U8072HUXXH", "ean": "4006381333931"}
ITEM = {"listing_id": "111", "sku": "50441", "currency": "EUR", "price": "299.90", "quantity": 3,
        "variations": [], "title": "Smart TV Samsung UE43U8072HUXXH"}


def match(remote=(), *, product=None, catalog=None, local=()):
    p = product or PRODUCT
    rows = [{"item": item, **matches.snapshot_fields(item)} for item in remote]
    return matches.match_rows([p], {p["id"]: matches.product_keys(p)}, catalog or [p], local, rows)[0]


class CatalogMatchTests(unittest.TestCase):
    def test_exact_parent_and_variant(self):
        self.assertEqual(match([ITEM])["match"]["price"], "299.90")
        specifics = [{"name": "Taglia", "values": ["M"]}]
        variant = dict(ITEM, sku="altro", variations=[{"sku": "50441", "price": "45.00", "quantity": 0,
                                                       "currency": "EUR", "specifics": specifics}])
        row = match([variant])
        self.assertEqual((row["match"]["quantity"], row["match"]["variation_specifics"]), (0, specifics))
        variant["variations"].append(variant["variations"][0])
        self.assertEqual(match([variant])["status"], "ambiguous")
        variant["sku"] = "50441"
        variant["variations"] = [{"sku": "altro"}]
        self.assertIsNone(match([variant])["match"])

    def test_duplicates_and_other_catalog_owner_block_updates(self):
        for other in [dict(PRODUCT, id="p2"), dict(PRODUCT, id="p2", sku="other"),
                      dict(PRODUCT, id="p2", sku="other", ean="")]:
            self.assertEqual(match([ITEM], catalog=[PRODUCT, other])["status"], "ambiguous")
        owner = {"product_id": "other", "ebay_item_id": "111", "status": "ACTIVE", "mode": "live", "sku": "other"}
        self.assertIsNone(match([ITEM], local=[owner])["match"])
        self.assertEqual(match([ITEM, dict(ITEM, listing_id="222")])["status"], "ambiguous")

    def test_other_codes_title_and_identifier_are_review_hints_only(self):
        for text in [PRODUCT["title"], "Custodia per UE43U8072HUXXH", "Ricambio 4006381333931"]:
            other = dict(ITEM, title=text, sku="different", listing_id="222")
            self.assertEqual(match([other])["status"], "ambiguous")
            self.assertIsNone(match([other])["match"])
            row = match([ITEM, other])
            self.assertEqual((row["status"], row["listing_ids"]), ("ambiguous", ["111", "222"]))
        self.assertEqual(match([dict(ITEM, sku="", title="Custodia per UE43U8072HUXXH-XL")])["status"], "absent")
        self.assertTrue(matches.snapshot_fields(dict(ITEM, sku=""))["unidentified"])

    def test_catalog_origin_and_history(self):
        p = dict(PRODUCT, published=True)
        mock = {"mode": "mock", "status": "ACTIVE", "sku": p["sku"], "product_id": p["id"], "ebay_item_id": "demo"}
        self.assertEqual(match([], product=p, local=[mock])["status"], "absent")
        self.assertEqual(match([], product=p)["status"], "unknown")
        live = dict(mock, mode="live", ebay_item_id="111", offer_id="abc")
        self.assertEqual(match([ITEM], product=p, local=[live])["match"]["offer_id"], "abc")
        self.assertEqual(match([], product=p, local=[live])["status"], "unknown")
        self.assertIsNone(match([dict(ITEM, sku="different")], local=[live])["match"])
        for sku in ["", "SKU-00001"]:
            self.assertEqual(match([], product=dict(PRODUCT, sku=sku))["status"], "unknown")
        self.assertEqual(match([], product=dict(PRODUCT, sku="SKU-00001", sku_generated=False))["status"], "absent")

    def test_snapshot_grant_freshness_and_invalidation(self):
        active = {"import_id": "id", "imported_at": NOW.isoformat(), "started_at": NOW.isoformat(),
                  "count": 0, "total_entries": 0, "batches": [], "connected_at": "grant",
                  "unidentified_listings": 0}
        self.assertIsNotNone(matches.fresh_snapshot({"active": active}, "grant", now=NOW))
        self.assertIsNone(matches.fresh_snapshot({"active": active}, "other", now=NOW))
        self.assertIsNone(matches.fresh_snapshot({"active": {**active, "total_entries": 1}}, "grant", now=NOW))
        self.assertIsNone(matches.fresh_snapshot({"active": {**active, "next_page": 2}}, "grant", now=NOW))
        self.assertIsNone(matches.fresh_snapshot({"active": active}, "grant", now=NOW + timedelta(minutes=16)))
        self.assertIsNone(matches.fresh_snapshot({"active": {**active, "invalidated": True}}, "grant", now=NOW))


class RefreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_checks_share_a_page_lease(self):
        state = AsyncMock()
        state.find_one.return_value = {"pending": {"next_page": 2, "total_pages": 4}}
        state.update_one.return_value = SimpleNamespace(matched_count=0)
        with patch.object(active_listings, "record_page", new_callable=AsyncMock) as read:
            reply = await active_listings.advance_check(SimpleNamespace(ebay_active_state=state), "grant")
            self.assertEqual((reply["status"], reply["next_page"]), ("refreshing", 2))
            self.assertGreater(reply["retry_after_ms"], 0)
            read.assert_not_awaited()

    async def test_resume_one_page_and_release_lease_on_error(self):
        state = AsyncMock()
        run = {"connected_at": "grant", "started_at": NOW.isoformat(), "import_id": "run", "next_page": 3}
        state.find_one.return_value = {"pending": run}
        state.update_one.return_value = SimpleNamespace(matched_count=1)
        db = SimpleNamespace(ebay_active_state=state)
        with patch.object(active_listings, "record_page", new_callable=AsyncMock) as read:
            read.return_value = {"next_page": 4, "total_pages": 5}
            reply = await active_listings.advance_check(db, "grant")
            self.assertEqual(reply["next_page"], 4)
            read.assert_awaited_once_with(db, run, 3, "grant")
            read.side_effect = active_listings.HTTPException(502, "eBay")
            with self.assertRaises(active_listings.HTTPException):
                await active_listings.advance_check(db, "grant")
            condition, update = state.update_one.await_args.args
            self.assertEqual(condition["_id"], "catalog-refresh")
            self.assertIn("owner", condition)
            self.assertIn("owner", update["$unset"])


if __name__ == "__main__":
    unittest.main()
