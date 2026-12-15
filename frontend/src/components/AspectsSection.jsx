import { useEffect, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { AspectPriority } from "@/components/ListingDraft";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Search, Tags, Save } from "lucide-react";
import { toast } from "sonner";

const NONE = "__none__";

const CategoryPicker = ({ categoryId, onPick }) => {
  const [q, setQ] = useState("");
  const [results, setResults] = useState([]);
  const [busy, setBusy] = useState(false);

  const search = async () => {
    if (q.trim().length < 2) return;
    setBusy(true);
    try {
      const { data } = await api.get("/ebay/categories/suggest", { params: { q } });
      setResults(data);
      if (!data.length) toast.info("Nessuna categoria trovata");
    } catch (e) {
      toast.error(formatApiError(e, "Errore ricerca categorie"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex gap-2">
        <Input data-testid="aspects-cat-search" placeholder="Cerca categoria eBay (es. olio d'oliva)" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} />
        <Button data-testid="aspects-cat-search-btn" variant="outline" onClick={search} disabled={busy}><Search className="w-4 h-4" /></Button>
      </div>
      {results.length > 0 && (
        <div className="border border-[#E5E7EB] rounded-md max-h-48 overflow-auto divide-y divide-[#F3F4F6]">
          {results.map((r) => (
            <button key={r.id} data-testid={`aspects-cat-option-${r.id}`} onClick={() => { onPick(r.id); setResults([]); }} className={`w-full text-left px-3 py-2 text-sm hover:bg-[#F9FAFB] transition-colors ${r.id === categoryId ? "bg-[#EEF2F7]" : ""}`}>
              <div className="font-semibold">{r.name} <span className="font-mono text-xs text-[#6B7280]">#{r.id}</span></div>
              <div className="text-[11px] text-[#6B7280] truncate">{r.path}</div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

const AspectRow = ({ aspect, rule, headers, onChange }) => (
  <div data-testid={`aspect-row-${aspect.name}`} className="grid grid-cols-1 md:grid-cols-5 gap-2 items-center py-2">
    <div className="md:col-span-2 min-w-0">
      <div className="text-sm font-semibold truncate">{aspect.name}</div>
      <div className="flex flex-wrap items-center gap-1">
        {aspect.required && <Badge className="bg-[#FEE2E2] text-[#B91C1C] hover:bg-[#FEE2E2] border-0 text-[10px]">Obbligatoria</Badge>}
        <AspectPriority aspect={aspect} />
      </div>
    </div>
    <div className="md:col-span-3 grid grid-cols-2 gap-2">
      <Select value={rule.column || NONE} onValueChange={(v) => onChange({ ...rule, column: v === NONE ? null : v })}>
        <SelectTrigger data-testid={`aspect-col-${aspect.name}`}><SelectValue placeholder="Colonna CSV" /></SelectTrigger>
        <SelectContent>
          <SelectItem value={NONE}>— nessuna colonna —</SelectItem>
          {headers.map((h) => <SelectItem key={h} value={h}>{h}</SelectItem>)}
        </SelectContent>
      </Select>
      <Input data-testid={`aspect-val-${aspect.name}`} list={`vals-${aspect.name}`} placeholder={rule.column ? "Valore se vuoto" : "Valore fisso"} value={rule.value || ""} onChange={(e) => onChange({ ...rule, value: e.target.value })} />
      <datalist id={`vals-${aspect.name}`}>{aspect.values.map((v) => <option key={v} value={v} />)}</datalist>
    </div>
  </div>
);

export const AspectsSection = ({ source, headers, onSaved }) => {
  const [categoryId, setCategoryId] = useState(source.ebay_category_id || "");
  const [rules, setRules] = useState(source.aspect_mapping || {});
  const [aspects, setAspects] = useState([]);
  const [showAll, setShowAll] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!categoryId) { setAspects([]); return; }
    setLoading(true);
    api.get("/ebay/aspects", { params: { category_id: categoryId } })
      .then(({ data }) => setAspects(data))
      .catch((e) => toast.error(formatApiError(e, "Errore caricamento caratteristiche")))
      .finally(() => setLoading(false));
  }, [categoryId]);

  const visible = showAll ? aspects : aspects.filter((a) =>
    a.required || a.usage === "RECOMMENDED" || a.search_count > 0 || rules[a.name]);
  const missing = aspects.filter((a) => a.required && !rules[a.name]?.column && !rules[a.name]?.value?.trim());

  const save = async () => {
    try {
      await api.post(`/csv-sources/${source.id}/aspects`, { ebay_category_id: categoryId, aspect_mapping: rules });
      toast.success("Caratteristiche salvate. Reimporta il CSV per applicarle ai prodotti.");
      onSaved?.();
    } catch (e) {
      toast.error(formatApiError(e));
    }
  };

  return (
    <div data-testid="aspects-section" className="bg-white border border-[#E5E7EB] rounded-xl p-6 space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div className="flex items-center gap-2">
          <Tags className="w-4 h-4 text-[#0053A0]" />
          <h3 className="font-heading text-lg font-semibold tracking-tight">Caratteristiche eBay (marca, modello…)</h3>
        </div>
        {categoryId && <span data-testid="aspects-category-id" className="text-xs font-mono bg-[#F3F4F6] rounded px-2 py-1">Categoria #{categoryId}</span>}
      </div>
      <p className="text-sm text-[#6B7280] -mt-2">Scegli la categoria eBay dei prodotti di questo fornitore: carico da eBay le caratteristiche richieste e tu indichi la colonna CSV (o un valore fisso) per ognuna.</p>
      <CategoryPicker categoryId={categoryId} onPick={setCategoryId} />

      {loading && <div className="text-sm text-[#6B7280]">Carico le caratteristiche da eBay…</div>}
      {!loading && aspects.length > 0 && (
        <>
          {missing.length > 0 && (
            <div data-testid="aspects-missing" className="text-xs text-[#92400E] bg-[#FFFBEB] border border-[#FDE68A] rounded-md px-3 py-2">
              Mancano {missing.length} caratteristiche obbligatorie: {missing.map((m) => m.name).join(", ")}
            </div>
          )}
          <div className="divide-y divide-[#F3F4F6]">
            {visible.map((a) => (
              <AspectRow key={a.name} aspect={a} headers={headers} rule={rules[a.name] || {}} onChange={(r) => setRules({ ...rules, [a.name]: r })} />
            ))}
          </div>
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <button data-testid="aspects-toggle-all" onClick={() => setShowAll(!showAll)} className="text-xs text-[#0053A0] font-semibold hover:underline">
              {showAll ? "Mostra solo i campi principali e configurati" : `Mostra tutte (${aspects.length})`}
            </button>
            <Button data-testid="aspects-save" onClick={save} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
              <Save className="w-4 h-4 mr-2" /> Salva caratteristiche
            </Button>
          </div>
        </>
      )}
    </div>
  );
};
