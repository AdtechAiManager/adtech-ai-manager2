import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { RefreshCw } from "lucide-react";

const KIND_LABEL = {
  fetch: "CSV",
  publish: "Pubblicazione",
  stock_sync: "Sincronizzazione scorte",
  powertech: "Quantità Power Tech",
  powertech_sync: "Quantità Power Tech",
  powertech_preview: "Simulazione Power Tech",
  cron: "Esecuzione programmata",
  alert: "Avviso email",
};

const STATUS_LABEL = { success: "Completata", warning: "Con avvisi", error: "Errore", running: "In corso" };

// I dettagli grezzi possono includere URL privati dei fornitori.
const COUNTS = {
  rows: "Righe", imported: "Importati", matched: "Abbinate", changed: "Differenze",
  updated: "Aggiornamenti", skipped: "Escluse", errors: "Errori", went_out_of_stock: "Esauriti",
};

function LogCounts({ details }) {
  const counts = Object.entries(COUNTS)
    .filter(([key]) => Number.isInteger(details?.[key]))
    .map(([key, label]) => `${label} ${details[key]}`);
  return counts.length ? <div className="mt-1 text-xs text-[#6B7280]">{counts.join(" · ")}</div> : null;
}

export function logMessage(message = "") {
  return message.replace(/https?:\/\/\S+/gi, "[URL riservato]")
    .replace(/\S+@\S+\.\S+/g, "[email]")
    .replace(/(?:bearer\s+|(?:[\w-]*token|api[_-]?key|password|secret)\s*[:=]\s*)\S+/gi, "[riservato]");
}

export default function Logs() {
  const [logs, setLogs] = useState([]);

  const load = async () => {
    const { data } = await api.get("/sync/logs", { params: { limit: 100 } });
    setLogs(data);
  };
  useEffect(() => { load(); }, []);

  return (
    <div className="space-y-6 max-w-[1200px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Log di sincronizzazione</h2>
          <p className="text-[#6B7280] mt-1">Importazioni CSV, pubblicazioni e aggiornamenti delle quantità Power Tech su eBay.</p>
        </div>
        <Button data-testid="logs-reload" onClick={load} variant="outline"><RefreshCw className="w-4 h-4 mr-2" /> Ricarica</Button>
      </div>

      <div className="bg-white border border-[#E5E7EB] rounded-xl divide-y divide-[#F3F4F6]">
        {logs.length === 0 && <div className="p-10 text-center text-sm text-[#6B7280]">Nessun log disponibile.</div>}
        {logs.map((l) => (
          <div key={l.id} data-testid={`logs-item-${l.id}`} className="p-4 flex items-start gap-4">
            <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
              l.status === "success" ? "bg-[#10B981]" : l.status === "error" ? "bg-[#EF4444]" : l.status === "warning" ? "bg-[#F59E0B]" : "bg-[#6B7280]"
            }`} />
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[10px] uppercase tracking-wider font-semibold text-[#6B7280]">{KIND_LABEL[l.kind] || l.kind}</span>
                <span className="text-xs font-medium">{STATUS_LABEL[l.status]}</span>
                <span className="text-xs text-[#6B7280]">·</span>
                <span className="text-xs text-[#6B7280]">{new Date(l.created_at).toLocaleString("it-IT")}</span>
              </div>
              <div className="text-sm mt-0.5 break-words">{logMessage(l.message)}</div>
              <LogCounts details={l.details} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
