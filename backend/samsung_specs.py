"""Look up Italian Samsung product pages without sending store data or using a search engine."""
import html
import json
import re

from listing_copy import clean_mpn, colors


_SITE = "https://www.samsung.com"
_PHONE = re.compile(r"^(?:(?:smartphone|cellulare|telefono cellulare) )?samsung (?:sm-)?"
                    r"(?P<code>[a-z]\d{3}) (?P<name>galaxy [a-z]\d{1,3}(?: ultra| plus| fe)? [45]g) "
                    r"(?:(?P<ram>\d{1,2})\s*(?:gb)?\s*\+\s*)?(?P<storage>\d{2,4})\s*gb "
                    r"(?:(?:duos|dual[ -]sim) )?(?P<color>[a-z]+)(?: italia| it| eu| europa)?$")


def _json(text):
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except (ValueError, RecursionError, TypeError):
        return {}


def _index(title, code):
    if re.match(r"^(?:SM|EP|EF|EO|GP)-", code):
        return "im"
    if re.search(r"\b(?:tv|monitor|televisore|soundbar|proiettore)\b", title):
        return "vd"
    if re.search(r"\b(?:microsd|micro sd|memory card|ssd|memoria|chiavetta)\b", title):
        return "memory"
    if re.search(r"\b(?:lavatrice|frigorifero|frigo|forno|microonde|asciugatrice|aspirapolvere|lavastoviglie|"
                 r"climatizzatore|congelatore|piano cottura)\b", title):
        return "da"
    return "im"


def _full_url(text, code):
    suffix = "-" + code.lower().replace("/", "-") + "/"
    urls = {url for url in re.findall(r"<loc>(https://www\.samsung\.com/it/(?:[a-z0-9-]+/){2,8})</loc>", text)
            if url.endswith(suffix)}
    return urls.pop() if len(urls) == 1 else ""


def _variant(text, phone):
    # Short CSV model codes may denote dozens of products. Match one complete retail
    # variant in the Italian smartphone sitemap, never a case or accessory for it.
    prefix = phone["name"].replace(" ", "-")
    leaf = (rf"{re.escape(prefix)}-(?P<color>[a-z]+)-{phone['storage']}gb-"
            rf"(?P<sku>sm-{phone['code']}[a-z][a-z0-9]{{3,12}})")
    matches = {(m["url"], m["sku"].upper()) for m in re.finditer(
        rf"<loc>(?P<url>https://www\.samsung\.com/it/smartphones/(?:[a-z0-9-]+/)?{leaf}/)</loc>", text
    ) if colors(m["color"]) == colors(phone["color"])}
    return matches.pop() if len(matches) == 1 else ("", "")


def _identity(text, code, ean):
    # The page also contains thousands of unrelated identifiers in reviews, accessories
    # and variant selectors. Only accept the primary product schema.
    docs = []
    for block in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', text, re.S):
        if len(block) > 250_000:
            continue
        doc = _json(block)
        if doc.get("@type") == "Product" and doc.get("sku"):
            docs.append(doc)
    if len(docs) != 1 or docs[0]["sku"] != code:
        return {}
    doc = docs[0]
    brand = doc.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    if brand and str(brand).casefold() not in {"samsung", "samsung electronics", "samsung galaxy", "galaxy"}:
        return {}
    for key in ("gtin13", "gtin8", "gtin", "gtin14"):
        if ean and doc.get(key) and str(doc[key]).lstrip("0") != ean.lstrip("0"):
            return {}
    return doc


def _specs(text):
    # Scope each value to its own specification row. In particular do not scrape
    # marketing paragraphs, review text or a table comparing other devices.
    prefix = r'pdd\d+-product-spec__'
    facts = {}
    for part in re.split(r'<button class="' + prefix + r'toggle-cta"[^>]*>', text)[1:]:
        heading = part.split("<", 1)[0].strip()
        for row in re.findall(r'<li class="' + prefix + r'content-item"[^>]*>(.*?)</li>', part, re.S):
            title = re.search(r'<p class="' + prefix + r'content-item-title">([^<]+)</p>', row)
            # Some capacities are followed by two line breaks and a storage disclaimer.
            desc = re.search(r'<p class="' + prefix + r'content-item-desc">([^<]+)(?:</p>|<br\s*/?><br\s*/?><b>Informazion)', row)
            if not desc:
                continue
            name = html.unescape(title[1] if title else heading).strip()
            value = " ".join(html.unescape(desc[1]).split())
            if name and value and len(name) <= 70 and len(value) <= 200:
                facts.setdefault(name, set()).add(value)
    return {name: values.pop() for name, values in facts.items() if len(values) == 1}


def _common(spec):
    # No SIM configuration, regional network bands, colour, RAM, storage capacity,
    # EAN or SKU is inferred from a family code.
    names = {
        "Tipo CPU": "Processore", "Tecnologia (Schermo Principale)": "Tecnologia schermo",
        "Freq. max di aggiornamento (Schermo Principale)": "Frequenza di aggiornamento",
        "Sistema Operativo": "Sistema operativo", "Versione Bluetooth": "Versione Bluetooth",
        "Fotocamera frontale - Risoluzione": "Risoluzione fotocamera frontale",
    }
    out = {dest: [spec[src]] for src, dest in names.items() if src in spec}
    for src, dest, unit in (("Capacità batteria (mAh, Tipica)", "Capacità della batteria", "mAh"),
                            ("Peso (g)", "Peso", "g")):
        if re.fullmatch(r"\d+(?:[.,]\d+)?", spec.get(src, "")):
            out[dest] = [f"{spec[src]} {unit}"]
    display = re.search(r'\((\d+(?:[.,]\d+)?)" intera superficie', spec.get("Dimensioni (Schermo Principale)", ""))
    if display:
        out["Dimensioni schermo"] = [display[1].replace(".", ",") + " pollici"]
    resolution = re.match(r"\d+ x \d+\b", spec.get("Risoluzione (Schermo Principale)", ""))
    if resolution:
        out["Risoluzione schermo"] = [resolution[0]]
    dimensions = spec.get("Dimensioni (AxLxP, mm)", "").split(" x ")
    if len(dimensions) == 3 and all(re.fullmatch(r"\d+(?:[.,]\d+)?", value) for value in dimensions):
        for name, value in zip(("Altezza", "Larghezza", "Profondità"), dimensions):
            out[name] = [value.replace(".", ",") + " mm"]
    if re.match(r"microSD\b", spec.get("Supporto Archiviazione esterna", ""), re.I):
        out["Tipo di scheda di memoria"] = ["microSD"]
    rear = spec.get("Fotocamera posteriore - Risoluzione (Multipla)", "")
    if re.fullmatch(r"\d+(?:\.\d+)? MP(?: \+ \d+(?:\.\d+)? MP)*", rear):
        primary = max(float(v.split()[0]) for v in rear.split(" + "))
        out["Risoluzione fotocamera"] = [f"{primary:g} MP"]
    features = []
    if spec.get("Fotocamera posteriore - Flash") == "Sì":
        features.append("Flash")
    if "Sensore impronte digitali" in spec.get("Sensori", ""):
        features.append("Sensore di impronte digitali")
    if features:
        out["Caratteristiche"] = features
    connectivity = []
    if spec.get("Wi-Fi", "").startswith(("802.11", "Sì")):
        connectivity.append("Wi-Fi")
    if spec.get("Versione Bluetooth", "").startswith("Bluetooth v"):
        connectivity.append("Bluetooth")
    if spec.get("Interfaccia USB", "") == "USB Tipo-C":
        connectivity.append("USB tipo C")
    if connectivity:
        out["Connettività"] = connectivity
    return out


async def lookup_samsung(product: dict, get_text) -> tuple[str, dict[str, list[str]]]:
    """Fetch at most one official index and one verified product page."""
    if (product.get("brand") or "").strip().casefold() != "samsung":
        return "", {}
    code = clean_mpn(product.get("mpn"), product.get("sku", "")).upper()
    title = " ".join((product.get("title") or "").casefold().split())
    phone = _PHONE.fullmatch(title)
    # Some feeds use the marketing model (A17) in the MPN column. It
    # must agree with the title. Require the device code (A176) as well.
    family_only = phone and code.removeprefix("SM-") in {
        phone["code"].upper(), phone["name"].split()[1].upper(), ""
    }
    if family_only and colors(phone["color"]):
        url, code = _variant(await get_text(_SITE + "/it/im-sitemap.xml"), phone)
    elif (not family_only and re.fullmatch(r"[A-Z0-9][A-Z0-9/-]{6,34}", code)
          and re.search(r"\d", code) and re.search(r"[A-Z]", code)):
        url = _full_url(await get_text(f"{_SITE}/it/{_index(title, code)}-sitemap.xml"), code)
    else:
        return "", {}
    if not url:
        return "", {}
    text = await get_text(url)
    identity = _identity(text, code, str(product.get("ean") or ""))
    if not identity:
        return "", {}
    spec = _specs(text)
    if not spec:
        return "", {}
    if phone:
        if (not code.startswith("SM-" + phone["code"].upper()) or str(identity.get("name")).casefold() != phone["name"]
                or " " in spec.get("Colore", "") or colors(spec.get("Colore", "")) != colors(phone["color"])
                or spec.get("Spazio di Archiviazione (GB)") != phone["storage"]
                or (phone["ram"] and spec.get("Memoria (GB)") != phone["ram"])):
            return "", {}
    if family_only:
        facts = _common(spec)
        # The CSV shorthand by itself is insufficient. Here both numbers
        # matched the separately labelled fields on the exact product page.
        if phone["ram"]:
            facts["RAM"] = [spec["Memoria (GB)"] + " GB"]
        if title.endswith((" italia", " it")):
            for key, name in (("Numero di SIM", "Slot scheda SIM"),
                              ("Classe di Efficienza Energetica", "Classe di efficienza energetica")):
                if key in spec:
                    facts[name] = [spec[key]]
    else:
        if colors(title) and colors(spec.get("Colore", "")) and colors(title).isdisjoint(colors(spec["Colore"])):
            return "", {}
        facts = {key: [value] for key, value in spec.items()}
        if "/smartphones/" in url:
            capacity = spec.get("Spazio di Archiviazione (GB)", "")
            ram = spec.get("Memoria (GB)", "")
            sizes = re.findall(r"\b(?:\d+\+)?(\d+)\s*gb\b", title)
            if capacity and len(sizes) == 1 and capacity != sizes[0]:
                return "", {}
            facts.update(_common(spec))
            if ram.isdigit():
                facts["RAM"] = [ram + " GB"]
            if capacity.isdigit():
                facts["Capacità di memorizzazione"] = [capacity + " GB"]
            if "Numero di SIM" in spec:
                facts["Slot scheda SIM"] = [spec["Numero di SIM"]]
    return (url, facts) if facts else ("", {})
