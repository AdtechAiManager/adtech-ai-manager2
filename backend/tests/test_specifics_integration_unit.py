import asyncio
import copy
import unittest
from unittest.mock import patch

import httpx

import ebay
import official_sites as official
from catalog_fields import additional_fields
from listing_draft import prepare_listing, listing_product
from listing_taxonomy import prepare_taxonomy


PHONE = {"title": "SMARTPHONE SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA",
         "brand": "SAMSUNG", "mpn": "A176", "ean": "8806097640264", "sku": "private",
         "image": "https://example.test/a.jpg", "ebay_category_id": "9355", "quantity": 3,
         "ebay_category_name": "Cellulari e smartphone"}
PAGE = "https://www.samsung.com/it/smartphones/galaxy-a/example/"


def attr(name, values=None, **kw):
    return {"name": name, "required": False, "values": values or [], **kw}


class SpecificsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.items = self.enterContext(patch.object(ebay, "aspects_cached", return_value=[]))
        self.official = self.enterContext(patch("listing_taxonomy.lookup_official", return_value={
            "status": "found", "url": PAGE,
            "facts": {"Sistema operativo": ["Android"], "Connettività": ["Wi-Fi", "Bluetooth", "USB tipo C"],
                      "CPU": ["Octa-Core"], "Peso": ["192 g"], "Colore": ["Nero"],
                      "Materiale": ["Vetro"], "Garanzia venditore": ["2 anni"]}}))

    async def test_iron_uses_soleplate_from_row_and_only_missing_fields_from_verified_sheet(self):
        self.items.return_value = [
            attr("Colore"), attr("Materiale della piastra", ["Acciaio inox", "Ceramica"]),
            attr("Capacità"), attr("Caratteristiche", ["Autopulizia", "Stiratura verticale", "Spray"],
                                   mode="SELECTION_ONLY", cardinality="MULTI"), attr("Tasso di vapore")]
        product = {"title": "FERRO DA STIRO A VAPORE BIANCO/VIOLA", "ebay_category_id": "43513",
                   "description": "La piastra in acciaio inox ad alta scorrevolezza assicura una distribuzione "
                                  "uniforme del calore e una resistenza eccellente nel tempo, permettendo di "
                                  "scivolare delicatamente sui capi senza rovinare le fibre."}
        self.official.return_value = {"status": "found", "url": "https://example.test/iron", "facts": {
            "Colore": ["Bianco"], "Materiale piastra": ["Ceramica"], "Capacità serbatoio": ["280 ml"],
            "Self-cleaning": ["Sì"], "Stiratura verticale": ["Sì"], "Pulsante spray": ["No"],
            "Colpo vapore": ["156 g"]}}
        draft = await prepare_taxonomy(product, {})
        self.assertEqual(draft["aspects"], {"Materiale della piastra": ["Acciaio inox"], "Capacità": ["280 ml"],
                                            "Caratteristiche": ["Autopulizia", "Stiratura verticale"]})
        origins = {x["name"]: x["source"] for x in draft["specifics"]}
        self.assertEqual(origins["Materiale della piastra"], "csv")
        self.assertEqual(origins["Capacità"], "manufacturer")
        self.assertIsNone(origins["Colore"])
        self.assertIsNone(origins["Tasso di vapore"])
        other = await prepare_taxonomy({**product, "title": "FILTRO PER FERRO DA STIRO", "description": ""}, {})
        self.assertNotIn("Capacità", other["aspects"])
        self.assertNotIn("Caratteristiche", other["aspects"])
        negative = await prepare_taxonomy({**product, "description": "Stiratura verticale: No"}, {})
        self.assertNotIn("Caratteristiche", negative["aspects"])

    async def test_no_replacement_for_uncertain_or_unusable_csv_values(self):
        self.items.return_value = [attr("Peso"), attr("Materiale", ["Vetro"], mode="SELECTION_ONLY"),
                                   attr("Sistema operativo")]
        product = {**PHONE, "csv_fields": {"Peso": "180 g", "Weight": "195 g", "Materiale": "Acciaio"}}
        draft = await prepare_taxonomy(product, {})
        self.assertEqual(draft["aspects"], {"Sistema operativo": ["Android"]})
        self.assertEqual(draft["specifics"][2]["source"], "manufacturer")

    async def test_real_taxonomy_fields_sorted_and_constrained_without_truncating_choices(self):
        raw = [
            {"localizedAspectName": "Opzionale", "aspectConstraint": {"aspectUsage": "OPTIONAL"}},
            {"localizedAspectName": "Consigliata", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}},
            {"localizedAspectName": "Obbligatoria", "aspectConstraint": {"aspectRequired": True}},
            {"localizedAspectName": "Colore", "relevanceIndicator": {"searchCount": 88},
             "aspectConstraint": {"aspectMode": "SELECTION_ONLY", "itemToAspectCardinality": "MULTI"},
             "aspectValues": [{"localizedValue": str(i)} for i in range(310)] + [
                 {"localizedValue": "Grigio", "valueConstraints": [{
                     "applicableForLocalizedAspectName": "Marca",
                     "applicableForLocalizedAspectValues": ["Samsung"]}]}]},
            {"localizedAspectName": "Modello", "relevanceIndicator": {"searchCount": 9100}},
        ]
        with patch.object(ebay, "_tree_id", return_value="1"), patch.object(ebay, "_taxonomy", return_value={"aspects": raw}):
            attributes = await ebay.category_aspects("9355")
        self.assertEqual([a["name"] for a in attributes], ["Obbligatoria", "Modello", "Colore", "Consigliata", "Opzionale"])
        self.assertIsNone(attributes[3]["search_count"])
        self.assertEqual(attributes[1]["search_count"], 9100)
        self.assertEqual(attributes[2]["cardinality"], "MULTI")
        self.assertEqual(attributes[2]["values"][-1], "Grigio")
        self.assertEqual(attributes[2]["dependencies"]["Grigio"], [("Marca", ["Samsung"])])

    async def test_one_verified_page_fills_only_missing_and_valid_values_before_review(self):
        self.items.return_value = [
            attr("Marca", required=True), attr("Colore", search_count=432), attr("Processore", ["Octa Core"], mode="SELECTION_ONLY"),
            attr("Sistema operativo", ["Android", "iOS"], mode="SELECTION_ONLY", search_count=500),
            attr("Materiale"), attr("Peso"), attr("Garanzia venditore"),
            attr("Connettività", ["Wi-Fi", "5G", "Bluetooth"], mode="SELECTION_ONLY", cardinality="MULTI"),
            attr("Età consigliata"), attr("Certificazione", ["IP68"], mode="SELECTION_ONLY"),
        ]
        product = {**PHONE, "csv_fields": {"Weight": "195 g", "Certificazione": "IP67"},
                   "extra_aspects": {"Materiale": ["Originale"]}}
        before = copy.deepcopy(product)
        draft = await prepare_listing(product, {})
        self.assertEqual(product, before)
        self.official.assert_awaited_once()
        self.assertEqual(draft["manufacturer"], {"status": "found", "url": PAGE})
        self.assertEqual(draft["aspects"], {
            "Marca": ["SAMSUNG"], "Colore": ["Grigio"], "Processore": ["Octa Core"],
            "Sistema operativo": ["Android"], "Peso": ["195 g"], "Materiale": ["Originale"],
            "Connettività": ["5G"]})
        sources = {i["name"]: i["source"] for i in draft["specifics"]}
        self.assertEqual(sources["Peso"], "csv")
        self.assertEqual(sources["Materiale"], "manual")
        self.assertEqual(sources["Processore"], "manufacturer")
        self.assertEqual(sources["Connettività"], "csv")
        self.assertIsNone(sources["Età consigliata"])
        self.assertEqual(len(sources), len(self.items.return_value))
        self.assertFalse(draft["issues"])
        self.assertIn("Android", draft["description"])
        self.assertNotIn("samsung.com", draft["description"])
        self.assertEqual(ebay._inventory_item(listing_product(product, draft), "NEW")["product"]["aspects"], draft["aspects"])

    async def test_no_external_calls_if_already_covered_and_no_unvalidated_conditionals(self):
        self.items.return_value = [attr("Colore", ["Grigio"], required=True, mode="SELECTION_ONLY",
                                         dependencies={"Grigio": [("Marca", ["Altra"])]}),
                                   attr("Marca"), attr("RAM"), attr("Materiale", max_length=4)]
        product = {**PHONE, "csv_fields": {"RAM": "8 GB"}, "extra_aspects": {"Materiale": ["Vetro"]}}
        result = await prepare_listing(product, {})
        self.official.assert_not_awaited()
        self.assertEqual(result["aspects"], {"Marca": ["SAMSUNG"], "RAM": ["8 GB"]})
        self.assertEqual(result["missing"], ["Colore"])
        self.assertEqual(result["missing_detail"][0]["values"], [])
        self.assertTrue(result["issues"])

    async def test_missing_optional_does_not_block_and_provider_unavailable_never_guesses_required(self):
        self.official.return_value = {"status": "unavailable", "url": ""}
        self.items.return_value = [attr("Marca"), attr("Sistema operativo", search_count=33)]
        result = await prepare_listing(PHONE, {})
        self.assertFalse(result["issues"])
        self.assertEqual(result["manufacturer"]["status"], "unavailable")
        self.assertIsNone(result["specifics"][1]["source"])
        self.items.return_value[1]["required"] = True
        blocked = await prepare_listing(PHONE, {})
        self.assertIn("Sistema operativo", blocked["issues"][0])
        self.assertNotIn("Sistema operativo", blocked["aspects"])

    async def test_unmapped_csv_fields_and_link_are_private(self):
        row = {"CodArticolo": "private", "Peso": "195 g", "Nome": "private title",
               "LinkProduttore": PAGE, "Prezzo": "100", "mail": "private@example.test",
               "api_token": "private", "URL": "https://example.test/private", "Fornitore": "vendor"}
        fields = additional_fields(row, {"title": "Nome"})
        self.assertEqual(fields, {"csv_fields": {"Peso": "195 g"}, "manufacturer_url": PAGE})
        self.items.return_value = [attr("Peso")]
        result = await prepare_taxonomy({**PHONE, **fields}, {})
        self.assertEqual(result["aspects"], {"Peso": ["195 g"]})
        self.official.assert_not_awaited()

    async def test_wrong_memory_in_description_is_not_confirmed(self):
        self.items.return_value = [attr("Capacità di memorizzazione")]
        product = {**PHONE, "description": "Memoria interna: 128 GB"}
        draft = await prepare_listing(product, {})
        self.assertTrue(draft["issues"])
        self.assertNotIn("Capacità di memorizzazione", draft["aspects"])
        self.assertEqual(draft["missing_detail"][0]["name"], "Capacità di memorizzazione")
        draft = await prepare_listing({**product, "extra_aspects": {"Capacità di memorizzazione": ["256 GB"]}}, {})
        self.assertFalse(draft["issues"])
        self.assertNotIn("128 GB", draft["description"])
        self.official.assert_not_awaited()


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(official, "_CACHE", official.OrderedDict()))
        self.enterContext(patch.object(official, "_LIMITS", {}))
        self.calls = []
        self.client = httpx.AsyncClient
        self.product = {"brand": "LAVAZZA", "title": "MACCHINA DA CAFFE' LAVAZZA JOLIE EVO BLACK",
                        "sku": "private", "price": 543.21, "ean": "8000070073579", "mpn": ""}
        self.url = "https://www.lavazza.it/it/jolie-evo"
        self.routes = {
            "https://www.lavazza.it/robots.txt": "User-agent: *\nDisallow: /internal",
            "https://www.lavazza.it/sitemap.xml": f"<urlset><loc>{self.url}</loc></urlset>",
            self.url: "<table><tr><th>EAN</th><td>8000070073579</td></tr><tr><th>Potenza</th><td>1250 W</td></tr></table>",
        }
        def handle(request):
            url = str(request.url)
            self.calls.append(url)
            data = self.routes[url]
            if isinstance(data, Exception):
                raise data
            return data if isinstance(data, httpx.Response) else httpx.Response(200, text=data)
        def client(**kw):
            return self.client(transport=httpx.MockTransport(handle), **kw)
        self.enterContext(patch.object(official.httpx, "AsyncClient", side_effect=client))

    async def test_lookup_and_cache_only_verified_data(self):
        a, b = await asyncio.gather(official.lookup_official(self.product), official.lookup_official(self.product))
        c = await official.lookup_official({**self.product, "price": 9})
        self.assertEqual(a["status"], "found")
        self.assertEqual(a["facts"]["Potenza"], ["1250 W"])
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertEqual(self.calls, list(self.routes))

    async def test_reject_foreign_link_malicious_redirect_and_wrong_host(self):
        self.routes[self.url] = httpx.Response(302, headers={"Location": "https://example.test/other"})
        item = {**self.product, "manufacturer_url": "https://www.lavazza.it@example.test/a"}
        self.assertNotEqual((await official.lookup_official(item))["status"], "found")
        self.assertEqual(self.calls, list(self.routes))
        for url in ["http://www.lavazza.it", "https://www.lavazza.it.evil.test/", "https://127.0.0.1",
                    "https://www.lavazza.it:8443", "https://www.lavazza.it\\@example.test"]:
            self.assertFalse(official._allowed(url, {"www.lavazza.it"}))

    async def test_disallowed_page_timeout_and_unknown_brand(self):
        result = await official.lookup_official({**self.product, "brand": "example.test"})
        self.assertEqual(result["status"], "unknown_brand")
        self.assertFalse(self.calls)
        self.routes[self.url] = httpx.ReadTimeout("details")
        result = await official.lookup_official({**self.product, "manufacturer_url": "https://www.lavazza.it/internal"})
        self.assertEqual(result, {"status": "unavailable", "url": ""})
        self.assertEqual(self.calls, list(self.routes))
