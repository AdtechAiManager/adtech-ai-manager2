"""Read-only review and guarded publication of new listings from the catalog."""
import asyncio
from collections import Counter
import hashlib
import json
import logging
import math
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import ebay
from listing_draft import listing_product, prepare_listing
from listing_copy import clean_ean, make_copy


class PreviewRequest(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=2000)
    single: bool = False


class PublicationCheckFailed(Exception):
    """A read-only check stopped publication before any marketplace write."""


class ReviewedItem(BaseModel):
    id: str
    snapshot: str = Field(min_length=1, max_length=64)


class PublishRequest(BaseModel):
    items: list[ReviewedItem] = Field(min_length=1, max_length=5)
    single: bool = False


RULE_FIELDS = {"_id": 0, "id": 1, "markup_pct": 1, "rounding": 1}
IDENTITY = {"_id": 0, "sku": 1, "title": 1}
HISTORY = {**IDENTITY, "product_id": 1, "status": 1, "mode": 1, "offer_id": 1, "error": 1}
REFURBISHED = re.compile(r"\b(?:ricond(?:izionat[oaie])?|rigenerat[oaie]|refurb(?:ished)?|renewed|usat[oaie])\b", re.I)


def _key(value):
    return " ".join(value.casefold().split())


def _snapshot(product, source, settings, draft, previous, digest, snapshot_id):
    # A stock refresh with identical values does not invalidate a review.
    sale = {k: v for k, v in product.items() if k != "updated_at"}
    # Search volumes and lookup messages are informational. The full set of
    # actual values, description and all sale inputs still have to match.
    content = {k: v for k, v in draft.items() if k not in {"specifics", "manufacturer"}}
    data = json.dumps([sale, source, settings, content, previous, digest, snapshot_id], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _valid_photo(image, mocks):
    try:
        url = urlsplit(image)
        return (url.scheme in ("http", "https") and url.hostname
                and image.replace("http://", "https://", 1) not in mocks)
    except ValueError:
        return False


def _positive(value):
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def build_bulk_publication(db, publish_context, publish_one, mark_error, log_event, apply_pricing, mock_images,
                           read_current_rows, *, check_products=None, current_snapshot_identity=None):
    router = APIRouter(prefix="/products")

    async def review(ids, single=False, sale_rows=None):
        if single and len(ids) != 1:
            raise HTTPException(422, "Seleziona un solo articolo per l'anteprima singola.")
        mode, settings = await publish_context()
        if mode != "live":
            raise HTTPException(409, "Collega l'account eBay in modalità LIVE per caricare in massa.")

        # Check collisions outside the selected filters too, without loading other descriptions or CSV URLs.
        products, others, history, rules = await asyncio.gather(
            db.products.find({"id": {"$in": ids}}, {"_id": 0}).to_list(None),
            db.products.find({"id": {"$nin": ids}}, {**IDENTITY, "brand": 1, "mpn": 1, "ean": 1}).to_list(None),
            db.listings.find({}, HISTORY).to_list(None),
            db.csv_sources.find({}, RULE_FIELDS).to_list(None),
        )
        stored = {p["id"]: p for p in products}
        by_id, file_errors = await read_current_rows(products)
        products = [by_id.get(p["id"], p) for p in products]
        if check_products is None or current_snapshot_identity is None:
            raise HTTPException(409, "Verifica delle inserzioni attive eBay non disponibile.")
        missing_check = "Presenza su eBay da verificare. Aggiorna il controllo delle inserzioni attive."
        try:
            comparison = await check_products(products)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            comparison = {}
            missing_check = str(exc.detail)
        snapshot_id = comparison.get("snapshot_id") if comparison.get("status") == "ready" else None
        matches = {row["id"]: row for row in comparison.get("items", [])}
        sources = {s["id"]: s for s in rules}
        # Mock rows may be replaced by a first live offer only after checking the actual account.
        previous_by_id = {h["product_id"]: h for h in history if h.get("mode") == "mock"}
        history = [h for h in history if h.get("mode") != "mock"]
        if single:
            old = next((h for h in history if h["product_id"] == ids[0] and h.get("mode") == "live"), None)
            if old and (old["status"] == "ENDED" or (
                old["status"] == "ERROR" and not old.get("offer_id") and
                (old.get("error") or "").startswith(("Mancano caratteristiche obbligatorie", "Manca la categoria eBay", "Manca una foto reale"))
            )):
                previous_by_id[old["product_id"]] = old
                history.remove(old)
        if sale_rows is not None:
            sale_rows.update({pid: (row, previous_by_id.get(pid), snapshot_id) for pid, row in by_id.items()})
        listed = {h["product_id"] for h in history}
        all_rows = products + others + history
        skus = Counter(_key(p["sku"]) for p in all_rows)
        history_titles = {_key(h["title"][:80]) for h in history}
        titles = Counter(_key(p["title"][:80]) for p in products + others)
        catalog_eans = Counter(clean_ean(p.get("ean")) for p in products + others)
        # A long shared prefix can hide the actual variant (e.g. model code and colour).
        # Only disambiguate these cases when the final titles really differ.
        collisions = {_key(p["title"][:80]) for p in products
                      if len(p["title"]) > 80 and titles[_key(p["title"][:80])] > 1}
        variants = Counter(
            _key(make_copy(p)["title"]) for p in products + others if _key(p["title"][:80]) in collisions
        )

        def exclusion(p, rule):
            if not p:
                return "Prodotto non trovato"
            match = matches.get(p["id"], {})
            if not snapshot_id:
                return missing_check
            if match.get("status") != "absent":
                return match.get("reason") or missing_check
            if p["id"] in listed:
                return "Presente nello storico del gestionale. Verifica l’esito prima di pubblicare."
            if p.get("published") and (previous_by_id.get(p["id"]) or {}).get("mode") != "mock":
                return "Il catalogo segnala una pubblicazione precedente. Verifica l’inserzione."
            if p.get("bulk_pending"):
                return "Tentativo in corso o da verificare su eBay"
            if not _positive(p.get("quantity")):
                return "Esaurito"
            if not p["sku"].strip() or skus[_key(p["sku"])] != 1:
                return "SKU mancante o duplicato"
            ean = clean_ean(p.get("ean"))
            if ean and catalog_eans[ean] > 1:
                return "Lo stesso EAN identifica più righe del catalogo. Verifica gli SKU."
            prefix = _key(p["title"][:80])
            if not prefix or prefix in history_titles or (titles[prefix] > 1 and len(p["title"]) <= 80):
                return "Titolo eBay mancante o duplicato nei primi 80 caratteri"
            if not rule or not _positive(p.get("price")) or not _positive(p.get("cost_price")):
                return "Fonte o prezzo non valido"
            if p["price"] != apply_pricing(p["cost_price"], rule.get("markup_pct", 0), rule.get("rounding", ".90")):
                return "Prezzo diverso dalla regola della fonte CSV"
            if not _valid_photo(p.get("image", ""), mock_images):
                return "Manca una foto reale del prodotto"
            if settings["condition"] == "NEW" and any(REFURBISHED.search(p.get(k, "")) for k in ("title", "category", "description")):
                return "Prodotto usato o ricondizionato con condizione impostata su Nuovo"
            return ""

        gate = asyncio.Semaphore(5)
        async def enrich(item):
            if item["reason"]:
                return
            product = by_id[item["id"]]
            async with gate:
                draft = await prepare_listing(product, settings)
            previous = previous_by_id.get(item["id"])
            relist = bool(previous and previous.get("mode") == "live" and previous["status"] == "ENDED")
            item.update(title=draft["title"], draft=draft, relist=relist)
            item["reason"] = " ".join(draft["issues"])
            if _key(product["title"][:80]) in collisions and variants[_key(draft["title"])] != 1:
                item["reason"] = "Titolo preparato duplicato. Verifica la variante."
            if not item["reason"]:
                item["snapshot"] = _snapshot(
                    stored[item["id"]], sources[product["source_id"]], settings, draft,
                    previous, product.get("csv_digest"), snapshot_id,
                )

        items = []
        seen = set()
        for pid in ids:
            p = by_id.get(pid, {})
            reason = "Prodotto ripetuto nella richiesta" if pid in seen else (
                file_errors.get(pid) or exclusion(p, sources.get(p.get("source_id"))))
            seen.add(pid)
            items.append({
                "id": pid, "sku": stored.get(pid, {}).get("sku", ""), "title": p.get("title", ""),
                "price": p["price"] if _positive(p.get("price")) else 0,
                "quantity": p["quantity"] if _positive(p.get("quantity")) else 0,
                "snapshot": "", "reason": reason,
            })
            if single and reason and p and not p.get("published"):
                # Show specifications even when a price or stock check prevents a sale.
                proof = await prepare_listing(p, settings)
                if not _valid_photo(p.get("image", ""), mock_images):
                    proof["image"] = ""
                items[-1].update(title=proof["title"], draft=proof)
        await asyncio.gather(*(enrich(item) for item in items if not item["reason"]))
        final_titles = Counter(_key(h["title"][:80]) for h in history)
        final_titles.update(_key(item["title"]) for item in items if item["snapshot"])
        for item in items:
            if item["snapshot"] and final_titles[_key(item["title"])] > 1:
                item.update(reason="Titolo preparato già presente. Verifica la variante.", snapshot="")
        return {"items": items, "condition": settings["condition"], "merchant_location_key": settings["merchant_location_key"]}

    @router.post("/bulk-preview")
    async def preview(body: PreviewRequest):
        return await review(body.product_ids, body.single)

    async def submit(row, expected_snapshot, sale_data):
        pid = row["id"]
        changed = "Dati modificati dopo l'anteprima. Aggiorna l'anteprima."
        if row["reason"] or expected_snapshot != row["snapshot"]:
            return {"status": "skipped", "reason": row["reason"] or changed}

        # Atomic across workers. An interrupted sale stays blocked until checked,
        # since eBay may have accepted it even if no response reached this worker.
        current, previous_at_review, snapshot_id = sale_data
        claim = {"id": pid, "bulk_pending": {"$exists": False}}
        if (previous_at_review or {}).get("mode") != "mock":
            claim["published"] = {"$ne": True}
        product = await db.products.find_one_and_update(
            claim,
            {"$set": {"bulk_pending": expected_snapshot}}, projection={"_id": 0},
        )
        if not product:
            return {"status": "skipped", "reason": "Prodotto indisponibile o già in elaborazione"}
        release = True
        try:
            try:
                mode, settings = await publish_context()
            except HTTPException as exc:
                return {"status": "skipped", "reason": str(exc.detail)}
            source = await db.csv_sources.find_one({"id": product["source_id"]}, RULE_FIELDS)
            previous = await db.listings.find_one({"product_id": pid}, HISTORY)
            if mode != "live" or not source or expected_snapshot != _snapshot(
                product, source, settings, row["draft"], previous, current.get("csv_digest"), snapshot_id,
            ):
                return {"status": "skipped", "reason": changed}
            try:
                if await current_snapshot_identity() != snapshot_id:
                    return {"status": "skipped", "reason": "Controllo eBay cambiato. Aggiorna l’anteprima."}
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                return {"status": "skipped", "reason": str(exc.detail)}
            release = False
            try:
                listing = await publish_one(listing_product(current, row["draft"]), mode, settings)
                result = {"status": "published", "item_id": listing.ebay_item_id}
            except PublicationCheckFailed as exc:
                release = True
                return {"status": "skipped", "reason": str(exc)}
            except Exception as exc:
                reason = "Pubblicazione non confermata. Verifica l'inserzione su eBay."
                if isinstance(exc, ebay.EbayError):
                    reason = str(exc)[:500]
                else:
                    logging.getLogger(__name__).exception("Pubblicazione non confermata per %s", pid)
                await mark_error(product, reason)
                result = {"status": "error", "reason": reason}
            release = True  # success or failure is now recorded in listings
            return result
        finally:
            if release:
                await db.products.update_one({"id": pid, "bulk_pending": expected_snapshot}, {"$unset": {"bulk_pending": ""}})

    async def publish_checked(ids, single=False, *, expected_snapshots=None):
        sale_rows = {}
        rows = (await review(ids, single, sale_rows))["items"]
        results, published, errors = [], [], []
        for index, row in enumerate(rows):
            snapshot = row["snapshot"] if expected_snapshots is None else expected_snapshots[index]
            result = await submit(row, snapshot, sale_rows.get(row["id"]))
            results.append({"id": row["id"], **result})
            if result["status"] == "published":
                published.append(result["item_id"])
            elif result["status"] == "error":
                errors.append({"sku": row["sku"], "error": result["reason"]})
        skipped = len(results) - len(published) - len(errors)
        await log_event("publish", "success" if published else "error" if errors else "info",
                        f"Caricamento eBay LIVE. Pubblicati {len(published)}, esclusi {skipped}, errori {len(errors)}",
                        {"mode": "live", "items": published, "errors": errors, "skipped": skipped})
        return {"results": results}

    @router.post("/bulk-publish-new")
    async def publish(body: PublishRequest):
        return await publish_checked([item.id for item in body.items], body.single,
                                     expected_snapshots=[item.snapshot for item in body.items])

    return router, publish_checked


def build_bulk_publication_router(*args, **kwargs):
    router, _ = build_bulk_publication(*args, **kwargs)
    return router
