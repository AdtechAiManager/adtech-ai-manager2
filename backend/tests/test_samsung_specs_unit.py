import json
import unittest
from unittest.mock import AsyncMock

from samsung_specs import lookup_samsung


PHONE = {"brand": "SAMSUNG", "mpn": "A176", "ean": "8806097640264",
         "title": "SMARTPHONE SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA"}
CODE = "SM-A176BZADEUE"
PAGE = "/it/smartphones/galaxy-a/galaxy-a17-5g-gray-256gb-sm-a176bzadeue/"
URL = "https://www.samsung.com" + PAGE
OTHER = URL.replace("256gb", "128gb").replace("bzadeue", "bzaaeue")
INDEX = f"<loc>{URL}</loc><loc>{URL}buy/</loc><loc>{OTHER}</loc>"


def page(**override):
    identity = {"@type": "Product", "name": "Galaxy A17 5G", "sku": CODE, **override}
    markup = '<script type="application/ld+json">' + json.dumps(identity) + '</script>'
    markup += '<p>Una recensione con dati di un dispositivo 128 GB.</p>'
    markup += '<button class="pdd32-product-spec__toggle-cta">Specifiche</button>'
    for key, value in {
        "Colore": "Gray", "Memoria (GB)": "8", "Tipo CPU": "Octa-Core",
        "Spazio di Archiviazione (GB)": "256<br /><br /><b>Informazione importante: Archiviazione</b>",
        "Spazio di Archiviazione disponibile (GB)": "234.5", "Numero di SIM": "Dual-SIM",
        "Dimensioni (Schermo Principale)": "169.1mm (6.7&quot; intera superficie del display)",
        "Capacità batteria (mAh, Tipica)": "5000", "Peso (g)": "192", "Wi-Fi": "802.11a/b/g/n/ac",
        "Versione Bluetooth": "Bluetooth v5.3", "Interfaccia USB": "USB Tipo-C",
    }.items():
        markup += (f'<li class="pdd32-product-spec__content-item" role="listitem">'
                   f'<p class="pdd32-product-spec__content-item-title">{key}</p>'
                   f'<p class="pdd32-product-spec__content-item-desc">{value}</p></li>')
    return markup + ('<button class="pdd32-product-spec__toggle-cta">Sistema Operativo</button>'
                     '<li class="pdd32-product-spec__content-item">'
                     '<p class="pdd32-product-spec__content-item-desc">Android</p></li>')


class SamsungTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_model_requires_an_exact_variant_and_verifies_ram(self):
        read = AsyncMock(side_effect=[INDEX, page()])
        url, values = await lookup_samsung(PHONE, read)
        self.assertEqual(URL, url)
        self.assertEqual([c.args[0] for c in read.await_args_list],
                         ["https://www.samsung.com/it/im-sitemap.xml", URL])
        self.assertEqual(values["Processore"], ["Octa-Core"])
        self.assertEqual(values["Sistema operativo"], ["Android"])
        self.assertEqual(values["Dimensioni schermo"], ["6,7 pollici"])
        self.assertEqual(values["Capacità della batteria"], ["5000 mAh"])
        self.assertEqual(values["Connettività"], ["Wi-Fi", "Bluetooth", "USB tipo C"])
        self.assertEqual(values["RAM"], ["8 GB"])
        self.assertEqual(values["Slot scheda SIM"], ["Dual-SIM"])
        self.assertFalse({"Colore", "Capacità di memorizzazione"} & values.keys())

    async def test_marketing_mpn_still_requires_exact_device_variant(self):
        url, values = await lookup_samsung({**PHONE, "mpn": "A17"}, AsyncMock(side_effect=[INDEX, page()]))
        self.assertEqual(url, URL)
        self.assertEqual(values["RAM"], ["8 GB"])
        self.assertEqual(await lookup_samsung({**PHONE, "mpn": "A18"}, AsyncMock()), ("", {}))
        self.assertEqual(await lookup_samsung({**PHONE, "mpn": "A17"},
                         AsyncMock(side_effect=[INDEX, page().replace(">256<", ">128<")])), ("", {}))

    async def test_model_code_query_is_exact_and_has_no_store_fields(self):
        read = AsyncMock(side_effect=[INDEX, page()])
        url, values = await lookup_samsung({**PHONE, "mpn": CODE, "sku": "private", "price": 123.45}, read)
        self.assertEqual(URL, url)
        self.assertEqual(values["RAM"], ["8 GB"])
        self.assertEqual(values["Capacità di memorizzazione"], ["256 GB"])
        query = read.await_args_list[0].args[0]
        self.assertEqual(query, "https://www.samsung.com/it/im-sitemap.xml")
        for value in ("private", "123.45", PHONE["title"], PHONE["ean"]):
            self.assertNotIn(value, query)
        self.assertEqual(read.await_count, 2)

    async def test_incomplete_or_ambiguous_identity_never_returns_specs(self):
        read = AsyncMock()
        for overrides in [{"brand": "Other"}, {"mpn": "A175"}, {"title": "SMARTPHONE SAMSUNG A176"},
                          {"title": PHONE["title"].replace("GRAY", "GRAY BLACK")}]:
            self.assertEqual(await lookup_samsung({**PHONE, **overrides}, read), ("", {}))
        read.assert_not_awaited()
        for index in ("", INDEX.replace("5g-", "4g-"), INDEX.replace("/smartphones/", "/mobile-accessories/"),
                      INDEX + INDEX.replace("bzadeue", "bzadeuf")):
            read = AsyncMock(return_value=index)
            self.assertEqual(await lookup_samsung(PHONE, read), ("", {}))
            self.assertEqual(read.await_count, 1)

    async def test_inconsistent_product_page_fails_closed(self):
        for text in ("", page(sku="SM-A176BZAAEUE"), page(name="Galaxy A17 4G"), page(gtin13="4006381333931"),
                     page().replace("Gray", "Black"), page().replace(">256<", ">128<"),
                     page().replace(">8<", ">4<"), page() + page(sku="Other")):
            self.assertEqual(await lookup_samsung(PHONE, AsyncMock(side_effect=[INDEX, text])), ("", {}))

    async def test_untrusted_or_invalid_lookup_result_is_not_followed(self):
        for text in ["bad", "{}", INDEX.replace("www.samsung.com", "other.test"),
                     INDEX.replace("/it/", "/it/../../private/"), INDEX.replace(CODE.lower(), "other")]:
            read = AsyncMock(return_value=text)
            self.assertEqual(await lookup_samsung({**PHONE, "mpn": CODE}, read), ("", {}))
            self.assertEqual(read.await_count, 1)

    async def test_charger_code_selects_the_right_accessory_and_checks_colour(self):
        prefix = "https://www.samsung.com/it/mobile-accessories/25w-power-adapter-"
        white = prefix + "white-with-cable-ep-t2510xwegeu/"
        black = prefix + "black-with-cable-ep-t2510xbegeu/"
        index = f"<loc>{black}</loc><loc>{white}</loc>"
        adapter = {"brand": "Samsung", "mpn": "EP-T2510XWEGEU", "title": "Caricabatteria Samsung 25W White"}
        text = ('<script type="application/ld+json">{"@type":"Product","sku":"EP-T2510XWEGEU"}</script>'
                '<button class="pdd32-product-spec__toggle-cta">Specifiche</button>'
                '<li class="pdd32-product-spec__content-item">'
                '<p class="pdd32-product-spec__content-item-title">Colore</p>'
                '<p class="pdd32-product-spec__content-item-desc">White</p></li>'
                '<li class="pdd32-product-spec__content-item">'
                '<p class="pdd32-product-spec__content-item-title">Interfaccia</p>'
                '<p class="pdd32-product-spec__content-item-desc">USB Type-C</p></li>')
        url, values = await lookup_samsung(adapter, AsyncMock(side_effect=[index, text]))
        self.assertEqual(url, white)
        self.assertEqual(values["Interfaccia"], ["USB Type-C"])
        self.assertEqual(await lookup_samsung(adapter, AsyncMock(side_effect=[index, text.replace("White", "Black")])),
                         ("", {}))
