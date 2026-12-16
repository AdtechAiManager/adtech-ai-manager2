"""Synthetic manufacturer pages only. No network or saved site content."""
import json
import unittest

from official_parser import parse_official_page


PHONE = {"brand": "Acme", "mpn": "X-21B", "ean": "4006381333931", "title": "Smartphone Acme X-21B Black"}
MATCH = {"@type": "Product", "brand": {"@type": "Brand", "name": "Acme"}, "mpn": "X-21B", "color": "Black"}


def script(obj):
    return '<script type="application/ld+json">' + json.dumps(obj) + '</script>'


def table(rows):
    return "<table>" + "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows) + "</table>"


class OfficialParserTests(unittest.TestCase):
    def test_gtin_match_nested_quantities_multiple_explicit_values(self):
        node = {"@type": "https://schema.org/Product", "gtin13": PHONE["ean"],
                "weight": {"@type": "QuantitativeValue", "value": 161, "unitCode": "GRM"},
                "additionalProperty": [
                    {"@type": "PropertyValue", "name": "RAM", "value": 8, "unitText": "GB"},
                    {"name": "Connectivity", "value": ["USB-C", "Bluetooth"]},
                    {"name": "Height", "value": {"value": 140, "unitCode": "MMT"}},
                ]}
        result = parse_official_page(script({"@graph": [{"@type": "WebSite"}, node]}), PHONE)
        self.assertEqual(result, {"weight": ["161 g"], "RAM": ["8 GB"],
                                  "Connectivity": ["USB-C", "Bluetooth"], "Height": ["140 mm"]})

    def test_exact_mpn_and_brand_with_italian_table_and_definition_list(self):
        html = (script({"@type": "WebPage", "mainEntity": MATCH})
                + table([("Batteria", "<strong>4000</strong> mAh"), ("Display", "OLED"), ("Display", "OLED")])
                + "<dl><dt>RAM (GB)</dt><dd>8</dd><dt>USB</dt><dd>✓</dd></dl>")
        result = parse_official_page(html, {**PHONE, "brand": "ACME", "mpn": "x-21b"})
        self.assertEqual(result, {"color": ["Black"], "Batteria": ["4000 mAh"], "Display": ["OLED"],
                                  "RAM (GB)": ["8"], "USB": ["Sì"]})

    def test_identifiers_must_be_explicit_valid_and_consistent(self):
        html = script(MATCH)
        for override in ({"brand": ""}, {"brand": "Acme Pro"}, {"mpn": "X-21"}, {"mpn": "X21B"}, {"mpn": ""}):
            self.assertEqual(parse_official_page(html, {**PHONE, **override}), {})
        for override in ({"gtin": "96385074"}, {"mpn": "X-21", "gtin": PHONE["ean"]},
                         {"mpn": None, "sku": "X-21B"}, {"gtin": "4006381333932"}, {"brand": "Other"}):
            self.assertEqual(parse_official_page(script({**MATCH, **override}), PHONE), {})
        self.assertEqual(parse_official_page(table([("EAN", "00000000"), ("RAM", "8 GB")]), {"ean": "00000000"}), {})

    def test_table_only_identity_and_exclusion_of_logistics(self):
        html = table([("Codice EAN", "8003705107342"), ("Potenza", "2200 W"), ("Peso prodotto", "1.14 kg"),
                      ("Peso scatola", "1.38 kg"), ("Pezzi pallet", "180"), ("Garanzia", "2 anni")])
        self.assertEqual(parse_official_page(html, {"ean": "8003705107342"}),
                         {"Potenza": ["2200 W"], "Peso prodotto": ["1.14 kg"]})
        self.assertEqual(parse_official_page(html, PHONE), {})

    def test_exact_gtin_for_two_tone_article_does_not_allow_another_colour(self):
        product = {"title": "FERRO DA STIRO ACCIAIO INOX A VAPORE ARIETE 2200W 6215 BIANCO/VIOLA",
                   "brand": "Ariete", "ean": "8003705107342", "mpn": ""}
        html = table([("EAN", product["ean"]), ("Potenza", "2200 W")])
        self.assertEqual(parse_official_page(html, product), {"Potenza": ["2200 W"]})
        for color in ("White", "Viola", "Bianco/Viola", "White / Purple"):
            self.assertIn("Potenza", parse_official_page(html + table([("Colore", color)]), product))
        for color in ("Red", "Bianco/Nero", "Bianco oppure Viola"):
            self.assertEqual(parse_official_page(html + table([("Colore", color)]), product), {})

    def test_recommendations_and_nested_products_cannot_identify_page(self):
        pairs = table([("EAN", PHONE["ean"]), ("Potenza", "18 W")])
        for page in [script({"@type": "ItemList", "itemListElement": [MATCH]}),
                     script({"@type": "Product", "isRelatedTo": MATCH, "weight": "100 g"}),
                     script({"@type": "Review", "itemReviewed": MATCH}), f'<aside>{pairs}</aside>',
                     f'<div class="product-recommendations">{pairs}</div>',
                     f'<h3>Prodotti correlati</h3>{pairs}', f'<nav>{script(MATCH)}</nav>',
                     f'<div class="related-products">{script(MATCH)}</div>']:
            self.assertEqual(parse_official_page(page, PHONE), {})
        self.assertEqual(parse_official_page(script(MATCH) + f"<aside>{pairs}</aside>", PHONE), {"color": ["Black"]})

    def test_scoped_product_microdata_and_meta_identifiers(self):
        page = ('<div itemscope itemtype="https://schema.org/Product"><span itemprop="brand">'
                '<meta itemprop="name" content="Acme"></span><span itemprop="mpn">X-21B</span>'
                '<span itemprop="material">Aluminium</span><meta itemprop="color" content="Black"></div>')
        self.assertEqual(parse_official_page(page, PHONE), {"material": ["Aluminium"], "color": ["Black"]})
        self.assertEqual(parse_official_page(page + page, PHONE), {})
        self.assertEqual(parse_official_page(script(MATCH).replace("<script", '<script id="related-products"'), PHONE), {})

    def test_ambiguous_variants_lists_and_colour_conflicts_rejected(self):
        for page in [script([MATCH, {**MATCH, "mpn": "X-21C"}]),
                     script({**MATCH, "model": [{"name": "A"}, {"name": "B"}]}),
                     script({"@type": "ProductGroup", "hasVariant": [MATCH]}),
                     script({**MATCH, "hasVariant": [{**MATCH, "mpn": "X-21C"}]}),
                     script(MATCH) + table([("MPN", "X-21C")]),
                     script({**MATCH, "color": "Red"}),
                     script(MATCH) + table([("RAM", "8 GB"), ("RAM", "16 GB")]),
                     script(MATCH) + table([("RAM", "8GB / 16GB")]),
                     script(MATCH) + table([("Storage", "256 GB"), ("Memoria interna", "128 GB")])]:
            self.assertEqual(parse_official_page(page, PHONE), {})

    def test_name_photo_or_same_colour_cannot_replace_identifiers(self):
        html = script({"@type": "Product", "name": "Lavazza A Modo Mio Jolie Evo", "brand": "Lavazza",
                       "image": "https://example.test/nero.jpg"})
        html += table([("Potenza", "1250 W"), ("Capacità del serbatoio", "0.6 l")])
        maker = {"brand": "LAVAZZA", "title": "MACCHINA DA CAFFE' A MODO MIO LAVAZZA JOLIE EVO BLACK"}
        self.assertEqual(parse_official_page(html, maker), {})
        self.assertEqual(parse_official_page(html + table([("Colore", "Nero")]), maker), {})
        self.assertEqual(parse_official_page(html, {**maker, "mpn": "X-21B", "ean": PHONE["ean"]}), {})
        page = script({"@type": "Product", "name": "Amico Favoloso"}) + table([("Bluetooth", "Sì"), ("Dual Sim", "Sì")])
        phone = {"brand": "BRONDI", "title": "CELLULARE BRONDI AMICO FAVOLOSO BLACK ITALIA"}
        self.assertEqual(parse_official_page(page, phone), {})

    def test_exact_code_is_rejected_if_row_fields_conflict_with_variant(self):
        page = script({**MATCH, "gtin13": PHONE["ean"], "size": "M"})
        page += table([("RAM (GB)", "8"), ("Storage", "256 GB"), ("Bluetooth", "Sì")])
        for override in ({"title": "Acme X-21B 128GB"}, {"title": "Acme X-21B 8+128GB"},
                         {"title": "Acme X-21B 12GB RAM 256GB"}, {"title": "Acme X-21B taglia L"},
                         {"csv_fields": {"Taglia": "L"}}, {"csv_fields": {"Colore": "Verde"}},
                         {"description": "Memoria interna: 128 GB"}, {"description": "Colore: Rosso"},
                         {"aspects": {"Memoria RAM": ["16 GB"]}}, {"csv_fields": {"Storage (GB)": "128"}}):
            with self.subTest(override=override):
                self.assertEqual(parse_official_page(page, {**PHONE, **override}), {})
        for title in ("Acme X-21B 8GB RAM 256GB", "Acme X-21B 8+256GB", "Acme X-21B 8GB+256GB", "Acme X-21B 256GB"):
            result = parse_official_page(page, {**PHONE, "title": title, "csv_fields": {"Taglia": "M", "Colore": "Nero"}})
            self.assertEqual(result["Bluetooth"], ["Sì"])

    def test_page_variant_in_heading_and_product_name_checked_too(self):
        phone = {**PHONE, "title": "Acme X-21B 8+256GB Black"}
        self.assertEqual(parse_official_page(script({**MATCH, "name": "Acme X-21B 128GB"}), phone), {})
        self.assertEqual(parse_official_page(script(MATCH) + "<h1>Acme X-21B White</h1>", phone), {})

    def test_no_script_execution_links_or_sales_claims(self):
        page = ('<script>window.product = ' + json.dumps(MATCH) + ';</script><script type="application/ld+json">bad</script>'
                + table([("Potenza", "18 W"), ("Display", '<a href="x">Click</a>'),
                         ("Bluetooth", "https://shop.example"), ("Materiale", "Super offerta!"),
                         ("Power", "Buy now"), ("Disponibilità", "12"), ("Prezzo", "15 €"),
                         ("RAM", "8 GB gratis"), ("Memoria", "Opzioni disponibili"), ("Model", "<script>code()</script>")]))
        self.assertEqual(parse_official_page(page, PHONE), {})
        self.assertEqual(parse_official_page(script(MATCH) + page, PHONE), {"color": ["Black"], "Potenza": ["18 W"]})
