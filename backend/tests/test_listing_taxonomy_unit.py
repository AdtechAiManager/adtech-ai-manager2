import copy
import unittest
from unittest.mock import patch

import ebay
import listing_taxonomy as taxonomy


PHONE = {"title": "SMARTPHONE SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA", "brand": "SAMSUNG"}


def attr(name, values=(), *, required=True, fixed=False):
    return {"name": name, "values": list(values), "mode": "SELECTION_ONLY" if fixed else "FREE_TEXT",
            "required": required}


class PrepareTaxonomyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        taxonomy._CATEGORY_CACHE.clear()
        self.addCleanup(taxonomy._CATEGORY_CACHE.clear)
        self.suggest = self.enterContext(patch.object(ebay, "suggest_categories", return_value=[]))
        self.official = self.enterContext(patch.object(taxonomy, "lookup_official", return_value={"status": "no_match", "url": ""}))
        self.best = self.enterContext(patch.object(ebay, "best_categories", return_value=[]))
        self.aspects = self.enterContext(patch.object(ebay, "aspects_cached", return_value=[]))

    async def test_smartphone_uses_correct_variant_and_cached_device_category(self):
        self.suggest.return_value = [{"name": "Custodie per smartphone", "id": "11"},
                                     {"name": "Cellulari e smartphone", "id": "12"}]
        self.aspects.return_value = [
            attr("Marca", ["Samsung"], fixed=True), attr("Colore", ["Nero", "Grigio"], fixed=True),
            attr("Capacità di memorizzazione", ["8 GB", "256 GB"], fixed=True),
            attr("RAM", ["8 GB", "256 GB"], required=False),
            attr("Modello", ["Samsung Galaxy A17", "Samsung Galaxy A17 5G"]),
        ]
        result = await taxonomy.prepare_taxonomy(PHONE, {})
        self.assertEqual(result["category_id"], "12")
        self.assertFalse(result["issues"] or result["missing"])
        self.assertEqual(result["aspects"], {"Marca": ["Samsung"], "Colore": ["Grigio"],
                         "Capacità di memorizzazione": ["256 GB"], "Modello": ["Samsung Galaxy A17 5G"]})
        await taxonomy.prepare_taxonomy({**PHONE, "title": PHONE["title"].replace("GRAY", "BLUE")}, {})
        self.suggest.assert_awaited_once()

    async def test_explicit_category_and_manual_aspects_preserved_without_mutation(self):
        product = {**PHONE, "ebay_category_id": "51", "ebay_category_name": "Cellulari",
                   "aspects": {"Marca": ["SAMSUNG"], "Colore": ["Blu"], "MPN": ["AB-CD"]},
                   "extra_aspects": {"Colore": ["Grigio"], "Modello": ["A176"]}}
        before = copy.deepcopy(product)
        self.aspects.return_value = [attr("Modello"), attr("Colore")]
        result = await taxonomy.prepare_taxonomy(product, {"category_id": "32"})
        self.assertEqual(product, before)
        self.assertEqual(result["category_id"], "51")
        self.assertEqual(result["aspects"], {**product["aspects"], **product["extra_aspects"]})
        self.assertFalse(result["issues"])
        self.best.assert_not_awaited()
        self.suggest.assert_not_awaited()

    async def test_conflicting_colour_requires_confirmation(self):
        product = {"title": "MOUSE OTTICO CORDLESS USB LOGITECH M185 SWIFT GREY 910-002238",
                   "description": "Colore : Nero<><>Tipologia : Mouse ottico standard<><>Interfaccia: USB",
                   "ebay_category_id": "1", "brand": "LOGITECH", "mpn": "M185"}
        self.aspects.return_value = [attr("Colore", ["Nero", "Grigio"], fixed=True), attr("Interfaccia"),
                                     attr("Marca"), attr("MPN")]
        result = await taxonomy.prepare_taxonomy(product, {})
        self.assertIn("colore", result["issues"][0])
        self.assertEqual(result["aspects"], {"Interfaccia": ["USB"], "Marca": ["LOGITECH"], "MPN": ["M185"]})
        self.assertEqual(result["missing"], ["Colore"])
        result = await taxonomy.prepare_taxonomy({**product, "extra_aspects": {"Colore": ["Grigio"]}}, {})
        self.assertFalse(result["issues"] or result["missing"])
        self.assertEqual(result["aspects"]["Colore"], ["Grigio"])

    async def test_machine_is_not_a_spare_part_and_wrong_explicit_choice_is_not_overwritten(self):
        product = {"title": "MACCHINA DA CAFFE' A MODO MIO LAVAZZA JOLIE EVO BLACK"}
        self.suggest.return_value = [{"id": "11", "name": "Ricambi per macchine da caffè"},
                                     {"id": "184665", "name": "Macchine da caffè americano"},
                                     {"id": "79630", "name": "Caffè: capsule e cialde"},
                                     {"id": "156775", "name": "Macchine espresso a cialde, capsule"}]
        result = await taxonomy.prepare_taxonomy(product, {})
        self.assertEqual(result["category_id"], "156775")
        self.suggest.assert_awaited_once_with("macchina da caffè a capsule")
        result = await taxonomy.prepare_taxonomy({**product, "ebay_category_id": "11",
                                                  "ebay_category_name": "Ricambi caffè e tè"}, {})
        self.assertTrue(result["issues"])
        self.assertEqual(result["category_id"], "11")
        self.assertEqual(result["suggested_category"], self.suggest.return_value[3])
        selected = await taxonomy.prepare_taxonomy({**product, "ebay_category_id": "156775"}, {})
        self.assertFalse(selected["issues"])
        self.assertEqual(selected["category_name"], "Macchine espresso a cialde, capsule")

    async def test_capsule_machine_cannot_fall_back_to_filter_coffee_or_consumables(self):
        self.suggest.return_value = [{"id": "184665", "name": "Macchine da caffè americano"},
                                     {"id": "79630", "name": "Caffè: capsule e cialde"}]
        product = {"title": "MACCHINA DA CAFFÈ A CAPSULE"}
        for selected in ({}, {"ebay_category_id": "184665", "ebay_category_name": "Macchine da caffè americano"}):
            result = await taxonomy.prepare_taxonomy({**product, **selected}, {})
            self.assertTrue(result["issues"])
            self.assertIsNone(result["suggested_category"])
        self.aspects.assert_not_awaited()
        result = await taxonomy.prepare_taxonomy({"title": "MACCHINA DA CAFFÈ AMERICANO"}, {})
        self.assertEqual(result["category_id"], "184665")

    async def test_cover_does_not_inherit_the_phone_model_or_brand(self):
        self.suggest.return_value = [{"id": "11", "name": "Cellulari e smartphone"},
                                     {"id": "12", "name": "Custodie e cover"}]
        self.aspects.return_value = [attr("Modello", ["iPhone 14"]), attr("Marca", ["Apple"]),
                                     attr("Marca compatibile", ["Apple"])]
        result = await taxonomy.prepare_taxonomy({"title": "COVER PER APPLE IPHONE 14"}, {})
        self.assertEqual(result["category_id"], "12")
        self.assertFalse(result["aspects"])
        self.assertEqual(result["missing"], ["Modello", "Marca", "Marca compatibile"])

    async def test_ambiguous_units_and_selection_only_options(self):
        self.aspects.return_value = [
            attr("Capacità di memorizzazione", ["128 GB", "64 GB"]),
            attr("Potenza", ["15 W", "65 W"]),
            attr("Colore", [str(i) for i in range(120)], fixed=True),
        ]
        result = await taxonomy.prepare_taxonomy({
            "title": "Prodotto 64 GB / 128 GB 15W 65W RED", "aspects": {"Colore": ["Rosso"]},
        }, {"category_id": "1"})
        self.assertFalse(result["aspects"])
        self.assertTrue(result["warnings"])
        self.assertEqual(len(result["missing"]), 3)
        self.assertEqual(len(result["missing_detail"][2]["values"]), 100)

    async def test_literal_phone_model_and_explicit_units(self):
        self.aspects.return_value = [attr("Modello"), attr("Capacità di memorizzazione", ["256 GB"]),
                                     attr("Memoria RAM", ["8 GB"]), attr("Tensione", ["5 V"])]
        result = await taxonomy.prepare_taxonomy(
            {"title": "SMARTPHONE MARCA FOX 5G 8GB RAM 256GB SSD 5V", "brand": "MARCA", "category": "51"}, {})
        self.assertEqual(result["aspects"]["Modello"], ["FOX 5G"])
        self.assertEqual(result["aspects"]["Memoria RAM"], ["8 GB"])
        self.assertEqual(result["aspects"]["Tensione"], ["5 V"])
        self.assertEqual(result["aspects"]["Capacità di memorizzazione"], ["256 GB"])

    async def test_no_fallback_to_a_different_model_or_card_format(self):
        self.aspects.return_value = [attr("Modello", ["Apple iPhone 15", "Apple iPhone 15 Pro"], fixed=True)]
        result = await taxonomy.prepare_taxonomy(
            {"title": "APPLE IPHONE 15 PRO MAX 256GB", "brand": "APPLE", "ebay_category_id": "51"}, {})
        self.assertEqual(result["missing"], ["Modello"])
        self.aspects.return_value = [attr("Formato", ["SD", "microSD"], fixed=True)]
        result = await taxonomy.prepare_taxonomy(
            {"title": "MEMORY CARD MICRO SD 64GB SANDISK", "ebay_category_id": "11"}, {})
        self.assertEqual(result["aspects"], {"Formato": ["microSD"]})

    async def test_no_category_blocks_and_errors_propagate(self):
        product = {"title": "Articolo senza categoria"}
        result = await taxonomy.prepare_taxonomy(product, {})
        self.assertFalse(result["category_id"])
        self.assertTrue(result["issues"])
        self.aspects.assert_not_awaited()
        self.best.side_effect = ebay.EbayError("Temporaneamente non disponibile")
        with self.assertRaises(ebay.EbayError):
            await taxonomy.prepare_taxonomy(product, {})

    async def test_full_phone_model_takes_priority_over_generic_series_and_measure_is_not_a_code(self):
        self.aspects.return_value = [attr("Modello", ["Samsung Galaxy", "Samsung Galaxy A17"])]
        result = await taxonomy.prepare_taxonomy({**PHONE, "ebay_category_id": "9355"}, {})
        self.assertEqual(result["aspects"]["Modello"], ["Samsung Galaxy A17 5G"])
        self.aspects.return_value = [attr("Tipo"), attr("Potenza")]
        iron = {"title": "FERRO DA STIRO ACCIAIO INOX A VAPORE ARIETE 2200W 6215 BIANCO/VIOLA",
                "brand": "ARIETE", "ebay_category_id": "43513"}
        result = await taxonomy.prepare_taxonomy(iron, {})
        self.assertEqual(result["aspects"], {"Tipo": ["Ferro da stiro a vapore"], "Potenza": ["2200W"]})
