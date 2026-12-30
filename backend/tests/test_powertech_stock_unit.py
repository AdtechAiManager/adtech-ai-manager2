"""Isolated simulation. No eBay, supplier or database credentials needed."""
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import powertech_stock as pt

HEADER = "CodArticolo|Nome_Articolo|EAN|Giacenza|Arrivi|Prezzo_Imponibile|CodiceProduttore\r\n"
CSV = HEADER + (
    "12345|Camera|'123456789012|42,000000|10|54,50|Q1\r\n"
    "23456|Tablet||0,000000|36|329|W1\r\n"
    "34567|Monitor||-1,000000|10|99|MM\r\n"
    "19016|WiFi|6935364050696|14,000000|0|3|TL-WN823N\r\n"
    "50659|Fire TV Stick HD|'840414634510|3,000000|0|30|B0DJGCX6Q2\r\n"
    "50872|BaByliss||18,000000|0|50|AS965E\r\n")
URL = "https://csv.powertechstore.com/?example=private"


def item(sku="12345", iid="10001", qty=3, **other):
    return {"sku": sku, "item_id": iid, "quantity": qty, "title": "Camera",
            "offer_id": "", "ean": "", **other}


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.rows, _ = pt.parse_feed(CSV)

    def test_singles_lots_and_reserved_caps(self):
        active = [item("PT-12345", ean="0123456789012"), item("23456","2"),
                  item("34567","3"), item("19016-X3","257909722414",title="Lotto da 3 adattatori",
                  tracking="ItemID",lot_size=3,blocked_reason="Lotto da verificare",
                  detail={"lot":3,"parts":["TL-WN823N"],"codes":[]}),
                  item("uuid","257688362295", title="Fire TV Stick HD"), item("50872","6")]
        m, skip = pt.plan(self.rows, active, [], [])
        self.assertEqual(skip, {})
        self.assertEqual([x["target"] for x in m], [5,0,0,4,1,4])
        self.assertFalse(any("price" in x for x in m))

    def test_no_accidental_matches(self):
        active = [item(iid="1",ean="9988776655443"), item("PT-12345","2"),
                  item("12345","3"),item("23456","4",blocked_reason="variant"),
                  item("34567","5",title="Realme 14t"),item("23456","257850756451"),
                  item("99999","6"), item("not-PT","7",ean="123456789012"),
                  item("19016-X4","257909722414"), item("50872","9",title="Lotto da 2"),
                  item("12345","10")]
        match, skipped = pt.plan(self.rows, active, [], [{"ebay_item_id":"10","product_id":"outside"}])
        self.assertFalse(match)
        self.assertEqual(sum(skipped.values()), len(active))

    def test_invalid_is_not_zero(self):
        rows, bad = pt.parse_feed(CSV+"12345|Duplicate||1|0|10|a\n45678|Empty|||4|10|b\n")
        self.assertNotIn("12345",rows)
        self.assertNotIn("45678",rows)
        self.assertEqual(bad,2)
        for text in ["<html>no</html>",HEADER,CSV+"too|short\n",HEADER+"45678|Empty||0|4|10|b\n"]:
            with self.assertRaises(pt.StopSync):
                pt.parse_feed(text)
        with self.assertRaises(pt.StopSync):
            pt.parse_feed(CSV,previous=40)

    def test_origin(self):
        self.assertTrue(pt.pt_url(URL))
        for url in ["https://csv.powertechstore.com.example.org", "https://csv.powertechstore.com@example.org/",
                    "http://csv.powertechstore.com", "https://example.org"]:
            self.assertFalse(pt.pt_url(url))


class Records:
    def __init__(self, rows):
        self.rows = rows
        self.bulk_write = AsyncMock()

    async def find(self, *args):
        for row in self.rows:
            yield row


class TestJob(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(
            csv_sources=Records([{"id":"other","url":"https://other.invalid/file"},
                                 {"id":"pt","url":URL}]),
            products=Records([{"id":"a","sku":"12345","quantity":1,"price":299.90}]),
            listings=Records([{"ebay_item_id":"10001","product_id":"a"}]),
            app_config=SimpleNamespace(find_one=AsyncMock(return_value=None), update_one=AsyncMock()))
        self.auth = self.enterContext(patch.object(pt.ebay, "status", AsyncMock(
            return_value={"configured":True,"connected":True,"connected_at":"v1"})))
        self.fetch = self.enterContext(patch.object(pt, "download", AsyncMock(return_value=CSV)))
        self.read = self.enterContext(patch.object(pt.active_ebay, "discover", AsyncMock(
            return_value=[item(),item("23456","2",qty=1),item("50872","3",qty=4),item("unknown","4")])))
        self.write = self.enterContext(patch.object(pt.active_ebay,"update_quantities",AsyncMock(return_value={})))

    async def test_preview_and_changed_only(self):
        r = await pt.execute(self.db,False)
        self.assertEqual((r["matched"],r["changed"],r["updated"],r["skipped"]),(3,2,0,1))
        self.write.assert_not_awaited()
        self.db.products.bulk_write.assert_not_awaited()
        self.db.listings.bulk_write.assert_not_awaited()
        self.fetch.assert_awaited_once_with(URL)
        self.assertNotIn("private",str(r))
        self.write.return_value = {"2":"errore"}
        log = AsyncMock()
        real = await pt.run(self.db,log,scheduled=True)
        self.assertEqual((real["updated"],real["errors"]),(1,1))
        self.assertEqual([v["target"] for v in self.write.await_args.args[1]],[5,0])
        self.assertEqual(log.await_args.args[1],"warning")
        for coll in (self.db.products,self.db.listings):
            for op in coll.bulk_write.await_args.args[0]:
                self.assertNotIn("price",str(op._doc))
        updates = self.db.listings.bulk_write.await_args.args[0]
        self.assertNotIn("quantity",updates[1]._doc["$set"])

    async def test_no_cache_fallback_no_token_leak(self):
        self.fetch.side_effect = pt.httpx.ReadTimeout(URL)
        r=await pt.execute(self.db,True)
        self.assertEqual(r["errors"],1)
        self.assertNotIn("private",str(r))
        self.write.assert_not_awaited()
        self.read.assert_not_awaited()

    async def test_no_seller_authorization(self):
        self.auth.return_value={"configured": True,"connected":False}
        r=await pt.execute(self.db,True)
        self.assertEqual(r["errors"],1)
        self.write.assert_not_awaited()

    async def test_detail_only_when_missing_for_a_flagged_sku(self):
        flagged = item("44790", "11")
        listings = [flagged, item("35322","12",ean="4006381333931"), item("42153","13"),
                    item("43925","14",offer_id="inventory"), item("12345","15")]
        rows = {sku: {"stock": 10, "ean": pt.gtin("123456789012"), "name":"Camera", "mpn":""}
                for sku in ("44790", "35322", "43925", "12345")}
        with patch.object(pt.active_ebay, "enrich_gtins", AsyncMock()) as details:
            await pt.check_missing_gtins(self.db, rows, listings)
            details.assert_awaited_once_with(self.db, [flagged])
        m, _ = pt.plan(rows, listings, [], [])
        self.assertEqual([x["supplier_sku"] for x in m], ["12345"])
        flagged["ean"] = "123456789012"
        m, _ = pt.plan(rows, listings, [], [])
        self.assertEqual([x["supplier_sku"] for x in m], ["44790", "12345"])

    async def test_no_overlapping_runs(self):
        self.db.app_config.update_one.side_effect=pt.DuplicateKeyError("busy")
        self.assertTrue((await pt.run(self.db, AsyncMock(),scheduled=True))["duplicate"])
        self.assertIn("slot",self.db.app_config.update_one.await_args.args[0])
        self.write.assert_not_awaited()
        self.fetch.assert_not_awaited()

    async def test_health_check_in_production_only_cannot_write_stock(self):
        cfg = self.db.app_config.update_one
        cfg.return_value = SimpleNamespace(modified_count=1)
        with patch.dict(pt.os.environ, {"VERCEL_ENV":"preview", "VERCEL_GIT_COMMIT_SHA":"test"}), \
                patch.object(pt.ebay, "_access_token", AsyncMock(side_effect=pt.ebay.EbayError())):
            await pt.preflight_after_failure(self.db)
            cfg.assert_not_awaited()
            pt.os.environ["VERCEL_ENV"]="production"
            await pt.preflight_after_failure(self.db)
            self.fetch.assert_awaited_once()
            self.db.products.bulk_write.assert_not_awaited()
            self.write.assert_not_awaited()
            cfg.return_value = SimpleNamespace(modified_count=0)
            await pt.preflight_after_failure(self.db)
            self.fetch.assert_awaited_once()
