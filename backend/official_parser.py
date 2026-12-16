"""Read explicit technical data from a single, upstream-verified manufacturer page.

The caller verifies the official origin. This module never fetches URLs or runs
scripts and deliberately does not follow JSON-LD links or nested recommendations.
"""
from collections import defaultdict
from html import unescape
from html.parser import HTMLParser
import json
import re

from listing_copy import clean_mpn, colors
from specifics_facts import _field, facts_from_catalog


def _text(value):
    return " ".join(unescape(str(value)).split()) if isinstance(value, (str, int, float)) else ""


def _many(value):
    return value if isinstance(value, list) else [value]


def _norm(value):
    return re.sub(r"[\s._/-]+", "", _text(value).casefold())


def _identity(label):
    key = _norm(label)
    if re.fullmatch(r"(?:codice)?(?:ean|gtin|upc)(?:8|12|13|14)?|eangtin|gtinean", key):
        return "gtin"
    if key in {"mpn", "partnumber", "manufacturerpartnumber", "codiceproduttore", "codicempn"}:
        return "mpn"
    if key in {"marca", "marchio", "brand"}:
        return "brand"
    return ""


def _gtin(value):
    code = re.sub(r"[\s-]", "", _text(value))
    if not re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", code) or len(set(code)) == 1:
        return ""
    return "" if sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(code[::-1])) % 10 else code


_UNITS = {"MMT": "mm", "CMT": "cm", "MTR": "m", "KGM": "kg", "GRM": "g", "WTT": "W",
          "VLT": "V", "LTR": "l", "MLT": "ml", "INH": "in", "HUR": "h", "MIN": "min", "SEC": "s"}


def _values(obj):
    for value in _many(obj):
        if not isinstance(value, dict):
            yield _text(value)
            continue
        unit = _text(value.get("unitText") or value.get("unitCode"))
        unit = _UNITS.get(unit, unit)
        for part in _many(value.get("value", value.get("name"))):
            if isinstance(part, dict):
                # Support an embedded QuantitativeValue, never traverse arbitrary nested objects.
                unit = _text(part.get("unitText") or part.get("unitCode") or unit)
                unit = _UNITS.get(unit, unit)
                part = part.get("value")
            text = _text(part)
            if text:
                yield f"{text} {unit}" if unit and re.fullmatch(r"-?\d+(?:[.,]\d+)?", text) else text


def _properties(obj):
    for key in ("brand", "mpn", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "ean", "upc",
                "model", "color", "material", "size", "width", "height", "depth", "weight", "pattern"):
        if key in obj:
            for value in _values(obj[key]):
                yield key, value
    for prop in _many(obj.get("additionalProperty")):
        if isinstance(prop, dict) and "value" in prop:
            label = _text(prop.get("name") or prop.get("propertyID"))
            for value in _values(prop):
                yield label, value


# Only direct Product documents, WebPage.mainEntity and top-level graph members.
# A code in offers, ItemList, review or isRelatedTo never identifies the page.
def _entities(root):
    for node in _many(root):
        if not isinstance(node, dict):
            continue
        types = {_text(t).rstrip("/").rsplit("/", 1)[-1].lower() for t in _many(node.get("@type"))}
        if types & {"productgroup", "itemlist", "collectionpage", "searchresultspage"}:
            yield None
        elif "product" in types:
            if node.get("hasVariant") or len(_many(node.get("model"))) > 1:
                yield None
            else:
                yield node
        elif types & {"webpage", "itempage"} and node.get("mainEntity"):
            yield from _entities(node["mainEntity"])
        if node.get("@graph"):
            yield from _entities(node["@graph"])


_RELATED = re.compile(r"related|recommend|upsell|cross.?sell|similar|correlat|consigliat|potrebbe.?piacerti|"
                      r"recently.?viewed|product.?list|compare(?!-info\b)|comparison|confronto|itemlist|productgroup|"
                      r"alternative.?products|accessories|accessori.?compatibili|suggested.?products", re.I)


class _Page(HTMLParser):
    """Keep labelled pairs only, ignoring navigation, related products and links."""
    void = {"img", "br", "meta", "area", "base", "col", "embed", "hr", "input", "link", "source", "wbr"}

    def __init__(self):
        super().__init__()
        self.entities, self.pairs, self.headings = [], [], []
        self.hidden = []
        self.json = None
        self.row, self.cell, self.term = [], None, ""
        self.related_section = False
        self.scopes = 0

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in attrs}
        if self.related_section:
            return
        if self.hidden:
            if tag not in self.void:
                self.hidden.append(tag)
            return
        marker = " ".join(attrs.get(k, "") for k in ("id", "class", "itemtype", "aria-label", "data-testid"))
        if (tag == "script" and attrs.get("type", "").lower().split(";")[0].strip() == "application/ld+json"
                and "src" not in attrs and not _RELATED.search(marker)):
            self.json = []
            return
        if (tag in {"footer", "nav", "aside", "script", "template", "iframe", "a", "style", "noscript", "svg", "form"}
                or "hidden" in attrs or _RELATED.search(marker)):
            if tag not in self.void:
                self.hidden.append(tag)
            return
        if attrs.get("itemtype", "").lower().rstrip("/").endswith("/product"):
            self.scopes += 1
        prop = attrs.get("itemprop") or attrs.get("property", "").removeprefix("product:")
        if prop and attrs.get("content"):
            if self.cell and _identity(self.cell[1]) == "brand" and prop == "name":
                self.cell[2].append(attrs["content"])
            elif _identity(prop) or (tag == "meta" and attrs.get("itemprop")):
                self.pairs.append((prop, attrs["content"]))
        if tag == "tr":
            self.row = []
        if tag in {"td", "th", "dt", "dd", "h1", "h2", "h3", "h4"} or (
                prop and tag not in self.void and (_identity(prop) or (not self.cell and _TECH.search(prop)))):
            self.cell = (tag, prop, [])

    def handle_data(self, data):
        if self.json is not None:
            self.json.append(data)
        elif self.cell and not self.hidden:
            self.cell[2].append(data)

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
            return
        if tag == "script" and self.json is not None:
            try:
                self.entities.extend(_entities(json.loads("".join(self.json))))
            except (ValueError, RecursionError):
                pass
            self.json = None
        if self.cell and self.cell[0] == tag:
            _, prop, bits = self.cell
            self.cell = None
            value = _text("".join(bits))
            if tag == "h1":
                self.headings.append(value)
            elif tag in {"h2", "h3", "h4"}:
                self.related_section = bool(_RELATED.search(value))
            elif tag in {"th", "td"}:
                self.row.append(value)
            elif tag == "dt":
                self.term = value
            elif tag == "dd" and self.term:
                self.pairs.append((self.term, value))
            elif prop and value:
                self.pairs.append((prop, value))
        if tag == "tr" and len(self.row) == 2:
            self.pairs.append(tuple(self.row))
        if tag == "dl":
            self.term = ""


# Permit technical labels, never descriptions, price/availability or arbitrary marketing text.
_TECH = re.compile(
    r"\b(?:model\w*|colou?rs?|colore|material\w*|size|taglia|pattern|format\w*|tipo|type|peso|weight|"
    r"altezza|larghezza|lunghezza|profondità|length|width|depth|height|dimension\w*|potenza|power|watt\w*|"
    r"alimentazione|tensione|voltaggio|voltage|frequenz\w*|frequency|energy|energetic\w*|"
    r"autonomia|batter\w*|capacity|capacità|serbatoio|vapore|stiratura|piastra|spray|self.cleaning|"
    r"riscaldamento|decalcificazione|autospegnimento|spegnimento|pressione|pressure|espresso|"
    r"interfacc\w*|interface|conness\w*|connett\w*|connect\w*|rete|network|standard|wi.?fi|bluetooth|"
    r"porta|porte|ports?|ethernet|hdmi|usb|audio|microfono|speaker\w*|cable|cavo|jack|wireless|"
    r"memori\w*|memory|storage|ram|rom|ssd|hdd|flash|process\w*|chipset|cpu|gpu|core|graphics|grafica|"
    r"velocità|speed|tecnolog\w*|technology|compatib\w*|sistema|operating|os|android|ios|"
    r"schermo|display|panel|pannello|screen|resolution|risoluzione|touchscreen|fotocamera|videocamera|camera|"
    r"refresh|sensore|sensor|sim|esim|[2-5]g|tast\w*|buttons?|vivavoce|torcia|flip|radio|sms|gps|nfc|"
    r"slot|resistenza|protection|waterproof|raffreddamento|cooling|features|funzioni|caratteristiche)\b", re.I)
_REJECT = re.compile(
    r"[@<>€$!]|://|//|www\.|\b[\w-]+\.(?:com|net|it|shop|org|io|eu|de|es|fr|co|test)\b|"
    r"\b(?:http\w*|javascript|mailto|url|link|promo\w*|best|miglior\w*|premium|free|regalo|scont\w*|"
    r"gratis|incredibil\w*|esclusiv\w*|offert\w*|offer\w*|garanzi\w*|garant\w*|warranty|guarantee\w*|"
    r"shipping|spedizion\w*|consegn\w*|acquista|buy|shop|sale|price|prezzo|stock|cost\w*|disponibil\w*|"
    r"varianti|variants?|options?|opzional\w*|available|sku|scatola|imball\w*|master|pallet|packag\w*|"
    r"shipping|inclu\w*|configurazion\w*|scegli|choose|download|sales|productid|productcode|"
    r"assistenza|supporto clienti|contact|contatt\w*|visit\w*|clic\w*)\b", re.I)
_VARIANT = re.compile(r"\b(?:colou?r\w*|colore|size|taglia|pattern|memori\w*|memory|storage|ram|rom|ssd|hdd|"
                      r"process\w*|chipset|cpu|gpu|core|grafica|graphics|quantit\w*|number|numero|pezzi|"
                      r"formato|material\w*|compatib\w*|version\w*|edizione|capacity|capacità)\b", re.I)


_MEMORY = r"\d+(?:[.,]\d+)?\s*(?:GB|MB|TB)\b"
_MEM_LABEL = r"(?:RAM|ROM|SSD|HDD|memoria interna|internal storage|storage)\b"


def _variant_conflict(product, headings, facts, exact_gtin):
    """Compare only this row and this page. Inferred labels are never returned as facts."""
    seen = defaultdict(set)

    def capacity(key, value):
        seen[key].add(re.sub(r"\s+", "", value.lower().replace(",", ".")))

    title = product.get("title") or ""
    for text in [title, *headings]:
        seen["color"].update(colors(text))
        seen["size"].update(re.findall(r"\b(?:taglia|size)\s*:?\s*([\w.-]+)", text.lower()))
        seen["size"].update(re.findall(r"\b(?:x{1,3}[ls])\b", text.lower()))
        # Check both parts of "8+256GB" without adding either one to the output.
        remaining = text
        for pair in re.finditer(rf"\b(\d+)\s*(?:GB)?\s*[+/]\s*({_MEMORY})", text, re.I):
            capacity("ram", pair[1] + "GB")
            capacity("storage", pair[2])
            remaining = remaining.replace(pair[0], "", 1)
        # Consume labels only once: '8GB RAM 256GB' must not assign 256GB to RAM.
        for match in re.finditer(rf"\b({_MEMORY}|{_MEM_LABEL})\s*:?\s*({_MEMORY}|{_MEM_LABEL})", remaining, re.I):
            left, right = match.groups()
            if left[0].isdigit() != right[0].isdigit():
                number, label = (left, right) if left[0].isdigit() else (right, left)
                capacity("ram" if label.lower() == "ram" else "storage", number)
                remaining = remaining.replace(match[0], "", 1)
        if not re.search(r"\b(?:RAM|DDR\d?|DIMM|SODIMM)\b", remaining, re.I):
            for number in re.findall(_MEMORY, remaining, re.I):
                capacity("storage", number)

    direct = {k: product[k] for k in ("color", "colour", "size", "ram", "storage") if product.get(k)}
    for source in (facts, facts_from_catalog(product), direct, product.get("aspects") or {}, product.get("extra_aspects") or {}):
        for label, values in source.items():
            field, unit = _field(label)
            for raw in _many(values):
                value = _text(raw).casefold()
                if not value:
                    continue
                if field == "colore":
                    if re.search(r"\b(?:or|oppure|varianti?|assortiti)\b", value):
                        return True
                    seen["color"].update(colors(value) or {value})
                elif field in {"size", "taglia"}:
                    seen["size"].add(value)
                elif field in {"ram", "capacita di memorizzazione", "rom", "capacita ssd", "capacita hard disk"}:
                    if unit and value.isdigit():
                        value += unit
                    for number in re.findall(_MEMORY, value, re.I):
                        capacity("ram" if field == "ram" else "storage", number)
    # A single GTIN can identify a two-tone article. A page may mention just
    # the main colour, but it may never introduce a third or different colour.
    shades = seen.pop("color", set())
    if len(shades) > 1 and not (exact_gtin and shades <= colors(title)
                                and not re.search(r"\b(?:or|oppure|varianti?|assortiti)\b", title, re.I)):
        return True
    return any(len(values) > 1 for values in seen.values())


def parse_official_page(html: str, product: dict) -> dict[str, list[str]]:
    """Return original technical labels and explicit values, or {} on uncertainty."""
    page = _Page()
    try:
        page.feed(html)
        page.close()
    except (ValueError, AssertionError, RecursionError):
        return {}
    if page.scopes > 1 or len(page.entities) > 1 or None in page.entities:
        return {}
    entity = page.entities[0] if page.entities else {}
    ids, facts = defaultdict(set), defaultdict(list)
    for label, value in [*_properties(entity), *page.pairs]:
        label, value = _text(label).strip(" :"), _text(value)
        if not label or not value:
            continue
        key = _identity(label)
        if key:
            ids[key].add({"gtin": _gtin, "mpn": lambda s: clean_mpn(s).casefold(), "brand": _norm}[key](value))
        elif (len(label) <= 65 and len(value) <= 120 and _TECH.search(label)
              and not _REJECT.search(label + " " + value) and value.lower() not in {"-", "n/a", "n.d.", "unknown"}):
            if _norm(label) in {"dimensioni", "dimensions"} and not re.search(r"\d", value):
                continue
            value = {"✓": "Sì", "✔": "Sì", "✗": "No"}.get(value, value)
            if value not in facts[label]:
                facts[label].append(value)

    if any(len(values) > 1 or "" in values for values in ids.values()):
        return {}
    brand = _text(product.get("brand"))
    gtins = {_gtin(product[k]) for k in ("ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "upc")
             if product.get(k)}
    if len(gtins) > 1:
        return {}
    gtin = next(iter(gtins), "")
    mpn = clean_mpn(product.get("mpn"), product.get("sku", "")).casefold()
    local = {"gtin": gtin, "mpn": mpn, "brand": _norm(brand)}
    if any(local[key] and local[key] not in values for key, values in ids.items()):
        return {}
    # A product family name, matching photo or colour alone cannot authenticate a variant.
    exact_gtin = gtin in ids["gtin"]
    if not (exact_gtin or (mpn in ids["mpn"] and _norm(brand) in ids["brand"])):
        return {}
    if any(_VARIANT.search(k) and len({_norm(v) for v in values}) > 1 for k, values in facts.items()):
        return {}
    if _variant_conflict(product, [*page.headings, _text(entity.get("name"))], facts, exact_gtin):
        return {}
    return dict(facts)
