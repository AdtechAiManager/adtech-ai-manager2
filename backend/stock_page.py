"""Standalone stock controls for deployments without the React dashboard."""

PAGE = r'''<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Giacenze Power Tech · AD-TECH</title>
<style>
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:#f4f7fb;color:#10243f;font:15px/1.5 system-ui,sans-serif}
header{background:#07132b;color:white}
main,header div{width:min(92%,780px);margin:auto}
header div,.line,.actions{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header div{min-height:70px;font-weight:750;letter-spacing:.08em}
header span{font-size:12px;color:#a6c4ef}
main{padding:clamp(22px,6vw,48px) 0}
h1,h2,p,dl,dd{margin:0}
h1{font-size:clamp(24px,5vw,34px);letter-spacing:-.04em}
h2{font-size:18px}
p,dt{color:#51647c}
section,form{padding:clamp(16px,4vw,25px);background:white;border:1px solid #dfe6ef;border-radius:16px;margin-top:18px}
form{max-width:430px}
label{display:block;font-weight:550;margin:16px 0}
input,button{font:inherit;border:1px solid #c8d4e4;border-radius:9px;padding:10px 15px;min-height:44px}
input{display:block;width:100%;margin-top:5px;font-size:16px}
button{color:#054e95;background:white;cursor:pointer;font-weight:600}
button.primary{color:white;background:#0053a0;border-color:#0053a0}
button:hover{filter:brightness(.94)}
button:disabled{opacity:.55;cursor:wait}
#logout{color:#dbeafe;border-color:#48617e;background:none;font-size:14px}
:focus-visible{outline:3px solid #ee9f32;outline-offset:3px}
#notice:not(:empty),#connection{margin-top:16px}
#connection{margin:0}
#notice{font-weight:550;color:#174e83}
#notice.bad{color:#a12718}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,185px),1fr));gap:14px;margin:18px 0}
dt{font-size:13px}
dd{font-weight:600;font-variant-numeric:tabular-nums}
#state{background:#ecf3fb;padding:5px 12px;border-radius:8px;font-size:14px;font-weight:600}
#state[data-state=success]{background:#e2f6ec;color:#116240}
#state[data-state=error],#state[data-state=warning]{background:#fff0d6;color:#894006}
#history,#count{font-size:14px;overflow-wrap:anywhere}
.actions{justify-content:flex-start;border-top:1px solid #e8edf3;padding-top:16px;margin-top:16px}
ul{list-style:none;padding:0;max-height:300px;overflow:auto}
li{display:flex;gap:12px;justify-content:space-between;align-items:center;padding:11px 0;border-bottom:1px solid #e8edf3}
li span{overflow-wrap:anywhere}
li strong{white-space:nowrap;font-variant-numeric:tabular-nums}
@media(max-width:480px){main button{width:100%}dl{grid-template-columns:1fr}}
</style>
</head>
<body>
<header><div><div style="width:auto;margin:0">AD-TECH <span>STORE</span></div><button id="logout" hidden>Esci</button></div></header>
<main>
<h1>Giacenze Power Tech</h1>
<p>Sincronizzazione delle quantità su eBay Italia · Prezzi invariati</p>
<p id="notice" role="status" aria-live="polite">Verifica della sessione…</p>
<form id="login" method="post" autocomplete="off" hidden>
  <h2>Accesso amministratore</h2>
  <label>Email<input id="email" type="email" autocapitalize="off" spellcheck="false" autocomplete="off" required></label>
  <label>Password<input id="password" type="password" autocomplete="off" required></label>
  <button class="primary" type="submit">Accedi</button>
</form>
<div id="panel" hidden>
  <section>
    <div class="line"><h2 id="connection"></h2><button id="refresh">Aggiorna stato</button></div>
    <div id="oauth" class="actions" hidden>
      <button id="connect" class="primary">Collega eBay ↗</button>
      <p>Autorizza il negozio su eBay. Poi torna qui e aggiorna lo stato.</p>
    </div>
  </section>
  <section>
    <div class="line"><h2>Ultima esecuzione</h2><span id="state"></span></div>
    <dl>
      <div><dt>Avvio</dt><dd id="run"></dd></div>
      <div><dt>Ultimo successo</dt><dd id="ok"></dd></div>
      <div><dt>Ultimo avvio programmato</dt><dd id="scheduled"></dd></div>
    </dl>
    <p id="history"></p>
    <details id="mapping" hidden>
      <summary>Abbinamenti e quantità sospese</summary>
      <p id="coverage"></p>
      <ul id="guardList"></ul>
    </details>
    <div class="actions"><button id="preview" class="primary" hidden>Simula quantità</button><p id="interval"></p></div>
  </section>
  <section id="result" hidden>
    <h2 id="resultTitle"></h2>
    <p id="count"></p>
    <ul id="rows"></ul>
    <div id="confirm" hidden>
      <p>La conferma rilegge le giacenze e modifica le quantità su eBay. I valori possono variare rispetto alla simulazione.</p>
      <div class="actions">
        <button id="cancel">Annulla</button>
        <button id="apply" class="primary">Aggiorna quantità su eBay</button>
      </div>
    </div>
  </section>
</div>
</main>
<script>
(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const text = (id, value) => { el(id).textContent = value; };
  const labels = { success:"Completata", warning:"Con avvisi", error:"Errore", running:"In corso" };
  const date = value => value ? new Date(value).toLocaleString("it-IT", { timeZone:"Europe/Rome" }) : "—";
  let busy = false, canApply = false, awaitingEbay = false;

  function notice(msg = "", bad = false) {
    text("notice", msg);
    el("notice").classList.toggle("bad", bad);
  }

  async function api(path, method = "GET", data) {
    const response = await fetch("/api/" + path, {
      method, mode:"same-origin", credentials:"same-origin", redirect:"error", cache:"no-store",
      headers: data ? { "Content-Type":"application/json" } : {},
      body: data ? JSON.stringify(data) : undefined
    });
    if (!response.ok) throw new Error(String(response.status));
    return response.json();
  }

  function discard() {
    canApply = false;
    el("result").hidden = el("confirm").hidden = true;
    el("rows").replaceChildren();
    text("count", "");
    el("mapping").hidden = true;
    el("guardList").replaceChildren();
    text("coverage", "");
  }

  function signOut() {
    discard();
    awaitingEbay = false;
    el("panel").hidden = el("logout").hidden = true;
    el("login").reset();
    el("login").hidden = false;
    for (const id of ["connection","state","run","ok","scheduled","history","interval"]) text(id, "");
  }

  async function task(action, pending, failure) {
    if (busy) return;
    busy = true;
    const buttons = document.querySelectorAll("button");
    buttons.forEach(b => b.disabled = true);
    notice(pending);
    try {
      await action();
    } catch (e) {
      discard();
      if (e.message === "401" || e.message === "403") {
        signOut();
        notice(failure || "Accedi per continuare.", true);
      } else {
        notice(e.message === "429" ? "Troppi tentativi. Riprova tra 15 minuti." : failure || "Servizio non disponibile. Ricarica la pagina.", true);
      }
    } finally {
      buttons.forEach(b => b.disabled = false);
      busy = false;
    }
  }

  function totals(data, simulation = false) {
    const change = simulation ? data.changed + " da aggiornare" : data.updated + " aggiornate";
    return data.matched + " abbinate · " + change + " · " + data.skipped + " escluse · " +
      data.errors + " errori. " + (data.message || "");
  }

  async function refresh() {
    discard();
    el("preview").hidden = el("oauth").hidden = true;
    const [account, status] = await Promise.all([api("ebay/status"), api("sync/powertech/status")]);
    if (account.connected) awaitingEbay = false;
    el("panel").hidden = el("logout").hidden = false;
    el("login").hidden = true;
    const linked = account.configured && account.connected;
    text("connection", linked ? "eBay collegato" : account.configured ? "eBay da collegare" : "Integrazione eBay da configurare");
    el("oauth").hidden = !account.configured || account.connected;
    text("state", labels[status.last_status] || "Nessuna esecuzione");
    el("state").dataset.state = status.last_status || "";
    text("run", date(status.last_run));
    text("ok", date(status.last_ok));
    text("scheduled", date(status.last_scheduled));
    text("interval", status.interval_minutes ? "Intervallo previsto di " + status.interval_minutes + " minuti" : "");
    text("history", status.summary && status.last_status !== "running" ? totals(status.summary) : "");
    if (Number.isInteger(status.summary?.unmatched_codes)) {
      const audit = status.summary;
      el("mapping").hidden = false;
      text("coverage", (audit.matched - audit.other_matches) + " abbinate per SKU · " +
        audit.other_matches + " con altri riferimenti · " + audit.unmatched_codes + " codici da verificare");
      const lines = [
        ...(audit.pending || []).map(id => [id, "Associazione non confermata"]),
        ...(audit.holds || []).map(item => [item.id, "Riassortimento sospeso · " + item.reason]),
        ...(audit.standby || []).map(id => [id, "Copia della stessa offerta · quantità riservata alla principale"])
      ];
      for (const [id, reason] of lines) {
        const li = document.createElement("li");
        li.textContent = id + " · " + reason;
        el("guardList").append(li);
      }
    }
    el("preview").hidden = !linked || status.last_status === "running";
    notice();
  }

  async function session() {
    const user = await api("auth/me");
    if (user.role !== "admin") throw new Error("403");
    el("login").hidden = true;
    el("logout").hidden = false;
    await refresh();
  }

  el("login").onsubmit = event => {
    event.preventDefault();
    task(async () => {
      const login = api("auth/login", "POST", { email:el("email").value.trim(), password:el("password").value });
      el("login").reset();
      await login;
      await session();
    }, "Accesso in corso…", "Accesso non riuscito. Verifica le credenziali o ricarica la pagina.");
  };
  el("logout").onclick = () => task(async () => {
    await api("auth/logout", "POST");
    signOut();
    notice("Sessione terminata.");
  }, "Uscita in corso…", "Uscita non confermata. Riprova.");
  el("refresh").onclick = () => task(refresh, "Controllo dello stato…");
  el("connect").onclick = () => task(async () => {
    const tab = window.open("", "_blank");
    if (!tab) return notice("Consenti l’apertura di una nuova scheda e riprova.", true);
    tab.opener = null;
    try {
      const data = await api("ebay/connect");
      const url = new URL(data.url);
      if (url.origin !== "https://auth.ebay.com" || url.pathname !== "/oauth2/authorize" ||
          url.username || url.password || !url.searchParams.get("state")) throw new Error("url");
      tab.location.replace(url.href);
      awaitingEbay = true;
      notice("Completa il collegamento nella scheda eBay e torna qui.");
    } catch (e) {
      tab.close();
      throw e;
    }
  }, "Apertura di eBay…", "Collegamento non avviato. Aggiorna lo stato e riprova.");
  window.addEventListener("focus", () => {
    if (awaitingEbay && !busy) task(refresh, "Controllo del collegamento…");
  });
  window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });

  el("preview").onclick = () => task(async () => {
    discard();
    const data = await api("sync/powertech/preview", "POST");
    text("resultTitle", "Simulazione · Nessuna modifica inviata");
    text("count", totals(data, true));
    for (const item of data.changes || []) {
      const row = document.createElement("li");
      const label = document.createElement("span");
      const qty = document.createElement("strong");
      label.textContent = item.title + " · SKU " + item.sku + " · eBay " + item.item_id;
      qty.textContent = item.quantity + " → " + item.target;
      row.append(label, qty);
      el("rows").append(row);
    }
    canApply = data.errors === 0 && data.changed > 0 && data.changed === data.changes?.length;
    el("confirm").hidden = !canApply;
    el("result").hidden = false;
    notice(data.errors ? "Simulazione incompleta. Verifica gli errori." : data.changed ? "" : "Nessuna variazione da applicare.", !!data.errors);
    el("result").scrollIntoView({block:"nearest"});
  }, "Confronto delle giacenze con eBay…", "Simulazione non disponibile. Nessuna modifica inviata.");
  el("cancel").onclick = () => { discard(); notice("Simulazione annullata."); };
  el("apply").onclick = () => {
    if (!canApply || busy || !window.confirm("Confermi l’aggiornamento delle quantità sulle inserzioni eBay abbinate a Power Tech?")) return;
    task(async () => {
      discard();
      const data = await api("sync/stock", "POST");
      await refresh();
      notice(totals(data), !!data.errors || !!data.duplicate);
    }, "Aggiornamento delle quantità su eBay…", "Esito non confermato. Aggiorna lo stato e verifica eBay prima di riprovare.");
  };

  task(session, "Verifica della sessione…");
})();
</script>
</body>
</html>'''
