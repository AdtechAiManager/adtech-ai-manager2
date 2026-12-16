"""Generate the customer-facing title and HTML from a single catalog record."""
from html import escape, unescape
from html.parser import HTMLParser
import re


# Only text from the supplier can reach the renderer. Links, media and scripts
# are discarded with their contents, even if they arrive as encoded markup.
class _Text(HTMLParser):
    skip = {"script", "style", "iframe", "object", "svg", "template", "noscript", "form", "a"}
    breaks = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "hr"}

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.hidden.append(tag)
        elif tag in self.breaks:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in self.breaks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(raw):
    text = unescape(str(raw or "")).replace("<>", "\n")
    if "<" in text:
        parser = _Text()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    return re.sub(r"[\x00-\x08\x0b-\x1f\u200b-\u200f\u202a-\u202e\ufeff\U0001f000-\U0001faff]", "", text)


def _inline(raw):
    return " ".join(plain_text(raw).split())


_PRIVATE = re.compile(
    r"@|€|\$|://|\b(?:www\.|mailto:|tel:|javascript:|data:)|\b[\w-]+\.(?:it|com|net|org|biz|eu|shop|store|co|io|xyz|info|de|es|fr|cn|uk)\b"
    r"|\b(?:sku|stock|prezz\w*|cost[oi]|listin\w*|iva|eur|euro|scont\w*|pagament\w*|quantità disponibile|"
    r"disponibil\w*|giacenz\w*|magazzin\w*|fornitor\w*|grossist\w*|rivenditor\w*|dropship\w*|power[\s-]*tech(?:store)?|"
    r"garanzi\w*|garant\w*|spedizion\w*|spediam\w*|consegn\w*|reso|resi|recesso|rimborso|corriere|ritiro|brt|dhl|gls|"
    r"telefonare|tel|fax|contatt\w*|whats\s?app|e-?mail|assistenza|indirizzo|clicca|sito web|codice articolo|"
    r"shipping|warranty|returns?|supplier|price|cost|sale|offerta|promozion\w*|acquista|ordina|compralo)\b"
    r"|(?<![\w-])(?:\+?39[ .-]?)?[03](?:[ .-]?\d){8,10}(?![\w-])", re.I)
_EMPTY = re.compile(r"(?:n[./ ]?[ad]|n[./ ]?d\.?|non (?:applicabile|disponibile|specificato)|"
                    r"senza marca|nessun[ao]?|no (?:brand|mpn)|does not apply|unknown|null|none|nd|na|-+|0+)", re.I)
_SLOGAN = re.compile(
    r"^(?:caratteristiche\b[^:]{0,40}$|entra (?:nella|in una) nuova era\b|gusta\b|elegante e compatta\b)"
    r"|\b(?:incredibil[ei]|senza limiti|senza sforzo|come al bar|in totale relax|"
    r"attenzione al dettaglio|assicura prestazioni|ogni immagine è|la libertà di)\b", re.I)
_PHONE_DETAILS = (
    ("Processore", r"^(?:il )?processore ((?:Exynos|Dimensity|Helio|Snapdragon)\s+[a-z]?\d+\w*(?:\s+Gen\s+\d+)?)\s+(?:assicura|offre|è)"),
    ("Display", r"^(?:con (?:l['’]ampio |il |un ))?display ((?:(?:Super |Dynamic )?AMOLED|OLED|IPS LCD|LCD) da \d{1,2}(?:[.,]\d+)?\s*(?:[\"”″]|pollici))"),
    ("Fotocamera principale", r"^(?:la )?fotocamera principale da (\d+\s*MP\b(?: con OIS\b)?)"),
)


def clean_ean(value) -> str:
    """Only EAN-8 and EAN-13, including a valid GS1 check digit."""
    code = re.sub(r"[\s-]", "", str(value or "").strip().lstrip("'"))
    if not re.fullmatch(r"[0-9]{8}(?:[0-9]{5})?", code) or len(set(code)) == 1:
        return ""
    checksum = sum(int(digit) * (3 if i % 2 else 1) for i, digit in enumerate(reversed(code)))
    return "" if checksum % 10 else code


def clean_mpn(value, sku="") -> str:
    code = _inline(value)
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+./_ -]{1,64}", code)
            or code.casefold() == str(sku).strip().casefold() or _EMPTY.fullmatch(code)
            or _PRIVATE.search(code) or "//" in code or re.fullmatch(r"\d{1,2}\.\d{1,2}", code)
            or re.fullmatch(r"\d+(?:[.,]\d+)?\s*(?:W|kW|watt|mAh|GB|TB|MHz|GHz|Hz|MP)", code, re.I)
            or (not re.search(r"\d", code) and " " in code)):
        return ""
    return code


_CASE = {word.lower(): word for word in (
    "iPhone iPad iMac MacBook AirPods AirTag iOS macOS Apple Samsung Galaxy Brondi TP-Link D-Link "
    "Logitech Lavazza Tecnonew Xiaomi Redmi OPPO HONOR Motorola Huawei ASUS Acer Canon Brother Sony "
    "HP LG JBL USB USB-C USB-A Type-C Bluetooth Wi-Fi WiFi HDMI VGA SSD HDD GB TB MB RAM ROM DDR4 "
    "DDR5 LCD LED OLED TV NFC SD microSD SIM GPS DVD CD PC LAN WLAN RGB USB3 Dual Pro Max Plus Ultra "
    "Duos Evo Fox Jolie Swift Grey Gray Black White Silver Blue Red Green Gold Pink Italia Android "
    "a da con di del e il in per su da al la nero nera bianco bianca grigio grigia blu ottico ottica "
    "cordless wireless universale connettori caffè notebook pollici tasti ricarica rapido rapida "
    "SanDisk microSD/TransFlash rete cavo adattatori SDXC SDHC USB-C QLED SODIMM DDR3 Full HD UHD"
).split()}
_TYPE = re.compile(r"^(macchina da caffè|alimentatore(?: universale)?|mouse(?: ottico)?|smartphone|cellulare|"
                   r"telefono|tablet|notebook|monitor|caricabatteri[ae]|stampante|router|tastiera|auricolari|cuffie)\b", re.I)
_COLORS = {word: label for label, words in {
    "Arancione": "arancio arancione orange", "Marrone": "marrone brown",
    "Nero": "nero nera black", "Bianco": "bianco bianca white", "Grigio": "grigio grigia grey gray",
    "Blu": "blue blu", "Rosso": "rosso rossa red", "Verde": "verde green", "Argento": "silver argento",
    "Rosa": "pink rosa", "Oro": "gold oro", "Viola": "viola purple violet", "Giallo": "giallo gialla yellow",
}.items() for word in words.split()}


def colors(text):
    return {_COLORS[w] for w in re.findall(r"\w+", text.lower()) if w in _COLORS}


def _word(word):
    if word.lower() in _CASE:
        return _CASE[word.lower()]
    if re.search(r"\d", word) or word.isupper() and len(word) <= 2:
        return word
    return word.capitalize() if word.isupper() else word


def _pretty(text):
    return " ".join(_word(w) for w in text.split())


def _title(raw, brand, mpn, warnings):
    raw = re.sub(r"\bcaffe['’]", "caffè", raw, flags=re.I)
    raw = re.sub(r"\bmicro\s+sd\b", "microSD", raw, flags=re.I)
    raw = re.sub(r"\b(?:tp[ -]?link|wifi|wi-fi|type c|usb c)\b",
                 lambda m: {"tplink": "TP-Link", "wifi": "Wi-Fi", "typec": "Type-C", "usbc": "USB-C"}[
                     re.sub(r"[- ]", "", m[0].lower())], raw, flags=re.I)
    raw = re.sub(r"\b(a\d{3}\w*) (galaxy \w+(?: [45]g)?)\b", r"\2 \1", raw, flags=re.I)
    words = []
    for word in _pretty(raw).split():
        if word in {"|", "-", "•", "*"}:
            continue
        words.append(word)
        # Repeated words and phrases occur in exports with concatenated titles.
        for n in range(1, min(10, len(words) // 2) + 1):
            if words[-n:] == words[-2*n:-n]:
                del words[-n:]
                break
    text = " ".join(words)
    kind = _TYPE.match(text)
    if brand and kind:
        rest = text[kind.end():].strip()
        match = re.compile(r"(?<!\w)" + re.escape(brand) + r"(?!\w)", re.I)
        if not re.search(r"\b(?:per|for|compatibile con) " + match.pattern, rest, re.I):
            rest = " ".join(match.sub(" ", rest).split())
            # Compact mouse model numbers go before the connection and colour variant.
            if kind[0].lower().startswith("mouse") and mpn and mpn in rest.split():
                rest = " ".join([mpn] + [w for w in rest.split() if w != mpn])
            text = f"{kind[0]} {brand} {rest}".strip()
    text = text.replace("a Modo Mio", "A Modo Mio")
    if len(text) > 80:
        text = re.sub(r"^Alimentatore universale ", "Alimentatore ", text)
    if len(text) > 80 and text.lower().startswith("caricabatter"):
        text = re.sub(r"\bda rete |Super Fast Charging ", "", text, flags=re.I)
        text = re.sub(r"\+\s+cavo Type-C\b", "con cavo USB-C", text, flags=re.I)
    if len(text) > 80:
        # Keep the product type, brand, model codes and variant before optional words.
        words = text.split()
        def priority(i):
            word = words[i]
            if i == 0 or word in brand.split() or word == mpn:
                return 0
            if word.lower() in {"di", "da", "con", "per", "e", "a", "il", "la", "+"}:
                return 3
            if re.search(r"\d", word) or colors(word) or word in {"USB-C", "Type-C", "USB"} or i in (1, 2):
                return 1
            return 2
        chosen, size = [], 0
        for i in sorted(range(len(words)), key=priority):
            if size + len(words[i]) <= 80:
                chosen.append(i)
                size += len(words[i]) + 1
        text = " ".join(words[i] for i in sorted(chosen)
                        if priority(i) != 3 or (i - 1 in chosen and i + 1 in chosen))
        warnings.append("Titolo abbreviato entro 80 caratteri. Controlla modello e variante.")
    if not text:
        warnings.append("Manca un titolo utilizzabile. Verifica il prodotto.")
    return text if text.startswith(("iPhone", "iPad", "iMac", "microSD")) else text[:1].upper() + text[1:]


def _intro(title):
    t = title.lower()
    if t.startswith(("memory card", "scheda di memoria", "microsd")) and "microsd" in t:
        return "Aggiungi spazio per foto, video e file sui dispositivi compatibili con questa scheda microSD."
    if t.startswith(("memoria usb", "chiavetta usb")):
        return "Porta con te documenti e foto e trasferiscili tra dispositivi dotati di una porta USB compatibile."
    if t.startswith("caricabatter") and "usb-c" in t:
        return "Ricarica i dispositivi compatibili tramite USB-C. La potenza effettiva dipende anche dal cavo e dal dispositivo."
    if t.startswith("router") and "dual band" in t:
        return "Scegli per ogni dispositivo la banda Wi-Fi più adatta alla copertura e alla velocità richieste."
    if t.startswith("tastiera") and "mouse" in t and "wireless" in t:
        return "Usa tastiera e mouse senza far passare i cavi sulla scrivania."
    if t.startswith("mouse") and re.search(r"\b(?:wireless|cordless)\b", t):
        return "Muovi il mouse senza l’ingombro del cavo sulla scrivania."
    if t.startswith("macchina da caffè") and "a modo mio" in t:
        return "Prepara il caffè a casa con il sistema A Modo Mio."
    if t.startswith("alimentatore") and "notebook" in t and "connettori" in t:
        count = re.search(r"\b([2-9]|\d{2}) connettori\b", t)
        if count:
            return f"Con {count[1]} connettori puoi usare lo stesso alimentatore con diversi notebook compatibili."
    if t.startswith(("smartphone", "cellulare", "telefono", "iphone")):
        if re.search(r"\bdual[ -]?sim\b", t):
            return "Gestisci due numeri sullo stesso telefono, per esempio uno personale e uno di lavoro."
        if re.search(r"\b5g\b", t):
            return "Puoi usare la rete mobile 5G con un piano compatibile nelle zone coperte."
    if t.startswith(("ripetitore", "range extender")) and "wi-fi" in t:
        return "Estendi la copertura della rete Wi-Fi nelle stanze più lontane dal router."
    return ""


def _render(title, intro, details, specs):
    head = ('<div lang="it" style="font:16px/1.5 Arial,sans-serif;color:#142942;max-width:760px;margin:auto">'
            '<div style="background:#102e50;color:#fff;padding:14px 20px;font-size:19px"><b>Ad-tech store</b></div>'
            '<div style="padding:0 20px 16px">'
            f'<h2 style="font-size:22px;line-height:1.3">{escape(title)}</h2>')
    if intro:
        head += f"<p>{escape(intro)}</p>"
    tail = ('<div style="border-top:1px solid #d5e0eb;padding-top:14px">'
            '<b style="color:#084d87">Compralo subito</b>'
            '<p>Hai domande sul prodotto? Scrivici tramite i messaggi eBay.</p></div></div></div>')
    # Fit whole rows, including their escaped text. Never cut the HTML itself.
    remaining = 3900 - len(head) - len(tail)
    table, paragraphs = "", ""
    kept_specs, kept_details = [], []
    for spec in specs:
        line = f'<li><b>{escape(spec["name"])}</b> — {escape(spec["value"])}</li>'
        if not table:
            line = "<h3>Specifiche tecniche</h3><ul>" + line
        if len(line) + 5 <= remaining:
            table += line
            kept_specs.append(spec)
            remaining -= len(line)
    if table:
        table += "</ul>"
        remaining -= 5
    for detail in details:
        line = f"<p>{escape(detail)}</p>"
        if len(line) <= remaining:
            paragraphs += line
            kept_details.append(detail)
            remaining -= len(line)
    return head + paragraphs + table + tail, kept_details, kept_specs


def make_copy(product: dict) -> dict:
    """Prepare a preview and the matching static eBay listing, without changing the product."""
    warnings = []
    sku = str(product.get("sku") or "").strip()
    internal = [sku, product.get("supplier_name"), product.get("source_name")]
    def private(text):
        return _PRIVATE.search(text) or any(
            x and len(x) >= 4 and re.search(r"(?<!\w)" + re.escape(x) + r"(?!\w)", text, re.I) for x in internal)

    aspects = {**(product.get("aspects") or {}), **(product.get("extra_aspects") or {})}
    def field(name, aspect):
        value = product.get(name) or aspects.get(aspect, "")
        return _inline(value[0] if isinstance(value, list) and value else value)

    brand = field("brand", "Marca")
    brand = "" if private(brand) or _EMPTY.fullmatch(brand) or len(brand) > 65 else _pretty(brand)
    mpn, ean = clean_mpn(field("mpn", "MPN"), sku), clean_ean(field("ean", "EAN"))
    if field("ean", "EAN") and not ean:
        warnings.append("EAN non valido, escluso dalle specifiche.")
    raw = _inline(product.get("title"))
    for value in internal:
        if value and len(value) >= 4:
            raw = re.sub(r"(?<!\w)" + re.escape(value) + r"(?!\w)", "", raw, flags=re.I)
    raw = _PRIVATE.split(raw, 1)[0].strip(" -|,;")
    title = _title(raw, brand, mpn, warnings)
    specs, details = {}, []
    title_colors = colors(raw)
    conflict = False

    def add(name, value):
        nonlocal conflict
        name, value = _inline(name), _inline(value)
        if (not name or not value or len(name) > 50 or len(value) > 120 or _EMPTY.fullmatch(value)
                or private(name) or private(value)):
            return
        label = name.lower().strip(" .")
        if label in {"ean", "upc", "isbn", "mpn", "gtin", "marca", "brand", "codice", "codice prodotto"}:
            return
        name = {"colore principale": "Colore", "color": "Colore", "colore": "Colore",
                "usb": "USB", "n° tasti": "Numero di tasti", "n. tasti": "Numero di tasti"}.get(
                    label, name[:1].upper() + name[1:])
        if name == "Colore" and title_colors and colors(value) and not title_colors.intersection(colors(value)):
            conflict = True
            return
        if value.lower() == "si":
            value = "Sì"
        specs.setdefault(name.casefold(), {"name": name, "value": value})

    for name, value in (("Marca", brand), ("MPN", mpn), ("EAN", ean)):
        if value:
            specs[name.lower()] = {"name": name, "value": value}
    for key, values in aspects.items():
        add(key, ", ".join(str(v) for v in values) if isinstance(values, list) else values)

    description = plain_text(product.get("description"))
    description = re.sub(r"\bcaratteristiche (?:principali|tecniche)\s*:?", "\n", description, flags=re.I)
    description = re.sub(r"(?<=[a-z0-9])(?=(?:Compatibilità|Memoria|Velocità|Alimentazione|Dimensioni|"
                         r"Connettività|Peso|Interfaccia|Potenza|Colore|Modello|Materiale|Contenuto)\s*:)", "\n", description)
    phone = title.lower().startswith(("smartphone", "cellulare", "telefono", "iphone", "apple iphone"))
    verified_storage = [v for k, values in aspects.items() if k.casefold() in
                        {"capacità di memorizzazione", "memoria interna", "capacità di archiviazione"} for v in values]
    seen = {frozenset(re.findall(r"\w+", v.lower())) for v in (raw, title)}
    for chunk in re.split(r"[\n|•;]+|(?<=[.!?])\s*(?=[A-ZÀ-Ú])", description):
        line = " ".join(chunk.split()).strip(" -•")
        line = re.sub(r",?\s+garantendo\b.*", "", line, flags=re.I)
        words = frozenset(re.findall(r"\w+", line.lower()))
        if not words or words in seen or private(line) or line.lower().startswith("la sua caratteristica distintiva"):
            continue
        if phone and verified_storage and re.search(r"\b(?:memoria interna|capacità di (?:memorizzazione|archiviazione))\b", line, re.I):
            # Do not reintroduce a conflicting CSV variant after an explicit correction.
            continue
        seen.add(words)
        if _SLOGAN.search(line):
            if phone:
                # Keep the explicit fact, omitting supplier claims about performance.
                for label, pattern in _PHONE_DETAILS:
                    match = re.match(pattern, line, re.I)
                    if match:
                        add(label, match[1])
                        break
            continue
        key, sep, value = line.partition(":")
        if sep and key and len(key) <= 50 and len(value) <= 75 and len(key.split()) <= 6:
            add(key, value)
            continue
        if "color" in line.lower() and title_colors and colors(line) and not title_colors.intersection(colors(line)):
            conflict = True
            continue
        if len(words) >= 3 and len(line) <= 420 and len(details) < 6:
            details.append(line if line.endswith((".", "!", "?")) else line + ".")

    if conflict:
        specs.pop("colore", None)
        warnings.append("Colore discordante rispetto al titolo. Verifica la variante.")
    elif len(title_colors) == 1:
        add("Colore", next(iter(title_colors)))
    if title.lower().startswith("alimentatore"):
        watts = re.search(r"\b(\d{1,4})\s*W\b", title, re.I)
        if watts:
            add("Potenza", f"{watts[1]} W")
        connectors = re.search(r"\b(\d+) connettori\b", title, re.I)
        if connectors:
            add("Numero di connettori", connectors[1])
    if phone:
        memory = re.search(r"\b(?:\d+\+)?\d+\s*(?:GB|TB)\b", title, re.I)
        if memory and not any("memoria" in k for k in specs):
            add("Configurazione memoria", memory[0])
        network = re.search(r"\b[345]G\b", title, re.I)
        if network and not any(network[0].lower() == spec["value"].lower() for spec in specs.values()):
            add("Rete mobile", network[0].upper())
        if re.search(r"\bdual[ -]?sim\b", title, re.I):
            add("SIM", "Dual SIM")

    model = re.search(r"\b(?:Fox S Duos|Jolie Evo|Galaxy [\w+.-]+(?: [45]G)?|iPhone \d+(?: Pro Max| Pro| Plus| Mini)?)\b", title)
    if (model and title.lower().startswith(("smartphone", "cellulare", "iphone", "macchina da caffè"))
            and "modello" not in specs and "modello compatibile" not in specs):
        add("Modello", model[0])
    intro = _intro(title)
    html, details, specs = _render(title, intro, details, list(specs.values()))
    return {"title": title, "intro": intro, "details": details, "specs": specs,
            "description": html, "warnings": warnings}
