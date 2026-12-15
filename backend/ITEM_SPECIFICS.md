# Specifiche oggetto per eBay Italia

Il Catalogo prepara le specifiche all’apertura di **Anteprima inserzione** e per i prodotti selezionati in **Carica in massa**. La preparazione non modifica le inserzioni attive. I dati ottenuti dalle schede ufficiali vengono calcolati per la bozza e verificati di nuovo alla conferma. Se cambiano i valori destinati a eBay, serve una nuova anteprima.

## Come interpretare le indicazioni

- **Di tendenza** compare per una specifica se eBay comunica un numero positivo di ricerche negli ultimi 30 giorni. I conteggi arrivano da `relevanceIndicator.searchCount` di `getItemAspectsForCategory`.
- **Consigliata** corrisponde a `aspectUsage = RECOMMENDED` per un campo facoltativo. Se eBay non rende disponibili i conteggi, il gestionale continua a cercare tutti i campi previsti dalla categoria.
- Se mancano dati obbligatori, controllare la categoria e completare i campi richiesti. Le specifiche facoltative senza riscontro rimangono vuote.

Per abilitare i dati sulle ricerche, eBay indica di aprire un [ticket App Check](https://developer.ebay.com/my/support/tickets?tab=app-check) per l’applicazione che usa il gestionale. Richiedere espressamente l’accesso a **Buyer Demand Data in the Taxonomy API**. Vedere lo [schema ufficiale della Taxonomy API](https://developer.ebay.com/api-docs/master/commerce/taxonomy/openapi/3/commerce_taxonomy_v1_oas3.json), sezioni Aspect e RelevanceIndicator.

## Origine dei dati

Il gestionale preserva i valori inseriti nel Catalogo, usa le colonne mappate, legge le altre colonne tecniche dal successivo import CSV e cerca indicazioni esplicite nel titolo e nella descrizione. Per le informazioni mancanti cerca una scheda sul dominio registrato del produttore. Alcuni siti pubblicano solo parte delle specifiche o usano schede dinamiche che non consentono il riconoscimento del singolo prodotto.

La colonna facoltativa `LinkProduttore` può contenere l’URL HTTPS canonico della scheda, senza parametri. Il dominio deve risultare tra quelli autorizzati per la marca. Il link agevola la ricerca, ma da solo non conferma l’identità. In assenza del link, il sistema consulta gli indici pubblici del produttore e, dove disponibile, la sua ricerca per codice.

Si accettano la corrispondenza del GTIN oppure della marca e del codice produttore, senza identificativi discordanti. In assenza di codici sulla scheda è ammesso il nome commerciale completo e univoco limitatamente alle caratteristiche comuni. Samsung prevede controlli aggiuntivi su modello, rete, memoria e colore. Non si usano fonti di rivenditori né dati dedotti dai modelli simili.

## Aggiungere una marca

Il registro si trova in `official_sites.py`. È possibile estenderlo nel backend con la variabile di ambiente `MANUFACTURER_SITES`, un oggetto JSON che associa la marca al dominio ufficiale verificato e facoltativamente al percorso della sitemap. Il blocco seguente usa un dominio dimostrativo.

```json
{"Marca dimostrativa":"www.example.org/it/sitemap.xml"}
```

Per una nuova marca usare solo il dominio ufficiale verificato e controllare una scheda con il codice corretto e una variante diversa. Il lettore riconosce JSON-LD Product, tabelle e liste di definizioni. Un sito con markup personalizzato può richiedere un adattatore dedicato. Il servizio non esegue script di terzi e controlla i reindirizzamenti. La cache in memoria delle schede verificate dura fino a sei ore e può scadere prima al riavvio del servizio.
