import { useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { Link2, FileUp } from "lucide-react";
import { toast } from "sonner";

const SAMPLE = `${process.env.REACT_APP_BACKEND_URL}/api/sample-csv`;

export const NewSourceDialog = ({ open, onOpenChange, onCreated }) => {
  const [tab, setTab] = useState("url");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState(null);
  const [saving, setSaving] = useState(false);

  const reset = () => { setName(""); setUrl(""); setFile(null); };

  const save = async () => {
    if (!name) return toast.error("Inserisci il nome del fornitore");
    setSaving(true);
    try {
      if (tab === "url") {
        if (!url) return toast.error("Inserisci l'URL del CSV");
        await api.post("/csv-sources", { name, url });
      } else {
        if (!file) return toast.error("Seleziona un file CSV");
        const fd = new FormData();
        fd.append("name", name);
        fd.append("file", file);
        await api.post("/csv-sources/upload", fd);
      }
      toast.success("Fonte CSV creata");
      reset();
      onOpenChange(false);
      onCreated();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore creazione fonte");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="font-heading">Aggiungi fonte CSV</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <div>
            <Label htmlFor="src-name">Nome fornitore</Label>
            <Input data-testid="src-name" id="src-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="es. Fornitore Rossi" />
          </div>
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="grid grid-cols-2 w-full">
              <TabsTrigger data-testid="src-tab-url" value="url"><Link2 className="w-4 h-4 mr-1.5" /> URL remoto</TabsTrigger>
              <TabsTrigger data-testid="src-tab-upload" value="upload"><FileUp className="w-4 h-4 mr-1.5" /> Carica file</TabsTrigger>
            </TabsList>
            <TabsContent value="url" className="pt-3">
              <Label htmlFor="src-url">URL del CSV</Label>
              <Input data-testid="src-url" id="src-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://..." />
              <button type="button" data-testid="src-sample" onClick={() => { setUrl(SAMPLE); if (!name) setName("Demo Fornitore"); }} className="text-xs text-[#0053A0] mt-1 hover:underline">
                Usa URL di esempio
              </button>
              <p className="text-xs text-[#6B7280] mt-2">Scaricato automaticamente ogni ora.</p>
            </TabsContent>
            <TabsContent value="upload" className="pt-3">
              <Label htmlFor="src-file">File CSV (max 20MB)</Label>
              <Input data-testid="src-file" id="src-file" type="file" accept=".csv,text/csv,text/plain" onChange={(e) => setFile(e.target.files?.[0] || null)} />
              <p className="text-xs text-[#6B7280] mt-2">Per aggiornare lo stock carica una nuova versione del file dalla scheda della fonte.</p>
            </TabsContent>
          </Tabs>
        </div>
        <DialogFooter>
          <Button data-testid="src-save" onClick={save} disabled={saving} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
            {saving ? "Salvo…" : "Salva"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
