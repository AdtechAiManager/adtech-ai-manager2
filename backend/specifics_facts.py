"""Find explicit technical facts for an eBay.it aspect, without guessing a variant."""
from functools import lru_cache
import re
import unicodedata

from listing_copy import _EMPTY, _PRIVATE, clean_ean, clean_mpn, plain_text


def _key(text):
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    text = re.sub(r"\bn[°º.]\s*", "numero ", text.casefold())
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


# Equivalences only. Never match by substring: "brand" and "compatible brand",
# "storage" and "expandable storage" describe different things.
_GROUPS = (
    "Marca|Brand", "Modello|Model|Product model", "MPN|Manufacturer part number|Codice produttore",
    "Colore|Color|Colour|Colore principale|Product color|Product colour",
    "Tipo|Tipologia|Type|Product type|Tipo di prodotto", "Materiale|Material",
    "Marca compatibile|Compatible brand", "Modello compatibile|Compatible model",
    "Caratteristiche|Features|Special features", "Connettività|Connectivity",
    "Interfaccia|Interface|Device interface", "Tecnologia di connessione|Connectivity technology",
    "Sistema operativo|Operating system|OS", "Versione Bluetooth|Bluetooth version",
    "RAM|Memoria RAM|Dimensioni RAM|Dimensione RAM|RAM size|Installed RAM|System RAM|RAM memory",
    "Capacità di memorizzazione|Capacità di archiviazione|Memoria interna|Capacità memoria interna|"
    "Internal storage|Storage|Storage capacity|Internal storage capacity",
    "Tipo di scheda di memoria|Tipo scheda di memoria|Memory card type|Scheda di memoria supportata",
    "Capacità SSD|Capacità dell'unità SSD|SSD capacity",
    "Capacità hard disk|Capacità disco rigido|HDD capacity|Hard drive capacity",
    "Processore|CPU|Processor|Processor model|Modello processore|CPU model",
    "Modello di chipset|Modello chipset|Modello del chipset|Chipset model|SoC model",
    "Numero di core|Numero core|Numero di core della CPU|Processor cores|CPU cores|Number of cores",
    "Velocità del processore|Velocità processore|Processor speed|CPU speed|Frequenza processore",
    "Dimensioni schermo|Dimensioni dello schermo|Dimensione schermo|Dimensioni display|Dimensione display|"
    "Diagonale schermo|Diagonale del display|Screen size|Display size|Display diagonal|Screen diagonal",
    "Tecnologia dello schermo|Tecnologia schermo|Tecnologia display|Tecnologia del display|Tipo di display|"
    "Tipo di schermo|Display technology|Screen technology|Display type|Screen type",
    "Risoluzione dello schermo|Risoluzione schermo|Risoluzione display|Screen resolution|Display resolution",
    "Frequenza di aggiornamento|Frequenza di aggiornamento dello schermo|Refresh rate|Screen refresh rate",
    "Risoluzione fotocamera|Risoluzione della fotocamera|Risoluzione fotocamera posteriore|"
    "Camera resolution|Main camera resolution|Rear camera resolution|Rear camera resolution (numeric)",
    "Risoluzione fotocamera frontale|Risoluzione fotocamera anteriore|Front camera resolution",
    "Capacità della batteria|Capacità batteria|Battery capacity|Battery capacity (typical)",
    "Tipo di batteria|Tipo batteria|Battery type", "Durata della batteria|Battery life",
    "Slot scheda SIM|Slot SIM|SIM card slot|SIM slots", "Tipo di SIM|SIM type|SIM card type",
    "Potenza|Power|Wattage", "Potenza massima|Max power|Maximum power", "Tensione|Voltaggio|Voltage",
    "Potenza di uscita|Output power", "Tensione di uscita|Output voltage", "Alimentazione|Power source",
    "Numero di tasti|Numero tasti|Numero pulsanti|Numero di pulsanti|Buttons quantity|Number of buttons",
    "Risoluzione massima|Maximum resolution|Max resolution", "Tecnologia di tracciamento|Tracking method",
    "Lunghezza cavo|Lunghezza del cavo|Cable length", "Lunghezza|Length|Item length",
    "Altezza|Height|Item height", "Larghezza|Width|Item width", "Profondità|Depth|Item depth",
    "Spessore|Thickness", "Peso|Weight|Item weight|Peso netto|Net weight",
    "Capacità|Capacity", "Pressione|Pressure", "Numero di tazze|Number of cups",
    "Capacità serbatoio acqua|Capacità del serbatoio dell'acqua|Water tank capacity",
    "Materiale della piastra|Materiale piastra|Soleplate material",
    "Tipo di caffè|Coffee input type|Coffee type", "Classe di efficienza energetica|Energy efficiency class",
    "Piattaforma|Platform", "Genere|Genre", "Lingua|Language", "Forma|Shape", "Finitura|Finish",
    "Motivo|Pattern", "Paese di fabbricazione|Paese di produzione|Country of manufacture",
    "Tipo di connettore|Tipo connettore|Connector type", "Porte|Ports", "Numero di porte|Number of ports",
    "Tipo di memoria|Memory type", "Dimensioni|Dimensions", "Volume|Volume totale|Total volume",
)
_ALIASES = {_key(term): _key(group.split("|")[0]) for group in _GROUPS for term in group.split("|")}
_UNITS = {u.casefold(): u for u in (
    "GB TB MB KB GHz MHz kHz Hz mAh Ah Wh kWh W kW V mV A mA MP dpi kg cm mm km ml cl L bar dB "
    "Gbps Mbps Gbit/s Mbit/s MB/s GB/s"
).split()}
_UNITS.update(dict.fromkeys(('in', 'inch', 'inches', '"', '″', '”', 'pollici'), "pollici"))
_UNITS.update(dict.fromkeys(("megapixel", "mpx"), "MP"))
_UNIT = "|".join(re.escape(u) for u in _UNITS)
_MEASURE = re.compile(rf"(\d+(?:[.,]\d+)?)\s*({_UNIT}|g|m)", re.I)
_FORBIDDEN = re.compile(
    r"\b(?:url|gtin interno|codarticolo|codice fornitore|descrizione|description|image|immagine|"
    r"seller|venditore|promo|spedizione|delivery|buy|wholesale|discount|quantity available|vat|"
    r"prezz\w*|listin\w*|giacenza|sconto|disponibilita|warehouse|margin|margine|tracking number)\b")
_UNCERTAIN = re.compile(
    r"\b(?:oppure|varianti?|variants?|assortiti|assortito|assorted|optional|opzionale|depending on|"
    r"fino a|up to|a seconda|salvo|non incluso|not included|non indicato|non specificato|not specified)\b", re.I)


@lru_cache(maxsize=1024)
def _field(name):
    name = name.strip()
    suffix = re.search(rf"(?:[\[(]|[ _]+)({_UNIT}|g|m)[\])]?$", name, re.I)
    # "USB A" and "Serie M" are not measured in amperes or metres.
    if suffix and len(suffix[1]) == 1 and suffix[0][0] not in "[(":
        if _key(name[:suffix.start()]) not in {"peso", "weight", "potenza", "power", "voltage", "tensione",
                                               "capacita", "capacity", "length", "lunghezza"}:
            suffix = None
    key = _key(name[:suffix.start()] if suffix else name)
    return _ALIASES.get(key, key), (suffix[1] if suffix else "")


def _technical(name, value):
    if not name or len(name) > 100 or not value or len(value) > 160:
        return False
    if _PRIVATE.search(name) or _PRIVATE.search(value) or _EMPTY.fullmatch(value):
        return False
    key = _key(name)
    return (bool(key) and not _FORBIDDEN.search(key) and not _FORBIDDEN.search(_key(value))
            and key not in {"id", "link", "quantita", "qta", "qty", "quantity", "nome", "title", "titolo", "categoria", "category"}
            and not re.search(r"[<>]|//|[\x00-\x08\x0b-\x1f\u200b-\u200f\u202a-\u202e]", name + value))


_SCREEN = r"(?:display|schermo|screen)"
_PANEL = r"(?:(?:Dynamic |Super )?AMOLED|OLED|IPS LCD|LCD|QLED)"
_DIAGONAL = r'\d{1,3}(?:[.,]\d+)?\s*(?:["”″]|pollici|inch(?:es)?)'
_PROSE = (
    ("Materiale della piastra", r"\bpiastra in (acciaio (?:inox|inossidabile)|ceramica|alluminio|titanio)\b"),
    ("Capacità serbatoio acqua", r"\bserbatoio (?:dell['’]acqua |acqua )?da (\d+(?:[.,]\d+)?\s*(?:ml|cl|litri|l))\b"),
    ("Modello di chipset", r"\b(?:processore|processor|cpu)\s*:?\s*((?:Exynos|Dimensity|Helio|Snapdragon)\s+[a-z]?\d+\w*(?:\s+Gen\s+\d+)?)(?![\w+])"),
    ("Tecnologia dello schermo", rf"\b{_SCREEN}\s*:?\s*({_PANEL})\b"),
    ("Dimensioni schermo", rf"\b{_SCREEN}\s*:?\s*(?:{_PANEL}\s+)?(?:da\s+)?({_DIAGONAL})"),
    ("Dimensioni schermo", rf"({_DIAGONAL})\s+(?:{_PANEL}\s+)?{_SCREEN}\b"),
    ("Risoluzione fotocamera", r"\b(?:fotocamera (?:principale|posteriore)|(?:rear|main) camera)\s*:?\s*(?:da\s+)?(\d+(?:[.,]\d+)?\s*(?:MP|megapixel))\b"),
    ("Risoluzione fotocamera frontale", r"\b(?:fotocamera (?:anteriore|frontale)|front camera)\s*:?\s*(?:da\s+)?(\d+\s*MP)\b"),
    ("Capacità batteria", r"\b(?:batteria|battery)\s*:?\s*(?:da\s+)?(\d+\s*mAh)\b"),
    ("RAM", r"(?<!GB )\bRAM\s*:?\s*(?:da\s+)?(\d+\s*GB)\b"),
    ("Memoria interna", r"\b(?:memoria interna|internal storage|archiviazione)\s*:?\s*(?:da\s+)?(\d+\s*[GT]B)\b"),
    ("Versione Bluetooth", r"\bBluetooth\s+v?(\d+\.\d+)\b"),
    ("Sistema operativo", r"\b(?:sistema operativo|operating system|OS)\s*:?\s*((?:Android|iOS|iPadOS)\s+\d+(?:\.\d+)?)\b"),
    ("Slot scheda SIM", r"\b(dual[ -]SIM|single[ -]SIM)\b"),
)


def facts_from_catalog(product: dict) -> dict[str, list[str]]:
    """Keep labelled data (including previously unseen CSV fields), not just known examples."""
    facts = {}

    def add(name, value):
        name, value = (" ".join(text.split()) for text in (name, value))
        if _technical(name, value) and value not in facts.setdefault(name, []):
            facts[name].append(value)

    sections = [product.get("description") or ""]
    for name, value in (product.get("csv_fields") or {}).items():
        if isinstance(name, str) and isinstance(value, str):
            if _key(name) in {"scheda tecnica", "specifiche tecniche", "dati tecnici", "specifications",
                              "caratteristiche tecniche", "technical specifications", "descrizione lunga"}:
                sections.append(value)
            else:
                add(name, plain_text(value))
    # Preserve the column boundary through plain_text; never flatten a comparison
    # table (more than one value column) into one product's specifications.
    raw = re.sub(r"</(?:th|td|dt)\s*>", "\t", "\n".join(sections), flags=re.I)
    description = plain_text(re.sub(r"</dd\s*>", "\n", raw, flags=re.I))
    for line in re.split(r"[\n;|•]", description):
        line = line.strip()
        if line.count("\t") > 1:
            continue
        parts = line.split("\t") if "\t" in line else re.split(r"[:=]|\s+[–—-]\s+", line, maxsplit=1)
        if len(parts) == 2:
            add(parts[0].rstrip(": "), parts[1])
    title = plain_text(product.get("title"))
    if re.match(r"\s*(?:cover|custodia|ricambi[oi]|pellicola|case|screen protector)\b", title, re.I):
        return facts
    for line in re.split(r"[\n;|•]|(?<=[.!?])\s+", title + "\n" + description):
        line = line.strip()
        # "Senza piastra" negates a feature. A trailing benefit clause
        # ("senza rovinare le fibre") does not negate an earlier specification.
        if not line or line.count("\t") > 1 or _UNCERTAIN.search(line) or re.search(
            r"\b(?:compatibil\w*|per|for|without|non|not|oppure|or|o)\b|"
            r"\bsenza\s+(?!(?:limiti|rovinare|danneggiare|graffiare)\b)|/", line, re.I
        ):
            continue
        line = re.split(r"\bsenza\s+(?:rovinare|danneggiare|graffiare)\b", line, maxsplit=1, flags=re.I)[0]
        for name, pattern in _PROSE:
            for value in re.findall(pattern, line, re.I):
                add(name, value)
    return facts


_IRON_FEATURES = {
    "self cleaning": "Autopulente", "stiratura verticale": "Stiratura verticale",
    "regolazione vapore": "Vapore regolabile", "pulsante spray": "Funzione spray",
}


def category_facts(title, facts):
    """Map explicit technical labels only where their meaning is specific to the appliance."""
    if not re.match(r"^\s*ferro da stiro\b", title, re.I):
        return facts
    result = dict(facts)
    labels = {}
    for key, values in facts.items():
        labels.setdefault(_key(key), []).extend(values)
    yes = {"si", "yes", "true"}

    def enabled(key):
        return bool(labels.get(key)) and all(_key(v) in yes for v in labels[key])

    if enabled("piastra inox"):
        result.setdefault("Materiale piastra", ["Acciaio inox"])
    if "capacita" not in labels:
        tank = [v for k, values in facts.items()
                if _field(k)[0] in {"capacita serbatoio acqua", "capacita serbatoio"}
                for v in values if re.fullmatch(r"\d+(?:[.,]\d+)?\s*(?:ml|cl|l|litri)", v, re.I)]
        if tank:
            result["Capacità"] = tank
    features = [feature for label, feature in _IRON_FEATURES.items() if enabled(label)]
    if features:
        result.setdefault("Caratteristiche", features)
    return result


def declared_fields(facts, attrs):
    """An explicit value which cannot be sent to eBay is still not an empty CSV field."""
    keys = {_field(key)[0] for key, values in facts.items() if values}
    if "piastra inox" in keys:
        keys.add("materiale della piastra")
    if keys.intersection(_IRON_FEATURES):
        keys.add("caratteristiche")
    return {attr["name"] for attr in attrs if _field(attr["name"])[0] in keys}


_TRANSLATIONS = {
    "yes": "Sì", "si": "Sì", "true": "Sì", "false": "No", "no": "No",
    "black": "Nero", "blue": "Blu", "green": "Verde", "white": "Bianco", "red": "Rosso", "yellow": "Giallo",
    "gray": "Grigio", "grey": "Grigio", "silver": "Argento", "pink": "Rosa", "purple": "Viola", "gold": "Oro",
    "stainless steel": "Acciaio inox", "plastic": "Plastica", "glass": "Vetro", "aluminum": "Alluminio",
}
_EQUIVALENTS = {
    "materiale della piastra": {"acciaio inossidabile": "acciaio inox", "stainless steel": "acciaio inox"},
    "caratteristiche": {"autopulizia": "autopulente", "funzione autopulente": "autopulente",
                       "vapore verticale": "stiratura verticale", "spray": "funzione spray"},
    "connettivita": {"wifi": "wi fi", "usb tipo c": "usb c", "usb type c": "usb c"},
    "slot scheda sim": {"doppia sim": "dual sim", "sim singola": "single sim", "singola sim": "single sim"},
}


def _normalize(value, unit, field):
    if unit and re.fullmatch(r"\d+(?:[.,]\d+)?", value):
        value += " " + unit
    measure = _MEASURE.fullmatch(value)
    if measure:
        number, raw = measure.groups()
        if raw == "G" and field != "peso":
            return value  # 5G is a mobile network, not 5 grams.
        if raw in {"Mb/s", "Gb/s"}:
            return number + " " + raw.replace("b/s", "bit/s")
        number = number.replace(",", ".")
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        return number + " " + _UNITS.get(raw.casefold(), raw.lower())
    low = value.casefold()
    if field in {"materiale", "colore"} or low in {"yes", "si", "no", "true", "false"}:
        return _TRANSLATIONS.get(low, value)
    return value


def _equivalent(value, field):
    if field in _EQUIVALENTS:
        key = re.sub(r"[\s-]+", " ", value.casefold())
        return _EQUIVALENTS[field].get(key, key)
    if field == "processore" and re.fullmatch(r"(?:octa|quad|dual|hexa)[- ]core", value, re.I):
        return _key(value)
    return value.casefold()


def match_facts(name: str, facts: dict[str, list[str]], attr: dict) -> list[str]:
    """Return unique, supported candidates only. The caller validates final eBay constraints."""
    field, target_unit = _field(name)
    singular = field in {"marca", "modello", "marca compatibile", "modello compatibile", "compatibilita", "colore", "ram",
                         "capacita di memorizzazione", "mpn", "capacita ssd", "capacita hard disk"}
    multi = not singular and attr.get("cardinality") == "MULTI"
    values = {}
    for source, raw in facts.items():
        source_field, unit = _field(source)
        if field in {"connettivita", "caratteristiche"} and source_field in {
            "wi fi", "wifi", "nfc", "bluetooth", "ethernet", "usb", "wireless"
        }:
            entries = raw if isinstance(raw, (tuple, list)) else [raw]
            if entries and all(str(v).casefold() in {"si", "sì", "yes", "true"} for v in entries):
                feature = next((v for v in attr.get("values", []) if _equivalent(v, field) == _equivalent(source, field)), None)
                if feature:
                    values.setdefault(_equivalent(feature, field), feature)
        if source_field != field:
            continue
        for value in raw if isinstance(raw, (tuple, list)) else [raw]:
            if not isinstance(value, str) or not _technical(source, value):
                continue
            if _UNCERTAIN.search(value) or re.search(r"\b(?:or|oppure|o)\b", value, re.I):
                return []
            if singular and re.search(r"/|\s+\+\s+|\d\+\d|\b(?:and|e)\b", value, re.I):
                return []
            for part in re.split(r"[;|\n]|,(?!\d)", value):
                part = _normalize(" ".join(part.split()), unit, field)
                if field == "ean":
                    part = clean_ean(part)
                elif field == "mpn":
                    part = clean_mpn(part)
                if part:
                    values.setdefault(_equivalent(part, field), part)
    if not values or (len(values) > 1 and not multi):
        return []
    choices = {_equivalent(_normalize(v, target_unit, field), field): v for v in attr.get("values", [])}
    return [choices.get(k, v) for k, v in values.items()]
