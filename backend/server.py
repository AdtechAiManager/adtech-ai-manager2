import asyncio
import csv
import io
import logging
import os
import secrets as pysecrets
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException, Header, Query
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.middleware.cors import CORSMiddleware

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# -- Config --
mongo_url = os.environ["MONGO_URL"]
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ["DB_NAME"]]
WEBHOOK_SECRET = os.environ.get("WEBHOOK_CRON_SECRET", "")

# Mock product images for demo flows
MOCK_IMAGES = [
    "https://images.unsplash.com/photo-1611930021592-a8cfd5319ceb?crop=entropy&cs=srgb&fm=jpg&w=400&q=80",
    "https://images.unsplash.com/photo-1611930021698-a55ec4d5fe6e?crop=entropy&cs=srgb&fm=jpg&w=400&q=80",
    "https://images.pexels.com/photos/8015807/pexels-photo-8015807.jpeg?auto=compress&cs=tinysrgb&w=400",
    "https://images.unsplash.com/photo-1523275335684-37898b6baf30?w=400&q=80",
    "https://images.unsplash.com/photo-1572635196237-14b3f281503f?w=400&q=80",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# -- Indexes --
INDEXES: dict[str, list[IndexModel]] = {
    "csv_sources": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "products": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("source_id", ASCENDING), ("sku", ASCENDING)], name="src_sku", unique=True),
    ],
    "listings": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("product_id", ASCENDING)], name="product_id", unique=True),
    ],
    "sync_logs": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("created_at", DESCENDING)], name="created_desc"),
    ],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "ensure_indexes(%s.%s): %s", collection, model.document["name"], exc
                )


# -- App --
app = FastAPI(title="eBay CSV Sync (Mock)")
api_router = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


# -- Models --
class CsvSourceCreate(BaseModel):
    name: str
    url: str


class ColumnMapping(BaseModel):
    sku: Optional[str] = None
    title: Optional[str] = None
    price: Optional[str] = None
    quantity: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    category: Optional[str] = None


class CsvSource(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    url: str
    mapping: ColumnMapping = Field(default_factory=ColumnMapping)
    headers: List[str] = Field(default_factory=list)
    last_fetched_at: Optional[str] = None
    row_count: int = 0
    created_at: str = Field(default_factory=now_iso)


class Product(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source_id: str
    sku: str
    title: str
    price: float = 0.0
    quantity: int = 0
    description: str = ""
    image: str = ""
    category: str = ""
    published: bool = False
    updated_at: str = Field(default_factory=now_iso)


class Listing(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    product_id: str
    ebay_item_id: str
    sku: str
    title: str
    price: float
    quantity: int
    status: str = "ACTIVE"  # ACTIVE | OUT_OF_STOCK | ENDED
    last_synced_at: str = Field(default_factory=now_iso)
    created_at: str = Field(default_factory=now_iso)


class SyncLog(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    kind: str  # fetch | publish | stock_sync | cron
    status: str  # success | error | info
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=now_iso)


async def log_event(kind: str, status: str, message: str, details: Optional[dict] = None) -> None:
    entry = SyncLog(kind=kind, status=status, message=message, details=details or {})
    await db.sync_logs.insert_one(entry.model_dump())


# -- CSV helpers --
async def fetch_csv_text(url: str) -> str:
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http:
        resp = await http.get(url)
        resp.raise_for_status()
        return resp.text


def parse_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    # Try semicolon first (common in IT supplier exports), fall back to comma
    sample = text[:4096]
    dialect_delim = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=dialect_delim)
    headers = reader.fieldnames or []
    rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]
    return headers, rows


def apply_mapping(row: dict, mapping: ColumnMapping, idx: int) -> dict:
    def g(key: Optional[str], default: str = "") -> str:
        if not key:
            return default
        return row.get(key, default)

    def to_float(val: str) -> float:
        try:
            return float(val.replace(",", ".").replace("€", "").strip())
        except Exception:
            return 0.0

    def to_int(val: str) -> int:
        try:
            return int(float(val.replace(",", ".").strip()))
        except Exception:
            return 0

    img = g(mapping.image)
    if not img:
        img = MOCK_IMAGES[idx % len(MOCK_IMAGES)]

    return {
        "sku": g(mapping.sku) or f"SKU-{idx+1:05d}",
        "title": g(mapping.title) or f"Prodotto {idx+1}",
        "price": to_float(g(mapping.price)),
        "quantity": to_int(g(mapping.quantity)),
        "description": g(mapping.description),
        "image": img,
        "category": g(mapping.category),
    }


# -- Routes: Health --
@api_router.get("/")
async def root():
    return {"message": "eBay CSV Sync API", "mode": "MOCK"}


DEMO_CSV = """sku;name;price;stock;description;category;image
SKU-001;Olio extravergine 500ml;9,90;120;Olio d'oliva italiano premium;Alimentari;https://images.unsplash.com/photo-1611930021592-a8cfd5319ceb?w=400
SKU-002;Pasta artigianale 500g;3,50;340;Pasta di grano duro trafilata al bronzo;Alimentari;
SKU-003;Caffè espresso 1kg;18,00;85;Miscela arabica 100%;Alimentari;
SKU-004;Aceto balsamico 250ml;14,20;60;Aceto balsamico di Modena IGP;Alimentari;
SKU-005;Passata pomodoro 700g;2,80;0;Pomodori italiani 100%;Alimentari;
SKU-006;Taralli classici 400g;4,10;210;Taralli pugliesi;Alimentari;
SKU-007;Vino rosso DOC 750ml;12,50;45;Chianti classico 2022;Vini;
SKU-008;Limoncello 500ml;16,90;30;Liquore di limoni costiera amalfitana;Vini;
SKU-009;Cioccolato fondente 70% 100g;3,20;180;Cioccolato artigianale;Alimentari;
SKU-010;Miele millefiori 500g;8,50;0;Miele italiano biologico;Alimentari;
SKU-011;Parmigiano 24m 1kg;28,00;25;Parmigiano Reggiano DOP stagionato 24 mesi;Formaggi;
SKU-012;Prosciutto crudo 150g;9,40;90;Prosciutto di Parma DOP;Salumi;
"""


@api_router.get("/sample-csv")
async def sample_csv():
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(DEMO_CSV, media_type="text/csv")


# -- Routes: CSV sources --
@api_router.post("/csv-sources", response_model=CsvSource)
async def create_source(payload: CsvSourceCreate):
    src = CsvSource(name=payload.name, url=payload.url)
    await db.csv_sources.insert_one(src.model_dump())
    await log_event("fetch", "info", f"Fonte CSV creata: {src.name}", {"source_id": src.id})
    return src


@api_router.get("/csv-sources", response_model=List[CsvSource])
async def list_sources():
    docs = await db.csv_sources.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [CsvSource(**d) for d in docs]


@api_router.delete("/csv-sources/{source_id}")
async def delete_source(source_id: str):
    await db.csv_sources.delete_one({"id": source_id})
    await db.products.delete_many({"source_id": source_id})
    return {"ok": True}


@api_router.post("/csv-sources/{source_id}/mapping", response_model=CsvSource)
async def set_mapping(source_id: str, mapping: ColumnMapping):
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    doc["mapping"] = mapping.model_dump()
    await db.csv_sources.update_one({"id": source_id}, {"$set": {"mapping": mapping.model_dump()}})
    return CsvSource(**doc)


@api_router.get("/csv-sources/{source_id}/preview")
async def preview_source(source_id: str, limit: int = Query(10, ge=1, le=50)):
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    try:
        text = await fetch_csv_text(doc["url"])
    except Exception as exc:
        raise HTTPException(400, f"Impossibile scaricare CSV: {exc}") from exc
    headers, rows = parse_csv(text)
    # persist latest headers
    await db.csv_sources.update_one({"id": source_id}, {"$set": {"headers": headers}})
    return {"headers": headers, "rows": rows[:limit], "total_rows": len(rows)}


async def _import_source(source_id: str) -> dict:
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    src = CsvSource(**doc)
    text = await fetch_csv_text(src.url)
    headers, rows = parse_csv(text)

    imported, updated = 0, 0
    for idx, row in enumerate(rows):
        mapped = apply_mapping(row, src.mapping, idx)
        existing = await db.products.find_one({"source_id": src.id, "sku": mapped["sku"]}, {"_id": 0})
        if existing:
            await db.products.update_one(
                {"id": existing["id"]},
                {"$set": {**mapped, "updated_at": now_iso()}},
            )
            updated += 1
            # if published, sync listing stock
            if existing.get("published"):
                await db.listings.update_one(
                    {"product_id": existing["id"]},
                    {
                        "$set": {
                            "price": mapped["price"],
                            "quantity": mapped["quantity"],
                            "status": "ACTIVE" if mapped["quantity"] > 0 else "OUT_OF_STOCK",
                            "last_synced_at": now_iso(),
                        }
                    },
                )
        else:
            prod = Product(source_id=src.id, **mapped)
            await db.products.insert_one(prod.model_dump())
            imported += 1

    await db.csv_sources.update_one(
        {"id": src.id},
        {"$set": {"headers": headers, "last_fetched_at": now_iso(), "row_count": len(rows)}},
    )
    summary = {"imported": imported, "updated": updated, "rows": len(rows)}
    await log_event("fetch", "success", f"Importato CSV: {src.name}", {"source_id": src.id, **summary})
    return summary


@api_router.post("/csv-sources/{source_id}/fetch")
async def fetch_source(source_id: str):
    try:
        return await _import_source(source_id)
    except HTTPException:
        raise
    except Exception as exc:
        await log_event("fetch", "error", f"Errore CSV: {exc}", {"source_id": source_id})
        raise HTTPException(400, str(exc)) from exc


# -- Routes: Products --
@api_router.get("/products", response_model=List[Product])
async def list_products(source_id: Optional[str] = None, published: Optional[bool] = None):
    q: dict = {}
    if source_id:
        q["source_id"] = source_id
    if published is not None:
        q["published"] = published
    docs = await db.products.find(q, {"_id": 0}).sort("updated_at", -1).to_list(2000)
    return [Product(**d) for d in docs]


class BulkPublish(BaseModel):
    product_ids: List[str]


def _mock_ebay_item_id() -> str:
    return "EB-" + pysecrets.token_hex(5).upper()


async def _publish_one(product: dict) -> Listing:
    existing = await db.listings.find_one({"product_id": product["id"]}, {"_id": 0})
    if existing:
        await db.listings.update_one(
            {"product_id": product["id"]},
            {
                "$set": {
                    "title": product["title"],
                    "sku": product["sku"],
                    "price": product["price"],
                    "quantity": product["quantity"],
                    "status": "ACTIVE" if product["quantity"] > 0 else "OUT_OF_STOCK",
                    "last_synced_at": now_iso(),
                }
            },
        )
        return Listing(**{**existing, "title": product["title"], "price": product["price"], "quantity": product["quantity"]})
    listing = Listing(
        product_id=product["id"],
        ebay_item_id=_mock_ebay_item_id(),
        sku=product["sku"],
        title=product["title"],
        price=product["price"],
        quantity=product["quantity"],
        status="ACTIVE" if product["quantity"] > 0 else "OUT_OF_STOCK",
    )
    await db.listings.insert_one(listing.model_dump())
    await db.products.update_one({"id": product["id"]}, {"$set": {"published": True}})
    return listing


@api_router.post("/products/bulk-publish")
async def bulk_publish(payload: BulkPublish):
    published: List[str] = []
    for pid in payload.product_ids:
        prod = await db.products.find_one({"id": pid}, {"_id": 0})
        if not prod:
            continue
        listing = await _publish_one(prod)
        published.append(listing.ebay_item_id)
    await log_event(
        "publish",
        "success",
        f"Pubblicati {len(published)} prodotti su eBay (MOCK)",
        {"items": published},
    )
    return {"published": len(published), "ebay_item_ids": published}


@api_router.post("/products/{product_id}/publish", response_model=Listing)
async def publish_one(product_id: str):
    prod = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not prod:
        raise HTTPException(404, "Product not found")
    listing = await _publish_one(prod)
    await log_event("publish", "success", f"Pubblicato su eBay: {prod['title']}", {"ebay_item_id": listing.ebay_item_id})
    return listing


@api_router.post("/products/{product_id}/unpublish")
async def unpublish(product_id: str):
    await db.listings.update_one({"product_id": product_id}, {"$set": {"status": "ENDED", "last_synced_at": now_iso()}})
    await db.products.update_one({"id": product_id}, {"$set": {"published": False}})
    await log_event("publish", "info", "Inserzione terminata", {"product_id": product_id})
    return {"ok": True}


# -- Routes: Listings --
@api_router.get("/listings", response_model=List[Listing])
async def list_listings():
    docs = await db.listings.find({}, {"_id": 0}).sort("last_synced_at", -1).to_list(2000)
    return [Listing(**d) for d in docs]


# -- Routes: Stock sync --
async def _sync_all_stock() -> dict:
    sources = await db.csv_sources.find({}, {"_id": 0}).to_list(500)
    totals = {"sources": 0, "imported": 0, "updated": 0, "rows": 0}
    for s in sources:
        try:
            r = await _import_source(s["id"])
            totals["sources"] += 1
            totals["imported"] += r["imported"]
            totals["updated"] += r["updated"]
            totals["rows"] += r["rows"]
        except Exception as exc:
            await log_event("stock_sync", "error", f"Errore sync {s['name']}: {exc}", {"source_id": s["id"]})
    await log_event("stock_sync", "success", "Sync stock completato", totals)
    return totals


@api_router.post("/sync/stock")
async def sync_stock_now():
    return await _sync_all_stock()


@api_router.get("/sync/logs", response_model=List[SyncLog])
async def get_logs(limit: int = Query(50, ge=1, le=200)):
    docs = await db.sync_logs.find({}, {"_id": 0}).sort("created_at", -1).limit(limit).to_list(limit)
    return [SyncLog(**d) for d in docs]


# -- Dashboard --
@api_router.get("/dashboard/stats")
async def dashboard_stats():
    total_products = await db.products.count_documents({})
    published = await db.products.count_documents({"published": True})
    out_of_stock = await db.products.count_documents({"quantity": 0})
    sources = await db.csv_sources.count_documents({})
    listings_active = await db.listings.count_documents({"status": "ACTIVE"})
    last_log = await db.sync_logs.find_one({"kind": {"$in": ["stock_sync", "cron"]}}, {"_id": 0}, sort=[("created_at", -1)])
    return {
        "total_products": total_products,
        "published": published,
        "out_of_stock": out_of_stock,
        "sources": sources,
        "listings_active": listings_active,
        "last_sync_at": last_log.get("created_at") if last_log else None,
        "mode": "MOCK",
    }


# -- Cron endpoint --
def _verify_bearer(auth: Optional[str]) -> None:
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=500, detail="Server not configured")
    if not auth or not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    token = auth.split(" ", 1)[1].strip()
    if not pysecrets.compare_digest(token, WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Unauthorized")


@api_router.post("/cron/sync-stock")
async def cron_sync_stock(
    background: BackgroundTasks,
    authorization: Optional[str] = Header(default=None),
    x_webhook_id: Optional[str] = Header(default=None),
):
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    _verify_bearer(authorization)
    run_id = x_webhook_id or str(uuid.uuid4())
    # idempotency: skip if run_id already handled
    existing = await db.sync_logs.find_one({"details.run_id": run_id, "kind": "cron"}, {"_id": 0})
    if existing:
        return {"accepted": True, "duplicate": True, "run_id": run_id}
    await log_event("cron", "info", "Cron ricevuto - hourly stock sync", {"run_id": run_id})
    background.add_task(_sync_all_stock)
    return {"accepted": True, "run_id": run_id}


# -- Mount & middleware --
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    app.state.index_task = asyncio.create_task(ensure_indexes())


@app.on_event("shutdown")
async def on_shutdown():
    app.state.index_task.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.index_task
    client.close()
