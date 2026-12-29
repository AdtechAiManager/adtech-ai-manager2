import { useEffect, useState } from "react";
import useSWR from "swr";
import { api } from "@/lib/api";
import { Package, ShoppingBag, AlertTriangle, Database, RefreshCw, Clock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle, AlertDialogDescription, AlertDialogFooter, AlertDialogCancel } from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { logMessage } from "./Logs";

const SYNC_STATUS = {
  success: "Completata",
  warning: "Completata con avvisi",
  error: "Errore",
  running: "In corso",
};

const dateLabel = (iso) => iso ? new Date(iso).toLocaleString("it-IT") : "—";

export function PowerTechSync({ testId, onComplete, disabled, busy, setBusy }) {
  const [preview, setPreview] = useState(null);
  const { data: status, error, mutate } = useSWR(
    "/sync/powertech/status",
    async (url) => (await api.get(url)).data,
    { refreshInterval: (data) => data?.last_status === "running" ? 10000 : 60000 }
  );
  const running = status?.last_status === "running";
  const blocked = disabled || busy || running;
  const canApply = preview?.changed > 0 && preview.errors === 0;
  const examples = preview?.changes?.slice(0, 5) || [];

  const simulate = async () => {
    if (blocked) return;
    setBusy(true);
    try {
      const { data } = await api.post("/sync/powertech/preview");
      setPreview(data);
    } catch {
      toast.error("Simulazione Power Tech non riuscita. Nessuna modifica inviata a eBay.");
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (blocked || !canApply) return;
    setBusy(true);
    try {
      const { data } = await api.post("/sync/stock");
      const result = `Power Tech · ${data.updated} aggiornate su eBay, ${data.skipped} escluse, ${data.errors} errori`;
      if (data.errors || !data.matched || data.updated < data.changed) toast.warning(result);
      else toast.success(result);
    } catch {
      toast.error("Aggiornamento non confermato. Controlla il registro prima di riprovare.");
    } finally {
      setPreview(null);
      setBusy(false);
      mutate();
      onComplete().catch(() => toast.error("Ricarica la pagina per vedere i dati aggiornati."));
    }
  };

  return (
    <section className="bg-white border border-[#E5E7EB] rounded-xl p-6 flex flex-wrap items-start content-start justify-between gap-4">
      <div className="min-w-0 space-y-2">
        <h3 className="font-heading text-lg font-semibold tracking-tight">Power Tech · Solo quantità</h3>
        <div data-testid="powertech-status" role="status" className="text-sm space-y-1">
          {error ? <p>Stato non disponibile</p> : !status ? <p>Verifica dello stato…</p> : (
            <>
              <p className="flex items-center gap-1.5 font-semibold">
                <Clock className="w-4 h-4 shrink-0" />
                {SYNC_STATUS[status.last_status] || (status.last_run ? "Esito sconosciuto" : "Nessuna esecuzione registrata")}
              </p>
              <p>Ultima esecuzione · {dateLabel(status.last_run)}</p>
              <p>Ultimo successo · {dateLabel(status.last_ok)}</p>
              {status.interval_minutes > 0 && <p className="text-xs text-[#6B7280]">Intervallo previsto di {status.interval_minutes} minuti</p>}
              {status.last_run && !running && status.summary && (
                <div className="text-xs space-y-1">
                  <p>{status.summary.updated} aggiornate · {status.summary.skipped} escluse · {status.summary.errors} errori</p>
                  {status.summary.message && <p className="break-words">{logMessage(status.summary.message)}</p>}
                </div>
              )}
            </>
          )}
        </div>
      </div>
      <Button data-testid="powertech-preview" onClick={simulate} disabled={blocked}
        className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
        <RefreshCw className={`w-4 h-4 mr-2 ${busy ? "animate-spin" : ""}`} />
        {busy && !preview ? "Simulazione…" : "Simula quantità"}
      </Button>
      <AlertDialog open={!!preview} onOpenChange={(open) => { if (!open && !busy) setPreview(null); }}>
        <AlertDialogContent className="max-w-[calc(100%-2rem)] sm:max-w-lg max-h-[85vh] overflow-y-auto">
          <AlertDialogHeader>
            <AlertDialogTitle>Simulazione Power Tech</AlertDialogTitle>
            <AlertDialogDescription>
              {busy ? "Aggiornamento delle quantità su eBay in corso…" : "Nessuna modifica inviata. La conferma rilegge le giacenze e aggiorna solo le quantità su eBay. I prezzi restano invariati."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {preview && (
            <div className="text-sm space-y-3">
              <p>{preview.matched} abbinate · {preview.changed} da aggiornare · {preview.skipped} escluse · {preview.errors} errori</p>
              {examples.length > 0 && (
                <div>
                  <p className="text-xs text-[#6B7280]">Anteprima di {examples.length} su {preview.changed} modifiche · attuale → proposta</p>
                  <ul className="divide-y divide-[#F3F4F6]">
                    {examples.map((item) => (
                      <li key={item.item_id} className="flex gap-3 justify-between py-2">
                        <div className="min-w-0">
                          <div className="truncate">{item.title}</div>
                          <div className="text-xs text-[#6B7280] break-all">SKU {item.sku} · eBay {item.item_id}</div>
                        </div>
                        <strong className="whitespace-nowrap">{item.quantity} → {item.target}</strong>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {preview.message && <p className="break-words">{logMessage(preview.message)}</p>}
              {preview.errors > 0 ? <p role="alert">Risolvi gli errori prima di aggiornare eBay.</p>
                : preview.changed === 0 && <p>Nessuna quantità da aggiornare.</p>}
            </div>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{canApply ? "Annulla" : "Chiudi"}</AlertDialogCancel>
            {canApply && (
              <Button data-testid={testId} onClick={apply} disabled={blocked} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
                {busy ? "Aggiornamento…" : "Conferma e aggiorna su eBay"}
              </Button>
            )}
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

function Kpi({ label, value, icon: Icon, accent, testId }) {
  return (
    <div data-testid={testId} className="card-hover bg-white border border-[#E5E7EB] rounded-xl p-6">
      <div className="flex items-center justify-between">
        <div className="text-[11px] uppercase tracking-[0.2em] text-[#6B7280] font-semibold">{label}</div>
        <div className={`w-8 h-8 rounded-md flex items-center justify-center ${accent}`}>
          <Icon className="w-4 h-4 text-white" />
        </div>
      </div>
      <div className="mt-4 font-heading text-3xl font-semibold tracking-tight">{value}</div>
    </div>
  );
}

export default function Dashboard() {
  const [stats, setStats] = useState(null);
  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    const [s, l] = await Promise.all([
      api.get("/dashboard/stats"),
      api.get("/sync/logs", { params: { limit: 8 } }),
    ]);
    setStats(s.data);
    setLogs(l.data);
  };

  useEffect(() => { load(); }, []);

  return (
    <div className="space-y-8 max-w-[1400px]">
      <div>
        <h2 className="font-heading text-3xl lg:text-4xl font-semibold tracking-tight">Panoramica integrazione</h2>
        <p className="text-[#6B7280] mt-2">Simula le quantità da aggiornare su eBay con il CSV di Power Tech. I prezzi restano invariati.</p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <Kpi testId="kpi-products" label="Prodotti totali" value={stats?.total_products ?? "—"} icon={Package} accent="bg-[#0053A0]" />
        <Kpi testId="kpi-listings" label="Inserzioni attive" value={stats?.listings_active ?? "—"} icon={ShoppingBag} accent="bg-[#10B981]" />
        <Kpi testId="kpi-oos" label="Esauriti" value={stats?.out_of_stock ?? "—"} icon={AlertTriangle} accent="bg-[#F59E0B]" />
        <Kpi testId="kpi-sources" label="Fonti CSV" value={stats?.sources ?? "—"} icon={Database} accent="bg-[#111827]" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <PowerTechSync testId="dashboard-sync-now" onComplete={load} busy={loading} setBusy={setLoading} />
        <div className="lg:order-first lg:col-span-2 bg-white border border-[#E5E7EB] rounded-xl p-6">
          <h3 className="font-heading text-lg font-semibold tracking-tight mb-4">Attività recenti</h3>
          <ul className="divide-y divide-[#F3F4F6]">
            {logs.length === 0 && <li className="text-sm text-[#6B7280] py-6">Nessuna attività. Aggiungi una fonte CSV per iniziare.</li>}
            {logs.map((l) => (
              <li key={l.id} data-testid={`log-row-${l.id}`} className="py-3 flex items-start gap-3">
                <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
                  l.status === "success" ? "bg-[#10B981]" : l.status === "error" ? "bg-[#EF4444]" : l.status === "warning" ? "bg-[#F59E0B]" : "bg-[#6B7280]"
                }`} />
                <div className="flex-1 min-w-0">
                  <div className="text-sm text-[#111827] break-words">{logMessage(l.message)}</div>
                  <div className="text-xs text-[#6B7280] mt-0.5">
                    {new Date(l.created_at).toLocaleString("it-IT")} · {l.kind}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
