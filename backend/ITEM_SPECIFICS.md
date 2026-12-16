# Specifiche oggetto per eBay Italia

Il Catalogo prepara le specifiche all’apertura di **Anteprima inserzione** e per i prodotti selezionati in **Carica in massa**. La preparazione non modifica le inserzioni attive. I dati ottenuti dalle schede ufficiali vengono calcolati per la bozza e verificati di nuovo alla conferma. Se cambiano i valori destinati a eBay, serve una nuova anteprima.

## Come interpretare le indicazioni

- **Di tendenza** compare per una specifica se eBay comunica un numero positivo di ricerche negli ultimi 30 giorni. I conteggi arrivano da `relevanceIndicator.searchCount` di `getItemAspectsForCategory`.
- **Consigliata** corrisponde a `aspectUsage = RECOMMENDED` per un campo facoltativo. Se eBay non rende disponibili i conteggi, il gestionale continua a cercare tutti i campi previsti dalla categoria.
- Se mancano dati obbligatori, controllare la categoria e completare i campi richiesti. Le specifiche facoltative senza riscontro rimangono vuote.

Per abilitare i dati sulle ricerche, eBay indica di aprire un [ticket App Check](https://developer.ebay.com/my/support/tickets?tab=app-check) per l’applicazione che usa il gestionale. Richiedere espressamente l’accesso a **Buyer Demand Data in the Taxonomy API**. Vedere lo [schema ufficiale della Taxonomy API](https://developer.ebay.com/api-docs/master/commerce/taxonomy/openapi/3/commerce_taxonomy_v1_oas3.json), sezioni Aspect e RelevanceIndicator.

## Origine dei dati

Per ogni gruppo in anteprima e alla conferma il gestionale rilegge il CSV dal suo URL o dal file caricato. Individua una sola riga per fonte e codice SKU esatto. Conserva gli zeri iniziali, le colonne vuote e i ritorni a capo tra virgolette. Se la riga manca, è duplicata o risulta incoerente, la vendita viene bloccata. Una verifica interna sull’intero contenuto della riga rileva anche i cambiamenti tra anteprima e conferma. La riga completa resta sul server.

Il gestionale usa le colonne mappate e quelle tecniche della stessa riga e cerca indicazioni esplicite nel titolo e nella descrizione. Per i soli campi ancora vuoti cerca una scheda sul dominio registrato del produttore. Alcuni siti pubblicano solo parte delle specifiche o usano schede dinamiche che non consentono il riconoscimento del singolo prodotto.

La colonna facoltativa `LinkProduttore` può contenere l’URL HTTPS canonico della scheda, senza parametri. Il dominio deve risultare tra quelli autorizzati per la marca. Il link agevola la ricerca, ma da solo non conferma l’identità. In assenza del link, il sistema consulta gli indici pubblici del produttore e, dove disponibile, la sua ricerca per codice.

Si accettano la corrispondenza del GTIN oppure della marca e del codice produttore, senza identificativi discordanti. Per gli smartphone Samsung con codice parziale, devono coincidere il codice del dispositivo, il modello completo, la rete, il colore e la memoria dichiarata, su una sola scheda. Il nome commerciale da solo non basta. Non si usano fonti di rivenditori né dati dedotti dai modelli simili.

## Aggiungere una marca

Il registro si trova in `official_sites.py`. È possibile estenderlo nel backend con la variabile di ambiente `MANUFACTURER_SITES`, un oggetto JSON che associa la marca al dominio ufficiale verificato e facoltativamente al percorso della sitemap. Il blocco seguente usa un dominio dimostrativo.

```json
{"Marca dimostrativa":"www.example.org/it/sitemap.xml"}
```

Per una nuova marca usare solo il dominio ufficiale verificato e controllare una scheda con il codice corretto e una variante diversa. Il lettore riconosce JSON-LD Product, tabelle e liste di definizioni. Un sito con markup personalizzato può richiedere un adattatore dedicato. Il servizio non esegue script di terzi e controlla i reindirizzamenti. La cache in memoria delle schede verificate dura fino a sei ore e può scadere prima al riavvio del servizio.
