import { useEffect, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Mail, Send } from "lucide-react";
import { toast } from "sonner";

export const AlertsCard = () => {
  const [cfg, setCfg] = useState(null);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    api.get("/alerts/settings").then(({ data }) => setCfg(data));
  }, []);

  const toggle = async (enabled) => {
    const { data } = await api.post("/alerts/settings", { enabled });
    setCfg(data);
    toast.success(enabled ? "Avvisi email attivati" : "Avvisi email disattivati");
  };

  const sendTest = async () => {
    setSending(true);
    try {
      const { data } = await api.post("/alerts/test");
      toast.success(`Email di prova inviata a ${data.recipient}`);
    } catch (e) {
      toast.error(formatApiError(e, "Invio non riuscito"));
    } finally {
      setSending(false);
    }
  };

  if (!cfg) return null;
  return (
    <div data-testid="alerts-card" className="bg-white border border-[#E5E7EB] rounded-xl p-6 space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex gap-3">
          <div className="w-9 h-9 rounded-md bg-[#EEF2F7] flex items-center justify-center shrink-0"><Mail className="w-4 h-4 text-[#0053A0]" /></div>
          <div>
            <h3 className="font-heading text-lg font-semibold tracking-tight">Avvisi prodotti esauriti</h3>
            <p className="text-sm text-[#6B7280]">Un&apos;email quando un prodotto pubblicato va a zero nel CSV del fornitore (una sola email per ogni sync).</p>
          </div>
        </div>
        <Switch data-testid="alerts-toggle" checked={cfg.enabled} onCheckedChange={toggle} />
      </div>
      <div className="flex items-center justify-between gap-3 flex-wrap rounded-md bg-[#F9FAFB] border border-[#F3F4F6] px-3 py-2">
        <div className="text-sm">Destinatario: <span data-testid="alerts-recipient" className="font-semibold">{cfg.recipient}</span></div>
        <Button data-testid="alerts-test-btn" variant="outline" size="sm" onClick={sendTest} disabled={sending}>
          <Send className="w-4 h-4 mr-1.5" /> {sending ? "Invio…" : "Invia email di prova"}
        </Button>
      </div>
    </div>
  );
};
