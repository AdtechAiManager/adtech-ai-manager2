import { useEffect, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { ArrowLeft, Save, Eye, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { AspectsSection } from "@/components/AspectsSection";

const FIELDS = [
  { key: "sku", label: "SKU", required: true, hint: "Codice univoco prodotto" },
  { key: "title", label: "Titolo", required: true, hint: "Titolo inserzione eBay" },
  { key: "price", label: "Prezzo", required: true, hint: "In EUR" },
  { key: "quantity", label: "Quantità (stock)", required: true, hint: "Numero pezzi disponibili" },
  { key: "description", label: "Descrizione" },
  { key: "image", label: "URL immagine" },
  { key: "category", label: "Categoria" },
  { key: "brand", label: "Marca", hint: "Usata anche come caratteristica eBay" },
  { key: "mpn", label: "Codice produttore (MPN)" },
  { key: "ean", label: "EAN / codice a barre" },
];

const NEW_FIELDS = ["brand", "mpn", "ean"];

const NONE = "__none__";

function autoDetect(headers) {
  const h = headers.map((x) => x.toLowerCase());
  const pick = (names) => {
    for (const n of names) {
      const idx = h.findIndex((x) => x === n || x.includes(n));
      if (idx >= 0) return headers[idx];
    }
    return null;
  };
  return {
    sku: pick(["sku", "codarticolo", "cod_articolo", "codice articolo", "codice", "code", "id"]),
    title: pick(["title", "titolo", "name", "nome"]),
    price: pick(["price", "prezzo", "cost"]),
    quantity: pick(["quantity", "qty", "stock", "quantita", "giacenza"]),
    description: pick(["description", "desclunga", "descrizione lunga", "descbreve", "descrizione", "desc"]),
    image: pick(["image", "immagine", "img", "photo", "picture"]),
    category: pick(["category", "categoria", "catmerceologica", "type"]),
    brand: pick(["brand", "marca", "produttore", "manufacturer"]),
    mpn: pick(["mpn", "codiceproduttore", "codice produttore", "part number", "partnumber"]),
    ean: pick(["ean", "gtin", "barcode", "upc"]),
  };
}

export default function Mapping() {
  const { id } = useParams();
  const nav = useNavigate();
  const [preview, setPreview] = useState({ headers: [], rows: [], total_rows: 0 });
  const [mapping, setMapping] = useState({});
  const [loading, setLoading] = useState(true);
  const [source, setSource] = useState(null);

  const load = async () => {
    setLoading(true);
    try {
      const [p, src] = await Promise.all([
        api.get(`/csv-sources/${id}/preview`, { params: { limit: 8 } }),
        api.get("/csv-sources").then((r) => r.data.find((x) => x.id === id)),
      ]);
      setPreview(p.data);
      setSource(src || null);
      const existing = src?.mapping || {};
      const hasAny = Object.values(existing).some((v) => v);
      const auto = autoDetect(p.data.headers);
      const filled = Object.fromEntries(NEW_FIELDS.map((k) => [k, existing[k] || auto[k]]));
      setMapping(hasAny ? { ...existing, ...filled } : auto);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore caricamento preview");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, [id]);  // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    const clean = Object.fromEntries(Object.entries(mapping).map(([k, v]) => [k, v || null]));
    await api.post(`/csv-sources/${id}/mapping`, clean);
    toast.success("Mapping salvato");
  };

  const saveAndImport = async () => {
    await save();
    try {
      const { data } = await api.post(`/csv-sources/${id}/fetch`);
      toast.success(`Importati ${data.rows} prodotti`);
      nav("/catalog");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore import");
    }
  };

  return (
    <div className="space-y-6 max-w-[1400px]">
      <div className="flex items-center gap-3">
        <Button data-testid="map-back" variant="ghost" onClick={() => nav("/sources")} className="px-2">
          <ArrowLeft className="w-4 h-4" />
        </Button>
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Mapping colonne CSV → eBay</h2>
          <p className="text-[#6B7280] mt-1">Associa le colonne del tuo CSV ai campi eBay. L&apos;auto-rilevamento è già applicato.</p>
        </div>
      </div>

      {loading && <div className="text-sm text-[#6B7280]">Caricamento anteprima CSV…</div>}

      {!loading && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white border border-[#E5E7EB] rounded-xl p-6">
            <div className="flex items-center justify-between mb-5">
              <h3 className="font-heading text-lg font-semibold tracking-tight">Campi eBay</h3>
              <button data-testid="map-auto" onClick={() => setMapping(autoDetect(preview.headers))} className="text-xs text-[#0053A0] font-semibold inline-flex items-center gap-1 hover:underline">
                <Wand2 className="w-3 h-3" /> Auto-rileva
              </button>
            </div>
            <div className="space-y-4">
              {FIELDS.map((f) => (
                <div key={f.key} className="grid grid-cols-5 items-center gap-3">
                  <div className="col-span-2">
                    <div className="text-sm font-semibold text-[#111827]">
                      {f.label} {f.required && <span className="text-[#EF4444]">*</span>}
                    </div>
                    {f.hint && <div className="text-[11px] text-[#6B7280]">{f.hint}</div>}
                  </div>
                  <div className="col-span-3">
                    <Select
                      value={mapping[f.key] || NONE}
                      onValueChange={(v) => setMapping({ ...mapping, [f.key]: v === NONE ? "" : v })}
                    >
                      <SelectTrigger data-testid={`map-select-${f.key}`}>
                        <SelectValue placeholder="— seleziona colonna —" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NONE}>— nessuna —</SelectItem>
                        {preview.headers.map((h) => (
                          <SelectItem key={h} value={h}>{h}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              ))}
            </div>
            <div className="flex gap-3 mt-6 pt-5 border-t border-[#F3F4F6]">
              <Button data-testid="map-save" onClick={save} variant="outline" className="flex-1">
                <Save className="w-4 h-4 mr-2" /> Salva mapping
              </Button>
              <Button data-testid="map-save-import" onClick={saveAndImport} className="flex-1 bg-[#0053A0] hover:bg-[#003F7D] text-white">
                Salva e importa
              </Button>
            </div>
          </div>

          <div className="bg-white border border-[#E5E7EB] rounded-xl p-6">
            <div className="flex items-center gap-2 mb-5">
              <Eye className="w-4 h-4 text-[#6B7280]" />
              <h3 className="font-heading text-lg font-semibold tracking-tight">Anteprima CSV ({preview.total_rows} righe totali)</h3>
            </div>
            <div className="overflow-auto max-h-[500px] border border-[#F3F4F6] rounded-lg">
              <table className="w-full text-xs">
                <thead className="bg-[#F9FAFB] sticky top-0">
                  <tr>
                    {preview.headers.map((h) => (
                      <th key={h} className="text-left px-3 py-2 font-semibold text-[#374151] whitespace-nowrap border-b border-[#E5E7EB]">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((r, i) => (
                    <tr key={i} className="row-hover">
                      {preview.headers.map((h) => (
                        <td key={h} className="px-3 py-2 border-b border-[#F3F4F6] max-w-[200px] truncate">{r[h]}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
      {!loading && source && <AspectsSection key={source.id} source={source} headers={preview.headers} />}
    </div>
  );
}
