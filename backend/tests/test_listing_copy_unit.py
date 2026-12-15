from copy import deepcopy
from html import escape, unescape
import unittest

from listing_copy import clean_ean, clean_mpn, make_copy


def specs(copy):
    return {entry["name"]: entry["value"] for entry in copy["specs"]}


class ListingCopyTests(unittest.TestCase):
    def test_phone_keeps_the_exact_variant_and_does_not_infer_sim_count(self):
        title = "CELLULARE BRONDI FOX S DUOS BLACK ITALIA"
        source = {"title": title, "description": f"<p>{title}</p>", "brand": "BRONDI",
                  "sku": "49610", "cost_price": 17.22, "quantity": 30}
        original = deepcopy(source)
        result = make_copy(source)
        self.assertEqual(source, original)
        self.assertEqual(result, make_copy(source))
        self.assertEqual(result["title"], "Cellulare Brondi Fox S Duos Black Italia")
        self.assertEqual(result["details"], [])
        self.assertEqual(specs(result)["Modello"], "Fox S Duos")
        self.assertNotIn("Dual SIM", result["description"])
        self.assertNotIn("49610", result["description"])
        self.assertNotIn("17.22", result["description"])
        for text in ("Ad-tech store", "Compralo subito", "messaggi eBay", "Specifiche tecniche"):
            self.assertIn(text, result["description"])

    def test_capsule_system_and_model_are_kept_without_inventing_accessories(self):
        result = make_copy({"title": "MACCHINA DA CAFFE' A MODO MIO LAVAZZA JOLIE EVO BLACK", "brand": "LAVAZZA",
                            "description": "Elegante e compatta. Prepara un espresso o un caffè lungo. "
                                           "Caratteristiche Jolie Evo. Gusta un vero espresso come al bar."})
        self.assertEqual(result["details"], ["Prepara un espresso o un caffè lungo."])
        self.assertEqual(result["title"], "Macchina da caffè Lavazza A Modo Mio Jolie Evo Black")
        self.assertIn("A Modo Mio", result["intro"])
        self.assertNotIn("inclus", result["description"])

    def test_phone_specifics_replace_advertising_without_duplicate_connectivity(self):
        result = make_copy({
            "title": "SMARTPHONE SAMSUNG A176 GALAXY A17 5G",
            "aspects": {"Connettività": ["5G"]},
            "description": "Entra nella nuova era della connettività. Naviga a velocità incredibile. "
                           "Il processore Exynos 1330 assicura prestazioni fluide e reattive. "
                           'Con l\'ampio display Super AMOLED da 6.7", ogni immagine è vivida e luminosa. '
                           "La fotocamera principale da 50MP con OIS ti dà la libertà di scattare senza limiti.",
        })
        self.assertEqual(result["details"], [])
        self.assertEqual(specs(result)["Processore"], "Exynos 1330")
        self.assertEqual(specs(result)["Display"], 'Super AMOLED da 6.7"')
        self.assertEqual(specs(result)["Fotocamera principale"], "50MP con OIS")
        self.assertNotIn("Rete mobile", specs(result))

    def test_mouse_conflicting_colour_and_supplier_delimiters(self):
        result = make_copy({"title": "MOUSE OTTICO CORDLESS USB LOGITECH M185 SWIFT GREY 910-002238",
                            "mpn": "M185", "brand": "LOGITECH",
                            "description": "Colore : Nero<><>Tipologia : Mouse ottico standard<><>Usb : Si"
                                           "<><>Wireless : Si<><>Interfaccia: USB<><>N° tasti : 3"})
        self.assertIn("Logitech M185", result["title"])
        self.assertIn("Swift Grey 910-002238", result["title"])
        self.assertTrue(any("Colore" in w for w in result["warnings"]))
        self.assertNotIn("Nero", result["description"])
        self.assertNotIn("Colore", specs(result))
        self.assertEqual(specs(result)["Numero di tasti"], "3")
        self.assertEqual(specs(result)["Wireless"], "Sì")
        self.assertIn("cavo", result["intro"])

    def test_long_power_adapter_title_keeps_part_number_and_technical_details(self):
        result = make_copy({
            "title": "ALIMENTATORE UNIVERSALE PER NOTEBOOK 8 CONNETTORI TYPE-C TECNONEW 90W TN-UNIVC-90W",
            "brand": "TECNONEW", "mpn": "TN-UNIVC-90W",
            "description": "Con una capacità massima di 90W, questo caricabatterie supporta gli ultrabook, "
                           "garantendo tempi di ricarica rapidi e stabilità di corrente.",
        })
        self.assertLessEqual(len(result["title"]), 80)
        for word in ("notebook", "Tecnonew", "8 connettori", "Type-C", "90W", "TN-UNIVC-90W"):
            self.assertIn(word, result["title"])
        self.assertEqual(specs(result)["Potenza"], "90 W")
        self.assertNotIn("garantendo", result["description"])
        self.assertIn("ultrabook", result["description"])

    def test_model_formatting_code_memory_and_duplicated_tokens(self):
        result = make_copy({"title": "SMARTPHONE SAMSUNG SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA",
                            "brand": "SAMSUNG"})
        self.assertEqual(result["title"], "Smartphone Samsung Galaxy A17 5G A176 8+256GB Duos Gray Italia")
        self.assertEqual(specs(result)["Configurazione memoria"], "8+256GB")
        self.assertNotIn("RAM", result["description"])
        self.assertEqual(make_copy({"title": "IPHONE 14 PLUS 256GB GRAY"})["title"], "iPhone 14 Plus 256GB Gray")
        self.assertIn("TP-Link", make_copy({"title": "ROUTER TP-LINK AX1800 WI-FI"})["title"])

    def test_concatenated_sections_and_duplicate_paragraphs(self):
        result = make_copy({
            "title": "MASTERIZZATORE DVD",
            "description": "Caratteristiche principaliVelocità di scrittura: L'unità offre una velocità "
                           "di scrittura massima di 8x per i DVD+/-R e 24x per i CD-R. Supporta anche la "
                           "masterizzazione su DVD+/-R DL (Double Layer) a 6x e DVD-RAM a 5x.Compatibilità: "
                           "È compatibile con sistemi operativi Windows e Mac<p>Si collega tramite USB.</p>"
                           "<p>Si collega tramite USB.</p>",
        })
        for text in ("8x", "24x", "Double Layer", "Windows e Mac"):
            self.assertIn(text, result["description"])
        self.assertEqual(result["description"].count("Si collega tramite USB."), 1)
        self.assertNotIn("principaliVelocità", result["description"])

    def test_identifiers_and_aspects(self):
        self.assertEqual(clean_ean("'4006381333931"), "4006381333931")
        self.assertEqual(clean_ean("96385074"), "96385074")
        for code in ("00000000", "4006381333932", "0000000000000", "xyz", "N/D", ""):
            self.assertFalse(clean_ean(code))
        for code in ("sku-2", "N/A", "Non applicabile", "http://example.test", "n.d.", "0000", ""):
            self.assertFalse(clean_mpn(code, "SKU-2"))
        result = make_copy({"title": "ROUTER WI-FI", "ean": "4006381333932", "mpn": "ABC-212",
                            "aspects": {"EAN": ["4006381333932"], "MPN": ["ABC-212"], "Tipo": ["Router"]},
                            "extra_aspects": {"Tipo": ["Router wireless"], "Porte": ["LAN", "WAN"]}})
        self.assertNotIn("4006381333932", result["description"])
        self.assertEqual(specs(result)["MPN"], "ABC-212")
        self.assertEqual(specs(result)["Tipo"], "Router wireless")
        self.assertEqual(specs(result)["Porte"], "LAN, WAN")

    def test_internal_fields_contacts_promises_and_external_markup_are_removed(self):
        result = make_copy({
            "title": "MOUSE USB 49610 GARANZIA 2 ANNI", "sku": "49610", "supplier_name": "Acme", "quantity": 23,
            "description": "<script>evil()</script>&lt;iframe&gt;testo nascosto&lt;/iframe&gt;"
                           "<a href='https://x.test'>Clicca qui</a><p>Prodotto di Acme</p><p>Power Tech</p>"
                           "<br>SKU 49610<br>Listino 17,22 €<br>Disponibilità: 23 pezzi<br>Spedizione gratuita"
                           "<br>Reso 30 giorni<br>Contatti info@example.it<br>Tel. +39 333 1234567"
                           "<img src=x onerror=alert()><p>Funziona con Windows &amp; macOS.</p>",
            "aspects": {"Fornitore": ["Acme"], "Costo": ["17,22"], "Pagina": ["https://example.test"],
                        "Materiale": ['ABS & PVC "trasparente"']},
        })
        html = result["description"]
        for text in ("49610", "Acme", "Power Tech", "17,22", "gratuita", "Garanzia", "Reso", "333",
                     "example", "Disponibilità", "evil", "http", "<script", "<img", "nascosto", "Clicca"):
            self.assertNotIn(text.lower(), html.lower())
        self.assertIn("Windows &amp; macOS", html)
        self.assertIn("ABS &amp; PVC &quot;trasparente&quot;", html)

    def test_limits_apply_to_whole_words_and_escaped_complete_html(self):
        result = make_copy({"title": "TABLET " + "PAROLALUNGA " * 20 + "SAMSUNG 128GB SM-X123",
                            "description": "Testo senza interruzioni " * 100,
                            "aspects": {f"Campo {i}": ["misto & " * 12] for i in range(100)}})
        self.assertLessEqual(len(result["title"]), 80)
        self.assertIn("SM-X123", result["title"])
        html = result["description"]
        self.assertLessEqual(len(html), 3900)
        self.assertEqual(html.count("<li>"), html.count("</li>"))
        self.assertTrue(html.endswith("</div></div></div>"))
        self.assertIn("Compralo subito", html)
        for entry in result["specs"]:
            self.assertIn(escape(entry["value"]), html)
        self.assertIn(result["title"], unescape(html))
