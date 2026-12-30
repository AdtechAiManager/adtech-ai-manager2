"""Half-hourly Power Tech stock only. No listing creation, pricing or fallback to stale imports."""
import asyncio
import csv
import io
import logging
import os
import re
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import time
from urllib.parse import urlsplit

import httpx
from pymongo import UpdateOne
from pymongo.errors import DuplicateKeyError

import active_ebay
import stock_review
import ebay

HOST = "csv.powertechstore.com"
JOB = "powertech-stock"
MAX_BYTES = 48 * 1024 * 1024
# Curated exceptions for this store. An identity check is still required on every run.
EXCLUDED_ITEMS = {"257807169499", "257903790017", "257903797615", "257851396607"}
PACKS = {"257913130492": ("47934", 5), "257913130494": ("18858", 10), "257909722414": ("19016", 3)}
CHECK_GTIN = {"44790", "35322", "46949", "42153", "38565", "49451", "43925", "18058"}
DISABLED_LABELS = {"10876-X5", "12773-X5", "29907-X5", "32477-X5", "40175-X3", "41205-X5"}
CAPS = {"50872": 4, "50659": 1}
LABEL = re.compile(r"(?:PT[-_ ]?)?(\d{5})(?:[-_]X([1-9]\d?))?", re.I)
BUNDLE = re.compile(r"\b(?:lott[oi]|kit da|set da|stock di|confezione da|multipack)\b|\b\d+\s*(?:pezzi|pz)\b", re.I)


class StopSync(Exception):
    """Only non-sensitive, user-facing messages are allowed."""


def now():
    return datetime.now(timezone.utc).isoformat()


def pt_url(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.hostname == HOST and u.port in (None, 443)
                and u.username is None and u.password is None and not u.fragment)
    except (ValueError, TypeError):
        return False


async def select_source(db):
    sources = [s async for s in db.csv_sources.find(
        {"kind": {"$ne": "upload"}}, {"id": 1, "url": 1, "row_count": 1})
        if pt_url(s.get("url") or "")]
    explicit = os.environ.get("POWERTECH_SOURCE_ID")
    if explicit:
        sources = [s for s in sources if s.get("id") == explicit]
    if len(sources) > 1:
        configured = os.environ.get("POWERTECH_CSV_URL", "")
        same = [s for s in sources if s.get("url") == configured]
        if len(same) == 1:
            return same[0]
        raise StopSync("Più fonti Power Tech. Selezionare quella corretta con POWERTECH_SOURCE_ID.")
    if sources:
        return sources[0]
    private_url = os.environ.get("POWERTECH_CSV_URL", "")
    if not explicit and pt_url(private_url):
        return {"id": "powertech-env", "url": private_url}
    raise StopSync("Serve la fonte CSV remota di Power Tech in Fonti CSV, non un file caricato.")


async def download(url):
    if not pt_url(url):
        raise StopSync("Origine del CSV Power Tech non valida.")
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        async with client.stream("GET", url, headers={"Cache-Control": "no-cache"}) as resp:
            if resp.status_code != 200:
                raise StopSync(f"Power Tech non disponibile (HTTP {resp.status_code}).")
            if "last-modified" in resp.headers:
                stamp = parsedate_to_datetime(resp.headers["last-modified"]).timestamp()
                if time() - stamp > 7200 or stamp > time() + 300:
                    raise StopSync("Il file Power Tech ha una data non valida o risale a oltre 2 ore fa.")
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    raise StopSync("File Power Tech troppo grande. Controllare il formato.")
    try:
        return buf.decode("utf-8-sig")
    except UnicodeDecodeError:
        return buf.decode("cp1252")


def gtin(value):
    raw = str(value or "").strip().lstrip("'")
    if re.fullmatch(r"(?:\d{8}|\d{12,14})", raw) and int(raw):
        return raw.zfill(14)
    return ""


def parse_feed(content, previous=0):
    """Read the real PT format, including decimal-comma integers and quoted EANs."""
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff"), newline=""), delimiter="|", strict=True)
    fields = [k.strip() for k in next(reader, [])]
    required = {"CodArticolo", "Giacenza", "EAN", "Nome_Articolo"}
    if not required.issubset(fields) or len(set(fields)) != len(fields):
        raise StopSync("Intestazioni del CSV Power Tech mancanti o duplicate.")
    rows, seen, bad = {}, set(), set()
    for cells in reader:
        if not cells or not any(c.strip() for c in cells):
            continue
        if len(cells) != len(fields):
            raise StopSync("Riga incompleta nel file Power Tech.")
        data = dict(zip(fields, cells))
        sku = data["CodArticolo"].strip().lstrip("'")
        qty = data["Giacenza"].strip()
        if (not sku or sku in seen or not re.fullmatch(r"-?\d{1,8}(?:[.,]0+)?", qty)
                or not data["Nome_Articolo"].strip()):
            bad.add(sku)
            rows.pop(sku, None)
        else:
            rows[sku] = {"stock": max(0, int(re.split("[.,]", qty)[0])), "ean": gtin(data["EAN"]),
                         "weight": data.get("Peso","").strip(),
                         "name": data["Nome_Articolo"].strip(), "mpn": data.get("CodiceProduttore", "").strip()}
        seen.add(sku)
    if not rows or len(rows) < previous * 0.8 or not any(r["stock"] for r in rows.values()):
        raise StopSync("File Power Tech vuoto, incompleto o interamente a zero. Aggiornamento sospeso.")
    return rows, len(bad)


def plan(rows, active, products, linked):
    """Require one seller SKU per PT code or a pre-existing, verified PT item link."""
    by_id = {p["id"]: p for p in products}
    by_sku = {p["sku"]: p for p in products}
    links = {str(l["ebay_item_id"]): by_id.get(l["product_id"]) for l in linked}
    ids = Counter(str(it.get("item_id", "")) for it in active)
    candidate_counts = Counter(m[1] for it in active
                               if (m := LABEL.fullmatch((it.get("sku") or "").strip())))
    grouped, ignored = defaultdict(list), Counter()
    for item in active:
        if item.get("discovery_error"):
            continue
        item_id = str(item.get("item_id") or "")
        label = (item.get("sku") or "").strip()
        title = item.get("title") or ""
        if item_id in EXCLUDED_ITEMS or label.upper() in DISABLED_LABELS or re.search(r"\brealme\b", title, re.I):
            ignored["esclusa"] += 1
            continue
        if item_id in links and not links[item_id]:
            ignored["altro_fornitore"] += 1
            continue
        match = LABEL.fullmatch(label)
        linked_product = links.get(item_id)
        if item_id == "257688362295" and not match and "fire tv" in title.lower():
            sku, units = "50659", 1
        elif match:
            sku, units = match[1], int(match[2] or 1)
            if item_id in PACKS:
                known, count = PACKS[item_id]
                if known != sku or (match[2] and units != count):
                    ignored["lotto_incoerente"] += 1
                    continue
                units = count
        elif not label and linked_product:
            sku, units = linked_product["sku"], 1
        else:
            ignored["sku_non_identificato"] += 1
            continue
        ref = rows.get(sku)
        if not ref:
            ignored["assente_nel_csv"] += 1
            continue
        if not item_id.isdigit() or ids[item_id] != 1:
            ignored["tipo_non_gestibile"] += 1
            continue
        if linked_product and linked_product["sku"] != sku:
            ignored["collegamento_incoerente"] += 1
            continue
        current = item.get("quantity")
        if type(current) is not int or current < 0:
            ignored["quantita_non_valida"] += 1
            continue
        product = by_sku.get(sku, {})
        codes = {c for c in (gtin(item.get("ean")), gtin(product.get("ean")), ref["ean"]) if c}
        validated = None
        if item_id in stock_review.BY_ID:
            validated = stock_review.review(item, sku, ref, units, codes)
            if not validated:
                ignored["dettagli_da_verificare"] += 1
                continue
            item = {**item, **validated}
        if item.get("blocked_reason"):
            ignored["tipo_non_gestibile"] += 1
            continue
        if not validated and sku in CHECK_GTIN and (not ref["ean"] or ref["ean"] != gtin(item.get("ean"))):
            ignored["ean_da_verificare"] += 1
            continue
        if item_id == "257688362295" and (sku != "50659" or ref["ean"] != gtin("840414634510")):
            ignored["identita_da_verificare"] += 1
            continue
        if not validated and len(codes) > 1:
            ignored["ean_diverso"] += 1
            continue
        # A manufacturer's retail pack is one PT unit. Extra seller bundles require a SKU suffix.
        if units == 1 and BUNDLE.search(title) and not BUNDLE.search(ref["name"]):
            ignored["lotto_incerto"] += 1
            continue
        if units > 1:
            val = re.search(r"\b(?:lotto|kit|set)\s+(?:da\s+)?(\d+)\b", title, re.I)
            if val and int(val[1]) != units:
                ignored["lotto_incoerente"] += 1
                continue
        cap = CAPS.get(sku, 5)
        if ref["mpn"].upper() == "B0DJGCX6Q2" or "B0DJGCX6Q2" in ref["name"].upper():
            cap = 1
        target = min(cap, ref["stock"] // units)
        if item.get("hold"):
            # Never reactivate an item with unresolved shipping or specification data.
            target = 0
        grouped[sku].append({**item, "item_id": item_id, "supplier_sku": sku, "target": target})

    matches = []
    for sku, group in grouped.items():
        if sku in active_ebay.PAIRS:
            primary, secondary = active_ebay.PAIRS[sku]
            indexed = {r["item_id"]: r for r in group}
            if (candidate_counts[sku] != 2 or len(group) != 2 or set(indexed) != {primary, secondary}
                    or not all(r.get("reviewed") and r["sku"] == sku for r in group)):
                ignored["coppia_da_verificare"] += len(group)
                continue
            indexed[secondary].update(target=0, standby=True)
            for record in group:
                record.update(pair_primary=primary, pair_secondary_zero=indexed[secondary]["quantity"] == 0)
            matches.extend(group)
        elif len(group) > 1:
            ignored["duplicata"] += len(group)
        else:
            matches.extend(group)
    return matches, dict(ignored)


def empty(message="", errors=0):
    return {"matched": 0, "changed": 0, "updated": 0, "skipped": 0, "errors": errors,
            "message": message, "changes": []}


async def check_missing_gtins(db, rows, active):
    """Only request the detail for historically conflicting products lacking a current GTIN."""
    candidates = []
    for item in active:
        key = LABEL.fullmatch((item.get("sku") or "").strip())
        if (key and key[1] in CHECK_GTIN and rows.get(key[1], {}).get("ean")
                and not item.get("ean") and not item.get("offer_id") and not item.get("blocked_reason")
                and item.get("item_id") not in EXCLUDED_ITEMS and item.get("item_id") not in stock_review.BY_ID):
            candidates.append(item)
    if candidates:
        await active_ebay.enrich_gtins(db, candidates)


async def snapshot(db):
    connection = await ebay.status(db)
    if not connection["configured"] or not connection["connected"]:
        raise StopSync("Collega l’account venditore eBay in produzione.")
    source = await select_source(db)
    state = await db.app_config.find_one({"_id": JOB}, {"rows": 1, "source_id": 1}) or {}
    previous = state.get("rows", 0) if state.get("source_id") == source["id"] else 0
    content = await download(source["url"])
    rows, bad = parse_feed(content, max(previous, int(source.get("row_count") or 0)))
    products = [p async for p in db.products.find({"source_id": source["id"]},
                {"_id": 0, "id": 1, "sku": 1, "quantity": 1, "ean": 1})]
    linked = [x async for x in db.listings.find({"mode": "live", "status": {"$ne": "ENDED"}},
              {"_id": 0, "ebay_item_id": 1, "product_id": 1})]
    def eligible(item):
        # Never request offers for unrelated Inventory SKUs. The classic list
        # still covers the whole shop, including the originally unlinked stock.
        key = LABEL.fullmatch((item.get("sku") or "").strip())
        product = item.get("product") or {}
        return bool((key and key[1] in rows)
                    or "fire tv" in (product.get("title") or "").lower()
                    or any(gtin(code) == gtin("840414634510") for code in product.get("ean") or []))

    active = await active_ebay.discover(db, eligible)
    stats = Counter()
    for row in active:
        if row.get("blocked_reason"):
            stats["blocked"] += 1
        match = LABEL.fullmatch((row.get("sku") or "").strip())
        if match and match[1] in rows:
            stats["pt_codes"] += 1
    print(f"powertech-check local_pt={len(products)} linked={len(linked)} "
          f"remote={source['id'] != 'powertech-env'} types={dict(stats)}", flush=True)
    await check_missing_gtins(db, rows, active)
    await stock_review.fetch_details(db, active)
    issues = [i["blocked_reason"] for i in active if i.get("discovery_error")]
    matched, skipped = plan(rows, active, products, linked)
    missing, other = stock_review.reconciliation(active, rows, matched, LABEL)
    print(f"pt-reconcile missing={len(missing)} outside={len(other)}", flush=True)
    reviewed = [r for r in matched if r.get("reviewed")]
    holds = [{"id":r["item_id"],"reason":r["hold"],"stock":rows[r["supplier_sku"]]["stock"]}
             for r in reviewed if r.get("hold")]
    standby = [r["item_id"] for r in reviewed if r.get("standby")]
    pending = sorted(set(missing) & set(stock_review.BY_ID))
    if pending:
        issues.append(f"{len(pending)} abbinamenti Power Tech richiedono verifica.")
    if any(entry["stock"] > 0 for entry in holds):
        issues.append("Riassortimento sospeso per dati prodotto o spedizione discordanti.")
    print("pt-validation", len(reviewed), "pending", pending, "standby", len(standby),
          "holds", [r["id"] for r in holds],
          "changes", [(r["item_id"], r["quantity"], r["target"]) for r in reviewed
                      if r["target"] != r["quantity"]], flush=True)
    changes = [r for r in matched if r["target"] != r["quantity"]]
    result = {**empty(), "reviewed":len(reviewed), "holds":holds, "standby":standby, "pending":pending,
              "unmatched_codes": len(missing), "other_matches": len(other), "rows": len(rows), "invalid_rows": bad, "source_id": source["id"],
              "matched": len(matched), "changed": len(changes), "skipped": sum(skipped.values()),
              "reasons": skipped, "errors": len(issues), "message": " ".join(issues),
              "changes": [{k: r[k] for k in ("item_id", "sku", "quantity", "target", "title")}
                          for r in changes]}
    if not result["matched"]:
        result["message"] = result["message"] or "Nessuna inserzione attiva abbinabile a Power Tech."
        result["errors"] = max(1, result["errors"])
    if bad:
        result["message"] += f" Righe CSV escluse per dati non validi o duplicati: {bad}."
    return result, connection, products, rows, matched, changes


async def apply_snapshot(db, result, connection, products, rows, matched, changes):
    if not result["matched"]:
        return
    if (await ebay.status(db)).get("connected_at") != connection.get("connected_at"):
        raise StopSync("Connessione eBay cambiata. Ripetere la verifica.")
    # Keep supplier stock separate from the capped number of sellable lots.
    ops = [UpdateOne({"id": p["id"], "source_id": result["source_id"], "sku": p["sku"]},
                     {"$set": {"quantity": rows[p["sku"]]["stock"], "updated_at": now()}})
           for p in products if p["sku"] in rows and p["quantity"] != rows[p["sku"]]["stock"]
           and (not gtin(p.get("ean")) or not rows[p["sku"]]["ean"]
                or gtin(p["ean"]) == rows[p["sku"]]["ean"])]
    if ops:
        await db.products.bulk_write(ops, ordered=False)
    failed = await active_ebay.update_quantities(db, changes) if changes else {}
    verification = [dict(r) for r in changes if r.get("reviewed") and r["item_id"] not in failed]
    if verification:
        try:
            await stock_review.fetch_details(db, verification, verify_quantity=True)
        except (ebay.EbayError, httpx.HTTPError):
            logging.warning("Power Tech: lettura di conferma non disponibile")
        for r in verification:
            if r.get("observed_quantity") != r["target"]:
                failed[r["item_id"]] = "Quantità da ricontrollare dopo la revisione."
    result["errors"] += len(failed)
    result["updated"] = len(changes) - len(failed)
    reviewed_changes = [r["item_id"] for r in changes if r.get("reviewed")]
    if reviewed_changes:
        print("pt-result confirmed", [k for k in reviewed_changes if k not in failed],
              "unconfirmed", [k for k in reviewed_changes if k in failed], flush=True)
    if failed:
        result["failures"] = failed
        result["message"] += " " + " ".join(dict.fromkeys(failed.values()))
    stamps = []
    for item in matched:
        item_id = item["item_id"]
        # The link is optional for listings published outside the manager.
        update = {"error": failed.get(item_id)}
        if item_id not in failed:
            update.update(quantity=item["target"], last_synced_at=now(),
                          status="ACTIVE" if item["target"] else "OUT_OF_STOCK")
        stamps.append(UpdateOne({"ebay_item_id": item_id, "mode": "live", "status": {"$ne": "ENDED"}},
                                {"$set": update}))
    if stamps:
        await db.listings.bulk_write(stamps, ordered=False)


async def execute(db, apply):
    try:
        async with asyncio.timeout(230):
            result, *inputs = await snapshot(db)
            if apply:
                await apply_snapshot(db, result, *inputs)
            return result
    except StopSync as exc:
        return empty(str(exc), 1)
    except (csv.Error, UnicodeError):
        return empty("CSV Power Tech illeggibile. Nessuna quantità inviata.", 1)
    except httpx.HTTPError:
        return empty("Connessione al fornitore o a eBay non riuscita. Ricontrollare le quantità.", 1)
    except ebay.EbayError:
        return empty("Accesso alle API eBay non riuscito. Verifica il collegamento del venditore.", 1)
    except TimeoutError:
        return empty("Tempo scaduto. Verificare su eBay eventuali aggiornamenti parziali.", 1)
    except Exception as exc:
        # Never log raw exceptions that could include supplier URLs or access tokens.
        logging.error("powertech-stock failure class=%s", type(exc).__name__)
        return empty("Sincronizzazione incompleta. Ricontrollare le quantità su eBay.", 1)


async def get_status(db):
    doc = await db.app_config.find_one({"_id": JOB}) or {}
    status = {k: doc.get(k) for k in ("last_run", "last_ok", "last_status", "summary", "last_scheduled")}
    if status["last_status"] == "running" and doc.get("lease", 0) <= time():
        status.update(last_status="error", summary=empty("Ultima esecuzione interrotta.", 1))
    return {**status, "interval_minutes": 30}


async def preflight_after_failure(db):
    """Check mappings once after changing verification rules or deploying a fix for a failed run."""
    release = os.getenv("VERCEL_GIT_COMMIT_SHA")
    if not release or os.getenv("VERCEL_ENV") != "production":
        return
    try:
        async with asyncio.timeout(60):
            claimed = await db.app_config.update_one(
                {"_id": JOB, "$or": [{"last_status": {"$in": ["error", "warning"]}},
                                      {"review_version": {"$ne": 2}, "last_status": "success"}],
                 "preflight_sha": {"$ne": release}, "lease": {"$lte": time()}},
                {"$set": {"preflight_sha": release, "review_version": 2}})
            if not claimed.modified_count:
                return
            print("powertech-check preflight", flush=True)
            async with httpx.AsyncClient(timeout=10) as client:
                try:
                    token = await ebay._access_token(db)
                    req = active_ebay._xml("GetUserPreferences", ShowOutOfStockControlPreference="true")
                    pref = await active_ebay._trade(client, token, req)
                    print("powertech-check zero_enabled", pref.findtext("OutOfStockControlPreference") == "true", flush=True)
                except Exception as exc:
                    print("powertech-check preferences", type(exc).__name__, flush=True)
            result = await execute(db, False)
            print("powertech-check", {k: result[k] for k in ("matched", "changed", "skipped",
                  "rows", "errors", "reasons", "message") if k in result}, flush=True)
    except Exception as exc:
        print("powertech-check unavailable", type(exc).__name__, flush=True)


async def run(db, log_event, *, scheduled=False):
    """Atomic lock and half-hour deduplication across concurrent serverless instances."""
    start = time()
    slot = int(start // 1800)
    run_id = uuid.uuid4().hex
    guard = {"_id": JOB, "$or": [{"lease": {"$exists": False}}, {"lease": {"$lte": start}}]}
    if scheduled:
        guard["slot"] = {"$ne": slot}
    stamp = now()
    update = {"key": JOB, "lease": start + 300, "owner": run_id, "last_run": stamp,
              "last_status": "running", "summary": empty()}
    if scheduled:
        update.update(slot=slot, last_scheduled=stamp)
    try:
        await db.app_config.update_one(guard, {"$set": update}, upsert=True)
    except DuplicateKeyError:
        return {**empty("Esecuzione già in corso o intervallo già elaborato."), "duplicate": True}
    result = await execute(db, True)
    if result["errors"]:
        state = "warning" if result["matched"] and (result["updated"] or not result["changed"]) else "error"
    else:
        state = "warning" if result.get("invalid_rows") else "success"
    message = (f"Power Tech · {result['matched']} abbinate, {result['updated']} aggiornate, "
               f"{result['skipped']} escluse, {result['errors']} errori. {result['message']}").strip()
    summary = {k: v for k, v in result.items() if k not in ("changes", "failures", "source_id")}
    final = {"last_status": state, "summary": summary, "lease": 0}
    if result.get("rows"):
        final.update(rows=result["rows"], source_id=result["source_id"])
    if not result["errors"]:
        final.update(last_ok=now())
    await db.app_config.update_one({"_id": JOB, "owner": run_id}, {"$set": final})
    await log_event("cron" if scheduled else "stock_sync", state, message,
                    {**result, "run_id": run_id, "job": JOB})
    print(f"powertech-stock {state} {message} Righe={result.get('rows', 0)} "
          f"Esclusioni={result.get('reasons', {})}", flush=True)
    return result
