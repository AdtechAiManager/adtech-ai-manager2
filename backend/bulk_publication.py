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


class PreviewRequest(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=2000)


class ReviewedItem(BaseModel):
    id: str
    snapshot: str = Field(min_length=1, max_length=64)


class PublishRequest(BaseModel):
    items: list[ReviewedItem] = Field(min_length=1, max_length=5)


RULE_FIELDS = {"_id": 0, "id": 1, "markup_pct": 1, "rounding": 1}
IDENTITY = {"_id": 0, "sku": 1, "title": 1}
REFURBISHED = re.compile(r"\b(?:ricond(?:izionat[oaie])?|rigenerat[oaie]|refurb(?:ished)?|renewed|usat[oaie])\b", re.I)


def _key(value):
    return " ".join(value.casefold().split())


def _snapshot(product, source, settings):
    # A stock refresh with identical values does not invalidate a review.
    sale = {k: v for k, v in product.items() if k != "updated_at"}
    data = json.dumps([sale, source, settings], sort_keys=True, separators=(",", ":"))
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


def build_bulk_publication_router(db, publish_context, publish_one, mark_error, log_event, apply_pricing, mock_images):
    router = APIRouter(prefix="/products")

    async def review(ids):
        mode, settings = await publish_context()
        if mode != "live":
            raise HTTPException(409, "Collega l'account eBay in modalità LIVE per caricare in massa.")

        # Check collisions outside the selected filters too, without loading other descriptions or CSV URLs.
        products, others, history, rules = await asyncio.gather(
            db.products.find({"id": {"$in": ids}}, {"_id": 0}).to_list(None),
            db.products.find({"id": {"$nin": ids}}, IDENTITY).to_list(None),
            db.listings.find({}, {**IDENTITY, "product_id": 1}).to_list(None),
            db.csv_sources.find({}, RULE_FIELDS).to_list(None),
        )
        by_id = {p["id"]: p for p in products}
        sources = {s["id"]: s for s in rules}
        listed = {l["product_id"] for l in history}
        all_rows = products + others + history
        skus = Counter(_key(p["sku"]) for p in all_rows)
        titles = Counter(_key(p["title"][:80]) for p in all_rows)

        def exclusion(p, rule):
            if not p:
                return "Prodotto non trovato"
            if p.get("published") or p["id"] in listed:
                return "Già pubblicato o presente nello storico delle inserzioni"
            if p.get("bulk_pending"):
                return "Tentativo in corso o da verificare su eBay"
            if not _positive(p.get("quantity")):
                return "Esaurito"
            if not p["sku"].strip() or skus[_key(p["sku"])] != 1:
                return "SKU mancante o duplicato"
            if not p["title"].strip() or titles[_key(p["title"][:80])] != 1:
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

        items = []
        seen = set()
        for pid in ids:
            p = by_id.get(pid, {})
            rule = sources.get(p.get("source_id"))
            reason = "Prodotto ripetuto nella richiesta" if pid in seen else exclusion(p, rule)
            seen.add(pid)
            items.append({
                "id": pid, "sku": p.get("sku", ""), "title": p.get("title", ""),
                "price": p["price"] if _positive(p.get("price")) else 0,
                "quantity": p["quantity"] if _positive(p.get("quantity")) else 0,
                "snapshot": "" if reason else _snapshot(p, rule, settings), "reason": reason,
            })
        return {"items": items, "condition": settings["condition"], "merchant_location_key": settings["merchant_location_key"]}

    @router.post("/bulk-preview")
    async def preview(body: PreviewRequest):
        return await review(body.product_ids)

    async def submit(item, row):
        changed = "Dati modificati dopo l'anteprima. Aggiorna l'anteprima."
        if row["reason"] or item.snapshot != row["snapshot"]:
            return {"status": "skipped", "reason": row["reason"] or changed}

        # Atomic across workers. An interrupted sale stays blocked until checked,
        # since eBay may have accepted it even if no response reached this worker.
        product = await db.products.find_one_and_update(
            {"id": item.id, "published": {"$ne": True}, "bulk_pending": {"$exists": False}},
            {"$set": {"bulk_pending": item.snapshot}}, projection={"_id": 0},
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
            if mode != "live" or not source or item.snapshot != _snapshot(product, source, settings):
                return {"status": "skipped", "reason": changed}
            if await db.listings.find_one({"product_id": item.id}, {"_id": 1}):
                return {"status": "skipped", "reason": "Prodotto già presente nello storico"}
            release = False
            try:
                listing = await publish_one(product, mode, settings)
                result = {"status": "published", "item_id": listing.ebay_item_id}
            except Exception as exc:
                reason = "Pubblicazione non confermata. Verifica l'inserzione su eBay."
                if isinstance(exc, ebay.EbayError):
                    reason = str(exc)[:500]
                else:
                    logging.getLogger(__name__).exception("Pubblicazione non confermata per %s", item.id)
                await mark_error(product, reason)
                result = {"status": "error", "reason": reason}
            release = True  # success or failure is now recorded in listings
            return result
        finally:
            if release:
                await db.products.update_one({"id": item.id, "bulk_pending": item.snapshot}, {"$unset": {"bulk_pending": ""}})

    @router.post("/bulk-publish-new")
    async def publish(body: PublishRequest):
        rows = (await review([item.id for item in body.items]))["items"]
        results, published, errors = [], [], []
        for item, row in zip(body.items, rows):
            result = await submit(item, row)
            results.append({"id": item.id, **result})
            if result["status"] == "published":
                published.append(result["item_id"])
            elif result["status"] == "error":
                errors.append({"sku": row["sku"], "error": result["reason"]})
        skipped = len(results) - len(published) - len(errors)
        await log_event("publish", "success" if published else "error" if errors else "info",
                        f"Caricamento eBay LIVE. Pubblicati {len(published)}, esclusi {skipped}, errori {len(errors)}",
                        {"mode": "live", "items": published, "errors": errors, "skipped": skipped})
        return {"results": results}

    return router
