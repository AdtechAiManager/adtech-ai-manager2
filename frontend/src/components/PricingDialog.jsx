import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { toast } from "sonner";

const ROUNDING = [
  { value: ".90", label: "Termina in ,90 (12,45 → 12,90)" },
  { value: ".99", label: "Termina in ,99 (12,45 → 12,99)" },
  { value: "integer", label: "Intero superiore (12,45 → 13,00)" },
  { value: "none", label: "Nessun arrotondamento" },
];

const EXAMPLE_COST = 10;

export const PricingDialog = ({ source, open, onOpenChange, onSaved }) => {
  const [markup, setMarkup] = useState("0");
  const [rounding, setRounding] = useState(".90");
  const [preview, setPreview] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (source) {
      setMarkup(String(source.markup_pct ?? 0));
      setRounding(source.rounding || ".90");
    }
  }, [source]);

  useEffect(() => {
    const m = parseFloat(markup.replace(",", "."));
    if (Number.isNaN(m)) {
      setPreview(null);
      return;
    }
    api.get("/pricing/preview", { params: { cost: EXAMPLE_COST, markup_pct: m, rounding } })
      .then(({ data }) => setPreview(data.price))
      .catch(() => setPreview(null));
  }, [markup, rounding]);

  const save = async () => {
    const m = parseFloat(markup.replace(",", "."));
    if (Number.isNaN(m)) return toast.error("Markup non valido");
    setSaving(true);
    try {
      await api.post(`/csv-sources/${source.id}/pricing`, { markup_pct: m, rounding });
      toast.success("Regola prezzo salvata e applicata ai prodotti");
      onSaved();
      onOpenChange(false);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore salvataggio");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="pricing-dialog">
        <DialogHeader>
          <DialogTitle className="font-heading">Regola prezzo · {source?.name}</DialogTitle>
          <DialogDescription>Il prezzo eBay = prezzo CSV + markup, poi arrotondato.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <div>
            <Label htmlFor="markup">Markup (%)</Label>
            <Input id="markup" data-testid="pricing-markup" inputMode="decimal" value={markup} onChange={(e) => setMarkup(e.target.value)} />
          </div>
          <div>
            <Label>Arrotondamento</Label>
            <Select value={rounding} onValueChange={setRounding}>
              <SelectTrigger data-testid="pricing-rounding"><SelectValue /></SelectTrigger>
              <SelectContent>
                {ROUNDING.map((r) => <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div data-testid="pricing-preview" className="rounded-md bg-[#F9FAFB] border border-[#E5E7EB] p-3 text-sm">
            Esempio: costo € {EXAMPLE_COST.toFixed(2)} → prezzo eBay{" "}
            <span className="font-semibold text-[#0053A0]">{preview != null ? `€ ${preview.toFixed(2)}` : "—"}</span>
          </div>
        </div>
        <DialogFooter>
          <Button data-testid="pricing-save" onClick={save} disabled={saving} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
            {saving ? "Salvo…" : "Salva e applica"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
