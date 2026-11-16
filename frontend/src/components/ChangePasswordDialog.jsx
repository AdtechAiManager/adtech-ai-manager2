import { useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { toast } from "sonner";

export const ChangePasswordDialog = ({ open, onOpenChange }) => {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (next.length < 10) return toast.error("La nuova password deve avere almeno 10 caratteri");
    setBusy(true);
    try {
      await api.post("/auth/change-password", { current_password: current, new_password: next });
      toast.success("Password aggiornata");
      setCurrent("");
      setNext("");
      onOpenChange(false);
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm" data-testid="change-password-dialog">
        <DialogHeader><DialogTitle className="font-heading">Cambia password</DialogTitle></DialogHeader>
        <div className="space-y-4 py-2">
          <div>
            <Label htmlFor="cur-pw">Password attuale</Label>
            <Input id="cur-pw" data-testid="cpw-current" type="password" value={current} onChange={(e) => setCurrent(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="new-pw">Nuova password (min 10 caratteri)</Label>
            <Input id="new-pw" data-testid="cpw-new" type="password" value={next} onChange={(e) => setNext(e.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button data-testid="cpw-save" onClick={save} disabled={busy} className="bg-[#0053A0] hover:bg-[#003F7D] text-white">Salva</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
