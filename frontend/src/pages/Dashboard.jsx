import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Package, ShoppingBag, AlertTriangle, Database, RefreshCw, CheckCircle2, Clock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";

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

  const runSync = async () => {
    setLoading(true);
    try {
      const { data } = await api.post("/sync/stock");
      toast.success(`Sync completato: ${data.updated} aggiornati, ${data.imported} nuovi`);
      await load();
    } catch (e) {
      toast.error("Errore durante il sync");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-8 max-w-[1400px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl lg:text-4xl font-semibold tracking-tight">Panoramica integrazione</h2>
          <p className="text-[#6B7280] mt-2">Stato della sincronizzazione fornitore → eBay, aggiornato in tempo reale dal CSV.</p>
        </div>
        <Button data-testid="dashboard-sync-now" onClick={runSync} disabled={loading} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
          <RefreshCw className={`w-4 h-4 mr-2 ${loading ? "animate-spin" : ""}`} />
          Sincronizza ora
        </Button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <Kpi testId="kpi-products" label="Prodotti totali" value={stats?.total_products ?? "—"} icon={Package} accent="bg-[#0053A0]" />
        <Kpi testId="kpi-listings" label="Inserzioni attive" value={stats?.listings_active ?? "—"} icon={ShoppingBag} accent="bg-[#10B981]" />
        <Kpi testId="kpi-oos" label="Esauriti" value={stats?.out_of_stock ?? "—"} icon={AlertTriangle} accent="bg-[#F59E0B]" />
        <Kpi testId="kpi-sources" label="Fonti CSV" value={stats?.sources ?? "—"} icon={Database} accent="bg-[#111827]" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 bg-white border border-[#E5E7EB] rounded-xl p-6">
          <div className="flex items-center justify-between mb-4">
            <h3 className="font-heading text-lg font-semibold tracking-tight">Attività recenti</h3>
            <span className="text-xs text-[#6B7280] inline-flex items-center gap-1.5">
              <Clock className="w-3 h-3" /> Ultimo sync: {stats?.last_sync_at ? new Date(stats.last_sync_at).toLocaleString("it-IT") : "mai"}
            </span>
          </div>
          <ul className="divide-y divide-[#F3F4F6]">
            {logs.length === 0 && <li className="text-sm text-[#6B7280] py-6">Nessuna attività. Aggiungi una fonte CSV per iniziare.</li>}
            {logs.map((l) => (
              <li key={l.id} data-testid={`log-row-${l.id}`} className="py-3 flex items-start gap-3">
                <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
                  l.status === "success" ? "bg-[#10B981]" : l.status === "error" ? "bg-[#EF4444]" : "bg-[#6B7280]"
                }`} />
                <div className="flex-1 min-w-0">
                  <div className="text-sm text-[#111827]">{l.message}</div>
                  <div className="text-xs text-[#6B7280] mt-0.5">
                    {new Date(l.created_at).toLocaleString("it-IT")} · {l.kind}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </div>

        <div className="bg-white border border-[#E5E7EB] rounded-xl p-6">
          <h3 className="font-heading text-lg font-semibold tracking-tight mb-4">Schedulazione</h3>
          <div className="space-y-4">
            <div className="flex items-start gap-3">
              <CheckCircle2 className="w-4 h-4 text-[#10B981] mt-0.5" />
              <div>
                <div className="text-sm font-semibold">Sync orario attivo</div>
                <div className="text-xs text-[#6B7280]">Ogni ora il sistema scarica i CSV fornitori e aggiorna stock e prezzi delle inserzioni.</div>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <CheckCircle2 className="w-4 h-4 text-[#10B981] mt-0.5" />
              <div>
                <div className="text-sm font-semibold">Mapping flessibile</div>
                <div className="text-xs text-[#6B7280]">Associa liberamente le colonne del CSV ai campi eBay.</div>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <CheckCircle2 className="w-4 h-4 text-[#10B981] mt-0.5" />
              <div>
                <div className="text-sm font-semibold">Pubblicazione manuale</div>
                <div className="text-xs text-[#6B7280]">Seleziona prodotti dal catalogo e pubblica in bulk su eBay (mock).</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
