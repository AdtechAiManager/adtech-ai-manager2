import { useEffect, useMemo, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Search, Upload, PackageX, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { CatalogFilters } from "@/components/CatalogFilters";
import { AspectFillDialog } from "@/components/AspectFillDialog";
import { BulkUpload } from "@/components/BulkUpload";

const MAX_ROWS = 300;
const MAX_SUGGEST = 50;

export default function Catalog() {
  const [products, setProducts] = useState([]);
  const [selected, setSelected] = useState(new Set());
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState({ category: "", brand: "", available: false });
  const [suggest, setSuggest] = useState({});
  const [suggesting, setSuggesting] = useState(false);
  const [fillFor, setFillFor] = useState(null);

  const refreshOne = async (id, withAlternatives = false) => {
    const { data } = await api.post("/products/suggest-categories", { product_ids: [id], alternatives: withAlternatives });
    setSuggest((prev) => ({ ...prev, [id]: { ...data[0], alternatives: prev[id]?.alternatives?.length ? prev[id].alternatives : data[0].alternatives } }));
  };

  const load = async () => {
    const { data } = await api.get("/products");
    setProducts(data);
  };
  useEffect(() => { load(); }, []);

  const filtered = useMemo(() => {
    const s = q.toLowerCase();
    return products.filter((p) => (!s || p.title.toLowerCase().includes(s) || p.sku.toLowerCase().includes(s))
      && (!filters.category || p.category === filters.category)
      && (!filters.brand || p.brand === filters.brand)
      && (!filters.available || p.quantity > 0));
  }, [products, q, filters]);
  const bulkScope = filtered.filter((p) => selected.has(p.id));

  const changeCategory = async (p, el) => {
    const name = el.options[el.selectedIndex].text.split(" (")[0];
    try {
      await api.post(`/products/${p.id}/category`, { ebay_category_id: el.value, ebay_category_name: name });
      await refreshOne(p.id);
      toast.success(`Categoria impostata: ${name}`);
      load();
    } catch (e) {
      toast.error(formatApiError(e));
    }
  };

  const findCategories = async () => {
    const ids = bulkScope.slice(0, MAX_SUGGEST).map(p => p.id);
    if (!ids.length) return toast.error("Seleziona almeno un prodotto");
    if (bulkScope.length > MAX_SUGGEST) toast.info(`Cerco le categorie per i primi ${MAX_SUGGEST} prodotti selezionati`);
    setSuggesting(true);
    try {
      const { data } = await api.post("/products/suggest-categories", { product_ids: ids });
      setSuggest((prev) => ({ ...prev, ...Object.fromEntries(data.map((r) => [r.id, r])) }));
      const missing = data.filter((r) => r.missing_aspects?.length).length;
      toast.success(`Categorie trovate per ${data.filter((r) => r.ebay_category_id).length} prodotti` + (missing ? `, ${missing} con caratteristiche da completare` : ""));
      load();
    } catch (e) {
      toast.error(formatApiError(e, "Ricerca categorie non riuscita"));
    } finally {
      setSuggesting(false);
    }
  };

  const toggle = (id) => {
    const n = new Set(selected);
    if (n.has(id)) n.delete(id); else n.add(id);
    setSelected(n);
  };
  const pages = Math.ceil(filtered.length / MAX_ROWS);
  const currentPage = Math.max(0, Math.min(page, pages - 1));
  const visible = filtered.slice(currentPage * MAX_ROWS, (currentPage + 1) * MAX_ROWS);
  const allChecked = visible.every((p) => selected.has(p.id));
  const toggleAll = () => {
    const next = new Set(selected);
    for (const p of visible) {
      if (allChecked) next.delete(p.id);
      else next.add(p.id);
    }
    setSelected(next);
  };
  const publish = async () => {
    if (selected.size !== 1 || bulkScope.length !== 1 || busy) return;
    const product = bulkScope[0];
    if (!window.confirm(`Pubblicare su eBay questo prodotto?\n\n${product.title}\nSKU ${product.sku} · € ${product.price.toFixed(2)} · Quantità ${product.quantity}`)) return;
    setBusy(true);
    try {
      const { data } = await api.post("/products/bulk-publish", { product_ids: Array.from(selected) });
      const label = data.mode === "live" ? "eBay" : "eBay (MOCK)";
      if (data.published) toast.success(`Pubblicati ${data.published} prodotti su ${label}`);
      if (data.errors?.length) toast.error(`${data.errors.length} errori: ${data.errors[0].sku} — ${data.errors[0].error.slice(0, 220)}`, { duration: 12000 });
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
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Catalogo prodotti</h2>
          <p className="text-[#6B7280] mt-1">Seleziona i prodotti e usa “Carica in massa” per scegliere quali pubblicare su eBay.</p>
        </div>
        <BulkUpload products={bulkScope} disabled={busy || suggesting}
          onFinished={async () => {
            setSelected(new Set());
            try { await load(); } catch { toast.error("Ricarica il catalogo per aggiornare gli stati."); }
          }} />
      </div>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="relative w-full sm:w-[260px]">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[#9CA3AF]" />
          <Input data-testid="cat-search" placeholder="Cerca SKU o titolo…" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} className="pl-9 w-full" />
        </div>
        <div className="flex flex-wrap gap-3 items-center">
          <Button data-testid="cat-suggest" variant="outline" disabled={!bulkScope.length || suggesting || busy} onClick={findCategories}>
            <Wand2 className={`w-4 h-4 mr-2 ${suggesting ? "animate-pulse" : ""}`} /> {suggesting ? "Cerco…" : "Trova categorie eBay"}
          </Button>
          {selected.size === 1 && bulkScope.length === 1 && (
            <Button data-testid="cat-publish" variant="outline" disabled={busy || suggesting} onClick={publish}>
              <Upload className="w-4 h-4" /> Pubblica singolo
            </Button>
          )}
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 flex-wrap">
        <CatalogFilters products={products} filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} />
      </div>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <span data-testid="cat-count" className="text-xs text-[#6B7280]">
          {filtered.length} prodotti · {bulkScope.length} selezionati
          {selected.size > bulkScope.length && ` · ${selected.size - bulkScope.length} fuori filtro esclusi`}
          {selected.size > 0 && <button className="ml-3 text-[#0053A0] hover:underline" onClick={() => setSelected(new Set())}>Azzera selezione</button>}
        </span>
        {pages > 1 && (
          <div className="flex gap-2 items-center text-xs">
            <Button variant="outline" size="sm" disabled={!currentPage} onClick={() => setPage(currentPage - 1)}>Indietro</Button>
            {currentPage + 1} di {pages}
            <Button data-testid="cat-next" variant="outline" size="sm" disabled={currentPage + 1 >= pages} onClick={() => setPage(currentPage + 1)}>Avanti</Button>
          </div>
        )}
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
                    <Checkbox data-testid="cat-select-all" aria-label="Seleziona la pagina" checked={allChecked} onCheckedChange={toggleAll} />
                  </th>
                  <th className="px-4 py-3 text-left font-semibold">Prodotto</th>
                  <th className="px-4 py-3 text-left font-semibold">SKU</th>
                  <th className="px-4 py-3 text-left font-semibold">Categoria eBay</th>
                  <th className="px-4 py-3 text-right font-semibold">Prezzo eBay</th>
                  <th className="px-4 py-3 text-right font-semibold">Stock</th>
                  <th className="px-4 py-3 text-left font-semibold">Stato eBay</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((p) => (
                  <tr key={p.id} data-testid={`cat-row-${p.id}`} className="border-t border-[#F3F4F6] row-hover">
                    <td className="px-4 py-3">
                      <Checkbox data-testid={`cat-check-${p.id}`} aria-label={`Seleziona ${p.sku}`} checked={selected.has(p.id)} onCheckedChange={() => toggle(p.id)} />
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3 min-w-0">
                        <img src={p.image} alt="" className="w-10 h-10 rounded-md object-cover bg-[#F3F4F6] shrink-0" onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
                        <div className="min-w-0">
                          <div className="font-semibold truncate max-w-[340px]">{p.title}</div>
                          {(p.category || p.brand) && <div className="text-xs text-[#6B7280] truncate">{[p.brand, p.category].filter(Boolean).join(" · ")}</div>}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-[#6B7280]">{p.sku}</td>
                    <td data-testid={`cat-ebay-category-${p.id}`} className="px-4 py-3 text-xs max-w-[220px]">
                      {p.ebay_category_id ? (
                        <div className="truncate"><span className="font-semibold">{p.ebay_category_name || "Categoria"}</span> <span className="font-mono text-[#6B7280]">#{p.ebay_category_id}</span></div>
                      ) : <span className="text-[#9CA3AF]">automatica alla pubblicazione</span>}
                      {p.ebay_category_id && !(suggest[p.id]?.alternatives?.length > 1) && (
                        <button data-testid={`cat-change-${p.id}`} onClick={() => refreshOne(p.id, true)} className="text-[#0053A0] hover:underline">Cambia categoria</button>
                      )}
                      {suggest[p.id]?.alternatives?.length > 1 && (
                        <select data-testid={`cat-alt-${p.id}`} value={p.ebay_category_id} onChange={(e) => changeCategory(p, e.target)} className="mt-1 w-full text-xs border border-[#E5E7EB] rounded px-1 py-0.5 bg-white">
                          {suggest[p.id].alternatives.map((a) => <option key={a.id} value={a.id}>{a.name} ({a.path.split(" > ").slice(-1)[0] || a.id})</option>)}
                        </select>
                      )}
                      {suggest[p.id]?.missing_aspects?.length > 0 && (
                        <div className="flex items-center gap-1.5 mt-0.5">
                          <span className="text-[#92400E] truncate" title={suggest[p.id].missing_aspects.join(", ")}>Mancano: {suggest[p.id].missing_aspects.join(", ")}</span>
                          <button data-testid={`cat-fill-${p.id}`} onClick={() => setFillFor(p)} className="shrink-0 font-semibold text-[#0053A0] hover:underline">Compila</button>
                        </div>
                      )}
                      {suggest[p.id] && !suggest[p.id].error && !suggest[p.id].missing_aspects?.length && (
                        <div data-testid={`cat-ready-${p.id}`} className="text-[#047857] font-semibold">Pronto per eBay</div>
                      )}
                      {suggest[p.id]?.error && <div className="text-[#B91C1C] truncate" title={suggest[p.id].error}>{suggest[p.id].error}</div>}
                    </td>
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
      <AspectFillDialog product={fillFor} missing={fillFor ? suggest[fillFor.id]?.missing_detail || [] : []} open={!!fillFor}
        onOpenChange={(v) => !v && setFillFor(null)} onSaved={() => fillFor && refreshOne(fillFor.id)} />
    </div>
  );
}
