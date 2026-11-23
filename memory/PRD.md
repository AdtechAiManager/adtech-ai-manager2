# PRD — Integrazione eBay CSV Sync

## Original problem statement
"Costruiscimi un integrazione per marketplace e bay, dove posso prendere file csv da fornitore, leggere i dati e condividere inserzioni su e bay e leggere lo stock in tempo reale dal csv stesso"

Follow-up (iter 2): "Upload Manuale: upload diretto di file CSV dal browser; eBay Reale: collega eBay vero con OAuth e API per pubblicare inserzioni live; Regole Prezzo: markup percentuale e arrotondamento automatico al prezzo CSV prima della pubblicazione"

## User choices
- Iter 1: eBay MOCK, CSV da URL remoto, sync ogni ora, mapping flessibile, l'utente sceglie i prodotti e il sistema pubblica + verifica stock
- Iter 2: eBay **Production** (EBAY_IT), OAuth consent in-app, regole prezzo **per fonte CSV**, arrotondamento predefinito **,90**

## Architecture
- Backend FastAPI + MongoDB: `server.py` (sources, products, listings, logs, pricing, cron, eBay routes), `ebay.py` (OAuth + Sell Inventory/Account API client, token cifrati con Fernet, chiave salvata in `app_config`)
- Collections: csv_sources, csv_files (testo dei CSV caricati), products (cost_price + price), listings (mode mock|live, offer_id), sync_logs, ebay_tokens, ebay_states, app_config (ebay_settings, chiave di cifratura)
- Frontend React + shadcn: Dashboard, Fonti CSV (URL/upload, prezzo), Mapping, Catalogo, Inserzioni, Log sync, Collegamento eBay
- Cron `.emergent/crons.yml` ogni ora → `/api/cron/sync-stock` (Bearer WEBHOOK_CRON_SECRET)
- Modalità: LIVE solo se EBAY_CLIENT_ID/EBAY_CLIENT_SECRET/EBAY_RUNAME sono presenti E l'account è collegato; altrimenti MOCK

## User personas
- Rivenditore eBay.it che rivende cataloghi di più fornitori e vuole stock/prezzi sempre allineati senza lavoro manuale

## Core requirements
- Import CSV (URL o file) con mapping colonne flessibile
- Selezione manuale prodotti → pubblicazione su eBay
- Stock e prezzo aggiornati automaticamente ogni ora dal CSV
- Prezzo di vendita = costo CSV + markup per fornitore, arrotondato

## Implemented
- 2026-11-16 (iter 1): fonti URL, mapping auto-rilevato, import con decimali IT, catalogo + pubblicazione bulk MOCK, inserzioni, log, dashboard, cron orario idempotente
- 2026-11-16 (iter 2): upload CSV dal browser (max 20MB, utf-8/cp1252) + ricaricamento nuova versione; regole prezzo per fonte (markup %, ,90/,99/intero/nessuno) con anteprima live e ricalcolo immediato; integrazione eBay Production: OAuth consent, refresh token automatico, caricamento policy/magazzini da eBay, pubblicazione via Inventory API (inventory_item → offer → publish), aggiornamento stock/prezzo via bulk_update_price_quantity, ritiro offerta; badge MOCK/LIVE
- 2026-11-16 (iter 3): login amministratore unico (email+password, JWT in cookie httpOnly, blocco dopo 5 tentativi per IP+email e 20 per email, cambio password), tutte le API protette tranne health, sample-csv, callback eBay e cron; caratteristiche prodotto eBay: ricerca categorie e caratteristiche obbligatorie/consigliate lette dal vivo da eBay Taxonomy API, mapping per fonte (colonna CSV o valore fisso), inviate nell'inventory item alla pubblicazione
- 2026-11-16 (iter 4): checklist "Prima pubblicazione" (6 passaggi con stato reale), controllo caratteristiche obbligatorie prima di inviare a eBay, errori eBay leggibili, pubblicazioni fallite visibili in Inserzioni (stato Errore); avvisi email prodotti esauriti (Emergent managed email, destinatario = admin, una email per sync, interruttore + email di prova)
- 2026-11-16 (iter 5): prevenzione errori eBay alla prima pubblicazione: creazione magazzino (inventory location) dall'app, attivazione policy aziendali (opt-in SELLING_POLICY_MANAGEMENT) quando eBay restituisce 20403, caricamento policy che mostra l'errore per singola sezione, blocco pubblicazione live senza foto reale del prodotto
- 2026-11-23 (iter 6): fix import CSV "'list' object has no attribute 'strip'" (fonte Power Tech, separatore "|"): rilevamento separatore tra ; , tab | sulla riga di intestazione, righe con campi in più/meno non vanno più in crash; blocco import se il mapping di sku/titolo/prezzo/quantità è vuoto; link immagini http convertiti in https alla pubblicazione; auto-rilevamento colonne migliorato (CodArticolo, DescLunga, CatMerceologica). Power Tech: 1921 prodotti importati

## Prioritized backlog
- P0: inserire credenziali eBay Production + configurare RuName → collegare account → test reale con un prodotto a basso valore
- P1: login/accesso protetto all'app — FATTO iter 3
- P1: aspetti/attributi obbligatori per categoria eBay (item specifics) — FATTO iter 3
- P2: varianti, export vendite, avvisi esauriti via email

## Next tasks
- Credenziali Production inserite e verificate (client credentials 200, RuName accettato → redirect a signin.ebay.it). Manca: consenso dell'utente + impostazioni policy/magazzino/categoria + prima pubblicazione reale di prova
