import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { ShoppingBag, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";

const STATUS = {
  ACTIVE: { label: "Attiva", cls: "bg-[#DCFCE7] text-[#15803D]" },
  OUT_OF_STOCK: { label: "Esaurita", cls: "bg-[#FEE2E2] text-[#B91C1C]" },
  ENDED: { label: "Terminata", cls: "bg-[#F3F4F6] text-[#6B7280]" },
  ERROR: { label: "Errore", cls: "bg-[#FEE2E2] text-[#B91C1C]" },
};

export default function Listings() {
  const [listings, setListings] = useState([]);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    const { data } = await api.get("/listings");
    setListings(data);
  };
  useEffect(() => { load(); }, []);

  const resync = async () => {
    setLoading(true);
    try {
      await api.post("/sync/stock");
      toast.success("Sync eseguito");
      load();
    } catch { toast.error("Errore sync"); }
    finally { setLoading(false); }
  };

  return (
    <div className="space-y-6 max-w-[1500px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Inserzioni eBay</h2>
          <p className="text-[#6B7280] mt-1">Inserzioni pubblicate. Stock e prezzo sono allineati dal CSV fornitore ogni ora.</p>
        </div>
        <Button data-testid="listings-resync" onClick={resync} disabled={loading} variant="outline">
          <RefreshCw className={`w-4 h-4 mr-2 ${loading ? "animate-spin" : ""}`} /> Risincronizza
        </Button>
      </div>

      <div className="bg-white border border-[#E5E7EB] rounded-xl overflow-hidden">
        {listings.length === 0 ? (
          <div className="p-16 text-center">
            <ShoppingBag className="w-8 h-8 mx-auto text-[#9CA3AF]" />
            <div className="mt-3 font-heading font-semibold">Nessuna inserzione</div>
            <p className="text-sm text-[#6B7280] mt-1">Pubblica prodotti dal catalogo per crearne.</p>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-[#F9FAFB] text-[#374151]">
              <tr>
                <th className="px-4 py-3 text-left font-semibold">Item eBay</th>
                <th className="px-4 py-3 text-left font-semibold">SKU</th>
                <th className="px-4 py-3 text-left font-semibold">Titolo</th>
                <th className="px-4 py-3 text-right font-semibold">Prezzo</th>
                <th className="px-4 py-3 text-right font-semibold">Stock</th>
                <th className="px-4 py-3 text-left font-semibold">Stato</th>
                <th className="px-4 py-3 text-left font-semibold">Modalità</th>
                <th className="px-4 py-3 text-left font-semibold">Ultimo sync</th>
              </tr>
            </thead>
            <tbody>
              {listings.map((l) => {
                const s = STATUS[l.status] || STATUS.ENDED;
                return (
                  <tr key={l.id} data-testid={`listing-row-${l.id}`} className="border-t border-[#F3F4F6] row-hover">
                    <td className="px-4 py-3 font-mono text-xs text-[#0053A0] font-semibold">{l.ebay_item_id}</td>
                    <td className="px-4 py-3 font-mono text-xs text-[#6B7280]">{l.sku}</td>
                    <td className="px-4 py-3 max-w-[380px] truncate">{l.title}</td>
                    <td className="px-4 py-3 text-right font-semibold">€ {l.price.toFixed(2)}</td>
                    <td className="px-4 py-3 text-right font-semibold">{l.quantity}</td>
                    <td className="px-4 py-3">
                      <Badge className={`${s.cls} hover:${s.cls} border-0`}>{s.label}</Badge>
                      {l.error && <div className="text-[11px] text-[#B91C1C] mt-1">{l.error}</div>}
                    </td>
                    <td className="px-4 py-3">
                      <span data-testid={`listing-mode-${l.id}`} className={`text-[11px] font-bold uppercase tracking-wider ${l.mode === "live" ? "text-[#047857]" : "text-[#92400E]"}`}>
                        {l.mode === "live" ? "Live" : "Mock"}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-[#6B7280]">{new Date(l.last_synced_at).toLocaleString("it-IT")}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
