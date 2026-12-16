import { useRef, useState } from "react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle, AlertDialogDescription, AlertDialogFooter,
} from "@/components/ui/alert-dialog";

const labels = { price: "Prezzo", quantity: "Disponibilità" };
function display(field, value, currency) {
  if (value == null || value === "") return "—";
  if (field === "quantity") return String(value);
  return `${Number(value).toLocaleString("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} ${currency || ""}`.trim();
}

export function UpdateEbayListing({ product, match, onClose, onUpdated }) {
  const [fields, setFields] = useState([]);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const active = useRef(false);
  const request = { product_id: product.id, sku: product.sku, listing_id: match.listing_id, fields };

  const toggle = (field) => {
    setFields((selected) => selected.includes(field) ? selected.filter((item) => item !== field) : [...selected, field]);
    setPreview(null);
    setError("");
  };

  const verify = async () => {
    if (!fields.length || active.current) return;
    active.current = true;
    setBusy(true);
    setPreview(null);
    setError("");
    try {
      const { data } = await api.post("/catalog/reconciliation/preview", request);
      const valid = data.product_id === product.id && data.listing_id === match.listing_id &&
        data.sku === product.sku && data.fingerprint && data.fields?.length === fields.length &&
        fields.every((field) => data.fields.includes(field)) && Array.isArray(data.changed_fields) &&
        data.changed_fields.every((field) => fields.includes(field)) && data.before && data.after;
      if (!valid) throw new Error("Anteprima incompleta");
      setPreview(data);
    } catch (e) {
      setError(formatApiError(e, "Impossibile verificare l’inserzione. Riprova dal catalogo."));
    } finally {
      active.current = false;
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!preview?.changed_fields?.length || active.current || uncertain) return;
    active.current = true;
    setBusy(true);
    setError("");
    try {
      const { data } = await api.post("/catalog/reconciliation/apply", { ...request, fingerprint: preview.fingerprint });
      if (data.applied !== true) throw new Error("Esito non confermato");
      onUpdated();
    } catch (e) {
      const code = e.response?.status;
      if (!code || code >= 500) setUncertain(true);
      setPreview(null);
      setError(formatApiError(e, "Esito incerto. Controlla l’inserzione su eBay prima di riprovare."));
    } finally {
      active.current = false;
      setBusy(false);
    }
  };

  return (
    <AlertDialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <AlertDialogContent className="max-w-[calc(100%-1rem)] sm:max-w-lg max-h-[90vh] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>Aggiorna su eBay</AlertDialogTitle>
          <AlertDialogDescription>{preview?.title || product.title}</AlertDialogDescription>
        </AlertDialogHeader>
        <div className="rounded-md bg-gray-50 p-3 text-sm break-words">
          <div>Oggetto eBay <strong>{match.listing_id}</strong></div>
          {preview?.ebay_title && preview.ebay_title !== product.title && <div>Titolo su eBay · {preview.ebay_title}</div>}
          <div>SKU catalogo {product.sku}{match.sku && match.sku !== product.sku && ` · SKU eBay ${match.sku}`}</div>
          {match.variation_specifics?.map(({ name, values }) => <div key={name}>{name} · {values.join(", ")}</div>)}
        </div>
        <fieldset disabled={busy || uncertain} className="space-y-2">
          <legend className="text-sm font-semibold">Quali valori vuoi aggiornare dal catalogo?</legend>
          {Object.entries(labels).map(([field, label]) => (
            <label key={field} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={fields.includes(field)} onChange={() => toggle(field)} />
              {label}
            </label>
          ))}
        </fieldset>
        {preview && (
          <div className="space-y-2 text-sm">
            <table className="w-full text-left">
              <caption className="sr-only">Valori verificati e modifiche selezionate</caption>
              <thead><tr>{["Campo", "Su eBay", "Dopo l’aggiornamento"].map((heading) => <th key={heading} className="py-2 pr-2" scope="col">{heading}</th>)}</tr></thead>
              <tbody>{fields.map((field) => (
                <tr key={field} className="border-t"><th scope="row" className="py-2 pr-2">{labels[field]}</th>
                  <td>{display(field, preview.before[field], preview.currency)}</td>
                  <td>{display(field, preview.after[field], preview.currency)}</td></tr>
              ))}</tbody>
            </table>
            {!preview.changed_fields.length && <p role="status">I valori selezionati sono già aggiornati.</p>}
            {preview.changed_fields.includes("quantity") && Number(preview.after.quantity) === 0 && <p className="text-amber-800">La disponibilità su eBay passerà a zero.</p>}
          </div>
        )}
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <AlertDialogFooter className="gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Chiudi</Button>
          {preview ? (
            <Button type="button" disabled={busy || !preview.changed_fields.length} onClick={apply}>
              {busy ? "Aggiornamento…" : "Conferma aggiornamento su eBay"}
            </Button>
          ) : (
            <Button type="button" disabled={busy || uncertain || !fields.length} onClick={verify}>
              {busy ? "Verifica…" : "Verifica anteprima"}
            </Button>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
