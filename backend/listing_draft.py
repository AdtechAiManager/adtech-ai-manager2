"""Generate the eBay offer from verified catalog data without changing the CSV row."""
import asyncio

import httpx

import ebay
from listing_copy import clean_ean, clean_mpn, make_copy
from listing_taxonomy import prepare_taxonomy


async def prepare_listing(product: dict, settings: dict) -> dict:
    """Return preview fields and issues. All copy is generated server-side."""
    ean = clean_ean(product.get("ean", ""))
    mpn = clean_mpn(product.get("mpn", ""), product.get("sku", ""))
    row = {**product, "ean": ean, "mpn": mpn}
    # Do not let a discarded identifier re-enter through an automatically mapped aspect.
    for field in ("aspects", "extra_aspects"):
        attrs = dict(row.get(field) or {})
        for key in list(attrs):
            if key.upper() == "MPN":
                valid = [clean_mpn(v, product["sku"]) for v in attrs[key]]
            elif key.upper() == "EAN":
                valid = [clean_ean(v) for v in attrs[key]]
            else:
                continue
            attrs[key] = [v for v in valid if v]
            if not attrs[key]:
                del attrs[key]
        row[field] = attrs

    try:
        taxonomy = await asyncio.wait_for(prepare_taxonomy(row, settings), timeout=27)
    except (ebay.EbayError, httpx.HTTPError, asyncio.TimeoutError):
        taxonomy = {
            "category_id": "", "category_name": "", "aspects": {**row["aspects"], **row["extra_aspects"]},
            "missing": [], "missing_detail": [], "warnings": [], "suggested_category": None,
            "issues": ["Verifica della categoria eBay non disponibile. Riapri l’anteprima per riprovare."],
        }
    copy = make_copy({**row, "aspects": taxonomy["aspects"], "extra_aspects": {}})
    warnings = [*taxonomy["warnings"], *copy["warnings"]]
    if product.get("ean") and not ean:
        warnings.append("EAN non valido, omesso dalla bozza.")
    if product.get("mpn") and not mpn:
        warnings.append("Codice produttore non valido, omesso dalla bozza.")
    if taxonomy["missing"]:
        taxonomy["issues"].append("Completa i campi obbligatori • " + ", ".join(taxonomy["missing"]))
    if not copy["title"].strip() or len(copy["title"]) > 80 or not copy["description"].strip():
        taxonomy["issues"].append("Titolo o descrizione non utilizzabili. Controlla la scheda prodotto.")
    return {
        **taxonomy, "title": copy["title"], "description": copy["description"],
        "quantity": product.get("quantity"), "price": product.get("price"),
        "ean": ean, "mpn": mpn, "warnings": list(dict.fromkeys(warnings)),
        "image": product.get("image", "").replace("http://", "https://", 1) if product.get("image", "").startswith("http://") else product.get("image", ""),
    }


def listing_product(product, draft):
    """Use exactly the offer shown in the preview, never HTML supplied by the browser."""
    if draft["issues"] or not draft["category_id"]:
        raise ebay.EbayError(" ".join(draft["issues"]) or "Categoria eBay mancante")
    return {
        **product, **{k: draft[k] for k in ("title", "description", "image", "ean", "mpn", "aspects")},
        "ebay_category_id": draft["category_id"], "ebay_category_name": draft["category_name"],
        "extra_aspects": {}, "_prepared": True,
    }
