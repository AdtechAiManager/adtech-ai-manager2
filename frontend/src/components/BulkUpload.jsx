import { useEffect, useRef, useState } from "react";
import { Layers, Loader2 } from "lucide-react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";

const BATCH_SIZE = 5;
const blue = "bg-[#0053A0] hover:bg-[#003F7D] text-white";
const euros = new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" });
const eligible = item => !item.reason && item.snapshot;
const uncertain = "Esito incerto. Controlla le inserzioni su eBay prima di riprovare.";

export function BulkUpload({ products, disabled, onFinished }) {
  const [open, setOpen] = useState(false);
  return (
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogTrigger asChild>
        <Button data-testid="cat-bulk-upload" className={blue} disabled={disabled || !products.length}>
          <Layers /> Carica in massa ({products.length})
        </Button>
      </AlertDialogTrigger>
      {open && <BulkReview products={products} onFinished={onFinished} />}
    </AlertDialog>
  );
}

function BulkReview({ products, onFinished }) {
  // Lock the selection at opening. Only a separate, explicit confirmation can start a batch.
  const [ids] = useState(() => products.map(p => p.id));
  const [preview, setPreview] = useState(null);
  const [included, setIncluded] = useState(new Set());
  const [phase, setPhase] = useState("loading");
  const [message, setMessage] = useState("");
  const [results, setResults] = useState([]);
  const stop = useRef(false);
  const started = useRef(false);
  const running = phase === "running" || phase === "stopping";
  const reviewing = phase === "review";

  useEffect(() => {
    let active = true;
    stop.current = false;
    api.post("/products/bulk-preview", { product_ids: ids }).then(({ data }) => {
      if (!active) return;
      const requested = new Set(ids);
      if (!Array.isArray(data.items) || data.items.length !== ids.length ||
          !data.items.every(item => requested.delete(item.id))) throw new Error("Invalid preview");
      setPreview(data);
      setIncluded(new Set(data.items.filter(eligible).map(item => item.id)));
      setPhase("review");
    }).catch(error => {
      if (!active) return;
      setMessage(formatApiError(error, "Non riesco a verificare la selezione. Riapri il riepilogo."));
      setPhase("failed");
    });
    return () => { active = false; stop.current = true; };
  }, [ids]);

  const items = preview?.items || [];
  const chosen = items.filter(item => included.has(item.id));
  const excluded = items.filter(item => !eligible(item)).length;
  const published = results.filter(r => r.status === "published").length;
  const toggle = id => setIncluded(current => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  async function publish() {
    if (!reviewing || !chosen.length || started.current) return;
    started.current = true;
    setPhase("running");
    const completed = [];
    for (let i = 0; i < chosen.length && !stop.current; i += BATCH_SIZE) {
      const batch = chosen.slice(i, i + BATCH_SIZE);
      try {
        const { data } = await api.post("/products/bulk-publish-new", {
          items: batch.map(({ id, snapshot }) => ({ id, snapshot })),
        });
        const byId = new Map(data.results.map(r => [r.id, r]));
        if (byId.size !== batch.length || !batch.every(p => byId.has(p.id))) throw new Error("Incomplete batch");
        completed.push(...batch.map(p => ({ ...p, ...byId.get(p.id) })));
        setResults([...completed]);
      } catch (error) {
        // A timeout can hide a successful listing. Never resubmit the same batch automatically.
        setMessage(formatApiError(error, uncertain));
        completed.push(...batch.map(p => ({ ...p, status: "unknown", reason: "Da verificare su eBay" })));
        setResults([...completed]);
        break;
      }
    }
    setPhase("done");
    onFinished();
  }

  return (
    <AlertDialogContent className="font-body w-[calc(100%-1.5rem)] max-w-2xl max-h-[92dvh] overflow-y-auto rounded-xl p-4 sm:p-6"
      onEscapeKeyDown={event => { if (running) event.preventDefault(); }}>
      <AlertDialogHeader className="text-left">
        <AlertDialogTitle className="font-heading">
          {running ? "Pubblicazione in corso" : phase === "done" ? "Esito della pubblicazione" : "Carica in massa"}
        </AlertDialogTitle>
        <AlertDialogDescription>
          {phase === "loading" && "Controllo dei prodotti selezionati…"}
          {phase === "failed" && "Nessun prodotto inviato a eBay."}
          {reviewing && "Scegli quali prodotti pubblicare. Puoi togliere la spunta a qualsiasi articolo."}
          {running && "Lascia aperta la pagina. Puoi fermare i prossimi gruppi di prodotti."}
          {phase === "done" && "Controlla gli esiti prima di avviare un nuovo caricamento."}
        </AlertDialogDescription>
      </AlertDialogHeader>
      {message && <div role="alert" className="p-3 text-sm text-red-800 bg-red-50 rounded-md break-words">{message}</div>}
      {reviewing && (
        <>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
            <strong className="text-[#0053A0]">Da pubblicare {chosen.length} di {items.length}</strong>
            <span className="text-gray-600">Esclusi dai controlli {excluded}</span>
          </div>
          <div className="max-h-[38dvh] overflow-y-auto divide-y rounded-lg border">
            {items.map(item => (
              <label key={item.id} className={`flex gap-3 p-3 text-sm ${eligible(item) ? "cursor-pointer hover:bg-blue-50" : "bg-gray-50"}`}>
                <input type="checkbox" className="mt-1 h-4 w-4 shrink-0 accent-[#0053A0]"
                  data-testid={`bulk-include-${item.id}`} aria-label={`Includi ${item.sku}`}
                  disabled={!eligible(item)} checked={included.has(item.id)} onChange={() => toggle(item.id)} />
                <span className="min-w-0 break-words">
                  <span className="block font-medium">{item.title || item.sku}</span>
                  <span className="block text-xs text-gray-600">SKU {item.sku} · {euros.format(item.price)} · Quantità {item.quantity}</span>
                  {item.reason && <span className="block text-xs text-amber-800">{item.reason}</span>}
                </span>
              </label>
            ))}
          </div>
          <div className="rounded-lg bg-[#EEF5FC] p-3 text-sm text-[#163C61]">
            <div className="font-semibold break-words">eBay.it · {preview.condition === "NEW" ? "Nuovo" : preview.condition} · {preview.merchant_location_key}</div>
            Le inserzioni confermate saranno acquistabili. eBay potrebbe applicare tariffe e verificare altri requisiti.
          </div>
        </>
      )}
      {(running || phase === "done") && (
        <div className="space-y-3 text-sm">
          {running && <progress aria-label="Prodotti elaborati" className="w-full accent-[#0053A0]" max={chosen.length} value={results.length} />}
          <div role="status" className="font-semibold">
            Pubblicati {published} · Non confermati {results.length - published} · {running ? "In attesa" : "Non inviati"} {chosen.length - results.length}
          </div>
          {results.length > 0 && (
            <ul className="max-h-[40dvh] overflow-y-auto divide-y rounded-lg border">
              {results.map(r => (
                <li key={r.id} className="p-3 break-words">
                  <span className="block">SKU {r.sku} · {r.title}</span>
                  {r.status === "published"
                    ? <span className="text-emerald-700">Pubblicato su eBay · {r.item_id}</span>
                    : <span className="text-amber-800">{r.reason || "Non pubblicato"}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <AlertDialogFooter className="gap-2">
        {!running && (
          <AlertDialogCancel data-testid="bulk-cancel" className="mt-0">
            {phase === "done" || phase === "failed" ? "Chiudi" : "Annulla"}
          </AlertDialogCancel>
        )}
        {reviewing && (
          <Button data-testid="bulk-confirm" disabled={!chosen.length} onClick={publish} className={blue}>
            Pubblica su eBay ({chosen.length})
          </Button>
        )}
        {running && (
          <Button variant="outline" data-testid="bulk-stop" disabled={phase === "stopping"}
            onClick={() => { stop.current = true; setPhase("stopping"); }}>
            <Loader2 className="animate-spin" /> {phase === "stopping" ? "Arresto in corso…" : "Ferma dopo questo gruppo"}
          </Button>
        )}
      </AlertDialogFooter>
    </AlertDialogContent>
  );
}
