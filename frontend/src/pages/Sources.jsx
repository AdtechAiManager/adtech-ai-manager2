import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Trash2, Plus, Download, Settings2, Database, ExternalLink } from "lucide-react";
import { toast } from "sonner";

const SAMPLE = `${process.env.REACT_APP_BACKEND_URL}/api/sample-csv`;

export default function Sources() {
  const [sources, setSources] = useState([]);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: "", url: "" });
  const [busy, setBusy] = useState(null);

  const load = async () => {
    const { data } = await api.get("/csv-sources");
    setSources(data);
  };
  useEffect(() => { load(); }, []);

  const create = async () => {
    if (!form.name || !form.url) return toast.error("Nome e URL obbligatori");
    await api.post("/csv-sources", form);
    setForm({ name: "", url: "" });
    setOpen(false);
    toast.success("Fonte CSV creata");
    load();
  };

  const fetchNow = async (id) => {
    setBusy(id);
    try {
      const { data } = await api.post(`/csv-sources/${id}/fetch`);
      toast.success(`${data.imported} nuovi, ${data.updated} aggiornati (${data.rows} righe)`);
      load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore download CSV");
    } finally {
      setBusy(null);
    }
  };

  const remove = async (id) => {
    await api.delete(`/csv-sources/${id}`);
    toast.success("Fonte eliminata");
    load();
  };

  return (
    <div className="space-y-6 max-w-[1400px]">
      <div className="flex items-start justify-between gap-6 flex-wrap">
        <div>
          <h2 className="font-heading text-3xl font-semibold tracking-tight">Fonti CSV fornitori</h2>
          <p className="text-[#6B7280] mt-1">Configura gli URL dei listini CSV dei tuoi fornitori. Il sistema li scarica e sincronizza ogni ora.</p>
        </div>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            <Button data-testid="sources-add-btn" className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
              <Plus className="w-4 h-4 mr-2" /> Nuova fonte
            </Button>
          </DialogTrigger>
          <DialogContent className="sm:max-w-lg">
            <DialogHeader>
              <DialogTitle className="font-heading">Aggiungi fonte CSV</DialogTitle>
            </DialogHeader>
            <div className="space-y-4 py-2">
              <div>
                <Label htmlFor="src-name">Nome fornitore</Label>
                <Input data-testid="src-name" id="src-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="es. Fornitore Rossi" />
              </div>
              <div>
                <Label htmlFor="src-url">URL del CSV</Label>
                <Input data-testid="src-url" id="src-url" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} placeholder="https://..." />
                <button type="button" onClick={() => setForm({ ...form, url: SAMPLE, name: form.name || "Demo Products" })} className="text-xs text-[#0053A0] mt-1 hover:underline">
                  Usa URL di esempio
                </button>
              </div>
            </div>
            <DialogFooter>
              <Button data-testid="src-save" onClick={create} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">Salva</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {sources.length === 0 && (
          <div className="col-span-full border-2 border-dashed border-[#E5E7EB] rounded-xl p-12 text-center">
            <Database className="w-8 h-8 mx-auto text-[#9CA3AF]" />
            <div className="mt-3 font-heading font-semibold">Nessuna fonte configurata</div>
            <p className="text-sm text-[#6B7280] mt-1">Aggiungi un URL CSV per iniziare a importare prodotti.</p>
          </div>
        )}
        {sources.map((s) => (
          <div key={s.id} data-testid={`source-card-${s.id}`} className="card-hover bg-white border border-[#E5E7EB] rounded-xl p-6">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="font-heading font-semibold tracking-tight truncate">{s.name}</div>
                <a href={s.url} target="_blank" rel="noreferrer" className="text-xs text-[#0053A0] hover:underline inline-flex items-center gap-1 mt-1 break-all">
                  {s.url.length > 50 ? s.url.slice(0, 50) + "…" : s.url} <ExternalLink className="w-3 h-3" />
                </a>
              </div>
              <button data-testid={`src-delete-${s.id}`} onClick={() => remove(s.id)} className="text-[#6B7280] hover:text-[#EF4444] transition-colors p-1">
                <Trash2 className="w-4 h-4" />
              </button>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
              <div className="bg-[#F9FAFB] rounded-md p-2">
                <div className="text-[10px] uppercase tracking-wider text-[#6B7280] font-semibold">Righe</div>
                <div className="font-semibold">{s.row_count}</div>
              </div>
              <div className="bg-[#F9FAFB] rounded-md p-2">
                <div className="text-[10px] uppercase tracking-wider text-[#6B7280] font-semibold">Ultimo fetch</div>
                <div className="font-semibold truncate">{s.last_fetched_at ? new Date(s.last_fetched_at).toLocaleString("it-IT") : "—"}</div>
              </div>
            </div>
            <div className="flex gap-2 mt-4">
              <Button data-testid={`src-fetch-${s.id}`} onClick={() => fetchNow(s.id)} disabled={busy === s.id} variant="outline" className="flex-1">
                <Download className="w-4 h-4 mr-1.5" /> {busy === s.id ? "Scarico…" : "Importa"}
              </Button>
              <Link to={`/sources/${s.id}/mapping`} className="flex-1">
                <Button data-testid={`src-map-${s.id}`} variant="outline" className="w-full">
                  <Settings2 className="w-4 h-4 mr-1.5" /> Mapping
                </Button>
              </Link>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
