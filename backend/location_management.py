"""Authenticated controls for inventory locations shown by this application."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import ebay

CONFIG_KEY = "ebay_location_visibility"


class VisibleLocations(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=1000)


async def inventory_locations(db):
    locations = []
    offset = 0
    while True:
        data = await ebay.api(db, "GET", f"{ebay.INVENTORY_API}/location?limit=100&offset={offset}")
        batch = data.get("locations", [])
        locations.extend(batch)
        offset += len(batch)
        if not batch or offset >= data.get("total", offset):
            return locations


def build_location_management_router(db, require_user):
    router = APIRouter(prefix="/api/ebay/location-manager", dependencies=[Depends(require_user)])

    async def get_locations():
        try:
            return await inventory_locations(db)
        except ebay.EbayError as exc:
            raise HTTPException(502, str(exc)) from exc

    @router.get("", response_class=HTMLResponse)
    async def page():
        return PAGE

    @router.get("/data")
    async def data():
        locations = await get_locations()
        config = await db.app_config.find_one({"key": CONFIG_KEY})
        return {
            "locations": [{"key": loc["merchantLocationKey"], "name": loc.get("name") or loc["merchantLocationKey"],
                           "address": loc.get("location", {}).get("address", {}),
                           "status": loc.get("merchantLocationStatus", "")} for loc in locations],
            "visible_keys": config["value"] if config else [loc["merchantLocationKey"] for loc in locations],
        }

    @router.post("/visibility")
    async def save_visibility(body: VisibleLocations):
        locations = await get_locations()
        known = {loc["merchantLocationKey"] for loc in locations}
        if set(body.keys) - known:
            raise HTTPException(400, "Una sede selezionata non esiste più su eBay. Ricarica l'elenco.")
        keys = list(dict.fromkeys(body.keys))
        settings = await db.app_config.find_one({"key": "ebay_settings"})
        current = (settings or {}).get("value", {}).get("merchant_location_key")
        if current and current not in keys:
            raise HTTPException(409, "La sede utilizzata per pubblicare deve restare visibile. Cambiala prima nei parametri eBay.")
        await db.app_config.update_one({"key": CONFIG_KEY}, {"$set": {"value": keys}}, upsert=True)
        return {"ok": True, "visible_keys": keys}

    return router


PAGE = r'''<!doctype html>
<html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Magazzini eBay · eBay Sync</title>
<style>
body{font-family:system-ui,sans-serif;background:#f7f9fc;color:#18324b;margin:0;padding:24px}
main{max-width:900px;margin:auto}section{background:white;border:1px solid #dce4ec;border-radius:12px;padding:24px;margin:20px 0}
h1{font-size:28px}h2{font-size:20px}a{color:#0053a0}label{display:block;margin:12px 0}input{font:inherit;padding:9px;border:1px solid #aebdcc;border-radius:6px;max-width:100%;box-sizing:border-box}
input:not([type=checkbox]){width:100%}button{background:#0053a0;color:white;border:0;border-radius:6px;padding:12px 20px;font:inherit;cursor:pointer}button:disabled{opacity:.5}
.location{display:flex;gap:12px;align-items:flex-start;border-bottom:1px solid #e8edf2;padding:12px 0}.location input{margin-top:5px}.details{font-size:14px;color:#52677b}.grid{display:grid;grid-template-columns:1fr 1fr;gap:0 20px}
#message{padding:14px;border-radius:8px;white-space:pre-wrap}#message:empty{display:none}.error{background:#ffeded;color:#a11420}.success{background:#e8f8ee;color:#176139}@media(max-width:600px){body{padding:12px}section{padding:18px}.grid{grid-template-columns:1fr}}
</style></head><body><main>
<a href="/ebay">Torna ai parametri eBay</a><h1>Magazzini eBay</h1>
<p>Gestisci le sedi disponibili nel gestionale. Le impostazioni di visibilità si applicano a eBay Sync. I magazzini e le inserzioni dell'account eBay restano disponibili.</p>
<div id="message" role="status" aria-live="polite"></div>
<section><h2>Sedi visibili nel gestionale</h2><form id="visibility"><div id="locations">Caricamento…</div><button id="save" type="submit" disabled>Salva sedi visibili</button></form></section>
<section><h2>Aggiungi magazzino su eBay</h2><form id="create"><div class="grid">
<label>Codice magazzino<input name="key" required pattern="[A-Za-z0-9_-]{1,36}" maxlength="36"></label>
<label>Nome magazzino<input name="name" required maxlength="100"></label>
<label>Indirizzo<input name="addressLine1" required maxlength="128"></label>
<label>Città<input name="city" required minlength="2" maxlength="64"></label>
<label>CAP<input name="postalCode" required pattern="[0-9]{5}" maxlength="5"></label>
<label>Provincia (sigla)<input name="stateOrProvince" required pattern="[A-Za-z]{2}" maxlength="2"></label>
</div><p>Paese Italia. Il nuovo magazzino viene creato nell'account eBay collegato.</p><button id="add" type="submit">Crea magazzino su eBay</button></form></section>
</main><script>
const message=document.getElementById('message');
function show(text,error=false){message.textContent=text;message.className=error?'error':'success';}
async function request(path,body){const response=await fetch(path,{credentials:'same-origin',method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});if(response.status===401)throw Error('Sessione scaduta. Accedi al gestionale e riapri questa pagina.');const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Operazione non riuscita. Verifica i dati e riprova.');return data;}
async function load(){const data=await request('/api/ebay/location-manager/data');const target=document.getElementById('locations');target.replaceChildren();for(const loc of data.locations){const label=document.createElement('label');label.className='location';const box=document.createElement('input');box.type='checkbox';box.value=loc.key;box.checked=data.visible_keys.includes(loc.key);const info=document.createElement('span');const title=document.createElement('strong');title.textContent=loc.name;const detail=document.createElement('div');detail.className='details';detail.textContent=[loc.key,loc.address.addressLine1,loc.address.postalCode,loc.address.city,loc.address.country,loc.status].filter(Boolean).join(' · ');info.append(title,detail);label.append(box,info);target.append(label);}document.getElementById('save').disabled=!data.locations.length;}
document.getElementById('visibility').addEventListener('submit',async event=>{event.preventDefault();const button=document.getElementById('save');button.disabled=true;try{const keys=Array.from(document.querySelectorAll('#locations input:checked'),box=>box.value);if(!keys.length)throw Error('Seleziona almeno un magazzino.');await request('/api/ebay/location-manager/visibility',{keys});show('Sedi visibili salvate. Ricarica i magazzini nei parametri eBay.');}catch(error){show(error.message,true);}finally{button.disabled=false;}});
document.getElementById('create').addEventListener('submit',async event=>{event.preventDefault();const button=document.getElementById('add');button.disabled=true;try{const body=Object.fromEntries(new FormData(event.target));await request('/api/ebay/locations',body);await load();const checkbox=Array.from(document.querySelectorAll('#locations input')).find(box=>box.value===body.key);if(checkbox)checkbox.checked=true;show('Magazzino creato su eBay. Seleziona le sedi desiderate e premi Salva sedi visibili.');event.target.reset();}catch(error){show(error.message,true);}finally{button.disabled=false;}});
load().catch(error=>show(error.message,true));
</script></body></html>'''
