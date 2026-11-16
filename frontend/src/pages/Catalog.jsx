import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Search, Upload, PackageX } from "lucide-react";
import { toast } from "sonner";

export default function Catalog() {
  const [products, setProducts] = useState([]);
  const [selected, setSelected] = useState(new Set());
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const { data } = await api.get("/products");
    setProducts(data);
  };
  useEffect(() => { load(); }, []);

  const filtered = useMemo(() => {
    const s = q.toLowerCase();
    return products.filter((p) => !s || p.title.toLowerCase().includes(s) || p.sku.toLowerCase().includes(s));
  }, [products, q]);

  const toggle = (id) => {
    const n = new Set(selected);
    if (n.has(id)) n.delete(id); else n.add(id);
    setSelected(n);
  };
  const toggleAll = () => {
    if (selected.size === filtered.length) setSelected(new Set());
    else setSelected(new Set(filtered.map((p) => p.id)));
  };

  const publish = async () => {
    if (selected.size === 0) return toast.error("Seleziona almeno un prodotto");
    setBusy(true);
    try {
      const { data } = await api.post("/products/bulk-publish", { product_ids: Array.from(selected) });
      const label = data.mode === "live" ? "eBay" : "eBay (MOCK)";
      if (data.published) toast.success(`Pubblicati ${data.published} prodotti su ${label}`);
      if (data.errors?.length) toast.error(`${data.errors.length} errori: ${data.errors[0].sku} — ${data.errors[0].error.slice(0, 160)}`);
      setSelected(new Set());
      load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore pubblicazione");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6 max-w-[1500px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Catalogo prodotti</h2>
          <p className="text-[#6B7280] mt-1">Prodotti importati dai CSV fornitori. Seleziona quelli da pubblicare su eBay.</p>
        </div>
        <div className="flex gap-3 items-center">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[#9CA3AF]" />
            <Input data-testid="cat-search" placeholder="Cerca SKU o titolo…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-9 w-[260px]" />
          </div>
          <Button data-testid="cat-publish" disabled={selected.size === 0 || busy} onClick={publish} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
            <Upload className="w-4 h-4 mr-2" /> Pubblica su eBay ({selected.size})
          </Button>
        </div>
      </div>

      <div className="bg-white border border-[#E5E7EB] rounded-xl overflow-hidden">
        {filtered.length === 0 ? (
          <div className="p-16 text-center">
            <PackageX className="w-8 h-8 mx-auto text-[#9CA3AF]" />
            <div className="mt-3 font-heading font-semibold">Nessun prodotto</div>
            <p className="text-sm text-[#6B7280] mt-1">Importa un CSV fornitore per vedere i prodotti qui.</p>
          </div>
        ) : (
          <div className="overflow-auto">
            <table className="w-full text-sm">
              <thead className="bg-[#F9FAFB] text-[#374151]">
                <tr>
                  <th className="px-4 py-3 text-left w-10">
                    <Checkbox data-testid="cat-select-all" checked={selected.size > 0 && selected.size === filtered.length} onCheckedChange={toggleAll} />
                  </th>
                  <th className="px-4 py-3 text-left font-semibold">Prodotto</th>
                  <th className="px-4 py-3 text-left font-semibold">SKU</th>
                  <th className="px-4 py-3 text-right font-semibold">Prezzo eBay</th>
                  <th className="px-4 py-3 text-right font-semibold">Stock</th>
                  <th className="px-4 py-3 text-left font-semibold">Stato eBay</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((p) => (
                  <tr key={p.id} data-testid={`cat-row-${p.id}`} className="border-t border-[#F3F4F6] row-hover">
                    <td className="px-4 py-3">
                      <Checkbox data-testid={`cat-check-${p.id}`} checked={selected.has(p.id)} onCheckedChange={() => toggle(p.id)} />
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3 min-w-0">
                        <img src={p.image} alt="" className="w-10 h-10 rounded-md object-cover bg-[#F3F4F6] shrink-0" onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
                        <div className="min-w-0">
                          <div className="font-semibold truncate max-w-[340px]">{p.title}</div>
                          {p.category && <div className="text-xs text-[#6B7280] truncate">{p.category}</div>}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-[#6B7280]">{p.sku}</td>
                    <td className="px-4 py-3 text-right">
                      <div data-testid={`cat-price-${p.id}`} className="font-semibold">€ {p.price.toFixed(2)}</div>
                      {p.cost_price !== p.price && <div className="text-[11px] text-[#6B7280]">costo € {(p.cost_price ?? 0).toFixed(2)}</div>}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span className={p.quantity === 0 ? "text-[#EF4444] font-semibold" : "font-semibold"}>{p.quantity}</span>
                    </td>
                    <td className="px-4 py-3">
                      {p.published ? (
                        <Badge className="bg-[#DCFCE7] text-[#15803D] hover:bg-[#DCFCE7] border-0">Pubblicato</Badge>
                      ) : (
                        <Badge variant="outline" className="text-[#6B7280]">Non pubblicato</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
