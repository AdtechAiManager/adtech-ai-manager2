import { useEffect, useMemo, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Search, PackageX, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { CatalogFilters } from "@/components/CatalogFilters";
import { AspectFillDialog } from "@/components/AspectFillDialog";
import { BulkUpload } from "@/components/BulkUpload";
import { UpdateEbayListing } from "@/components/UpdateEbayListing";
import { compareCatalog } from "@/lib/catalogComparison";

const MAX_ROWS = 300;
const MAX_SUGGEST = 50;
const MATCH_LABELS = {
  present: "Già su eBay", absent: "Nuovo candidato", ambiguous: "Da verificare", unknown: "Non verificato",
};
const SNAPSHOT_MAX_AGE = 15 * 60 * 1000;

export default function Catalog() {
  const [products, setProducts] = useState([]);
  const [selected, setSelected] = useState(new Set());
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [filters, setFilters] = useState({ category: "", brand: "", available: false });
  const [suggest, setSuggest] = useState({});
  const [suggesting, setSuggesting] = useState(false);
  const [fillFor, setFillFor] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [checkVersion, setCheckVersion] = useState(0);
  const [updating, setUpdating] = useState(null);
  const checked = comparison?.products === products ? comparison : null;

  useEffect(() => {
    if (!products.length) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    let pending = false;
    let timer;
    async function check() {
      if (pending || signal.aborted) return;
      clearTimeout(timer);
      pending = true;
      const progress = (message) => {
        if (!signal.aborted) setComparison({ products, message });
      };
      progress("Confronto con le inserzioni attive…");
      try {
        const result = await compareCatalog(products.map((p) => p.id), signal, progress);
        if (signal.aborted) return;
        setComparison({ products, ...result });
        const expires = Date.parse(result.importedAt) + SNAPSHOT_MAX_AGE;
        const delay = Number.isFinite(expires) ? Math.max(1000, expires - Date.now() + 1000) : SNAPSHOT_MAX_AGE;
        timer = setTimeout(() => { if (!document.hidden) check(); }, delay);
      } catch (e) {
        if (!signal.aborted) setComparison({ products, error: formatApiError(e, "Confronto con eBay non disponibile.") });
      } finally {
        pending = false;
      }
    }
    check();
    window.addEventListener("focus", check);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus", check);
    };
  }, [products, checkVersion]);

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

  const canPublish = (product) => checked?.rows?.get(product.id)?.status === "absent";
  const publishable = bulkScope.filter(canPublish);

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
  const refreshCatalog = async () => {
    try { await load(); } catch { toast.error("Ricarica il catalogo per aggiornare gli stati."); }
  };
  const afterPublication = () => {
    setSelected(new Set());
    return refreshCatalog();
  };

  return (
    <div className="space-y-6 max-w-[1500px]">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Catalogo prodotti</h2>
          <p className="text-[#6B7280] mt-1">Controlla la bozza di un articolo o seleziona più prodotti per prepararli insieme.</p>
        </div>
        <BulkUpload products={publishable} disabled={suggesting} onFinished={afterPublication} onSaved={refreshCatalog} />
      </div>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="relative w-full sm:w-[260px]">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[#9CA3AF]" />
          <Input data-testid="cat-search" placeholder="Cerca SKU o titolo…" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} className="pl-9 w-full" />
        </div>
        <div className="flex flex-wrap gap-3 items-center">
          <Button data-testid="cat-suggest" variant="outline" disabled={!bulkScope.length || suggesting} onClick={findCategories}>
            <Wand2 className={`w-4 h-4 mr-2 ${suggesting ? "animate-pulse" : ""}`} /> {suggesting ? "Cerco…" : "Trova categorie eBay"}
          </Button>
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 flex-wrap">
        <CatalogFilters products={products} filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} />
      </div>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <span data-testid="cat-count" className="text-xs text-[#6B7280]">
          {filtered.length} prodotti · {bulkScope.length} selezionati
          {bulkScope.length > 0 && ` · ${publishable.length} nuovi da pubblicare`}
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

      {products.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-sm text-gray-600">
          {checked?.error ? (
            <><span role="alert">{checked.error}</span><Button variant="outline" size="sm" onClick={() => setCheckVersion((value) => value + 1)}>Ricontrolla eBay</Button></>
          ) : !checked?.rows ? (
            <span role="status">{checked?.message || "Confronto con le inserzioni attive…"}</span>
          ) : (
            <><span>Inserzioni eBay verificate il {new Date(checked.importedAt).toLocaleString("it-IT")}.</span>
              {checked.unidentified > 0 && <span>{checked.unidentified} inserzioni con dati identificativi incompleti.</span>}</>
          )}
        </div>
      )}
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
                  <th className="px-4 py-3 text-right font-semibold">Prezzo catalogo</th>
                  <th className="px-4 py-3 text-right font-semibold">Stock</th>
                  <th className="px-4 py-3 text-left font-semibold">Stato eBay</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((p) => {
                  const result = checked?.rows?.get(p.id);
                  const match = result?.status === "present" ? result.match : null;
                  return (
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
                          {((!result && !p.published) || result?.status === "absent") && (
                            <BulkUpload single products={[p]} disabled={suggesting || !canPublish(p)} onFinished={refreshCatalog} onSaved={refreshCatalog} />
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-[#6B7280]">{p.sku}</td>
                    <td data-testid={`cat-ebay-category-${p.id}`} className="px-4 py-3 text-xs max-w-[220px]">
                      {p.ebay_category_id ? (
                        <div className="truncate"><span className="font-semibold">{p.ebay_category_name || "Categoria"}</span> <span className="font-mono text-[#6B7280]">#{p.ebay_category_id}</span></div>
                      ) : <span className="text-[#9CA3AF]">automatica in anteprima</span>}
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
                      {suggest[p.id]?.ebay_category_id && !suggest[p.id].error && !suggest[p.id].missing_aspects?.length && (
                        <div data-testid={`cat-ready-${p.id}`} className="text-[#047857] font-semibold">Campi obbligatori compilati</div>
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
                      <Badge variant="outline" className={match ? "text-emerald-700" : "text-gray-700"}>
                        {MATCH_LABELS[result?.status] || MATCH_LABELS.unknown}
                      </Badge>
                      {result?.reason && <div className="mt-1 max-w-xs text-xs text-gray-600">{result.reason}</div>}
                      {!!result?.listing_ids?.length && (
                        <div className="mt-1 flex flex-wrap gap-x-2 text-xs">
                          {result.listing_ids.map((id) => <a key={id} href={`https://www.ebay.it/itm/${encodeURIComponent(id)}`}
                            target="_blank" rel="noopener noreferrer" className="text-[#0053A0] underline">Oggetto {id}</a>)}
                        </div>
                      )}
                      {match && (
                        <button type="button" className="mt-1 block text-left text-xs font-semibold text-[#0053A0] underline"
                          onClick={() => setUpdating({ product: p, match })}>Aggiorna su eBay</button>
                      )}
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {updating && <UpdateEbayListing product={updating.product} match={updating.match} onClose={() => setUpdating(null)} onUpdated={() => {
        setUpdating(null);
        toast.success("Inserzione aggiornata su eBay");
        setCheckVersion((value) => value + 1);
      }} />}
      <AspectFillDialog product={fillFor} missing={fillFor ? suggest[fillFor.id]?.missing_detail || [] : []} open={!!fillFor}
        onOpenChange={(v) => !v && setFillFor(null)} onSaved={() => fillFor && refreshOne(fillFor.id)} />
    </div>
  );
}
