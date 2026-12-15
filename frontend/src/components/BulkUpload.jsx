import { useEffect, useRef, useState } from "react";
import { FileText, Layers, Loader2 } from "lucide-react";
import { api, formatApiError } from "@/lib/api";
import { ListingDraft } from "@/components/ListingDraft";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";

const BATCH_SIZE = 5;
const PREVIEW_SIZE = 10;
const blue = "bg-[#0053A0] hover:bg-[#003F7D] text-white";
const euros = new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" });
const eligible = item => !item.reason && item.snapshot && item.draft?.description && item.draft?.image;
const needsPhoto = "Verifica foto in corso…";

async function previewBatch(ids, single) {
  const { data } = await api.post("/products/bulk-preview", {
    product_ids: ids, ...(single && { single: true }),
  });
  const requested = new Set(ids);
  if (!Array.isArray(data.items) || data.items.length !== ids.length ||
      !data.items.every(item => requested.delete(item.id) && (item.reason || eligible(item)))) {
    throw new Error("Anteprima incompleta");
  }
  return data;
}

function checkSettings(first, next) {
  if (first && (first.condition !== next.condition || first.merchant_location_key !== next.merchant_location_key)) {
    throw new Error("Impostazioni cambiate");
  }
}

const uncertain = "Esito incerto. Controlla le inserzioni su eBay prima di riprovare.";

export function BulkUpload({ products, disabled, onFinished, onSaved, single = false }) {
  const [open, setOpen] = useState(false);
  const refreshAfterClose = useRef(false);
  function changeOpen(next) {
    setOpen(next);
    if (!next && refreshAfterClose.current) {
      refreshAfterClose.current = false;
      onFinished();
    }
  }
  function finish() {
    // Publishing hides the row's single-item trigger. Keep the receipt visible until dismissal.
    if (single) refreshAfterClose.current = true;
    else onFinished();
  }
  return (
    <AlertDialog open={open} onOpenChange={changeOpen}>
      <AlertDialogTrigger asChild>
        {single ? (
          <button type="button" className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-[#0053A0] hover:underline disabled:opacity-50"
            aria-label={`Anteprima inserzione ${products[0].sku}`} data-testid={`cat-preview-${products[0].id}`} disabled={disabled}>
            <FileText size={14} /> Anteprima inserzione
          </button>
        ) : (
          <Button data-testid="cat-bulk-upload" className={blue} disabled={disabled || !products.length}>
            <Layers /> Carica in massa ({products.length})
          </Button>
        )}
      </AlertDialogTrigger>
      {open && <BulkReview products={products} onFinished={finish} onSaved={onSaved} single={single} />}
    </AlertDialog>
  );
}

function BulkReview({ products, onFinished, onSaved, single }) {
  // Lock the selection at opening. Only a separate, explicit confirmation can start a batch.
  const [ids] = useState(() => products.map(p => p.id));
  const [preview, setPreview] = useState(null);
  const [included, setIncluded] = useState(new Set());
  const [phase, setPhase] = useState("loading");
  const [message, setMessage] = useState("");
  const [results, setResults] = useState([]);
  const [prepared, setPrepared] = useState(0);
  const [expanded, setExpanded] = useState(ids.length === 1 ? ids[0] : null);
  const [photos, setPhotos] = useState({});
  const [fixing, setFixing] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const stop = useRef(false);
  const started = useRef(false);
  const running = phase === "running" || phase === "stopping";
  const reviewing = phase === "review";

  useEffect(() => {
    let active = true;
    stop.current = false;
    async function prepare() {
      const items = [];
      let settings;
      for (let i = 0; i < ids.length && active; i += PREVIEW_SIZE) {
        const data = await previewBatch(ids.slice(i, i + PREVIEW_SIZE), single);
        if (!active) return;
        checkSettings(settings, data);
        settings = data;
        items.push(...data.items);
        setPrepared(items.length);
      }
      if (!active) return;
      setPreview({ ...settings, items });
      setIncluded(new Set(items.filter(eligible).map(item => item.id)));
      setPhase("review");
    }
    prepare().catch(error => {
      if (!active) return;
      setMessage(formatApiError(error, "Non riesco a preparare le bozze. Riprova tra poco."));
      setPhase("failed");
    });
    return () => { active = false; stop.current = true; };
  }, [ids, single, refresh]);

  const items = preview?.items || [];
  const duplicates = new Set();
  const titles = new Set();
  for (const item of items.filter(eligible)) {
    const key = item.title.trim().toLowerCase();
    if (titles.has(key)) duplicates.add(key);
    titles.add(key);
  }

  function blocked(item) {
    if (item.reason) return item.reason;
    if (duplicates.has(item.title.trim().toLowerCase())) return "Titolo duplicato tra le bozze. Verifica la variante.";
    if (photos[item.id]?.url !== item.draft?.image) return needsPhoto;
    return photos[item.id]?.error || "";
  }
  const chosen = items.filter(item => included.has(item.id) && !blocked(item));
  const pending = items.filter(item => blocked(item) === needsPhoto).length;
  const excluded = items.filter(item => blocked(item)).length - pending;
  function verifyPhoto(id, url, error = "") {
    setPhotos(prev => ({ ...prev, [id]: { url, error } }));
  }

  async function fix(item, changes) {
    if (fixing || !reviewing) return;
    setFixing(true);
    setMessage("");
    try {
      if (changes.category_id) {
        await api.post(`/products/${item.id}/category`, {
          ebay_category_id: changes.category_id, ebay_category_name: changes.category_name,
        });
      } else {
        await api.post(`/products/${item.id}/aspects`, changes);
      }
      onSaved();
      const data = await previewBatch([item.id], single);
      checkSettings(preview, data);
      const updated = data.items[0];
      setPreview(prev => ({ ...prev, items: prev.items.map(row => row.id === item.id ? updated : row) }));
      setIncluded(prev => {
        const next = new Set(prev);
        if (eligible(updated)) next.add(item.id);
        else next.delete(item.id);
        return next;
      });
    } catch (error) {
      setMessage(formatApiError(error, "Non riesco a verificare la modifica. Riapri l’anteprima."));
      setPhase("failed");
    } finally {
      setFixing(false);
    }
  }

  const published = results.filter(r => r.status === "published").length;
  const toggle = id => setIncluded(current => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  async function publish() {
    if (!reviewing || fixing || pending || !chosen.length || started.current) return;
    started.current = true;
    setPhase("running");
    const completed = [];
    for (let i = 0; i < chosen.length && !stop.current; i += BATCH_SIZE) {
      const batch = chosen.slice(i, i + BATCH_SIZE);
      try {
        const { data } = await api.post("/products/bulk-publish-new", {
          ...(single && { single: true }),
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
    <AlertDialogContent className="font-body w-[calc(100%-1.5rem)] max-w-[760px] max-h-[94dvh] min-w-0 grid-cols-[minmax(0,1fr)] overflow-y-auto rounded-xl p-4 sm:p-6"
      onEscapeKeyDown={event => { if (running || fixing) event.preventDefault(); }}>
      <AlertDialogHeader className="text-left">
        <AlertDialogTitle className="font-heading">
          {running ? "Pubblicazione in corso" : phase === "done" ? "Esito della pubblicazione" : single ? "Anteprima inserzione" : "Carica in massa"}
        </AlertDialogTitle>
        <AlertDialogDescription>
          {phase === "loading" && `Preparo testi, categorie e caratteristiche eBay… ${prepared} di ${ids.length}`}
          {phase === "failed" && "Nessun prodotto inviato a eBay."}
          {reviewing && (single ? "Controlla la bozza prima di pubblicare." : "Apri le bozze e scegli quali pubblicare. Le righe incomplete restano escluse.")}
          {running && "Lascia aperta la pagina. Puoi fermare i prossimi gruppi di prodotti."}
          {phase === "done" && "Controlla gli esiti prima di avviare un nuovo caricamento."}
        </AlertDialogDescription>
      </AlertDialogHeader>
      {message && <div role="alert" className="p-3 text-sm text-red-800 bg-red-50 rounded-md break-words">{message}</div>}
      {reviewing && (
        <>
          {!single && (
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
              <strong className="text-[#0053A0]">Da pubblicare {chosen.length} di {items.length}</strong>
              {excluded > 0 && <span className="text-gray-600">Da verificare {excluded}</span>}
              {pending > 0 && <span role="status" className="text-gray-600">Foto in verifica {pending}</span>}
            </div>
          )}
          <div className="max-h-[55dvh] overflow-y-auto divide-y rounded-lg border">
            {items.map(item => {
              const reason = blocked(item);
              return (
                <div key={item.id} className="p-3 text-sm">
                  <label className={`flex gap-3 ${reason ? "" : "cursor-pointer"}`}>
                    <input type="checkbox" className="mt-1 h-4 w-4 shrink-0 accent-[#0053A0]"
                      data-testid={`bulk-include-${item.id}`} aria-label={`Includi ${item.sku}`}
                      disabled={!!reason || fixing} checked={!reason && included.has(item.id)} onChange={() => toggle(item.id)} />
                    <span className="min-w-0 break-words">
                      <span className="block font-semibold">{item.title || item.sku}</span>
                      <span className="block text-xs text-gray-600">SKU {item.sku} · {euros.format(item.price)} · Quantità {item.quantity}</span>
                      {reason && <span className="block text-xs text-amber-800">{reason}</span>}
                      {item.relist && <span className="block text-xs text-amber-800">Inserzione terminata. La conferma la rimetterà in vendita.</span>}
                    </span>
                  </label>
                  <ListingDraft item={item} single={single} expanded={expanded === item.id} fixing={fixing}
                    onExpand={() => setExpanded(expanded === item.id ? null : item.id)} onFix={fix}
                    onPhotoReady={id => verifyPhoto(id, item.draft.image)}
                    onPhotoError={(id, error) => verifyPhoto(id, item.draft.image, error)} />
                </div>
              );
            })}
          </div>
          <div className="rounded-lg bg-[#EEF5FC] p-3 text-sm text-[#163C61]">
            <div className="font-semibold break-words">eBay.it · {preview.condition === "NEW" ? "Nuovo" : preview.condition} · {preview.merchant_location_key}</div>
            Con la conferma metti in vendita gli articoli spuntati. Si applicano le regole e le eventuali tariffe eBay.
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
          <AlertDialogCancel data-testid="bulk-cancel" className="mt-0" disabled={fixing}>
            {phase === "done" || phase === "failed" ? "Chiudi" : "Annulla"}
          </AlertDialogCancel>
        )}
        {phase === "failed" && (
          <Button variant="outline" onClick={() => { setPrepared(0); setMessage(""); setPhase("loading"); setRefresh(refresh + 1); }}>Riprova</Button>
        )}
        {reviewing && (
          <Button data-testid="bulk-confirm" disabled={!chosen.length || !!pending || fixing} onClick={publish} className={blue}>
            {fixing ? "Verifica in corso…" : `${chosen[0]?.relist ? "Ripubblica" : "Pubblica"} su eBay (${chosen.length})`}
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
