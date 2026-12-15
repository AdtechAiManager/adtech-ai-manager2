"""Read-only Italian eBay category and item-specific checks for a listing draft."""
import re
import time

import ebay
from listing_copy import colors, plain_text


def _norm(value):
    value = " ".join(value.casefold().split())
    value = re.sub(r"\b(micro|mini) sd", r"\1sd", value)
    return re.sub(r"(?<=\d)\s+(?=(?:[mgt]b|mah|w|v)\b)", "", value)


# Use eBay's IDs, never a fixed mapping. In particular a phone mentioned after
# "cover per" identifies the target device, not the item being sold.
_PHONE = r"(?:smartphone|cellulare|telefono cellulare|apple iphone)\b"
_COFFEE = r"(?:macchina|macchinetta) (?:da |per )?caff[eè]"
_CAPSULES = "macchina da caffè a capsule"
_POD_MACHINES = r"\bmacchin\w*\b.*\b(?:ciald[ae]|capsul[ae])\b"
_FAMILIES = (
    (_COFFEE + r".*\b(?:a modo mio|nespresso|dolce gusto|capsul[ae]|ciald[ae])\b", _CAPSULES, _POD_MACHINES),
    (_COFFEE, "macchina da caffè", r"macchin\w* .*(?:caff|espresso)"),
    (r"(?:cover|custodia|case)\b.*\b(?:iphone|galaxy|smartphone|cellular\w*|telefono)\b",
     "cover per smartphone", r"\b(?:cover|custodie|custodia|gusci)\b"),
    (_PHONE, "smartphone", r"\b(?:cellulari|smartphone)\b"),
    (r"(?:memory card|scheda di memoria|micro ?sd)\b", "memory card", r"memory card|schede di memoria"),
    (r"(?:memoria|chiavetta|pen drive) usb\b", "chiavetta USB", r"chiavette usb|pen drive|flash drive"),
)
_PARTS = re.compile(r"\b(?:ricambi|componenti|accessori|parti|riparazioni)\b")
_CATEGORY_CACHE = {}


async def _category(product, settings, result):
    title = product["title"]
    family = next(((q, pattern) for match, q, pattern in _FAMILIES if re.match(match, _norm(title))), None)
    selected = str(ebay.resolve_category(product, settings) or "")
    name = (product.get("ebay_category_name") or "") if selected else ""
    result.update(category_id=selected, category_name=name)
    if selected and not re.fullmatch(r"[0-9]{1,12}", selected):
        result["issues"].append("Correggi l’ID della categoria eBay.")
        return

    def conflict(label):
        text = _norm(label)
        if re.fullmatch(r"(?:cellulari|smartphone)(?: e (?:cellulari|smartphone))?", text):
            return bool(re.match(r"(?:cover|custodia|pellicola|caricabatteri[ae]|cavo|batteria|supporto)\b", _norm(title)))
        if not family:
            return False
        query = family[0]
        if query == _CAPSULES:
            return _PARTS.search(text) or not re.search(_POD_MACHINES, text)
        if query == "macchina da caffè" and re.search(r"\bamerican[oa]\b", text):
            return not re.search(r"\b(?:american[oa]|filtro)\b", _norm(title))
        if query == "smartphone":
            return _PARTS.search(text) or re.search(r"\b(?:cover|custodie|pellicole|caricabatterie|batterie)\b", text)
        if query == "cover per smartphone":
            return re.search(r"\b(?:tablet|fotocamer\w*|notebook|computer)\b", text)
        return _PARTS.search(text)

    if selected and not conflict(name):
        return
    if family:
        query, pattern = family
        # A small fixed set of product types recurs across the whole CSV.
        expires, options = _CATEGORY_CACHE.get(query, (0, []))
        if expires <= time.monotonic():
            options = await ebay.suggest_categories(query)
            if options:
                _CATEGORY_CACHE[query] = time.monotonic() + 1800, options
        options = [c for c in options if re.search(pattern, _norm(c["name"]))]
    else:
        options = await ebay.best_categories(title, product.get("brand", ""))
    best = next((c for c in options if str(c["id"]).isdigit() and str(c["id"]) != selected
                 and not conflict(c["name"])), None)
    if selected:
        result["issues"].append(f"Verifica la categoria «{name}», incoerente con il prodotto.")
        if best:
            result["suggested_category"] = {"id": str(best["id"]), "name": best["name"]}
    elif best:
        result.update(category_id=str(best["id"]), category_name=best["name"])
        if _norm(best["name"]).startswith("altro"):
            result["warnings"].append("La categoria suggerita da eBay è generica. Verificala prima di pubblicare.")
    else:
        result["issues"].append("Scegli una categoria eBay per il prodotto.")


def _one(values):
    distinct = {v for v in values if v}
    return distinct.pop() if len(distinct) == 1 else ""


def _fields(description):
    """Keep labelled technical facts separate from free prose and supplier HTML."""
    fields = {}
    for line in plain_text(description).splitlines():
        key, sep, value = line.partition(":")
        if sep and re.fullmatch(r"[\w\s.,+()/&'-]{1,65}", value.strip()) and not re.search(
            r"//|\b(?:www|fornitore|stock|prezzo|codice articolo|sku|power\s?tech)\b", value, re.I
        ):
            fields.setdefault(_norm(key), set()).add(value.strip())
    return fields


def _capacity(title, *, ram=False):
    # 8+256GB specifies 256 GB of storage. Never infer the RAM from the first number.
    size = r"\d+(?:[.,]\d+)?\s*(?:GB|TB|MB)\b"
    label = r"(?:RAM|ROM|memoria interna|SSD|HDD|storage)\b"
    explicit = []
    # Consume each label once, so "8GB RAM 256GB SSD" never yields RAM = 256GB.
    for before, after in re.findall(rf"(?<![\w.,])({size}|{label})\s*:?\s*({label}|{size})", title, re.I):
        if before[0].isdigit() == after[0].isdigit():
            continue
        value, key = (before, after) if before[0].isdigit() else (after, before)
        if (key.casefold() == "ram") == ram:
            explicit.append(value)
    if not ram:
        explicit.extend(re.findall(rf"\b\d+(?:\s*GB)?\s*\+\s*({size})", title, re.I))
    if ram or explicit:
        return _one(explicit)
    if re.search(r"\b(?:ram|ddr\d?|sodimm|dimm)\b", title, re.I):
        return ""
    return _one(re.findall(rf"(?<![\w.,]){size}", title, re.I))


def _phone_model(title, brand):
    """Keep the literal model string between a known brand and the first technical/colour marker."""
    if not brand:
        return ""
    prefix = rf"^(?:smartphone |cellulare |telefono cellulare )?{re.escape(brand)}\s+"
    if not re.match(prefix, title, re.I) or not re.match(_PHONE, _norm(title)):
        return ""
    words = []
    remaining = re.sub(prefix, "", title, flags=re.I)
    remaining = re.split(r"\b\d+\s*(?:\+|GB\b|TB\b)", remaining, flags=re.I)[0]
    for word in remaining.split():
        if colors(word) or word.casefold() in {"pantone", "italia", "europa", "ram", "dual"}:
            break
        words.append(word)
    model = " ".join(words)
    return model if len(model) <= 65 and re.search(r"[a-z]", model, re.I) else ""


def _candidate(name, values, product, color, fields):
    key = _norm(name)
    title = product["title"]
    if key in {"marca", "brand"}:
        return product.get("brand", "")
    if key == "mpn":
        return product.get("mpn", "")
    if key == "colore":
        return color
    if key in {"capacità di memorizzazione", "capacità di archiviazione", "memoria interna"}:
        return _capacity(title)
    if key in {"ram", "memoria ram", "dimensioni ram"}:
        return _capacity(title, ram=True)
    if key in {"potenza", "tensione", "capacità della batteria"}:
        unit = {"potenza": "W", "tensione": "V", "capacità della batteria": "mAh"}[key]
        return _one(re.findall(rf"(?<![\w.,])\d+(?:[.,]\d+)?\s*{unit}\b", title, re.I))
    if key in {"modello", "tipo", "formato", "interfaccia", "connettività"}:
        labelled = _one(fields.get(key, ()))
        if labelled:
            return labelled
        # A value for the model or type must not come from another device in a compatibility list.
        if re.search(r"\b(?:per|for|compatibile|cover|custodia|ricambio)\b", title, re.I):
            return ""
        phrase = _norm(title)
        matches = []
        for value in values:
            token = _norm(value)
            if key == "modello" and product.get("brand"):
                token = token.removeprefix(_norm(product["brand"]) + " ")
            if len(token) < 2:
                continue
            match = re.search(rf"(?<!\w){re.escape(token)}(?!\w)", phrase)
            if not match:
                continue
            if key == "tipo" and not phrase.startswith(token):
                continue
            if key == "modello":
                # Do not silently downgrade an iPhone Pro Max to a base iPhone.
                if token == _norm(product.get("brand", "")) or token in {"4g", "5g"}:
                    continue
                if re.match(r"\+|\s+(?:pro|max|ultra|plus|mini|lite|neo|se|fe|[45]g)\b", phrase[match.end():]):
                    continue
            matches.append((value, token))
        if key == "modello" and not matches:
            return _phone_model(title, product.get("brand", ""))
        return _one(v for v, t in matches if not any(t != other and t in other for _, other in matches))
    return ""


async def prepare_taxonomy(product: dict, settings: dict) -> dict:
    """Resolve a draft without editing the product. Taxonomy transport errors propagate to the caller."""
    aspects = {**(product.get("aspects") or {}), **(product.get("extra_aspects") or {})}
    result = {"aspects": aspects, "missing": [], "missing_detail": [], "issues": [], "warnings": [],
              "suggested_category": None}
    await _category(product, settings, result)
    if result["issues"]:
        return result
    fields = _fields(product.get("description") or "")
    title_colors = colors(product["title"])
    given = colors(" ".join(aspects.get("Colore", [])))
    from_csv = colors(" ".join(fields.get("colore", ())))
    confirmed = bool((product.get("extra_aspects") or {}).get("Colore")) and given == title_colors
    color_conflict = not confirmed and len(title_colors) == 1 and any(
        values and values.isdisjoint(title_colors) for values in (given, from_csv)
    )
    if color_conflict:
        result["issues"].append("Il colore nel titolo non coincide con la scheda prodotto. Verifica la variante.")
        aspects.pop("Colore", None)
    color = _one(title_colors | given | from_csv)
    for attr in await ebay.aspects_cached(result["category_id"]):
        name, values = attr["name"], attr.get("values", [])
        mode = attr.get("mode", "FREE_TEXT")
        supplied = [v.strip() for v in aspects.pop(name, []) if v.strip()]
        candidates = supplied or [_candidate(name, values, product, color, fields)]
        valid = []
        for value in candidates:
            if not value:
                continue
            choice = next((v for v in values if _norm(v) == _norm(value)), None)
            if not choice and mode == "SELECTION_ONLY":
                if supplied:
                    result["warnings"].append(f"Verifica il valore di «{name}» fra le opzioni eBay.")
                continue
            valid.append(choice or value)
        if valid:
            aspects[name] = valid
        elif attr["required"] or (color_conflict and name == "Colore"):
            if attr["required"]:
                result["missing"].append(name)
            result["missing_detail"].append({"name": name, "mode": mode, "values": values[:100]})
    return result
