"""Private import fields for resolving category-specific eBay details at preview time."""
import re

_PAGE = {"urlproduttore", "linkproduttore", "schedaproduttore", "linkschedatecnica", "sitoproduttore",
         "urlschedatecnica", "manufacturerurl", "manufacturerlink", "producturl", "linkarticolo",
         "officialurl", "urlprodotto", "linkprodotto"}
_SKIP = re.compile(
    r"prezz|costo|price|cost|margine|sconto|promo|spedizion|corriere|fornitor|supplier|(?:disponibil|quantit|magazzin)"
    r"|giacenz|listin|stock|riservat|password|token|secret|cliente|email|address|indirizzo|contatt|codarticolo|"
    r"ean|barcode|sku|immagin|photo|(?:^|\W)(?:id|iva|qta|qty|tel|url|mpn|codice|link|gtin|upc)(?:$|\W)", re.I)


def additional_fields(row, mapping):
    """Keep useful unmapped columns locally, never the source URL or customer/commercial fields."""
    reserved = set(mapping.values())
    fields, page = {}, ""
    for key, raw in row.items():
        name, value = key.strip(), raw.strip()
        if not value or name in reserved or not name or len(name) > 85:
            continue
        if re.sub("[^a-z]", "", name.lower()) in _PAGE:
            if value.startswith("https://") and len(value) <= 500 and not re.search(r"[?#@\s]", value):
                page = value
            continue
        if (len(fields) >= 180 or name.startswith("$") or "." in name or "\0" in name
                or _SKIP.search(name.replace("_", " ")) or re.search(r"@|://|www\.|[€$]", value, re.I)):
            continue
        if len(value) <= 2000:
            fields[name] = value
    return {"csv_fields": fields, "manufacturer_url": page}
