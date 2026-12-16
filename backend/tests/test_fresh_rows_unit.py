import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fresh_rows import _sale_fields_for_update, fresh_products


HEADER = "SKU;Nome;Prezzo;Qta;Marca;EAN;Colore;Descrizione;Foto\r\n"
ROW = '00012;"Modello; 12";22;8;Acme;4006381333931;Blu;"Una voce\r\nsu due righe";a.jpg\r\n'
OTHER = "12;Altro;120;4;Acme;8003705107342;Rosso;Diversa;b.jpg\r\n"
PRODUCT = {"sku": "00012", "id": "p1", "source_id": "source-A", "title": "Modello; 12", "brand": "Acme",
           "ean": "4006381333931", "description": "Dato precedente", "price": 987,
           "aspects": {"Colore": ["Nero"]}, "csv_fields": {"Lingua": "vecchia"}}


class UpdateSaleFieldsTests(unittest.TestCase):
    def test_quantity_update_distinguishes_explicit_zero_from_missing_or_fractional_stock(self):
        mapping = {"quantity": "Qta", "price": "Prezzo"}
        for value in ("", "disponibile", "-1", "1.5", "NaN", "inf"):
            with self.subTest(value=value):
                self.assertEqual(_sale_fields_for_update({"Qta": value, "Prezzo": "24,90"}, mapping), ["quantity"])
        self.assertEqual(_sale_fields_for_update({"Qta": "0,00", "Prezzo": "24,90"}, mapping), [])
        self.assertEqual(_sale_fields_for_update({"Qta": "5", "Prezzo": ""}, mapping), ["price"])


class RowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SimpleNamespace(csv_sources=SimpleNamespace(find_one=AsyncMock(
            side_effect=lambda q, projection: {"id": q["id"]})))
        self.read = AsyncMock(return_value=HEADER + OTHER + ROW)
        self.fields = dict(sku="SKU", title="Nome", price="Prezzo", quantity="Qta", image="Foto")

    async def current(self, products=None):
        def source_model(**doc):
            return SimpleNamespace(mapping=SimpleNamespace(**self.fields, model_dump=lambda: self.fields))

        def mapping(row, src, index):
            return {"sku": row["SKU"], "title": row["Nome"], "image": row["Foto"], "price": float(row["Prezzo"]),
                    "quantity": int(row["Qta"]), "brand": row["Marca"], "ean": row["EAN"],
                    "description": row["Descrizione"], "aspects": {"Colore": [row["Colore"]]} if row["Colore"] else {}}

        return await fresh_products(products or [PRODUCT], self.db, self.read, source_model, lambda s: ";", mapping)

    async def test_reloads_each_time_and_keeps_raw_values_isolated_from_catalog_or_adjacent_record(self):
        rows, errors = await self.current()
        self.assertEqual(errors, {})
        item = rows["p1"]
        self.assertEqual(item["aspects"], {"Colore": ["Blu"]})
        self.assertEqual(item["description"], "Una voce\r\nsu due righe")
        self.assertEqual(item["price"], 22)
        self.assertNotIn("Lingua", item["csv_fields"])
        self.assertNotIn("csv_row", item)
        self.read.return_value = HEADER + ROW.replace(";Blu;", ";;") + OTHER
        changed, errors = await self.current()
        self.assertFalse(errors)
        self.assertEqual(changed["p1"]["aspects"], {})
        self.assertNotEqual(item["csv_digest"], changed["p1"]["csv_digest"])
        self.assertEqual(self.read.await_count, 2)

    async def test_read_once_per_source_same_sku_different_files(self):
        self.read.side_effect = lambda doc: HEADER + (ROW + OTHER if doc["id"] == "source-A" else ROW.replace("Blu", "Verde"))
        rows, errors = await self.current([PRODUCT, {**PRODUCT, "source_id": "source-B", "id": "p2"},
                                           {"source_id": "source-A", "id": "p3", "sku": "12"}])
        self.assertEqual(errors, {})
        self.assertEqual([rows[p]["aspects"]["Colore"][0] for p in ["p1", "p2", "p3"]], ["Blu", "Verde", "Rosso"])
        self.assertEqual(self.read.await_count, 2)

    async def test_invalid_headers_missing_duplicate_shifted_or_changed_identity_cannot_fall_back(self):
        for text in [HEADER + OTHER, HEADER + ROW + ROW, HEADER + ROW.replace("Blu;", "Blu;new;"),
                     HEADER.replace("Marca", "SKU") + ROW, HEADER + ROW.replace("4006381333931", "8003705107342"),
                     HEADER + ROW.replace("Acme", "NewBrand"), HEADER + ROW.replace('"Una voce', '"broken"cell')]:
            self.read.return_value = text
            rows, errors = await self.current()
            self.assertFalse(rows, text)
            self.assertTrue(errors["p1"])

    async def test_no_old_data_or_credential_on_failure(self):
        self.read.side_effect = RuntimeError("https://example.test?password=PRIVATE")
        rows, errors = await self.current()
        self.assertFalse(rows)
        self.assertIn("CSV", errors["p1"])
        self.assertNotIn("PRIVATE", str(errors))
