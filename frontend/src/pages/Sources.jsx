import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { NewSourceDialog } from "@/components/NewSourceDialog";
import { PricingDialog } from "@/components/PricingDialog";
import { Trash2, Plus, Download, Settings2, Database, ExternalLink, Percent, FileUp } from "lucide-react";
import { toast } from "sonner";
import { logMessage } from "./Logs";

const ROUNDING_LABEL = { ".90": ",90", ".99": ",99", integer: "intero", none: "nessuno" };

function SourceUrl({ url }) {
  try {
    const source = new URL(url);
    if (source.protocol === "https:" || source.protocol === "http:") {
      if (source.username || source.password || source.search || source.hash) {
        return <span className="text-xs text-[#6B7280] break-all">{source.host}</span>;
      }
      return (
        <a href={url} target="_blank" rel="noreferrer" className="text-xs text-[#0053A0] hover:underline flex min-w-0 items-center gap-1 mt-1">
          <span className="min-w-0 truncate">{source.host}</span>
          <ExternalLink className="w-3 h-3 shrink-0" />
        </a>
      );
    }
  } catch {
    // Non mostrare l'URL grezzo del fornitore, che può contenere credenziali.
  }
  return <span className="text-xs text-[#6B7280]">Fonte remota</span>;
}

export default function Sources() {
  const [sources, setSources] = useState([]);
  const [open, setOpen] = useState(false);
  const [pricingSrc, setPricingSrc] = useState(null);
  const [busy, setBusy] = useState(null);

  const load = async () => {
    const { data } = await api.get("/csv-sources");
    setSources(data);
  };
  useEffect(() => { load(); }, []);

  const uploadNew = async (id, file) => {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    setBusy(id);
    try {
      await api.post(`/csv-sources/${id}/upload`, fd);
      const { data } = await api.post(`/csv-sources/${id}/fetch`);
      toast.success(`File caricato: ${data.imported} nuovi, ${data.updated} aggiornati`);
      load();
    } catch (e) {
      toast.error(logMessage(String(e?.response?.data?.detail || "Errore caricamento file")));
    } finally {
      setBusy(null);
    }
  };

  const fetchNow = async (id) => {
    setBusy(id);
    try {
      const { data } = await api.post(`/csv-sources/${id}/fetch`);
      toast.success(`${data.imported} nuovi, ${data.updated} aggiornati (${data.rows} righe)`);
      load();
    } catch (e) {
      toast.error(logMessage(String(e?.response?.data?.detail || "Errore download CSV")));
    } finally {
      setBusy(null);
    }
  };

  const remove = async (id) => {
    await api.delete(`/csv-sources/${id}`);
    toast.success("Fonte eliminata");
    load();
  };

  return (
    <div className="space-y-6 max-w-[1400px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Fonti CSV fornitori</h2>
          <p className="text-[#6B7280] mt-1">Importa i listini da URL o da file CSV. La sincronizzazione Power Tech su eBay riguarda solo le quantità.</p>
        </div>
        <Button data-testid="sources-add-btn" onClick={() => setOpen(true)} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
          <Plus className="w-4 h-4 mr-2" /> Nuova fonte
        </Button>
        <NewSourceDialog open={open} onOpenChange={setOpen} onCreated={load} />
        <PricingDialog source={pricingSrc} open={!!pricingSrc} onOpenChange={(v) => !v && setPricingSrc(null)} onSaved={load} />
      </div>

      <div className="grid gap-4" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 24rem), 1fr))" }}>
        {sources.length === 0 && (
          <div className="col-span-full border-2 border-dashed border-[#E5E7EB] rounded-xl p-12 text-center">
            <Database className="w-8 h-8 mx-auto text-[#9CA3AF]" />
            <div className="mt-3 font-heading font-semibold">Nessuna fonte configurata</div>
            <p className="text-sm text-[#6B7280] mt-1">Aggiungi un URL CSV per iniziare a importare prodotti.</p>
          </div>
        )}
        {sources.map((s) => (
          <div key={s.id} data-testid={`source-card-${s.id}`} className="card-hover min-w-0 bg-white border border-[#E5E7EB] rounded-xl p-5">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="font-heading font-semibold tracking-tight break-words">{s.name}</div>
                {s.kind === "upload" ? (
                  <div className="text-xs text-[#6B7280] inline-flex items-center gap-1 mt-1 break-all">
                    <FileUp className="w-3 h-3" /> {s.file_name || "file caricato"}
                  </div>
                ) : (
                  <SourceUrl url={s.url} />
                )}
              </div>
              <button data-testid={`src-delete-${s.id}`} aria-label={`Elimina ${s.name}`} onClick={() => remove(s.id)} className="shrink-0 text-[#6B7280] hover:text-[#EF4444] transition-colors p-1">
                <Trash2 className="w-4 h-4" />
              </button>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
              <div className="min-w-0 bg-[#F9FAFB] rounded-md p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#6B7280] font-semibold">Righe</div>
                <div className="font-semibold">{s.row_count}</div>
              </div>
              <div className="min-w-0 bg-[#F9FAFB] rounded-md p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#6B7280] font-semibold">Prezzo</div>
                <div data-testid={`src-pricing-label-${s.id}`} className="font-semibold break-words">+{s.markup_pct}% · {ROUNDING_LABEL[s.rounding] || s.rounding}</div>
              </div>
              <div className="col-span-2 min-w-0 bg-[#F9FAFB] rounded-md p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#6B7280] font-semibold">Ultimo aggiornamento</div>
                <div className="font-semibold break-words">{s.last_fetched_at ? new Date(s.last_fetched_at).toLocaleString("it-IT") : "—"}</div>
              </div>
            </div>
            <div className="flex flex-wrap gap-2 mt-4">
              {s.kind === "upload" ? (
                <label className="min-w-[6.5rem] flex-1">
                  <input data-testid={`src-reupload-${s.id}`} type="file" accept=".csv,text/csv,text/plain" className="hidden" onChange={(e) => { uploadNew(s.id, e.target.files?.[0]); e.target.value = ""; }} />
                  <span className={`inline-flex w-full items-center justify-center gap-2 h-9 px-3 rounded-md border border-[#E5E7EB] text-sm font-medium cursor-pointer hover:bg-[#F3F4F6] ${busy === s.id ? "opacity-50 pointer-events-none" : ""}`}>
                    <FileUp className="w-4 h-4 shrink-0" /> File
                  </span>
                </label>
              ) : (
                <Button data-testid={`src-fetch-${s.id}`} onClick={() => fetchNow(s.id)} disabled={busy === s.id} variant="outline" className="min-w-[6.5rem] flex-1 px-3">
                  <Download className="w-4 h-4" /> {busy === s.id ? "…" : "Importa"}
                </Button>
              )}
              <Button data-testid={`src-map-${s.id}`} variant="outline" asChild className="min-w-[6.5rem] flex-1 px-3">
                <Link to={`/sources/${s.id}/mapping`}><Settings2 className="w-4 h-4" /> Mapping</Link>
              </Button>
              <Button data-testid={`src-pricing-${s.id}`} variant="outline" onClick={() => setPricingSrc(s)} className="min-w-[6.5rem] flex-1 px-3">
                <Percent className="w-4 h-4" /> Prezzo
              </Button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
