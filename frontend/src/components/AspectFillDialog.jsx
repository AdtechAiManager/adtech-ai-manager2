import { useEffect, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { toast } from "sonner";

export const AspectFillDialog = ({ product, missing, open, onOpenChange, onSaved }) => {
  const [values, setValues] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => { setValues({}); }, [product?.id]);

  const save = async () => {
    setBusy(true);
    try {
      await api.post(`/products/${product.id}/aspects`, { aspects: values });
      toast.success("Caratteristiche salvate");
      onOpenChange(false);
      onSaved();
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setBusy(false);
    }
  };

  if (!product) return null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="aspect-fill-dialog">
        <DialogHeader>
          <DialogTitle className="font-heading">Caratteristiche richieste da eBay</DialogTitle>
          <DialogDescription className="truncate">{product.title}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 py-2 max-h-[60vh] overflow-auto">
          {missing.map((m) => (
            <div key={m.name}>
              <Label htmlFor={`fill-${m.name}`}>{m.name}</Label>
              <Input id={`fill-${m.name}`} data-testid={`fill-${m.name}`} list={`fill-vals-${m.name}`} placeholder={m.values.length ? "Scegli o scrivi un valore" : "Scrivi un valore"}
                value={values[m.name] || ""} onChange={(e) => setValues({ ...values, [m.name]: e.target.value })} />
              <datalist id={`fill-vals-${m.name}`}>{m.values.map((v) => <option key={v} value={v} />)}</datalist>
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button data-testid="fill-save" onClick={save} disabled={busy} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">Salva</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
