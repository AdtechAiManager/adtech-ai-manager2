import asyncio
import csv
import io
import logging
import math
import os
import re
import secrets as pysecrets
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse, RedirectResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.middleware.cors import CORSMiddleware

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

import ebay  # noqa: E402  (reads env after load_dotenv)
import ebay_catalog_update  # noqa: E402
import notifier  # noqa: E402
from active_listings import build_active_listings_router  # noqa: E402
from catalog_matches import check_products, current_snapshot_identity  # noqa: E402
from catalog_reconciliation import build_catalog_reconciliation_router  # noqa: E402
from auth import build_auth  # noqa: E402
from bulk_publication import PublicationCheckFailed, build_bulk_publication  # noqa: E402
from fresh_rows import fresh_products  # noqa: E402
from listing_draft import listing_product, prepare_listing  # noqa: E402
from location_management import build_location_management_router  # noqa: E402

APP_URL = os.environ.get("APP_PUBLIC_URL", "")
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
        IndexModel([("sku", ASCENDING)], name="sku"),
    ],
    "listings": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("product_id", ASCENDING)], name="product_id", unique=True),
    ],
    "sync_logs": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("created_at", DESCENDING)], name="created_desc"),
    ],
    "ebay_tokens": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "ebay_active_rows": [
        IndexModel([("batch_id", ASCENDING), ("item.listing_id", ASCENDING)], name="batch_listing"),
        IndexModel([("staged_at", ASCENDING)], name="staged_at"),
        IndexModel([("expires_at", ASCENDING)], name="retired_batches", expireAfterSeconds=0),
    ],
    "ebay_states": [IndexModel([("state", ASCENDING)], name="state", unique=True)],
    "app_config": [IndexModel([("key", ASCENDING)], name="key", unique=True)],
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
public_router = APIRouter(prefix="/api")
auth_router, require_user, seed_admin = build_auth(db)
api_router.dependencies.append(Depends(require_user))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


# -- Models --
class CsvSourceCreate(BaseModel):
    name: str
    url: str


ROUNDING_MODES = {"none", ".90", ".99", "integer"}


class PricingRule(BaseModel):
    markup_pct: float = Field(0.0, ge=-90, le=1000)
    rounding: str = ".90"


class ColumnMapping(BaseModel):
    sku: Optional[str] = None
    title: Optional[str] = None
    price: Optional[str] = None
    quantity: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    category: Optional[str] = None
    brand: Optional[str] = None
    mpn: Optional[str] = None
    ean: Optional[str] = None


class AspectRule(BaseModel):
    column: Optional[str] = None
    value: Optional[str] = None


class CategoryChoice(BaseModel):
    id: str = Field(pattern=r"^\d{1,12}$")
    name: str = Field(default="", max_length=200)


class CategoryMapIn(BaseModel):
    category_map: Dict[str, CategoryChoice] = Field(default_factory=dict)


class AspectMappingIn(BaseModel):
    ebay_category_id: str = ""
    aspect_mapping: Dict[str, AspectRule] = Field(default_factory=dict)


class CsvSource(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    kind: str = "url"  # url | upload
    url: str = ""
    file_name: Optional[str] = None
    markup_pct: float = 0.0
    rounding: str = ".90"
    ebay_category_id: str = ""
    aspect_mapping: Dict[str, AspectRule] = Field(default_factory=dict)
    category_map: Dict[str, CategoryChoice] = Field(default_factory=dict)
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
    sku_generated: Optional[bool] = None
    title: str
    cost_price: float = 0.0
    price: float = 0.0
    quantity: int = 0
    description: str = ""
    image: str = ""
    category: str = ""
    ebay_category_id: str = ""
    ebay_category_name: str = ""
    brand: str = ""
    mpn: str = ""
    ean: str = ""
    aspects: Dict[str, List[str]] = Field(default_factory=dict)
    extra_aspects: Dict[str, List[str]] = Field(default_factory=dict)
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
    status: str = "ACTIVE"  # ACTIVE | OUT_OF_STOCK | ENDED | ERROR
    mode: str = "mock"  # mock | live
    offer_id: Optional[str] = None
    error: Optional[str] = None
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


async def source_text(doc: dict) -> str:
    if doc.get("kind") == "upload":
        file_doc = await db.csv_files.find_one({"source_id": doc["id"]}, {"_id": 0})
        if not file_doc:
            raise HTTPException(400, "Nessun file caricato per questa fonte")
        return file_doc["text"]
    return await fetch_csv_text(doc["url"])


def decode_upload(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise HTTPException(400, "Codifica file non supportata")


def apply_pricing(cost: float, markup_pct: float, rounding: str) -> float:
    price = round(cost * (1 + markup_pct / 100), 6)
    if price <= 0:
        return 0.0
    if rounding == ".90":
        base = math.floor(price)
        price = base + 0.90 if price <= base + 0.90 else base + 1.90
    elif rounding == ".99":
        base = math.floor(price)
        price = base + 0.99 if price <= base + 0.99 else base + 1.99
    elif rounding == "integer":
        price = math.ceil(price)
    return round(price, 2)


CSV_DELIMITERS = (";", ",", "\t", "|")


def detect_delimiter(text: str) -> str:
    # the header line has no free text, so the most frequent candidate there is the separator
    header = text.lstrip("\ufeff").split("\n", 1)[0]
    best = max(CSV_DELIMITERS, key=header.count)
    return best if header.count(best) > 0 else ","


def parse_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text), delimiter=detect_delimiter(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    rows = []
    for row in reader:
        # extra fields land under key None as a list; missing fields have value None
        rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None and not isinstance(v, list)})
    return headers, rows


def _ebay_category_for(src: "CsvSource", supplier_category: str) -> str:
    choice = src.category_map.get(supplier_category)
    return choice.id if choice else src.ebay_category_id


def apply_mapping(row: dict, src: "CsvSource", idx: int) -> dict:
    mapping = src.mapping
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

    aspects: Dict[str, List[str]] = {}
    for name, rule in src.aspect_mapping.items():
        val = (row.get(rule.column, "") if rule.column else "") or (rule.value or "")
        if val.strip():
            aspects[name] = [val.strip()[:65]]
    brand, mpn = g(mapping.brand), g(mapping.mpn)
    ean = re.sub(r"\D", "", g(mapping.ean))  # supplier exports often prefix EANs with ' to keep leading zeros
    # eBay asks for these on almost every category: fill them from the CSV unless mapped explicitly
    if brand and "Marca" not in aspects:
        aspects["Marca"] = [brand[:65]]
    if mpn and "MPN" not in aspects:
        aspects["MPN"] = [mpn[:65]]

    return {
        "sku": g(mapping.sku) or f"SKU-{idx+1:05d}",
        "sku_generated": not bool(g(mapping.sku)),
        "title": g(mapping.title) or f"Prodotto {idx+1}",
        "cost_price": to_float(g(mapping.price)),
        "price": apply_pricing(to_float(g(mapping.price)), src.markup_pct, src.rounding),
        "quantity": to_int(g(mapping.quantity)),
        "description": g(mapping.description),
        "image": img,
        "category": g(mapping.category),
        "ebay_category_id": _ebay_category_for(src, g(mapping.category)),
        "brand": brand,
        "mpn": mpn,
        "ean": ean,
        "aspects": aspects,
    }


# -- Routes: Health --
@public_router.get("/")
async def root():
    return {"message": "eBay CSV Sync API", "mode": "LIVE" if ebay.is_configured() else "MOCK"}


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


@public_router.get("/sample-csv")
async def sample_csv():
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


MAX_UPLOAD_BYTES = 20 * 1024 * 1024


async def _store_upload(source_id: str, file: UploadFile) -> str:
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File troppo grande (max 20MB)")
    if not raw.strip():
        raise HTTPException(400, "File vuoto")
    text = decode_upload(raw)
    headers, _ = parse_csv(text)
    if not headers:
        raise HTTPException(400, "CSV senza intestazioni")
    await db.csv_files.update_one(
        {"source_id": source_id},
        {"$set": {"source_id": source_id, "text": text, "uploaded_at": now_iso()}},
        upsert=True,
    )
    return text


@api_router.post("/csv-sources/upload", response_model=CsvSource)
async def create_upload_source(name: str = Form(...), file: UploadFile = File(...)):
    src = CsvSource(name=name, kind="upload", file_name=file.filename)
    await _store_upload(src.id, file)
    await db.csv_sources.insert_one(src.model_dump())
    await log_event("fetch", "info", f"Fonte CSV caricata: {src.name} ({file.filename})", {"source_id": src.id})
    return src


@api_router.post("/csv-sources/{source_id}/upload", response_model=CsvSource)
async def replace_upload(source_id: str, file: UploadFile = File(...)):
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    if doc.get("kind") != "upload":
        raise HTTPException(400, "Questa fonte usa un URL, non un file")
    await _store_upload(source_id, file)
    await db.csv_sources.update_one({"id": source_id}, {"$set": {"file_name": file.filename}})
    await log_event("fetch", "info", f"Nuovo file caricato: {file.filename}", {"source_id": source_id})
    return CsvSource(**{**doc, "file_name": file.filename})


@api_router.post("/csv-sources/{source_id}/pricing", response_model=CsvSource)
async def set_pricing(source_id: str, rule: PricingRule):
    if rule.rounding not in ROUNDING_MODES:
        raise HTTPException(400, "Arrotondamento non valido")
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    await db.csv_sources.update_one({"id": source_id}, {"$set": rule.model_dump()})
    async for p in db.products.find({"source_id": source_id}, {"_id": 0, "id": 1, "cost_price": 1}):
        new_price = apply_pricing(p.get("cost_price", 0.0), rule.markup_pct, rule.rounding)
        await db.products.update_one({"id": p["id"]}, {"$set": {"price": new_price, "updated_at": now_iso()}})
    await log_event("fetch", "info", f"Regola prezzo aggiornata: +{rule.markup_pct}% / {rule.rounding}", {"source_id": source_id})
    return CsvSource(**{**doc, **rule.model_dump()})


@api_router.get("/pricing/preview")
async def pricing_preview(cost: float, markup_pct: float = 0.0, rounding: str = ".90"):
    if rounding not in ROUNDING_MODES:
        raise HTTPException(400, "Arrotondamento non valido")
    return {"price": apply_pricing(cost, markup_pct, rounding)}


@api_router.delete("/csv-sources/{source_id}")
async def delete_source(source_id: str):
    await db.csv_sources.delete_one({"id": source_id})
    await db.csv_files.delete_one({"source_id": source_id})
    product_ids = [p["id"] async for p in db.products.find({"source_id": source_id}, {"_id": 0, "id": 1})]
    await db.listings.delete_many({"product_id": {"$in": product_ids}, "mode": {"$ne": "live"}})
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
        text = await source_text(doc)
    except HTTPException:
        raise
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
    missing_map = [f for f in ("sku", "title", "price", "quantity") if not getattr(src.mapping, f)]
    if missing_map:
        raise HTTPException(400, f"Configura il mapping prima di importare: mancano {', '.join(missing_map)} (Fonti CSV \u2192 Mapping)")
    text = await source_text(doc)
    headers, rows = parse_csv(text)

    imported, updated = 0, 0
    went_oos: List[dict] = []
    for idx, row in enumerate(rows):
        mapped = apply_mapping(row, src, idx)
        existing = await db.products.find_one({"source_id": src.id, "sku": mapped["sku"]}, {"_id": 0})
        if existing:
            if existing.get("published") and existing.get("quantity", 0) > 0 and mapped["quantity"] == 0:
                went_oos.append({"sku": mapped["sku"], "title": mapped["title"], "source": src.name})
            upd = {**mapped, "updated_at": now_iso()}
            if not upd["ebay_category_id"]:
                # keep a category chosen automatically or by hand for this product
                upd.pop("ebay_category_id")
            await db.products.update_one({"id": existing["id"]}, {"$set": upd})
            updated += 1
        else:
            prod = Product(source_id=src.id, **mapped)
            await db.products.insert_one(prod.model_dump())
            imported += 1

    await db.csv_sources.update_one(
        {"id": src.id},
        {"$set": {"headers": headers, "last_fetched_at": now_iso(), "row_count": len(rows)}},
    )
    summary = {"imported": imported, "updated": updated, "rows": len(rows), "went_out_of_stock": len(went_oos)}
    await log_event("fetch", "success", f"Importato CSV: {src.name}", {"source_id": src.id, **summary})
    return {**summary, "_oos": went_oos}


async def get_alert_settings() -> dict:
    doc = await db.app_config.find_one({"key": "alerts"}, {"_id": 0})
    return {"enabled": True, **((doc or {}).get("value") or {})}


async def _notify_out_of_stock(items: List[dict]) -> None:
    if not items or not (await get_alert_settings())["enabled"]:
        return
    to = os.environ["ADMIN_EMAIL"].strip().lower()
    try:
        await notifier.send_out_of_stock_alert(to, items, APP_URL)
        await log_event("alert", "success", f"Email esauriti inviata a {to}: {len(items)} prodotti", {"skus": [i["sku"] for i in items[:50]]})
    except Exception as exc:
        await log_event("alert", "error", f"Email esauriti non inviata: {exc}")


@api_router.get("/alerts/settings")
async def alerts_settings():
    return {**(await get_alert_settings()), "recipient": os.environ["ADMIN_EMAIL"].strip().lower()}


class AlertSettingsIn(BaseModel):
    enabled: bool


@api_router.post("/alerts/settings")
async def save_alerts_settings(body: AlertSettingsIn):
    await db.app_config.update_one({"key": "alerts"}, {"$set": {"key": "alerts", "value": body.model_dump()}}, upsert=True)
    return await alerts_settings()


@api_router.post("/alerts/test")
async def alerts_test():
    last = await db.sync_logs.find_one({"kind": "alert", "details.test": True}, {"_id": 0}, sort=[("created_at", -1)])
    if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last["created_at"])).total_seconds() < 60:
        raise HTTPException(429, "Attendi un minuto prima di inviare un'altra email di prova")
    to = os.environ["ADMIN_EMAIL"].strip().lower()
    try:
        await notifier.send_test_alert(to, APP_URL)
    except Exception as exc:
        await log_event("alert", "error", f"Email di prova non inviata: {exc}", {"test": True})
        raise HTTPException(502, str(exc)) from exc
    await log_event("alert", "success", f"Email di prova inviata a {to}", {"test": True})
    return {"ok": True, "recipient": to}


@api_router.post("/csv-sources/{source_id}/fetch")
async def fetch_source(source_id: str):
    try:
        res = await _import_source(source_id)
    except HTTPException:
        raise
    except Exception as exc:
        await log_event("fetch", "error", f"Errore CSV: {exc}", {"source_id": source_id})
        raise HTTPException(400, str(exc)) from exc
    oos = res.pop("_oos")
    await _sync_listings()
    await _notify_out_of_stock(oos)
    return res


# -- Routes: Products --
@api_router.get("/products", response_model=List[Product])
async def list_products(source_id: Optional[str] = None, published: Optional[bool] = None):
    q: dict = {}
    if source_id:
        q["source_id"] = source_id
    if published is not None:
        q["published"] = published
    docs = await db.products.find(q, {"_id": 0, "csv_fields": 0, "manufacturer_url": 0}).sort("updated_at", -1).to_list(2000)
    return [Product(**d) for d in docs]


class BulkPublish(BaseModel):
    product_ids: List[str]


def _mock_ebay_item_id() -> str:
    return "EB-" + pysecrets.token_hex(5).upper()


EBAY_SETTINGS_FIELDS = ("merchant_location_key", "payment_policy_id", "fulfillment_policy_id", "return_policy_id")
SETTINGS_LABELS = {"merchant_location_key": "magazzino", "payment_policy_id": "policy pagamento",
                   "fulfillment_policy_id": "policy spedizione", "return_policy_id": "policy reso"}


class EbaySettings(BaseModel):
    merchant_location_key: str = ""
    payment_policy_id: str = ""
    fulfillment_policy_id: str = ""
    return_policy_id: str = ""
    category_id: str = ""
    condition: str = "NEW"


async def get_ebay_settings() -> dict:
    doc = await db.app_config.find_one({"key": "ebay_settings"}, {"_id": 0})
    return EbaySettings(**(doc or {}).get("value", {})).model_dump()


async def publish_mode() -> str:
    st = await ebay.status(db)
    return "live" if st["configured"] and st["connected"] else "mock"


def _stock_status(qty: int) -> str:
    return "ACTIVE" if qty > 0 else "OUT_OF_STOCK"


async def _auto_category(product: dict, settings: dict) -> dict:
    """Ask eBay for the best category from the product title when none is set; persists the choice."""
    if ebay.resolve_category(product, settings):
        return product
    suggestions = await ebay.best_categories(product["title"], product.get("brand", ""))
    if not suggestions:
        return product
    best = suggestions[0]
    upd = {"ebay_category_id": best["id"], "ebay_category_name": best["name"]}
    await db.products.update_one({"id": product["id"]}, {"$set": upd})
    return {**product, **upd, "_alternatives": suggestions}


async def _complete_aspects(product: dict, category_id: str) -> tuple[dict, list[dict]]:
    """Merge CSV aspects with per-product ones, auto-fill missing required ones from the title.
    Returns (product with merged aspects, missing required aspects with allowed values)."""
    extra = dict(product.get("extra_aspects") or {})
    merged = {**(product.get("aspects") or {}), **extra}
    missing = []
    changed = False
    for a in await ebay.aspects_cached(category_id):
        if not a["required"] or merged.get(a["name"]):
            continue
        val = ebay.match_value_from_title(a["values"], product["title"])
        if val:
            extra[a["name"]] = [val]
            merged[a["name"]] = [val]
            changed = True
        else:
            missing.append({"name": a["name"], "values": a["values"][:100], "mode": a["mode"]})
    if changed:
        await db.products.update_one({"id": product["id"]}, {"$set": {"extra_aspects": extra}})
    return {**product, "extra_aspects": extra, "aspects": merged}, missing


class SuggestIn(BaseModel):
    product_ids: List[str] = Field(min_length=1, max_length=50)
    force: bool = False
    alternatives: bool = False


@api_router.post("/products/suggest-categories")
async def suggest_product_categories(body: SuggestIn):
    settings = await get_ebay_settings()
    out = []
    for pid in body.product_ids:
        prod = await db.products.find_one({"id": pid}, {"_id": 0})
        if not prod:
            continue
        try:
            if body.force:
                prod = {**prod, "ebay_category_id": "", "ebay_category_name": ""}
                if str(prod.get("category", "")).isdigit():
                    prod["category"] = ""
            prod = await _auto_category(prod, settings)
            if body.alternatives and not prod.get("_alternatives"):
                prod["_alternatives"] = await ebay.best_categories(prod["title"], prod.get("brand", ""))
            cat = ebay.resolve_category(prod, settings)
            missing = (await _complete_aspects(prod, cat))[1] if cat else []
            out.append({"id": pid, "ebay_category_id": cat, "ebay_category_name": prod.get("ebay_category_name", ""),
                        "alternatives": prod.get("_alternatives", []), "missing_aspects": [m["name"] for m in missing],
                        "missing_detail": missing})
        except ebay.EbayError as exc:
            out.append({"id": pid, "error": str(exc)[:300]})
    return out


class ProductCategoryIn(BaseModel):
    ebay_category_id: str = Field(pattern=r"^\d{1,12}$")
    ebay_category_name: str = Field(default="", max_length=200)


@api_router.post("/products/{product_id}/category")
async def set_product_category(product_id: str, body: ProductCategoryIn):
    # title-derived values belong to the old category; they are re-derived for the new one
    res = await db.products.update_one({"id": product_id}, {"$set": {**body.model_dump(), "extra_aspects": {}}})
    if not res.matched_count:
        raise HTTPException(404, "Product not found")
    return {"ok": True, **body.model_dump()}


class ProductAspectsIn(BaseModel):
    aspects: Dict[str, str] = Field(max_length=30)


@api_router.post("/products/{product_id}/aspects")
async def set_product_aspects(product_id: str, body: ProductAspectsIn):
    prod = await db.products.find_one({"id": product_id}, {"_id": 0, "extra_aspects": 1})
    if prod is None:
        raise HTTPException(404, "Product not found")
    extra = dict(prod.get("extra_aspects") or {})
    for name, value in body.aspects.items():
        name, value = name.strip()[:65], value.strip()[:65]
        if not name:
            continue
        if value:
            extra[name] = [value]
        else:
            extra.pop(name, None)
    await db.products.update_one({"id": product_id}, {"$set": {"extra_aspects": extra}})
    return {"ok": True, "extra_aspects": extra}


async def _read_current_rows(products):
    return await fresh_products(products, db, source_text, CsvSource, detect_delimiter, apply_mapping)


async def _read_reconciliation_rows(products):
    return await fresh_products(products, db, source_text, CsvSource, detect_delimiter, apply_mapping, for_update=True)


async def _publish_one(product: dict, mode: str, settings: dict) -> Listing:
    existing = await db.listings.find_one({"product_id": product["id"]}, {"_id": 0})
    if mode == "live" and not product.get("_prepared") and not product.get("published"):
        rows, errors = await _read_current_rows([product])
        if errors:
            raise ebay.EbayError(errors[product["id"]])
        product = rows[product["id"]]
        product = listing_product(product, await prepare_listing(product, settings))
    base = {
        "title": product["title"],
        "sku": product["sku"],
        "price": product["price"],
        "quantity": product["quantity"],
        "status": _stock_status(product["quantity"]),
        "mode": mode,
        "error": None,
        "last_synced_at": now_iso(),
    }
    if mode == "live":
        img = product.get("image", "")
        if not img.startswith(("https://", "http://")) or img in MOCK_IMAGES:
            raise ebay.EbayError("Manca una foto reale del prodotto: in Mapping associa la colonna immagine del CSV (link https).")
        prev_offer = existing.get("offer_id") if existing and existing.get("mode") == "live" else None
        if not product.get("_prepared"):
            product = await _auto_category(product, settings)
            product, _ = await _complete_aspects(product, ebay.resolve_category(product, settings)) if ebay.resolve_category(product, settings) else (product, [])
        try:
            await ebay_catalog_update.check_publish_sku(
                db, product["sku"], ended_offer_id=prev_offer if (existing or {}).get("status") == "ENDED" else None,
            )
        except ebay.EbayError as exc:
            raise PublicationCheckFailed(str(exc)) from exc
        res = await ebay.publish(db, product, settings, prev_offer)
        base["offer_id"] = res["offer_id"]
        item_id = res.get("listing_id") or (existing or {}).get("ebay_item_id") or res["offer_id"]
    else:
        item_id = (existing or {}).get("ebay_item_id") if existing and existing.get("mode", "mock") == "mock" else _mock_ebay_item_id()
    base["ebay_item_id"] = item_id
    if existing:
        await db.listings.update_one({"product_id": product["id"]}, {"$set": base})
        listing = Listing(**{**existing, **base})
    else:
        listing = Listing(product_id=product["id"], **base)
        await db.listings.insert_one(listing.model_dump())
    await db.products.update_one({"id": product["id"]}, {"$set": {"published": True}})
    return listing


async def _mark_listing_error(product: dict, message: str) -> None:
    """Record a failed live publish so it shows in Inserzioni without touching a working listing."""
    existing = await db.listings.find_one({"product_id": product["id"]}, {"_id": 0})
    if existing and existing.get("mode") == "live" and existing.get("status") != "ERROR":
        await db.listings.update_one({"id": existing["id"]}, {"$set": {"error": message[:500], "last_synced_at": now_iso()}})
        return
    base = {"sku": product["sku"], "title": product["title"], "price": product["price"], "quantity": product["quantity"],
            "status": "ERROR", "mode": "live", "error": message[:500], "last_synced_at": now_iso()}
    if existing:
        await db.listings.update_one({"id": existing["id"]}, {"$set": base})
    else:
        await db.listings.insert_one(Listing(product_id=product["id"], ebay_item_id="—", **base).model_dump())


async def _publish_context() -> tuple[str, dict]:
    mode = await publish_mode()
    settings = await get_ebay_settings()
    if mode == "live":
        missing = [f for f in EBAY_SETTINGS_FIELDS if not settings.get(f)]
        if missing:
            raise HTTPException(400, f"Completa le impostazioni eBay prima di pubblicare (Collegamento eBay): manca {', '.join(SETTINGS_LABELS[m] for m in missing)}")
    return mode, settings


@api_router.post("/products/bulk-publish")
async def bulk_publish(payload: BulkPublish):
    mode, settings = await _publish_context()
    if mode == "live":
        outcome = await publish_checked(payload.product_ids)
        results = outcome["results"]
        item_ids = [r["item_id"] for r in results if r["status"] == "published"]
        failed = [r for r in results if r["status"] == "error"]
        rows = await db.products.find({"id": {"$in": [r["id"] for r in failed]}}, {"id": 1, "sku": 1}).to_list(None)
        skus = {row["id"]: row["sku"] for row in rows}
        return {
            "published": len(item_ids), "ebay_item_ids": item_ids, "mode": mode,
            "errors": [{"sku": skus.get(r["id"], ""), "error": r["reason"]} for r in failed],
            "skipped": [r for r in results if r["status"] == "skipped"],
        }
    published: List[str] = []
    errors: List[dict] = []
    for pid in payload.product_ids:
        prod = await db.products.find_one({"id": pid}, {"_id": 0})
        if not prod:
            continue
        try:
            listing = await _publish_one(prod, mode, settings)
            published.append(listing.ebay_item_id)
        except ebay.EbayError as exc:
            errors.append({"sku": prod["sku"], "error": str(exc)})
            await _mark_listing_error(prod, str(exc))
    label = "eBay LIVE" if mode == "live" else "eBay (MOCK)"
    await log_event(
        "publish",
        "error" if errors and not published else "success",
        f"Pubblicati {len(published)} prodotti su {label}" + (f", {len(errors)} errori" if errors else ""),
        {"items": published, "errors": errors, "mode": mode},
    )
    return {"published": len(published), "ebay_item_ids": published, "errors": errors, "mode": mode}


@api_router.post("/products/{product_id}/publish", response_model=Listing)
async def publish_one(product_id: str):
    prod = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not prod:
        raise HTTPException(404, "Product not found")
    mode, settings = await _publish_context()
    if mode == "live":
        outcome = await publish_checked([product_id], single=True)
        result = outcome["results"][0]
        if result["status"] != "published":
            raise HTTPException(409 if result["status"] == "skipped" else 502, result["reason"])
        return await db.listings.find_one({"product_id": product_id}, {"_id": 0})
    try:
        listing = await _publish_one(prod, mode, settings)
    except ebay.EbayError as exc:
        await _mark_listing_error(prod, str(exc))
        await log_event("publish", "error", f"Errore pubblicazione {prod['sku']}: {exc}", {"mode": mode})
        raise HTTPException(502, str(exc)) from exc
    await log_event("publish", "success", f"Pubblicato su eBay: {prod['title']}", {"ebay_item_id": listing.ebay_item_id, "mode": mode})
    return listing


@api_router.post("/products/{product_id}/unpublish")
async def unpublish(product_id: str):
    listing = await db.listings.find_one({"product_id": product_id}, {"_id": 0})
    if not listing:
        raise HTTPException(404, "Inserzione non trovata")
    if listing.get("status") == "ENDED":
        return {"ok": True}
    if listing.get("mode") == "live":
        if not listing.get("offer_id"):
            raise HTTPException(409, "Manca il riferimento dell'offerta eBay. Impossibile confermare la chiusura dell'inserzione.")
        try:
            await ebay.withdraw(db, listing["offer_id"])
        except ebay.EbayError as exc:
            raise HTTPException(502, str(exc)) from exc
    await db.listings.update_one({"product_id": product_id}, {"$set": {"status": "ENDED", "error": None, "last_synced_at": now_iso()}})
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
    totals = {"sources": 0, "imported": 0, "updated": 0, "rows": 0, "went_out_of_stock": 0}
    oos: List[dict] = []
    for s in sources:
        try:
            r = await _import_source(s["id"])
            oos.extend(r.pop("_oos"))
            totals["sources"] += 1
            totals["imported"] += r["imported"]
            totals["updated"] += r["updated"]
            totals["rows"] += r["rows"]
        except Exception as exc:
            await log_event("stock_sync", "error", f"Errore sync {s['name']}: {exc}", {"source_id": s["id"]})
    totals["went_out_of_stock"] = len(oos)
    totals.update(await _sync_listings())
    await log_event("stock_sync", "success", "Sync stock completato", totals)
    await _notify_out_of_stock(oos)
    return totals


async def _sync_listings() -> dict:
    """Align every non-ended listing with its product's current price/stock."""
    live_items: List[dict] = []
    mock_count = 0
    async for lst in db.listings.find({"status": {"$ne": "ENDED"}}, {"_id": 0}):
        prod = await db.products.find_one({"id": lst["product_id"]}, {"_id": 0})
        if not prod:
            continue
        if lst.get("mode") == "live":
            if not lst.get("offer_id"):
                continue
            live_items.append({"listing_id": lst["id"], "sku": prod["sku"], "offer_id": lst["offer_id"],
                               "quantity": prod["quantity"], "price": prod["price"]})
            continue
        await db.listings.update_one({"id": lst["id"], "status": {"$ne": "ENDED"}}, {"$set": {
            "price": prod["price"], "quantity": prod["quantity"],
            "status": _stock_status(prod["quantity"]), "last_synced_at": now_iso()}})
        mock_count += 1
    live_ok, live_err = 0, 0
    if live_items:
        try:
            res = await ebay.update_price_quantity(db, live_items)
            failed_skus = {r.get("sku") for r in res["responses"] if int(r.get("statusCode", 200)) >= 400}
        except ebay.EbayError as exc:
            failed_skus = {it["sku"] for it in live_items}
            await log_event("stock_sync", "error", f"Errore aggiornamento eBay: {exc}")
        for it in live_items:
            ok = it["sku"] not in failed_skus
            upd = {"last_synced_at": now_iso(), "error": None if ok else "Aggiornamento eBay fallito"}
            if ok:
                upd.update({"price": it["price"], "quantity": it["quantity"], "status": _stock_status(it["quantity"])})
                live_ok += 1
            else:
                live_err += 1
            await db.listings.update_one({"id": it["listing_id"], "status": {"$ne": "ENDED"}}, {"$set": upd})
    return {"listings_mock": mock_count, "listings_live": live_ok, "listings_live_errors": live_err}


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
        "mode": (await publish_mode()).upper(),
    }


# -- eBay OAuth & settings --
@api_router.get("/ebay/readiness")
async def ebay_readiness():
    st = await ebay.status(db)
    settings = await get_ebay_settings()
    missing_settings = [f for f in EBAY_SETTINGS_FIELDS if not settings.get(f)]
    sources = await db.csv_sources.find({}, {"_id": 0, "id": 1, "name": 1, "ebay_category_id": 1, "aspect_mapping": 1, "category_map": 1}).to_list(100)
    aspect_issues = []
    if st["configured"]:
        for s in sources:
            cats = list(dict.fromkeys([c["id"] for c in (s.get("category_map") or {}).values()] + [s.get("ebay_category_id") or settings.get("category_id") or ""]))
            cats = [c for c in cats if c]
            if not cats:
                continue  # categories are picked automatically per product from the title
            req: List[str] = []
            try:
                for c in cats[:15]:
                    req.extend(n for n in await ebay.required_aspects(c) if n not in req)
            except ebay.EbayError as exc:
                aspect_issues.append({"source_id": s["id"], "source": s["name"], "issue": str(exc)[:200]})
                continue
            rules = s.get("aspect_mapping") or {}
            miss = [n for n in req if not (rules.get(n, {}).get("column") or (rules.get(n, {}).get("value") or "").strip())]
            if miss:
                aspect_issues.append({"source_id": s["id"], "source": s["name"], "issue": f"Mancano: {', '.join(miss)}"})
    in_stock = await db.products.count_documents({"quantity": {"$gt": 0}})
    live = await db.listings.count_documents({"mode": "live", "status": {"$ne": "ENDED"}})
    last_err = await db.sync_logs.find_one({"kind": "publish", "status": "error", "details.mode": "live"}, {"_id": 0}, sort=[("created_at", -1)])
    steps = [
        {"key": "credentials", "done": st["configured"]},
        {"key": "connected", "done": st["connected"]},
        {"key": "settings", "done": not missing_settings, "missing": missing_settings},
        {"key": "aspects", "done": bool(sources) and not aspect_issues, "issues": aspect_issues},
        {"key": "products", "done": in_stock > 0, "count": in_stock},
        {"key": "first_listing", "done": live > 0, "count": live},
    ]
    return {"steps": steps, "last_error": last_err}


@api_router.get("/ebay/status")
async def ebay_status():
    return {**(await ebay.status(db)), "settings": await get_ebay_settings(), "mode": await publish_mode()}


@api_router.get("/ebay/connect")
async def ebay_connect():
    try:
        return {"url": await ebay.build_connect_url(db)}
    except ebay.EbayError as exc:
        raise HTTPException(400, str(exc)) from exc


@public_router.get("/ebay/callback")
async def ebay_callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    if error or not code or not state:
        await log_event("publish", "error", "Collegamento eBay annullato o rifiutato")
        return RedirectResponse("/ebay?status=denied")
    try:
        await ebay.handle_callback(db, code, state)
    except ebay.EbayError as exc:
        await log_event("publish", "error", f"Collegamento eBay fallito: {exc}")
        return RedirectResponse("/ebay?status=error")
    await log_event("publish", "success", "Account eBay collegato (Production)")
    return RedirectResponse("/ebay?status=connected")


@api_router.post("/ebay/disconnect")
async def ebay_disconnect():
    await ebay.disconnect(db)
    await log_event("publish", "info", "Account eBay scollegato")
    return {"ok": True}


@api_router.post("/ebay/settings")
async def ebay_save_settings(settings: EbaySettings):
    await db.app_config.update_one({"key": "ebay_settings"}, {"$set": {"key": "ebay_settings", "value": settings.model_dump()}}, upsert=True)
    return settings


@api_router.get("/ebay/policies")
async def ebay_policies():
    try:
        return await ebay.list_policies(db)
    except ebay.EbayError as exc:
        raise HTTPException(502, str(exc)) from exc


@api_router.post("/ebay/policies/opt-in")
async def ebay_policies_opt_in():
    try:
        await ebay.opt_in_business_policies(db)
    except ebay.EbayError as exc:
        await log_event("publish", "error", f"Attivazione policy aziendali fallita: {exc}", {"mode": "live"})
        raise HTTPException(502, str(exc)) from exc
    await log_event("publish", "success", "Richiesta attivazione policy aziendali inviata a eBay")
    return {"ok": True}


class LocationIn(BaseModel):
    key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,36}$")
    name: str = Field(min_length=1, max_length=100)
    addressLine1: str = Field(min_length=3, max_length=128)
    city: str = Field(min_length=2, max_length=64)
    postalCode: str = Field(pattern=r"^\d{5}$")
    stateOrProvince: str = Field(pattern=r"^[A-Za-z]{2}$")


@api_router.post("/ebay/locations")
async def ebay_create_location(body: LocationIn):
    address = {"addressLine1": body.addressLine1, "city": body.city, "postalCode": body.postalCode,
               "stateOrProvince": body.stateOrProvince.upper()}
    try:
        await ebay.create_location(db, body.key, body.name, address)
    except ebay.EbayError as exc:
        await log_event("publish", "error", f"Creazione magazzino fallita: {exc}", {"mode": "live"})
        raise HTTPException(502, str(exc)) from exc
    await log_event("publish", "success", f"Magazzino creato su eBay: {body.key}")
    return {"ok": True, "key": body.key}


@api_router.get("/ebay/categories/suggest")
async def ebay_category_suggest(q: str = Query(..., min_length=2, max_length=100)):
    try:
        return await ebay.suggest_categories(q)
    except ebay.EbayError as exc:
        raise HTTPException(502, str(exc)) from exc


@api_router.get("/ebay/aspects")
async def ebay_aspects(category_id: str = Query(..., pattern=r"^\d{1,12}$")):
    try:
        # Mapping only presents a short list of suggestions. The draft checks
        # every option, including conditional values and less common models.
        return [{**{k: v for k, v in a.items() if k != "dependencies"}, "values": a["values"][:300]}
                for a in await ebay.aspects_cached(category_id)]
    except ebay.EbayError as exc:
        raise HTTPException(502, str(exc)) from exc


@api_router.get("/csv-sources/{source_id}/categories")
async def source_categories(source_id: str):
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    pipeline = [
        {"$match": {"source_id": source_id}},
        {"$group": {"_id": "$category", "products": {"$sum": 1}, "in_stock": {"$sum": {"$cond": [{"$gt": ["$quantity", 0]}, 1, 0]}}}},
        {"$sort": {"in_stock": -1, "_id": 1}},
    ]
    cmap = doc.get("category_map") or {}
    rows = await db.products.aggregate(pipeline).to_list(1000)
    return [{"supplier_category": r["_id"] or "", "products": r["products"], "in_stock": r["in_stock"],
             "ebay": cmap.get(r["_id"] or "")} for r in rows]


@api_router.post("/csv-sources/{source_id}/category-map", response_model=CsvSource)
async def set_category_map(source_id: str, body: CategoryMapIn):
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    cmap = {k: v.model_dump() for k, v in body.category_map.items()}
    await db.csv_sources.update_one({"id": source_id}, {"$set": {"category_map": cmap}})
    # apply right away so a re-import isn't needed
    for supplier_cat, choice in cmap.items():
        await db.products.update_many({"source_id": source_id, "category": supplier_cat},
                                      {"$set": {"ebay_category_id": choice["id"], "ebay_category_name": choice.get("name", "")}})
    await log_event("fetch", "info", f"Categorie eBay aggiornate: {len(cmap)} categorie fornitore associate", {"source_id": source_id})
    return CsvSource(**{**doc, "category_map": cmap})


@api_router.post("/csv-sources/{source_id}/aspects", response_model=CsvSource)
async def set_aspects(source_id: str, body: AspectMappingIn):
    if body.ebay_category_id and not body.ebay_category_id.isdigit():
        raise HTTPException(400, "ID categoria non valido")
    doc = await db.csv_sources.find_one({"id": source_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Source not found")
    clean = {k: v.model_dump() for k, v in body.aspect_mapping.items() if k.strip() and (v.column or (v.value or "").strip())}
    upd = {"ebay_category_id": body.ebay_category_id, "aspect_mapping": clean}
    await db.csv_sources.update_one({"id": source_id}, {"$set": upd})
    await log_event("fetch", "info", f"Caratteristiche eBay salvate: {len(clean)} campi", {"source_id": source_id})
    return CsvSource(**{**doc, **upd})


# -- Cron endpoint --
def _verify_bearer(auth: Optional[str]) -> None:
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=500, detail="Server not configured")
    if not auth or not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    token = auth.split(" ", 1)[1].strip()
    if not pysecrets.compare_digest(token, WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Unauthorized")


@public_router.post("/cron/sync-stock")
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
api_router.include_router(build_active_listings_router(db))
api_router.include_router(build_catalog_reconciliation_router(db, _read_reconciliation_rows))
bulk_router, publish_checked = build_bulk_publication(
    db, _publish_context, _publish_one, _mark_listing_error, log_event, apply_pricing, MOCK_IMAGES, _read_current_rows,
    check_products=partial(check_products, db), current_snapshot_identity=partial(current_snapshot_identity, db),
)
api_router.include_router(bulk_router)
app.include_router(auth_router)
app.include_router(build_location_management_router(db, require_user))
app.include_router(public_router)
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
    await seed_admin()
    # backfill cost_price for products imported before pricing rules existed
    await db.products.update_many({"cost_price": {"$exists": False}}, [{"$set": {"cost_price": "$price"}}])


@app.on_event("shutdown")
async def on_shutdown():
    app.state.index_task.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.index_task
    client.close()
