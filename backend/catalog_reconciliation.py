"""Preview and explicitly apply selected catalog fields to one existing eBay listing."""
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo.errors import DuplicateKeyError

import ebay
import ebay_catalog_update as live
from catalog_matches import check_products, invalidate_snapshot


REVIEW_SECONDS = 600
# Allow a fresh read/preview to recover an abandoned request. The original
# fingerprint can never submit again after the request takes ownership.
IN_FLIGHT_SECONDS = 300


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str = Field(min_length=1, max_length=150)
    sku: str = Field(min_length=1, max_length=500)
    listing_id: str = Field(pattern=r"^[0-9]{1,25}$")
    fields: list[Literal["price", "quantity"]] = Field(min_length=1, max_length=2)

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, fields):
        if len(set(fields)) != len(fields):
            raise ValueError("Seleziona ogni campo una sola volta.")
        return sorted(fields)


class Approval(Selection):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


def conflict(detail):
    return HTTPException(409, detail)


def sale_values(current, before, fields):
    """Build the exact after image while keeping unselected fields intact."""
    invalid = set(current.get("invalid_sale_fields") or ())
    after = before.copy()
    if "price" in fields:
        try:
            price = Decimal(str(current["price"]))
            if not price.is_finite() or price <= 0 or price != price.quantize(Decimal("0.01")):
                raise ValueError
            after["price"] = f"{price:.2f}"
        except (KeyError, InvalidOperation, ValueError):
            invalid.add("price")
    if "quantity" in fields:
        qty = current.get("quantity")
        if type(qty) is not int or qty < 0:
            invalid.add("quantity")
        else:
            after["quantity"] = qty
    if invalid.intersection(fields):
        names = ["prezzo" if field == "price" else "quantità" for field in fields if field in invalid]
        raise conflict(f"Dati non validi nel CSV per {', '.join(names)}. Controlla la riga del fornitore.")
    return after


async def account(db):
    connection = await ebay.status(db)
    if not (connection["configured"] and connection["connected"] and connection.get("connected_at")):
        raise conflict("Collega il tuo account eBay e aggiorna la verifica delle inserzioni.")
    return connection["connected_at"]


async def review(db, load_fresh, selection):
    session = await account(db)
    product = await db.products.find_one({"id": selection.product_id, "sku": selection.sku}, {"_id": 0})
    if not product:
        raise conflict("Il prodotto o lo SKU è cambiato. Aggiorna il catalogo.")
    checked = await check_products(db, [product])
    row, = checked["items"]
    match = row.get("match")
    if row["status"] != "present" or not match or match["listing_id"] != selection.listing_id:
        raise conflict("L'inserzione non corrisponde in modo univoco al prodotto. Ripeti la verifica eBay.")
    target = {key: match.get(key) for key in ("listing_id", "sku", "offer_id", "variation_specifics")}
    current_rows, errors = await load_fresh([product])
    current = current_rows.get(product["id"])
    if not current:
        raise conflict(errors.get(product["id"]) or "Riga CSV corrente non disponibile.")
    try:
        actual = await live.probe_catalog_update(db, **target)
    except live.Conflict as exc:
        raise conflict(str(exc)) from exc
    except ebay.EbayError as exc:
        raise HTTPException(502, str(exc)) from exc
    if actual["currency"] != "EUR":
        raise conflict("La valuta dell'inserzione non corrisponde al catalogo in euro.")
    if await account(db) != session:
        raise conflict("Il collegamento eBay è cambiato. Ripeti la verifica eBay.")
    if actual.get("offer_id"):
        target["offer_id"] = actual["offer_id"]
    before = {key: actual[key] for key in ("price", "quantity")}
    after = sale_values(current, before, selection.fields)
    preview = {
        **selection.model_dump(exclude={"fingerprint"}), "source_id": product["source_id"],
        "title": current["title"], "ebay_title": actual.get("title"), "currency": actual["currency"],
        "before": before, "after": after,
        "changed_fields": [field for field in selection.fields if after[field] != before[field]],
    }
    # Bind approval to the connection, exact variant/offer and source record,
    # even when another match or CSV row would happen to have identical prices.
    return {"preview": preview, "target": target, "kind": actual["kind"], "account": session,
            "snapshot_id": checked["snapshot_id"], "csv_digest": current["csv_digest"]}


def digest(review_data):
    return hashlib.sha256(json.dumps(review_data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def build_catalog_reconciliation_router(db, load_fresh):
    router = APIRouter(prefix="/catalog/reconciliation")
    jobs = db.catalog_reconciliations

    @router.post("/preview")
    async def preview(selection: Selection):
        reviewed = await review(db, load_fresh, selection)
        fingerprint = secrets.token_hex(32)
        now = time.time()
        doc = {"fingerprint": fingerprint, "selection": selection.model_dump(), "digest": digest(reviewed),
               "account": reviewed["account"], "state": "ready", "created": now}
        # A single record per item serializes competing changes even across
        # variants. Replacing a preview always invalidates its previous ticket.
        try:
            await jobs.update_one(
                {"_id": selection.listing_id, "$or": [
                    {"state": {"$nin": ["applying", "unknown"]}}, {"started": {"$lt": now - IN_FLIGHT_SECONDS}},
                ]}, {"$set": doc, "$unset": {"result": "", "started": ""}}, upsert=True,
            )
        except DuplicateKeyError as exc:
            raise conflict("Aggiornamento eBay in corso o da verificare. Ricontrolla tra qualche minuto.") from exc
        return {**reviewed["preview"], "fingerprint": fingerprint}

    @router.post("/apply")
    async def apply(approval: Approval):
        key = {"_id": approval.listing_id, "fingerprint": approval.fingerprint}
        job = await jobs.find_one(key)
        selection = Selection(**approval.model_dump(exclude={"fingerprint"}))
        if not job or job["selection"] != selection.model_dump() or job["account"] != await account(db):
            raise conflict("Questa anteprima è stata sostituita. Verifica di nuovo i dati.")
        if job["state"] == "applied":
            return job["result"]
        now = time.time()
        claimed = await jobs.update_one(
            {**key, "state": "ready", "created": {"$gte": now - REVIEW_SECONDS}},
            {"$set": {"state": "applying", "started": now}},
        )
        if not claimed.matched_count:
            raise conflict("Anteprima scaduta, già utilizzata o aggiornamento in corso. Ripeti la verifica.")
        # Only the owning ticket may record a result. Before dispatch all
        # errors leave the remote item untouched.
        state = "failed"
        try:
            reviewed = await review(db, load_fresh, selection)
            if job["digest"] != digest(reviewed):
                raise conflict("I dati del catalogo, dell'inserzione o del collegamento sono cambiati. Ripeti l'anteprima.")
            plan = reviewed["preview"]
            changes = plan["changed_fields"]
            if not changes:
                raise conflict("I valori eBay coincidono già. Nessun aggiornamento da applicare.")
            owned = await jobs.update_one({**key, "state": "applying"}, {"$set": {"started": time.time()}})
            if not owned.matched_count:
                raise conflict("L'anteprima è stata sostituita. Ripeti la verifica.")
            before, after = plan["before"], plan["after"]
            state = "unknown"
            try:
                result = await live.apply_catalog_update(
                    db, **reviewed["target"], expected_price=before["price"], expected_quantity=before["quantity"],
                    price=after["price"] if "price" in changes else None,
                    quantity=after["quantity"] if "quantity" in changes else None,
                )
            except live.Conflict as exc:
                state = "failed"
                raise conflict(str(exc)) from exc
            except live.OutcomeUnknown as exc:
                raise HTTPException(502, "Esito eBay incerto. Verifica l'inserzione prima di riprovare.") from exc
            except ebay.EbayError as exc:
                state = "failed"
                raise HTTPException(502, str(exc)) from exc
            if result["currency"] != plan["currency"] or any(result[field] != after[field] for field in changes):
                raise HTTPException(502, "eBay ha risposto con valori diversi dall'anteprima. Verifica l'inserzione.")
            confirmed = {**plan, "fingerprint": approval.fingerprint, "applied": True,
                         "after": {k: result[k] for k in ("price", "quantity")}}
            await db.listings.update_one(
                {"mode": "live", "status": {"$ne": "ENDED"}, "product_id": plan["product_id"],
                 "ebay_item_id": plan["listing_id"], "sku": reviewed["target"]["sku"]},
                {"$set": {"price": float(result["price"]), "quantity": result["quantity"],
                          "status": "ACTIVE" if result["quantity"] > 0 else "OUT_OF_STOCK",
                          "last_synced_at": datetime.now(timezone.utc).isoformat()}},
            )
            await invalidate_snapshot(db, reviewed["snapshot_id"])
            await jobs.update_one(key, {"$set": {"state": "applied", "result": confirmed}})
            state = "applied"
            return confirmed
        finally:
            if state != "applied":
                if state == "unknown":
                    # The sale may already have changed remotely.
                    try:
                        await invalidate_snapshot(db, reviewed["snapshot_id"])
                    finally:
                        await jobs.update_one(key, {"$set": {"state": state}})
                else:
                    await jobs.update_one(key, {"$set": {"state": state}})

    return router
