import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { CheckCircle2, Circle, AlertTriangle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";

const FIELD_LABEL = {
  merchant_location_key: "magazzino",
  payment_policy_id: "policy pagamento",
  fulfillment_policy_id: "policy spedizione",
  return_policy_id: "policy reso",
  category_id: "categoria predefinita",
};

const STEP_TEXT = {
  credentials: { title: "Credenziali eBay Production", hint: "App ID, Cert ID e RuName inseriti" },
  connected: { title: "Collega il tuo account venditore", hint: "Premi \"Collega account eBay\" qui sotto e accedi a eBay.it" },
  settings: { title: "Magazzino, policy e categoria", hint: "Premi \"Carica da eBay\", scegli i valori e salva" },
  aspects: { title: "Caratteristiche obbligatorie", hint: "In Fonti CSV → Mapping scegli la categoria e compila Marca, ecc." },
  products: { title: "Prodotti con stock nel catalogo", hint: "Importa almeno un CSV con quantità maggiore di zero" },
  first_listing: { title: "Pubblica un prodotto di prova", hint: "In Catalogo seleziona 1 prodotto di poco valore e premi Pubblica" },
};

const Detail = ({ step }) => {
  if (step.done) return step.count ? <span className="text-xs text-[#6B7280]">{step.count}</span> : null;
  if (step.key === "settings" && step.missing?.length) {
    return <div className="text-xs text-[#92400E] mt-1">Mancano: {step.missing.map((m) => FIELD_LABEL[m] || m).join(", ")}</div>;
  }
  if (step.key === "aspects" && step.issues?.length) {
    return (
      <ul className="mt-1 space-y-0.5">
        {step.issues.map((i) => (
          <li key={i.source_id} className="text-xs text-[#92400E]">
            <Link to={`/sources/${i.source_id}/mapping`} className="font-semibold underline">{i.source}</Link>: {i.issue}
          </li>
        ))}
      </ul>
    );
  }
  return null;
};

export const ReadinessChecklist = ({ refreshKey }) => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const { data: d } = await api.get("/ebay/readiness");
      setData(d);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, [refreshKey]);

  if (!data) return null;
  const firstOpen = data.steps.find((s) => !s.done)?.key;
  const doneCount = data.steps.filter((s) => s.done).length;

  return (
    <div data-testid="readiness-checklist" className="bg-white border border-[#E5E7EB] rounded-xl p-6">
      <div className="flex items-center justify-between gap-4 mb-4">
        <div>
          <h3 className="font-heading text-lg font-semibold tracking-tight">Prima pubblicazione su eBay.it</h3>
          <p data-testid="readiness-progress" className="text-xs text-[#6B7280]">{doneCount} di {data.steps.length} passaggi completati</p>
        </div>
        <Button data-testid="readiness-refresh" variant="ghost" size="sm" onClick={load} disabled={loading}>
          <RefreshCw className={`w-4 h-4 mr-1.5 ${loading ? "animate-spin" : ""}`} /> Ricontrolla
        </Button>
      </div>
      <ol className="space-y-3">
        {data.steps.map((s, i) => (
          <li key={s.key} data-testid={`readiness-step-${s.key}`} data-done={s.done} className={`flex gap-3 rounded-lg p-3 ${s.key === firstOpen ? "bg-[#EEF2F7]" : ""}`}>
            {s.done ? <CheckCircle2 className="w-5 h-5 text-[#10B981] shrink-0" /> : <Circle className={`w-5 h-5 shrink-0 ${s.key === firstOpen ? "text-[#0053A0]" : "text-[#D1D5DB]"}`} />}
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold">{i + 1}. {STEP_TEXT[s.key].title}</div>
              {!s.done && <div className="text-xs text-[#6B7280]">{STEP_TEXT[s.key].hint}</div>}
              <Detail step={s} />
            </div>
          </li>
        ))}
      </ol>
      {data.last_error && (
        <div data-testid="readiness-last-error" className="mt-4 flex gap-2 rounded-md border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#991B1B]">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <div><span className="font-semibold">Ultimo errore di eBay:</span> {data.last_error.message}</div>
        </div>
      )}
    </div>
  );
};
