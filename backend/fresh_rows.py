"""Read the selected supplier records anew. Never fill down or combine SKU matches."""
import asyncio
from collections import defaultdict
import csv
import hashlib
import io
import json
import re
from decimal import Decimal

from catalog_fields import additional_fields


class InvalidCSV(ValueError):
    pass


def records(text, delimiter, sku_column, skus):
    """Match only the exact mapped SKU within one source, preserving raw cell contents."""
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), delimiter=delimiter, strict=True)
    names = next(reader, [])
    keys = [name.strip() for name in names]
    if not sku_column or sku_column not in keys:
        raise InvalidCSV("Colonna SKU non trovata nel CSV attuale.")
    if len(set(k for k in keys if k)) != sum(bool(k) for k in keys):
        raise InvalidCSV("Intestazioni duplicate nel file CSV. Verifica le colonne.")
    index = keys.index(sku_column)
    matches = {}
    for number, cells in enumerate(reader, 2):
        if not cells or len(cells) <= index:
            continue
        sku = cells[index].strip()
        if sku not in skus:
            continue
        if sku in matches:
            matches[sku] = "SKU duplicato nel CSV. Impossibile scegliere una riga univoca."
        elif len(cells) != len(names):
            matches[sku] = "Numero di colonne errato nella riga CSV. Verifica il file."
        else:
            matches[sku] = (number, dict(zip(keys, cells)))
    return matches


def _sale_fields_for_update(cells, mapping):
    """Keep the difference between an explicit supplier zero and invalid CSV stock."""
    invalid = []
    for field in ("price", "quantity"):
        column = mapping[field]
        value = cells[column]
        if field == "price":
            value = value.removeprefix("€").removesuffix("€").strip()
        number = Decimal(value.replace(",", ".")) if re.fullmatch(r"[0-9]{1,16}(?:[.,][0-9]{1,12})?", value) else None
        valid = number is not None
        if valid and field == "quantity":
            valid = number == number.to_integral_value() and number <= 2_147_483_647
        if valid and field == "price":
            valid = number > 0
        if not valid:
            invalid.append(field)
            cells[column] = "0"
    return invalid


def _current(previous, match, src, apply_mapping, for_update=False):
    if isinstance(match, str):
        return None, match
    if not match:
        return None, "SKU assente dal file CSV attuale. Aggiorna il catalogo."
    number, raw = match
    mapping = src.mapping.model_dump()
    if any(not mapping.get(key) or mapping[key] not in raw for key in ("sku", "title", "price", "quantity")):
        return None, "Manca una delle colonne configurate per SKU, titolo, prezzo o quantità."
    if not raw[mapping["title"]].strip():
        return None, "Titolo assente nella riga CSV."
    # Apply existing price rules and parsing to a separate copy. Keep the
    # source row intact for the seller and hash the entire record at review.
    cells = {k: v.strip() for k, v in raw.items()}
    invalid = _sale_fields_for_update(cells, mapping) if for_update else []
    mapped = apply_mapping(cells, src, number - 2)
    if for_update:
        mapped["invalid_sale_fields"] = invalid
    mapped.update(additional_fields(raw, mapping))
    if mapped["sku"] != previous["sku"]:
        return None, "Il codice nella riga non coincide con il prodotto selezionato."
    for field in ("brand", "ean", "mpn"):
        before, now = previous.get(field) or "", mapped.get(field) or ""
        if before and now and before.strip().casefold() != now.strip().casefold():
            return None, "Identificativi del prodotto cambiati nel CSV. Verifica la variante e aggiorna il catalogo."
    # Seller corrections remain applicable only to this identical product.
    same = all((previous.get(k) or "") == (mapped.get(k) or "") for k in ("title", "brand", "ean", "mpn", "category"))
    if same and not mapped.get("ebay_category_id"):
        mapped["ebay_category_id"] = previous.get("ebay_category_id", "")
    if same and mapped.get("ebay_category_id") == previous.get("ebay_category_id"):
        mapped["ebay_category_name"] = previous.get("ebay_category_name", "")
    row_hash = hashlib.sha256(json.dumps(list(raw.items()), ensure_ascii=False).encode()).hexdigest()
    item = {k: previous[k] for k in ("id", "source_id", "published", "bulk_pending") if k in previous}
    item.update(mapped, csv_digest=row_hash,
                extra_aspects=previous.get("extra_aspects", {}) if same else {})
    if not src.mapping.image or not raw.get(src.mapping.image, "").strip():
        item["image"] = ""
    return item, ""


async def fresh_products(products, db, source_text, source_model, detect_delimiter, apply_mapping, *, for_update=False):
    groups = defaultdict(list)
    for product in products:
        groups[product["source_id"]].append(product)
    current, errors = {}, {}

    async def read(source_id, group):
        try:
            doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
            if not doc:
                raise InvalidCSV("Fonte CSV non disponibile.")
            src = source_model(**doc)
            text = await asyncio.wait_for(source_text(doc), 15)
            matches = records(text, detect_delimiter(text), src.mapping.sku, {p["sku"] for p in group})
        except (InvalidCSV, csv.Error) as exc:
            message = str(exc) if isinstance(exc, InvalidCSV) else "File CSV non leggibile. Verifica le righe."
        except Exception:
            # URLs, query strings and credentials must never reach error messages.
            message = "Lettura del CSV non riuscita. Riprova prima di pubblicare."
        else:
            for product in group:
                row, error = _current(product, matches.get(product["sku"]), src, apply_mapping, for_update)
                if error:
                    errors[product["id"]] = error
                else:
                    current[product["id"]] = row
            return
        for product in group:
            errors[product["id"]] = message

    await asyncio.gather(*(read(sid, group) for sid, group in groups.items()))
    return current, errors
