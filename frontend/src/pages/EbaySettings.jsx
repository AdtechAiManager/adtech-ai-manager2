import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, API, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Plug, Unplug, CheckCircle2, AlertTriangle, RefreshCw, Save, Copy } from "lucide-react";
import { toast } from "sonner";
import { ReadinessChecklist } from "@/components/ReadinessChecklist";
import { AlertsCard } from "@/components/AlertsCard";
import { CreateLocationDialog } from "@/components/CreateLocationDialog";
import { ActiveEbayListings } from "@/components/ActiveEbayListings";

const FIELDS = [
  { key: "merchant_location_key", label: "Magazzino (location)", list: "locations" },
  { key: "payment_policy_id", label: "Policy pagamento", list: "payment_policy" },
  { key: "fulfillment_policy_id", label: "Policy spedizione", list: "fulfillment_policy" },
  { key: "return_policy_id", label: "Policy reso", list: "return_policy" },
];

const CONDITIONS = [
  { value: "NEW", label: "Nuovo" },
  { value: "NEW_OTHER", label: "Nuovo (altro)" },
  { value: "USED_EXCELLENT", label: "Usato - ottimo" },
];

const StatusBanner = ({ status }) => {
  if (!status) return null;
  if (!status.configured) {
    return (
      <div data-testid="ebay-status-unconfigured" className="flex gap-3 rounded-xl border border-[#FDE68A] bg-[#FFFBEB] p-5">
        <AlertTriangle className="w-5 h-5 text-[#B45309] shrink-0" />
        <div className="text-sm text-[#92400E]">
          <div className="font-semibold">Credenziali eBay non ancora inserite</div>
          Finché mancano App ID, Cert ID e RuName di produzione, le pubblicazioni restano in modalità MOCK.
        </div>
      </div>
    );
  }
  if (!status.connected) {
    return (
      <div data-testid="ebay-status-disconnected" className="flex gap-3 rounded-xl border border-[#E5E7EB] bg-white p-5">
        <Plug className="w-5 h-5 text-[#0053A0] shrink-0" />
        <div className="text-sm">
          <div className="font-semibold">Credenziali OK, account non collegato</div>
          Collega il tuo account venditore eBay.it per importare le inserzioni attive.
        </div>
      </div>
    );
  }
  return (
    <div data-testid="ebay-status-connected" className="flex gap-3 rounded-xl border border-[#A7F3D0] bg-[#ECFDF5] p-5">
      <CheckCircle2 className="w-5 h-5 text-[#047857] shrink-0" />
      <div className="text-sm text-[#065F46]">
        <div className="font-semibold">Account eBay.it collegato · LIVE</div>
        Collegato il {new Date(status.connected_at).toLocaleString("it-IT")}. Le nuove pubblicazioni andranno online su eBay.
      </div>
    </div>
  );
};

const PolicySelect = ({ field, options, value, onChange }) => (
  <div>
    <Label>{field.label}</Label>
    {options?.length ? (
      <Select value={value || undefined} onValueChange={onChange}>
        <SelectTrigger data-testid={`ebay-${field.key}`}><SelectValue placeholder="Seleziona…" /></SelectTrigger>
        <SelectContent>
          {options.map((o) => <SelectItem key={o.id} value={o.id}>{o.name}</SelectItem>)}
        </SelectContent>
      </Select>
    ) : (
      <Input data-testid={`ebay-${field.key}`} value={value} onChange={(e) => onChange(e.target.value)} placeholder="ID" />
    )}
  </div>
);

export default function EbaySettings() {
  const [params, setParams] = useSearchParams();
  const [status, setStatus] = useState(null);
  const [settings, setSettings] = useState(null);
  const [policies, setPolicies] = useState({});
  const [loadingPol, setLoadingPol] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [locOpen, setLocOpen] = useState(false);
  const [optingIn, setOptingIn] = useState(false);
  const [connectUrl, setConnectUrl] = useState("");
  const callbackUrl = new URL(`${API}/ebay/callback`, window.location.origin).href;

  const load = async () => {
    const { data } = await api.get("/ebay/status");
    setStatus(data);
    setSettings(data.settings);
  };

  useEffect(() => {
    load();
    const s = params.get("status");
    const msgs = {
      connected: () => toast.success("Account eBay collegato"),
      denied: () => toast.error("Autorizzazione eBay annullata"),
      error: () => toast.error("Collegamento eBay fallito: controlla i Log sync"),
    };
    if (msgs[s]) setTimeout(msgs[s], 300);
    if (s) setParams({}, { replace: true });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // While the eBay tab is open, poll until the callback stores the token
  useEffect(() => {
    if (!connectUrl || status?.connected) return undefined;
    let tries = 0;
    const t = setInterval(async () => {
      tries += 1;
      const { data } = await api.get("/ebay/status");
      if (data.connected) {
        setStatus(data);
        setSettings(data.settings);
        setConnectUrl("");
        setRefreshKey((k) => k + 1);
        toast.success("Account eBay collegato");
      }
      if (tries > 100) clearInterval(t);
    }, 3000);
    return () => clearInterval(t);
  }, [connectUrl, status?.connected]);

  const connect = async () => {
    // open the tab synchronously inside the click so popup blockers allow it; eBay refuses to load inside the preview frame
    const tab = window.open("about:blank", "_blank");
    try {
      const { data } = await api.get("/ebay/connect");
      setConnectUrl(data.url);
      if (tab) {
        tab.opener = null;
        tab.location.href = data.url;
      }
    } catch (e) {
      if (tab) tab.close();
      toast.error(formatApiError(e, "Impossibile avviare il collegamento"));
    }
  };

  const disconnect = async () => {
    await api.post("/ebay/disconnect");
    toast.success("Account scollegato");
    load();
  };

  const loadPolicies = async () => {
    setLoadingPol(true);
    try {
      const { data } = await api.get("/ebay/policies");
      setPolicies(data);
      const errs = Object.keys(data.errors || {}).length;
      if (errs) toast.warning("Alcuni dati non sono stati caricati da eBay: vedi i messaggi sotto");
      else toast.success("Policy caricate da eBay");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Errore caricamento policy");
    } finally {
      setLoadingPol(false);
    }
  };

  const optIn = async () => {
    setOptingIn(true);
    try {
      await api.post("/ebay/policies/opt-in");
      toast.success("Richiesta inviata. eBay può impiegare fino a qualche ora ad attivarle: poi crea le policy su eBay e ricarica.");
    } catch (e) {
      toast.error(formatApiError(e, "Attivazione non riuscita"));
    } finally {
      setOptingIn(false);
    }
  };

  const onLocationCreated = (key) => {
    setSettings((s) => ({ ...s, merchant_location_key: key }));
    loadPolicies();
  };

  const save = async () => {
    await api.post("/ebay/settings", settings);
    toast.success("Impostazioni eBay salvate");
    setRefreshKey((k) => k + 1);
  };

  const copy = () => { navigator.clipboard.writeText(callbackUrl); toast.success("URL copiato"); };

  return (
    <div className="space-y-6 max-w-[1100px]">
      <div>
        <h2 className="font-heading text-3xl font-semibold tracking-tight">Collegamento eBay</h2>
        <p className="text-[#6B7280] mt-1">Account venditore eBay.it (Production) e parametri di pubblicazione.</p>
      </div>

      <StatusBanner status={status} />

      <ActiveEbayListings key={status?.connected ? status.connected_at : "disconnected"} connected={status?.connected && status?.configured} />

      <ReadinessChecklist refreshKey={refreshKey} />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-[#E5E7EB] rounded-xl p-6 space-y-4">
          <h3 className="font-heading text-lg font-semibold tracking-tight">Account</h3>
          <div>
            <Label>Auth Accepted URL (da impostare nel RuName su developer.ebay.com)</Label>
            <div className="flex gap-2 mt-1">
              <Input data-testid="ebay-callback-url" readOnly value={callbackUrl} className="font-mono text-xs" />
              <Button data-testid="ebay-copy-callback" variant="outline" onClick={copy}><Copy className="w-4 h-4" /></Button>
            </div>
          </div>
          {status?.connected ? (
            <Button data-testid="ebay-disconnect" variant="outline" onClick={disconnect} className="w-full">
              <Unplug className="w-4 h-4 mr-2" /> Scollega account
            </Button>
          ) : (
            <Button data-testid="ebay-connect" onClick={connect} disabled={!status?.configured} className="w-full bg-[#0053A0] hover:bg-[#003F7D] text-white">
              <Plug className="w-4 h-4 mr-2" /> Collega account eBay
            </Button>
          )}
          {connectUrl && !status?.connected && (
            <div data-testid="ebay-connect-waiting" className="rounded-md border border-[#BFDBFE] bg-[#EFF6FF] p-3 text-xs text-[#1E3A8A] space-y-1.5">
              <div className="font-semibold">Accesso a eBay aperto in una nuova scheda</div>
              <div>Accedi e premi &quot;Accetto&quot;. Questa pagina si aggiorna da sola appena il collegamento è fatto.</div>
              <a data-testid="ebay-connect-link" href={connectUrl} target="_blank" rel="noopener noreferrer" className="inline-block font-semibold underline">
                Non si è aperta nessuna scheda? Clicca qui per aprire eBay
              </a>
            </div>
          )}
        </div>

        {settings && (
          <div className="bg-white border border-[#E5E7EB] rounded-xl p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-heading text-lg font-semibold tracking-tight">Parametri inserzione</h3>
              <Button data-testid="ebay-load-policies" variant="ghost" size="sm" onClick={loadPolicies} disabled={!status?.connected || loadingPol}>
                <RefreshCw className={`w-4 h-4 mr-1.5 ${loadingPol ? "animate-spin" : ""}`} /> Carica da eBay
              </Button>
            </div>
            {FIELDS.map((f) => (
              <PolicySelect key={f.key} field={f} options={policies[f.list]} value={settings[f.key]} onChange={(v) => setSettings({ ...settings, [f.key]: v })} />
            ))}
            {policies.errors && Object.keys(policies.errors).length > 0 && (
              <div data-testid="ebay-policy-errors" className="rounded-md border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#991B1B] space-y-1">
                {Object.entries(policies.errors).map(([k, v]) => <div key={k}><span className="font-semibold">{k}:</span> {v}</div>)}
              </div>
            )}
            {policies.needs_policy_opt_in && (
              <Button data-testid="ebay-opt-in" variant="outline" onClick={optIn} disabled={optingIn} className="w-full">
                Attiva le policy aziendali su eBay
              </Button>
            )}
            {status?.connected && (
              <div className="rounded-md bg-[#FFFBEB] border border-[#FDE68A] p-3 text-xs text-[#92400E] flex items-center justify-between gap-3">
                <a href="/api/ebay/location-manager" className="underline">Gestisci i magazzini visibili</a>
                <Button data-testid="ebay-create-location" size="sm" variant="outline" onClick={() => setLocOpen(true)}>Crea magazzino</Button>
              </div>
            )}
            <CreateLocationDialog open={locOpen} onOpenChange={setLocOpen} onCreated={onLocationCreated} />
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label>Categoria eBay predefinita (ID)</Label>
                <Input data-testid="ebay-category_id" value={settings.category_id} onChange={(e) => setSettings({ ...settings, category_id: e.target.value })} placeholder="es. 11116" />
              </div>
              <div>
                <Label>Condizione</Label>
                <Select value={settings.condition} onValueChange={(v) => setSettings({ ...settings, condition: v })}>
                  <SelectTrigger data-testid="ebay-condition"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {CONDITIONS.map((c) => <SelectItem key={c.value} value={c.value}>{c.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <p className="text-xs text-[#6B7280]">Se la colonna categoria del CSV contiene un ID numerico eBay, viene usato quello al posto del predefinito.</p>
            <Button data-testid="ebay-save-settings" onClick={save} variant="outline" className="w-full">
              <Save className="w-4 h-4 mr-2" /> Salva parametri
            </Button>
          </div>
        )}
      </div>

      <AlertsCard />
    </div>
  );
}
