"""Authenticated local snapshots of eBay's active listings, separate from managed stock."""
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import ebay
from catalog_matches import FRESH_FOR, check_products, fresh_snapshot, snapshot_fields


PAGE_SIZE = 200
STATE_ID = "snapshot"


class ImportPage(BaseModel):
    import_id: UUID
    page: int = Field(ge=2)


class CheckSelection(BaseModel):
    product_ids: list[Annotated[str, Field(min_length=1, max_length=150)]] = Field(min_length=1, max_length=500)


def progress(run):
    return {key: run.get(key) for key in
            ("import_id", "next_page", "total_pages", "total_entries", "imported_at")}


async def connection(db):
    status = await ebay.status(db)
    if not status["configured"] or not status["connected"]:
        raise HTTPException(409, "Per importare le inserzioni collega il tuo account eBay.")
    return status["connected_at"]


async def start_import(db, connected_at):
    now = datetime.now(timezone.utc)
    run = {"import_id": str(uuid4()), "connected_at": connected_at, "next_page": 1,
           "batches": [], "count": 0, "started_at": now.isoformat(), "unidentified_listings": 0}
    state = await db.ebay_active_state.find_one_and_update(
        {"_id": STATE_ID}, {"$set": {"pending": run}}, upsert=True, return_document=True,
    )
    # A new run supersedes every older pending run, while the active one
    # remains accessible. Expire retired batches after in-flight reads finish.
    active_id = (state.get("active") or {}).get("import_id")
    await db.ebay_active_rows.update_many(
        {"import_id": {"$ne": active_id}, "staged_at": {"$lt": now - timedelta(days=1)},
         "expires_at": {"$exists": False}},
        {"$set": {"expires_at": now + timedelta(hours=1)}},
    )
    return run


def current_run(state, import_id, page):
    for key in ("active", "pending"):
        run = (state or {}).get(key)
        if run and run["import_id"] == import_id:
            if key == "pending" and page > run["next_page"]:
                raise HTTPException(409, "Pagina fuori sequenza. Riprendi dall'ultima pagina confermata.")
            return run
    raise HTTPException(409, "Importazione sostituita da una nuova richiesta. Ricarica l'elenco.")


async def record_page(db, run, page, connected_at):
    try:
        result = await ebay.active_listings_page(db, page=page, page_size=PAGE_SIZE)
    except ebay.EbayError as exc:
        raise HTTPException(502, str(exc)) from exc

    total, pages, items = result["total_entries"], result["total_pages"], result["items"]
    ids = [row["listing_id"] for row in items]
    count = run["count"] + len(items)
    last = page >= pages
    changed = (page > 1 and (run["total_pages"] != pages or run["total_entries"] != total))
    if (changed or len(set(ids)) != len(ids) or count > total or (last and count != total)
            or (not last and not items)):
        raise HTTPException(409, "L'elenco eBay è cambiato durante la lettura. Avvia una nuova importazione.")
    if ids and run["batches"] and await db.ebay_active_rows.find_one(
        {"batch_id": {"$in": run["batches"]}, "item.listing_id": {"$in": ids}}, {"_id": 1},
    ):
        raise HTTPException(409, "eBay ha ripetuto un'inserzione tra due pagine. Ripeti l'importazione.")
    if await connection(db) != connected_at:
        raise HTTPException(409, "Il collegamento eBay è cambiato. Avvia una nuova importazione.")

    # A concurrent retry gets its own immutable batch. Only the batch
    # committed by the compare-and-set below can become visible.
    now = datetime.now(timezone.utc)
    batch_id = str(uuid4())
    unidentified = run.get("unidentified_listings", 0)
    if items:
        rows = [{"batch_id": batch_id, "import_id": run["import_id"], "staged_at": now,
                 "item": item, **snapshot_fields(item)} for item in items]
        await db.ebay_active_rows.insert_many(rows)
        unidentified += sum(row["unidentified"] for row in rows)
    updated = {**run, "batches": run["batches"] + ([batch_id] if items else []), "count": count,
               "unidentified_listings": unidentified, "total_entries": total, "total_pages": pages, "next_page": None if last else page + 1,
               "imported_at": now.isoformat() if last else None}
    update = ({"$set": {"active": updated}, "$unset": {"pending": ""}} if last
              else {"$set": {"pending": updated}})
    saved = await db.ebay_active_state.update_one(
        {"_id": STATE_ID, "pending.import_id": run["import_id"], "pending.next_page": page}, update,
    )
    if saved.matched_count:
        return progress(updated)
    if items:
        await db.ebay_active_rows.delete_many({"batch_id": batch_id})
    state = await db.ebay_active_state.find_one({"_id": STATE_ID})
    return progress(current_run(state, run["import_id"], page))


async def advance_check(db, grant):
    """Advance at most one page. Other tabs can poll the same import."""
    state = await db.ebay_active_state.find_one({"_id": STATE_ID})
    if fresh_snapshot(state, grant):
        return None
    now = datetime.now(timezone.utc)
    lock_id = "catalog-refresh"
    owner = str(uuid4())
    await db.ebay_active_state.update_one({"_id": lock_id}, {"$setOnInsert": {"until": now}}, upsert=True)
    acquired = await db.ebay_active_state.update_one(
        {"_id": lock_id, "until": {"$lte": now}},
        {"$set": {"owner": owner, "until": now + timedelta(minutes=2)}},
    )
    if not acquired.matched_count:
        pending = (state or {}).get("pending") or {}
        return {"status": "refreshing", "next_page": pending.get("next_page", 1),
                "total_pages": pending.get("total_pages"), "retry_after_ms": 1000}
    try:
        # Another worker may have finished while this request obtained its lease.
        state = await db.ebay_active_state.find_one({"_id": STATE_ID})
        if fresh_snapshot(state, grant):
            return None
        run = (state or {}).get("pending") or {}
        if (run.get("connected_at") != grant or not run.get("started_at") or
                datetime.fromisoformat(run["started_at"]) <= now - FRESH_FOR):
            run = await start_import(db, grant)
        try:
            result = await record_page(db, run, run["next_page"], grant)
        except HTTPException as exc:
            if exc.status_code == 409:
                await db.ebay_active_state.update_one({"_id": STATE_ID, "pending.import_id": run["import_id"]},
                                                      {"$unset": {"pending": ""}})
            raise
        if result["next_page"] is not None:
            return {"status": "refreshing", "next_page": result["next_page"],
                    "total_pages": result["total_pages"], "retry_after_ms": 0}
        return None
    finally:
        await db.ebay_active_state.update_one({"_id": lock_id, "owner": owner},
                                              {"$set": {"until": datetime.now(timezone.utc)}, "$unset": {"owner": ""}})


def build_active_listings_router(db):
    router = APIRouter(prefix="/ebay/active-listings")

    @router.get("")
    async def list_snapshot(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                            q: str = Query("", max_length=150)):
        state = await db.ebay_active_state.find_one({"_id": STATE_ID}, {"active": 1})
        active = (state or {}).get("active")
        if active:
            status = await ebay.status(db)
            if not status["connected"] or active["connected_at"] != status["connected_at"]:
                active = None
        count, items = 0, []
        if active and active["batches"]:
            query = {"batch_id": {"$in": active["batches"]}}
            term = q.strip()
            if term:
                query["$or"] = [{"item.sku": term}, {"item.variations.sku": term},
                                {"item.listing_id": term},
                                {"item.title": {"$regex": re.escape(term), "$options": "i"}}]
            count = await db.ebay_active_rows.count_documents(query) if term else active["total_entries"]
            offset = (page - 1) * page_size
            if offset < count:
                rows = db.ebay_active_rows.find(query, {"item": 1, "_id": 0}).sort("item.listing_id", 1)
                rows = await rows.skip(offset).limit(page_size).to_list(page_size)
                items = [row["item"] for row in rows]
        return {"items": items, "page": page, "page_size": page_size, "total_entries": count,
                "total_pages": math.ceil(count / page_size), "imported_at": active["imported_at"] if active else None}

    @router.post("/import")
    async def import_page(body: ImportPage | None = None):
        connected_at = await connection(db)
        if body is None:
            page = 1
            run = await start_import(db, connected_at)
        else:
            page = body.page
            state = await db.ebay_active_state.find_one({"_id": STATE_ID})
            run = current_run(state, str(body.import_id), page)
            if run["connected_at"] != connected_at:
                raise HTTPException(409, "Il collegamento eBay è cambiato. Avvia una nuova importazione.")
            if run["next_page"] != page:
                return progress(run)

        return await record_page(db, run, page, connected_at)

    @router.post("/check")
    async def check_catalog(body: CheckSelection):
        grant = await connection(db)
        refresh = await advance_check(db, grant)
        if refresh:
            return refresh
        ids = list(dict.fromkeys(body.product_ids))
        products = await db.products.find({"id": {"$in": ids}}, {
            "_id": 0, "id": 1, "sku": 1, "sku_generated": 1, "published": 1, "title": 1, "mpn": 1, "ean": 1, "brand": 1,
            "aspects.Marca": 1, "aspects.MPN": 1, "extra_aspects.Marca": 1, "extra_aspects.MPN": 1,
        }).to_list(len(ids))
        by_id = {p["id"]: p for p in products}
        return await check_products(db, [by_id.get(pid, {"id": pid}) for pid in ids])

    return router
