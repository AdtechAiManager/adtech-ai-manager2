import { useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { toast } from "sonner";

const EMPTY = { key: "magazzino-1", name: "Magazzino principale", addressLine1: "", city: "", postalCode: "", stateOrProvince: "" };

const FIELDS = [
  { k: "name", label: "Nome magazzino" },
  { k: "key", label: "Codice (lettere, numeri, - e _)" },
  { k: "addressLine1", label: "Indirizzo" },
  { k: "city", label: "Città" },
  { k: "postalCode", label: "CAP", placeholder: "00100" },
  { k: "stateOrProvince", label: "Provincia (sigla)", placeholder: "RM" },
];

export const CreateLocationDialog = ({ open, onOpenChange, onCreated }) => {
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/ebay/locations", form);
      toast.success("Magazzino creato su eBay");
      onCreated(data.key);
      onOpenChange(false);
      setForm(EMPTY);
    } catch (e) {
      toast.error(formatApiError(e, "Creazione non riuscita"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="create-location-dialog">
        <DialogHeader>
          <DialogTitle className="font-heading">Crea magazzino su eBay</DialogTitle>
          <DialogDescription>Indirizzo da cui spedisci: eBay lo usa per mostrare la località dell&apos;articolo.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3 py-2">
          {FIELDS.map((f) => (
            <div key={f.k} className={f.k === "addressLine1" || f.k === "name" ? "col-span-2" : ""}>
              <Label htmlFor={`loc-${f.k}`}>{f.label}</Label>
              <Input id={`loc-${f.k}`} data-testid={`loc-${f.k}`} placeholder={f.placeholder} value={form[f.k]} onChange={(e) => setForm({ ...form, [f.k]: e.target.value })} />
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button data-testid="loc-save" onClick={save} disabled={busy} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">
            {busy ? "Creo…" : "Crea magazzino"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
