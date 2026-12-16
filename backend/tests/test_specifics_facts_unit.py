import unittest
from copy import deepcopy

from specifics_facts import facts_from_catalog, match_facts


class SpecificsFactsTests(unittest.TestCase):
    def test_explicit_soleplate_material_never_inferred_from_an_accessory_or_alternatives(self):
        for line in ("Senza piastra in acciaio inox", "La piastra in ceramica o titanio offre più scorrevolezza.",
                     "La piastra in acciaio inox assicura ottimi risultati solo per i modelli con piastra inox.",
                     "La piastra in acciaio inox opzionale offre scorrevolezza."):
            facts = facts_from_catalog({"title": "Ferro da stiro", "description": line})
            self.assertNotIn("Materiale della piastra", facts)
        facts = facts_from_catalog({"title": "Ricambio per ferro da stiro",
                                    "description": "La piastra in ceramica offre un ottimo risultato."})
        self.assertNotIn("Materiale della piastra", facts)

    def test_explicit_samsung_description_and_no_inference_from_duos_or_memory_pair(self):
        source = {
            "title": "SMARTPHONE SAMSUNG A176 GALAXY A17 5G 8+256GB DUOS GRAY ITALIA",
            "description": "Il processore Exynos 1330 assicura prestazioni fluide e reattive. "
                           'Con l’ampio display Super AMOLED da 6.7", ogni immagine è vivida e luminosa. '
                           "La fotocamera principale da 50MP con OIS ti dà la libertà di scattare senza limiti.",
            "aspects": {"Tipo": ["Manuale"]}, "extra_aspects": {"RAM": ["16 GB"]},
        }
        original = deepcopy(source)
        facts = facts_from_catalog(source)
        self.assertEqual(source, original)
        self.assertEqual(match_facts("Modello chipset", facts, {}), ["Exynos 1330"])
        self.assertEqual(match_facts("Tecnologia display", facts, {}), ["Super AMOLED"])
        self.assertEqual(match_facts("Dimensioni schermo", facts, {"values": ["6,7 pollici"]}), ["6,7 pollici"])
        self.assertEqual(match_facts("Risoluzione della fotocamera", facts, {}), ["50 MP"])
        for field in ("RAM", "Tipo", "Slot scheda SIM", "Risoluzione fotocamera frontale"):
            self.assertEqual(match_facts(field, facts, {}), [])

    def test_power_tech_delimiters_and_explicit_features(self):
        facts = facts_from_catalog({
            "description": "Colore : Nero<><>Tipologia : Mouse ottico standard<><>Usb : Si"
                           "<><>Wireless : Sì<><>Interfaccia: USB<><>N° tasti : 3<><>Bluetooth: No",
        })
        self.assertEqual(match_facts("Numero di pulsanti", facts, {}), ["3"])
        self.assertEqual(match_facts("Tipo", facts, {}), ["Mouse ottico standard"])
        self.assertEqual(match_facts("Colore", facts, {}), ["Nero"])
        options = {"cardinality": "MULTI", "values": ["USB", "Bluetooth", "Wireless"]}
        self.assertEqual(match_facts("Connettività", facts, options), ["USB", "Wireless"])
        self.assertFalse(match_facts("Caratteristiche", facts, {}))

    def test_csv_columns_including_new_aspect_names(self):
        facts = facts_from_catalog({"csv_fields": {
            "Capacità della batteria (mAh)": "5000", "Display_diagonal": "6,7 inches",
            "Pressure": "15bar", "Numero di vani": "4", "OperatingSystem": "Android 15",
            "Altezza [mm]": "123,5", "Material": "Stainless steel",
        }})
        self.assertEqual(facts["Numero di vani"], ["4"])
        expected = {"Capacità batteria": "5000 mAh", "Dimensioni dello schermo": "6.7 pollici",
                    "Pressione": "15 bar", "NUMERO DI VANI": "4", "Sistema operativo": "Android 15",
                    "Altezza": "123.5 mm", "Materiale": "Acciaio inox"}
        for key, value in expected.items():
            with self.subTest(key=key):
                self.assertEqual(match_facts(key, facts, {}), [value])

    def test_html_tables_definition_lists_and_hidden_comparison_data(self):
        facts = facts_from_catalog({"description": """
            <table><tr><th>RAM (GB)</th><td><strong>8</strong></td></tr>
            <tr><td>Storage</td><td>128 GB</td><td>256 GB</td></tr></table>
            <dl><dt>Colour</dt><dd>Grey</dd><dt>Water tank capacity</dt><dd>0,6L</dd></dl>
            <script>Potenza: 250W</script><a href='https://invalid'>Peso: 165 g</a>
        """})
        self.assertEqual(match_facts("Memoria RAM", facts, {}), ["8 GB"])
        self.assertEqual(match_facts("Colore", facts, {}), ["Grigio"])
        self.assertEqual(match_facts("Capacità serbatoio acqua", facts, {}), ["0.6 L"])
        for key in ("Capacità di memorizzazione", "Potenza", "Peso"):
            self.assertEqual(match_facts(key, facts, {}), [])

    def test_official_properties_normalized_with_exact_ebay_units(self):
        facts = {"Weight": ["192g"], "Battery capacity": ["5000mAh"], "RAM": ["8 GB"],
                 "Display type": ["Super AMOLED"], "Operating system": ["Android"],
                 "Connectivity": ["Wi-Fi", "USB tipo C", "Bluetooth"], "Color": ["Gray"],
                 "Screen refresh rate": ["90hz"], "storage capacity": ["256 GB"],
                 "Memory card type": ["microSD"], "Connettività": ["Wi-Fi"]}
        self.assertEqual(match_facts("Peso", facts, {}), ["192 g"])
        self.assertEqual(match_facts("Frequenza di aggiornamento", facts, {}), ["90 Hz"])
        self.assertEqual(match_facts("Capacità della batteria", facts, {"values": ["5000 mAh"]}), ["5000 mAh"])
        self.assertEqual(match_facts("Connettività", facts, {"cardinality": "MULTI"}), ["Wi-Fi", "USB tipo C", "Bluetooth"])
        self.assertEqual(match_facts("Tipo di scheda di memoria", facts, {}), ["microSD"])
        self.assertEqual(match_facts("Capacità di memorizzazione", facts, {}), ["256 GB"])
        self.assertEqual(match_facts("Colore", facts, {}), ["Grigio"])
        self.assertEqual(match_facts("Dimensioni RAM", facts, {}), ["8 GB"])

    def test_exact_choice_equivalences_preserve_different_technical_terms(self):
        fields = {"Connettività": ["USB tipo C", "Wi-Fi", "5G+"], "Processore": ["Octa-Core"]}
        options = {"cardinality": "MULTI", "values": ["USB-C", "WiFi", "5G"]}
        self.assertEqual(match_facts("Connettività", fields, options), ["USB-C", "WiFi", "5G+"])
        self.assertEqual(match_facts("Processore", fields, {"values": ["Octa Core"]}), ["Octa Core"])
        self.assertEqual(match_facts("Velocità", {"Velocità": ["5 Mb/s"]}, {}), ["5 Mbit/s"])
        self.assertEqual(match_facts("Velocità", {"Velocità": ["5 MB/s"]}, {}), ["5 MB/s"])

    def test_unknown_conflicting_variants_and_compatibility_are_not_guesses(self):
        for field, facts in [
            ("Modello", {"Compatible model": ["Galaxy A17"]}),
            ("Marca", {"Compatible brand": ["Apple"]}),
            ("Marca compatibile", {"Brand": ["Apple"]}),
            ("Modello compatibile", {"Compatible model": ["iPhone 14/15"]}),
            ("RAM", {"RAM": ["8 GB", "12 GB"]}),
            ("RAM", {"RAM": ["8+256GB"]}),
            ("Colore", {"Colore": ["Nero"], "Colour": ["White"]}),
            ("Capacità di memorizzazione", {"Expandable storage": ["1 TB"]}),
            ("Capacità di memorizzazione", {"Storage": ["up to 256 GB"]}),
            ("Peso", {"Package weight": ["1 kg"]}),
        ]:
            with self.subTest(field=field, facts=facts):
                self.assertFalse(match_facts(field, facts, {"cardinality": "MULTI"}))
        cover = facts_from_catalog({"title": 'COVER PER IPHONE DISPLAY 6.7"', "description": "Camera 48MP"})
        self.assertFalse(match_facts("Dimensioni schermo", cover, {}))

    def test_commercial_content_and_internal_fields_rejected_in_both_sources(self):
        fields = {"Price": "19.90", "Codice fornitore": "S123", "SKU": "ABC-12", "Disponibilità": "50",
                  "Stock": "23", "Garanzia": "24 mesi", "Materiale": "http://example.test",
                  "Marca": "Power Tech", "Marchio": "test@example.com", "Modello": "N/D"}
        self.assertEqual(facts_from_catalog({"csv_fields": fields}), {})
        for key, value in fields.items():
            with self.subTest(key=key):
                self.assertEqual(match_facts(key, {key: [value]}, {}), [])
