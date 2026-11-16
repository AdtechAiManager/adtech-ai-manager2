import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { RefreshCw } from "lucide-react";

const KIND_LABEL = {
  fetch: "CSV",
  publish: "Pubblicazione",
  stock_sync: "Sync stock",
  cron: "Cron",
  alert: "Avviso email",
};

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
          <p className="text-[#6B7280] mt-1">Cronologia delle operazioni di import CSV, pubblicazioni e sync stock.</p>
        </div>
        <Button data-testid="logs-reload" onClick={load} variant="outline"><RefreshCw className="w-4 h-4 mr-2" /> Ricarica</Button>
      </div>

      <div className="bg-white border border-[#E5E7EB] rounded-xl divide-y divide-[#F3F4F6]">
        {logs.length === 0 && <div className="p-10 text-center text-sm text-[#6B7280]">Nessun log disponibile.</div>}
        {logs.map((l) => (
          <div key={l.id} data-testid={`logs-item-${l.id}`} className="p-4 flex items-start gap-4">
            <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
              l.status === "success" ? "bg-[#10B981]" : l.status === "error" ? "bg-[#EF4444]" : "bg-[#6B7280]"
            }`} />
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-[10px] uppercase tracking-wider font-semibold text-[#6B7280]">{KIND_LABEL[l.kind] || l.kind}</span>
                <span className="text-xs text-[#6B7280]">·</span>
                <span className="text-xs text-[#6B7280]">{new Date(l.created_at).toLocaleString("it-IT")}</span>
              </div>
              <div className="text-sm mt-0.5">{l.message}</div>
              {l.details && Object.keys(l.details).length > 0 && (
                <pre className="mt-2 text-[11px] bg-[#F9FAFB] border border-[#F3F4F6] rounded-md p-2 overflow-auto text-[#374151]">{JSON.stringify(l.details, null, 2)}</pre>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
