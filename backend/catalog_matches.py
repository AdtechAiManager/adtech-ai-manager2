"""Match a catalog selection against one complete, seller-bound active-listing snapshot."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re

from fastapi import HTTPException

import ebay
from listing_copy import clean_ean, clean_mpn, make_copy


FRESH_FOR = timedelta(minutes=15)
STATE_ID = "snapshot"
LEGACY_ROW_SKU = re.compile(r"SKU-\d{5,}")


def fresh_snapshot(state, connected_at, now=None):
    active = (state or {}).get("active") or {}
    if (not connected_at or active.get("connected_at") != connected_at or active.get("invalidated")
            or active.get("unidentified_listings") is None or not active.get("import_id")
            or not active.get("imported_at") or active.get("next_page") is not None
            or not isinstance(active.get("count"), int) or active["count"] != active.get("total_entries")
            or not isinstance(active.get("batches"), list) or bool(active["count"]) != bool(active["batches"])):
        return None
    try:
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(active["started_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return active if timedelta(0) <= age < FRESH_FOR else None


async def require_snapshot(db):
    state, status = await asyncio.gather(db.ebay_active_state.find_one({"_id": STATE_ID}, {"active": 1}),
                                         ebay.status(db))
    active = fresh_snapshot(state, status.get("connected_at")) if status["connected"] and status["configured"] else None
    if not active:
        raise HTTPException(409, "Aggiorna il controllo delle inserzioni attive eBay prima di continuare.")
    return active


async def current_snapshot_identity(db):
    return (await require_snapshot(db))["import_id"]


async def invalidate_snapshot(db, snapshot_id):
    # A refresh racing the external write may already have promoted a new
    # snapshot containing the *old* stock. Invalidate its generation too.
    if snapshot_id:
        await db.ebay_active_state.update_one({"_id": STATE_ID, "active.import_id": {"$exists": True}},
                                              {"$set": {"active.invalidated": True}, "$unset": {"pending": ""}})


def title_key(value):
    return " ".join(re.findall(r"[^\W_]+", str(value or "").casefold()))


def model_terms(text):
    # Keep whole model tokens, including separators within a manufacturer's
    # code. Matching a model in an accessory title can only trigger review.
    tokens = re.findall(r"[a-z0-9]+(?:[./_+-][a-z0-9]+)*", str(text or "").casefold())
    return {token for token in tokens if any(c.isdigit() for c in token)}


def snapshot_fields(item):
    variants = item.get("variations") or []
    terms = model_terms(item.get("title"))
    for variant in variants:
        for pair in variant.get("specifics") or []:
            for value in pair.get("values") or []:
                terms.update(model_terms(value))
    return {"title_key": title_key(item.get("title")), "model_terms": sorted(terms),
            "unidentified": any(not (entry.get("sku") or "").strip() for entry in variants or [item])}


def product_keys(product):
    sku = product.get("sku") or ""
    raw = product.get("title") or ""
    title_inputs = {k: product.get(k) for k in ("title", "sku", "brand", "mpn", "supplier_name", "source_name",
                                                 "aspects", "extra_aspects")}
    titles = {title_key(raw), title_key(raw[:80]), title_key(make_copy(title_inputs)["title"])} - {""}
    terms = {clean_ean(product.get("ean"))} - {""}
    mpn = clean_mpn(product.get("mpn"), sku).casefold()
    if mpn and len(mpn) >= 4 and len(mpn.split()) == 1 and any(c.isdigit() for c in mpn):
        terms.add(mpn)
    return titles, terms


def match_rows(products, key_sets, catalog_rows, local_rows, observations):
    owners = defaultdict(set)
    barcode_owners = defaultdict(set)
    model_owners = defaultdict(set)
    history = defaultdict(list)
    managed = defaultdict(list)
    by_listing, by_sku = {}, defaultdict(list)
    by_title, by_model = defaultdict(set), defaultdict(set)
    managed_owners = defaultdict(set)
    for row in catalog_rows:
        owners[row["sku"]].add(row["id"])
        barcode = clean_ean(row.get("ean"))
        model = clean_mpn(row.get("mpn"), row["sku"]).casefold()
        brand = title_key(row.get("brand"))
        if barcode:
            barcode_owners[barcode].add(row["id"])
        if model and brand:
            model_owners[(brand, model)].add(row["id"])
    for row in local_rows:
        history[row["product_id"]].append(row)
        if row.get("mode") != "live" or row.get("status") not in {"ACTIVE", "OUT_OF_STOCK"}:
            continue
        managed[row["product_id"]].append(row)
        managed_owners[row["ebay_item_id"]].add(row["product_id"])
    for row in observations:
        item = row["item"]
        lid = item["listing_id"]
        by_listing[lid] = item
        by_title[row["title_key"]].add(lid)
        for token in row["model_terms"]:
            by_model[token].add(lid)
        variants = item.get("variations") or []
        if item.get("sku") and (not variants or all(v.get("sku") != item["sku"] for v in variants)):
            by_sku[item["sku"]].append((lid, item, None, bool(variants)))
        for v in variants:
            if v.get("sku"):
                by_sku[v["sku"]].append((lid, v, v.get("specifics") or [], False))

    result = []
    for p in products:
        pid, sku = p["id"], p.get("sku") or ""
        exact = by_sku.get(sku, [])
        known = {row["ebay_item_id"] for row in managed[pid] if row["ebay_item_id"] in by_listing}
        ids = known | {entry[0] for entry in exact}
        titles, terms = key_sets[pid]
        hints = set().union(*(by_title[t] for t in titles), *(by_model[t] for t in terms))
        match = None
        conflicting_catalog = (barcode_owners[clean_ean(p.get("ean"))]
                               | model_owners[(title_key(p.get("brand")), clean_mpn(p.get("mpn"), sku).casefold())]) - {pid}
        if not sku.strip() or p.get("sku_generated") or (p.get("sku_generated") is None and LEGACY_ROW_SKU.fullmatch(sku)):
            status, reason = "unknown", "SKU fornitore assente o generato dalla posizione della riga CSV."
        elif len(owners[sku]) > 1:
            status, reason = "ambiguous", "Lo stesso SKU identifica più prodotti nel catalogo."
        elif conflicting_catalog:
            status, reason = "ambiguous", "Altri prodotti del catalogo hanno lo stesso EAN o la stessa marca e MPN."
        elif ids and hints - ids:
            ids.update(hints)
            status, reason = "ambiguous", "Lo SKU e i riferimenti del prodotto indicano inserzioni diverse."
        elif len(exact) > 1 or len(ids) > 1 or any(managed_owners[lid] - {pid} for lid in ids):
            status, reason = "ambiguous", "Più inserzioni, varianti o prodotti condividono questi riferimenti."
        elif exact:
            lid, entry, specifics, parent_only = exact[0]
            status, reason = "present", "SKU esatto nell'inserzione attiva."
            if parent_only:
                reason = "SKU dell'inserzione principale. La variante da aggiornare è incerta."
            else:
                local = next((r for r in managed[pid] if r["ebay_item_id"] == lid and r.get("sku") == sku), {})
                match = {**{k: entry.get(k) for k in ("sku", "quantity", "price", "currency")},
                         "listing_id": lid, "variation_specifics": specifics, "offer_id": local.get("offer_id")}
        elif known:
            status, reason = "present", "Numero oggetto già gestito, ma SKU corrente da verificare."
        elif managed[pid] or (p.get("published") and not any(r.get("mode") == "mock" for r in history[pid])):
            status, reason = "unknown", "Il catalogo segnala una pubblicazione che la copia eBay non conferma."
        elif hints:
            ids = hints
            status, reason = "ambiguous", "Possibile corrispondenza per titolo o codice prodotto. Verifica su eBay."
        else:
            status, reason = "absent", "Nessuna corrispondenza per SKU, titolo o codice prodotto nella copia eBay."
        source = ("managed" if known else "ebay") if status == "present" else None
        result.append({"id": pid, "status": status, "source": source, "reason": reason,
                       "listing_ids": sorted(ids)[:20], "candidate_count": len(ids), "match": match})
    return result


async def check_products(db, products):
    active = await require_snapshot(db)
    keys = {p["id"]: product_keys(p) for p in products}
    ids = list(keys)
    skus = list({p["sku"] for p in products if p.get("sku")})
    eans = list({code for p in products for code in (p.get("ean"), clean_ean(p.get("ean"))) if code})
    mpns = list({p["mpn"] for p in products if p.get("mpn") and p.get("brand")})
    history_fields = {"_id": 0, "sku": 1, "product_id": 1, "offer_id": 1, "ebay_item_id": 1, "mode": 1, "status": 1}
    catalog, local = await asyncio.gather(
        db.products.find({"$or": [{"sku": {"$in": skus}}, {"ean": {"$in": eans}}, {"mpn": {"$in": mpns}}]},
                         {"_id": 0, "sku": 1, "id": 1, "ean": 1, "mpn": 1, "brand": 1},
                         collation={"locale": "en", "strength": 2}).to_list(None),
        db.listings.find({"$or": [{"product_id": {"$in": ids}}, {"sku": {"$in": skus}, "mode": "live"}]},
                         history_fields).to_list(None),
    )
    titles = set().union(*(pair[0] for pair in keys.values()))
    models = set().union(*(pair[1] for pair in keys.values()))
    candidates = {"batch_id": {"$in": active["batches"]}, "$or": [
        {"item.sku": {"$in": skus}}, {"item.variations.sku": {"$in": skus}},
        {"item.listing_id": {"$in": [r["ebay_item_id"] for r in local if r.get("mode") == "live" and r.get("ebay_item_id")]}},
        {"title_key": {"$in": list(titles)}}, {"model_terms": {"$in": list(models)}},
    ]}
    rows = await db.ebay_active_rows.find(candidates, {"_id": 0, "item": 1, "model_terms": 1, "title_key": 1}).to_list(None)
    # Check owners by remote ID too: a locally managed listing might have
    # changed its SKU since publication or be linked to another catalog row.
    observed_ids = [r["item"]["listing_id"] for r in rows]
    if observed_ids:
        other_links = await db.listings.find({"mode": "live", "product_id": {"$nin": ids},
                                              "ebay_item_id": {"$in": observed_ids}}, history_fields).to_list(None)
        local.extend(other_links)
    if await current_snapshot_identity(db) != active["import_id"]:
        raise HTTPException(409, "Le inserzioni sono cambiate durante il controllo. Riprova.")
    return {"status": "ready", "snapshot_id": active["import_id"], "imported_at": active["imported_at"],
            "unidentified_listings": active["unidentified_listings"],
            "items": match_rows(products, keys, catalog, local, rows)}
