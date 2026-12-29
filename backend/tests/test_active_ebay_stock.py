"""Offline behavior checks. HTTP transport and OAuth are always local fakes."""
import json
import unittest
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET

import httpx

import active_ebay as sync
import ebay


def xml(call, content="", ack="Success"):
    text = f'<{call}Response xmlns="{sync.NS}"><Ack>{ack}</Ack>{content}</{call}Response>'
    return httpx.Response(200, text=text)


def classic(item_id, sku="", extra="", title="Smartphone"):
    return f"""<Item>
      <ItemID>{item_id}</ItemID><Site>Italy</Site><ListingType>FixedPriceItem</ListingType>
      <SKU>{sku}</SKU><Quantity>8</Quantity><Title>{title}</Title>
      <ListingDetails><StartTime>2020-06-02T03:04:05.000Z</StartTime></ListingDetails>
      <SellingStatus><ListingStatus>Active</ListingStatus><QuantitySold>5</QuantitySold></SellingStatus>
      {extra}</Item>"""


def page(items="", more=False):
    return xml("GetSellerList", "<ItemArray>" + items + "</ItemArray>"
               f"<HasMoreItems>{str(more).lower()}</HasMoreItems>")


def inventory(sku, **extra):
    return dict(sku=sku, product={"title": "Phone", "ean": ["6941764460188"]},
                availability={"shipToLocationAvailability": {"quantity": 4}}, **extra)


def offer(item_id, sku, **extra):
    return {"sku": sku, "offerId": f"o{item_id}", "marketplaceId": "EBAY_IT",
            "listing": {"listingId": item_id, "listingStatus": "ACTIVE"}, "availableQuantity": 3,
            "status": "PUBLISHED", "format": "FIXED_PRICE", **extra}


def change(number, inventory=False, **extra):
    return {"item_id": str(number), "sku": f"S{number}", "ean": "", "quantity": 3, "target": 5,
            "offer_id": f"o{number}" if inventory else "", "title": "Smartphone", **extra}


class ActiveStockTests(unittest.IsolatedAsyncioTestCase):
    def transport(self, handler):
        token = patch("ebay._access_token", AsyncMock(return_value="local-secret"))
        token.start()
        self.addCleanup(token.stop)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        stub = patch("active_ebay.httpx.AsyncClient", return_value=client)
        stub.start()
        self.addCleanup(stub.stop)

    async def test_paged_sources_merge_on_id_and_exclude_other_markets(self):
        calls = []

        def handler(req):
            self.assertEqual(req.url.host, "api.ebay.com")
            if req.url.path == "/ws/api.dll":
                self.assertEqual(req.headers["X-EBAY-API-SITEID"], "101")
                self.assertEqual(req.headers["Content-Type"], "text/xml")
                self.assertTrue(req.content.startswith(b'<?xml version="1.0" encoding="utf-8"?>'))
                root = ET.fromstring(req.content)
                number = root.findtext("{*}Pagination/{*}PageNumber")
                calls.append(number)
                self.assertIsNotNone(root.find("{*}EndTimeFrom"))
                self.assertIsNone(root.find("{*}StartTimeFrom"))
                if number == "1":
                    return page(classic("1", "C") + classic("2", "A+B") +
                                classic("6").replace("Italy", "France") +
                                classic("7").replace("Active", "Completed") +
                                classic("8").replace("FixedPriceItem", "Chinese"), True)
                return page(classic("4", "V", "<Variations/>") +
                            classic("5", "L", extra="<LotSize>3</LotSize>"))
            if req.url.path.endswith("/inventory_item"):
                if req.url.params["offset"] == "0":
                    return httpx.Response(200, json={"inventoryItems": [inventory("A+B")],
                        "next": "https://wrong.example/fake?offset=100", "total": 2})
                self.assertEqual(req.url.params["offset"], "100")
                return httpx.Response(200, json={"inventoryItems": [inventory("B")], "total": 2})
            sku = req.url.params["sku"]
            data = [offer("2", sku)] if sku == "A+B" else [offer("3", sku), offer("9", sku, status="UNPUBLISHED")]
            return httpx.Response(200, json={"offers": data})
        self.transport(handler)
        rows = {r["item_id"]: r for r in await sync.discover(None)}
        self.assertEqual(calls, ["1", "2"])
        self.assertEqual(set(rows), {"1", "2", "3", "4", "5"})
        self.assertEqual(rows["1"]["quantity"], 3)
        self.assertEqual(rows["1"]["offer_id"], "")
        self.assertEqual(rows["2"]["sku"], "A+B")
        self.assertEqual(rows["2"]["offer_id"], "o2")
        self.assertEqual(rows["2"]["ean"], "6941764460188")
        self.assertEqual(rows["3"]["quantity"], 3)
        self.assertTrue(rows["4"]["blocked_reason"])
        self.assertTrue(rows["5"]["blocked_reason"])

    async def test_sku_less_rows_are_not_enriched_by_expensive_per_item_calls(self):
        def handler(req):
            if req.method == "GET":
                return httpx.Response(200, json={"total": "0"})
            self.assertEqual(req.headers["X-EBAY-API-CALL-NAME"], "GetSellerList")
            return page(classic("1") + classic("2", "19016-X3", title="Lotto di 3 router"))
        self.transport(handler)
        rows = await sync.discover(None)
        self.assertEqual(rows[0]["sku"], "")
        self.assertEqual(rows[1]["sku"], "19016-X3")
        self.assertFalse(rows[1]["blocked_reason"])  # validated in the supplier plan

    async def test_only_eligible_inventory_products_request_offers(self):
        called = []
        def handler(req):
            if req.method == "POST":
                return page(classic("1","23999"))
            if req.url.path.endswith("/inventory_item"):
                return httpx.Response(200, json={"inventoryItems":[inventory("unrelated"),inventory("23999")]})
            called.append(req.url.params["sku"])
            return httpx.Response(200, json={"offers": [offer("1","23999")]})
        self.transport(handler)
        rows = await sync.discover(None, lambda p:p["sku"] == "23999")
        self.assertEqual(called, ["23999"])
        self.assertEqual(rows[0]["offer_id"],"o1")

    async def test_gtin_enrichment_only_for_preselected_single_listings_max_eight(self):
        requests = []
        ean = "6941764460188"
        def handler(req):
            self.assertEqual(req.headers["X-EBAY-API-CALL-NAME"], "GetItem")
            body = ET.fromstring(req.content)
            self.assertEqual(body.findtext("{*}IncludeItemSpecifics"), "true")
            item_id = body.findtext("{*}ItemID")
            requests.append(item_id)
            detail = (f"<ProductListingDetails><EAN>{ean}</EAN></ProductListingDetails>"
                      if item_id != "2" else f"<ItemSpecifics><NameValueList><Name>EAN</Name>"
                      f"<Value>{ean}</Value></NameValueList></ItemSpecifics>")
            return xml("GetItem", classic(item_id, "S" + item_id, detail))
        self.transport(handler)
        excluded = [change(10, True), change(11, sku=" "), change(12, ean="12345678"),
                    change(13, blocked_reason="varianti"), change(14, discovery_error=True)]
        rows = [change(i) for i in range(1, 10)]
        await sync.enrich_gtins(None, excluded + rows)
        self.assertCountEqual(requests, [str(i) for i in range(1, 9)])
        self.assertEqual([r["ean"] for r in rows], [ean] * 8 + [""])
        self.assertEqual([r["ean"] for r in excluded], ["", "", "12345678", "", ""])

    async def test_gtin_does_not_match_on_changed_identifiers_variants_lots_or_uncertainty(self):
        def handler(req):
            num = ET.fromstring(req.content).findtext("{*}ItemID")
            details = "<ProductListingDetails><EAN>6941764460188</EAN></ProductListingDetails>"
            extra = {"3": "<Variations/>", "4": "<LotSize>2</LotSize>",
                     "8": "<ItemSpecifics><NameValueList><Name>EAN</Name><Value>12345678</Value>"
                          "</NameValueList></ItemSpecifics>"}
            item = classic("99" if num == "1" else num, "XXX" if num == "2" else "S" + num,
                           details + extra.get(num, ""))
            if num == "5":
                item = item.replace("Italy", "France")
            if num == "6":
                item = item.replace("Active", "Completed")
            if num == "7":
                item = item.replace("FixedPriceItem", "Chinese")
            return xml("GetItem", item)
        self.transport(handler)
        rows = [change(i) for i in range(1, 9)]
        expected = [dict(r) for r in rows]
        await sync.enrich_gtins(None, rows)
        self.assertEqual(rows, expected)

    async def test_gtin_no_fallback_on_failure_logs_only_numeric_error_and_operation(self):
        def handler(req):
            num = ET.fromstring(req.content).findtext("{*}ItemID")
            if num == "1":
                return httpx.Response(403, text="local-secret")
            if num == "2":
                return xml("GetItem", "<Errors><ErrorCode>931</ErrorCode><LongMessage>"
                           "local-secret</LongMessage></Errors>", ack="Failure")
            return xml("GetItem", "<Errors><ErrorCode>local-secret</ErrorCode></Errors>", ack="Failure")
        self.transport(handler)
        rows = [change(i) for i in range(1, 4)]
        with self.assertLogs("active_ebay", level="WARNING") as logs:
            await sync.enrich_gtins(None, rows)
        self.assertTrue(all(not r["ean"] for r in rows))
        self.assertCountEqual([r.getMessage() for r in logs.records], ["GetItem 403", "GetItem 931", "GetItem 200"])

    async def test_write_failures_do_not_log_tokens_or_unsanitized_api_errors(self):
        def handler(req):
            if req.url.path == "/ws/api.dll":
                return xml("ReviseInventoryStatus", "<Errors><ErrorCode>21999</ErrorCode>"
                           "<LongMessage>local-secret</LongMessage></Errors>", ack="Failure")
            return httpx.Response(200, json={"responses": [
                {"sku": "S2", "offerId": "o2", "statusCode": 400, "errors": [
                    {"errorId": 25001, "message": "local-secret"}]}]})
        self.transport(handler)
        with self.assertLogs("active_ebay", level="WARNING") as logs:
            failed = await sync.update_quantities(None, [change(1), change(2, True)])
        self.assertEqual(set(failed), {"1", "2"})
        self.assertCountEqual([r.getMessage() for r in logs.records],
                              ["ReviseInventoryStatus 21999", "bulkUpdatePriceQuantity 25001"])

    async def test_http_inventory_failure_logs_only_numeric_status(self):
        def handler(req):
            if req.method == "POST":
                return page(classic("1", "A"))
            return httpx.Response(503, text="local-secret")
        self.transport(handler)
        with self.assertLogs("active_ebay", level="WARNING") as logs:
            result = await sync.discover(None)
        self.assertTrue(result[0]["discovery_error"])
        self.assertEqual([r.getMessage() for r in logs.records], ["getInventoryItems 503"])

    async def test_trading_denial_retains_inventory_and_reports_gap(self):
        def handler(req):
            if req.method == "POST":
                return httpx.Response(403, text="local-secret")
            if req.url.path.endswith("/inventory_item"):
                return httpx.Response(200, json={"inventoryItems": [inventory("S")]})
            return httpx.Response(200, json={"offers": [offer("11", "S")]})
        self.transport(handler)
        rows = await sync.discover(None)
        self.assertEqual(rows[0]["offer_id"], "o11")
        self.assertTrue(rows[1]["discovery_error"])
        self.assertNotIn("local-secret", str(rows))

    async def test_duplicate_skus_groups_multi_market_and_failed_offers_do_not_fall_back(self):
        def handler(req):
            if req.method == "POST":
                return page(classic("1", "A") + classic("2", "B") + classic("3", "B"))
            if req.url.path.endswith("/inventory_item"):
                return httpx.Response(200, json={"inventoryItems": [
                    inventory("A"), inventory("C", inventoryItemGroupKeys=["group"]), inventory("D")]})
            sku = req.url.params["sku"]
            if sku == "A":
                return httpx.Response(500, text="local-secret")
            offers = [offer("4", sku)] if sku == "C" else [offer("5", sku), offer("6", sku, marketplaceId="EBAY_FR")]
            return httpx.Response(200, json={"offers": offers})
        self.transport(handler)
        rows = await sync.discover(None)
        self.assertEqual({r["item_id"] for r in rows}, {"1", "2", "3", "4", "5", ""})
        self.assertTrue(all(r["blocked_reason"] for r in rows))
        self.assertNotIn("local-secret", str(rows))

    async def test_inventory_pagination_failure_does_not_send_classic_updates(self):
        def handler(req):
            if req.method == "POST":
                return page(classic("1", "A"))
            return httpx.Response(200, json={"inventoryItems": [inventory("A")], "next": "?offset=0"})
        self.transport(handler)
        rows = await sync.discover(None)
        self.assertTrue(rows[0]["discovery_error"])
        self.assertEqual(len(rows), 1)

    async def test_write_only_quantity_and_parse_each_result(self):
        counts = []
        def handler(req):
            self.assertEqual(req.method, "POST")
            self.assertNotIn(b"price", req.content.lower())
            if req.url.path == "/ws/api.dll":
                root = ET.fromstring(req.content)
                self.assertEqual(root.tag, f"{{{sync.NS}}}ReviseInventoryStatusRequest")
                self.assertTrue(all(n.findtext("{*}Quantity") == "5" for n in root))
                counts.append(len(root))
                if len(root) == 1:
                    self.assertEqual(root[0].findtext("{*}SKU"), "S5")
                    self.assertIsNone(root[0].find("{*}ItemID"))
                    return xml("ReviseInventoryStatus", "<InventoryStatus><ItemID>5</ItemID></InventoryStatus>")
                return xml("ReviseInventoryStatus", "".join(
                    f"<InventoryStatus><ItemID>{i}</ItemID></InventoryStatus>" for i in (3, 1, 4)),
                    ack="PartialFailure")
            self.assertTrue(req.url.path.endswith("/bulk_update_price_quantity"))
            payload = json.loads(req.content)["requests"]
            counts.append(len(payload))
            results = []
            for p in payload:
                self.assertEqual(p["shipToLocationAvailability"], {"quantity": 5})
                self.assertEqual(p["offers"][0]["availableQuantity"], 5)
                if p["sku"] != "S10":
                    results.append(dict(sku=p["sku"], offerId=p["offers"][0]["offerId"],
                                        statusCode=400 if p["sku"] == "S12" else 200))
            return httpx.Response(200, json={"responses": list(reversed(results))})
        self.transport(handler)
        changes = [change(i, tracking="SKU" if i == 5 else "ItemID") for i in range(1, 6)]
        changes += [change(i, True) for i in range(6, 32)]
        self.assertEqual(set(await sync.update_quantities(None, changes)), {"2", "10", "12"})
        self.assertEqual(counts, [4, 1, 25, 1])

    async def test_no_write_when_unsafe_or_zero_without_preference(self):
        calls = []
        def handler(req):
            calls.append(req.headers.get("X-EBAY-API-CALL-NAME"))
            return xml("GetUserPreferences", "<OutOfStockControlPreference>false</OutOfStockControlPreference>")
        self.transport(handler)
        changes = [change(1, target=0), change(2, True, target=0), change(3, blocked_reason="variante"),
                   change(4, target=-1), change(5, target=True), change(6, target=3),
                   change(7, title=""), change(8), change(8, True)]
        self.assertEqual(set(await sync.update_quantities(None, changes)), {"1", "2", "3", "4", "5", "7", "8"})
        self.assertEqual(calls, ["GetUserPreferences"])

    async def test_zero_allowed_and_uncertain_failure_not_retried_or_leaked(self):
        calls = []
        def handler(req):
            calls.append(req.headers.get("X-EBAY-API-CALL-NAME"))
            if len(calls) == 1:
                return xml("GetUserPreferences", "<OutOfStockControlPreference>true</OutOfStockControlPreference>")
            self.assertIn(b"<Quantity>0</Quantity>", req.content)
            raise httpx.ReadTimeout("local-secret")
        self.transport(handler)
        errors = await sync.update_quantities(None, [change(1, target=0)])
        self.assertEqual(set(errors), {"1"})
        self.assertNotIn("local-secret", str(errors))
        self.assertEqual(calls, ["GetUserPreferences", "ReviseInventoryStatus"])
