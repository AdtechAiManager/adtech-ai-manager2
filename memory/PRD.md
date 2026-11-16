# PRD — Integrazione eBay CSV Sync

## Problem Statement (originale IT)
"Costruiscimi un integrazione per marketplace e bay, dove posso prendere file csv da fornitore, leggere i dati e condividere inserzioni su e bay e leggere lo stock in tempo reale dal csv stesso"

## User Choices
- eBay: modalità MOCK (nessuna chiamata API reale)
- Fonte CSV: URL remoto
- Sincronizzazione stock: ogni ora (cron Emergent)
- Mapping colonne CSV ↔ campi eBay: flessibile (dropdown per ogni campo)
- Workflow: l'utente seleziona prodotti dal catalogo, il sistema pubblica e mantiene lo stock sincronizzato

## Architettura
- **Backend** FastAPI + MongoDB (motor)
  - CSV sources, Products, Listings (mock), SyncLogs
  - Cron webhook `/api/cron/sync-stock` protetto da `WEBHOOK_CRON_SECRET` (Bearer)
  - Endpoint `/api/sample-csv` fornisce un CSV demo IT (12 prodotti alimentari)
- **Frontend** React + Tailwind + shadcn/ui, Work Sans / IBM Plex Sans
  - Pagine: Dashboard, Fonti CSV, Mapping, Catalogo, Inserzioni eBay, Log sync
- **Cron**: `.emergent/crons.yml` → `0 * * * *` (ogni ora)

## Implementato (16/11/2026)
- CRUD fonti CSV + fetch remoto con auto-detect separatore (; o ,)
- Mapping flessibile con auto-rilevamento colonne (SKU, title, price, qty, desc, image, cat)
- Preview CSV live con headers + righe campione
- Importazione prodotti con normalizzazione prezzi IT (virgola decimale, €)
- Catalogo con filtro ricerca + selezione bulk + pubblicazione mock (EB-XXXXX item IDs)
- Inserzioni con stati ACTIVE / OUT_OF_STOCK / ENDED
- Sync stock automatico: aggiorna stock/prezzo delle inserzioni già pubblicate quando il CSV cambia
- Cron orario con idempotenza via `X-Webhook-Id`/`run_id`
- Log centralizzato per fetch/publish/stock_sync/cron

## Backlog (post-MVP)
- P1: upload CSV manuale (oltre a URL)
- P1: integrazione eBay reale (OAuth + Trading/Sell API)
- P2: gestione varianti (taglia/colore)
- P2: regole di pricing (markup %, arrotondamento)
- P2: export/report CSV delle vendite
