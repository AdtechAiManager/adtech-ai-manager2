import { useId, useState } from "react";
import { ChevronDown, ExternalLink, ImageOff, TrendingUp } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

// Keep the generated inline styles, but prevent the preview from loading any external resources.
const descriptionPage = html => `<!doctype html><html lang="it"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<style>body{background:white;margin:8px;overflow-wrap:anywhere}</style></head><body>${html}</body></html>`;

const sources = { mixed: "File CSV e produttore", csv: "File CSV", manual: "Inserimento manuale", manufacturer: "Produttore" };
const manufacturerStatus = {
  found: "Scheda ufficiale trovata.",
  no_match: "Nessuna scheda ufficiale corrisponde al prodotto.",
  unknown_brand: "Marca non riconosciuta per la ricerca sul sito ufficiale.",
  unavailable: "Verifica sul sito del produttore non disponibile.",
  not_needed: "Ricerca sul sito del produttore non necessaria.",
  missing_id: "Manca il codice prodotto per cercare la scheda ufficiale.",
};

function ManufacturerSource({ manufacturer }) {
  if (!manufacturer) return null;
  const { status, url } = manufacturer;
  if (status === "found" && /^https:\/\//i.test(url)) {
    try {
      const link = new URL(url);
      if (!link.username && !link.password) {
        return (
          <a href={link.href} rel="noopener noreferrer" target="_blank"
            className="inline-flex max-w-full items-center gap-1 text-xs font-medium text-[#0053A0] underline underline-offset-2">
            <span>Scheda ufficiale · {link.hostname}</span>
            <ExternalLink aria-hidden="true" size={13} className="shrink-0" />
            <span className="sr-only">Si apre in una nuova scheda</span>
          </a>
        );
      }
    } catch { /* Keep the lookup status visible if the link is malformed. */ }
  }
  return <p className="text-xs text-gray-600">{manufacturerStatus[status]}</p>;
}

export function AspectPriority({ aspect }) {
  const count = aspect?.search_count;
  if (Number.isFinite(count) && count > 0) {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800">
        <TrendingUp aria-hidden="true" size={13} className="shrink-0" />
        Di tendenza · {count.toLocaleString("it-IT")} {count === 1 ? "ricerca" : "ricerche"}
      </span>
    );
  }
  return aspect?.usage === "RECOMMENDED" && !aspect.required
    ? <span className="text-xs text-[#0053A0]">Consigliata</span> : null;
}

function DraftSpecifics({ draft }) {
  const { aspects = {}, specifics = [], manufacturer } = draft;
  const rows = new Map(specifics.map(field => [field.name, field]));
  // Keep supplier fields available even if eBay returned no metadata for them.
  for (const name of Object.keys(aspects)) {
    if (!rows.has(name)) rows.set(name, { name });
  }
  const filled = [];
  const optional = [];
  for (const field of rows.values()) {
    const values = aspects[field.name];
    if (Array.isArray(values) && values.length) filled.push({ ...field, values });
    else if (!field.required) optional.push(field);
  }
  if (!filled.length && !optional.length && !manufacturer) return null;
  return (
    <section className="min-w-0 space-y-2">
      <h4 className="font-semibold">Caratteristiche eBay</h4>
      {specifics.length > 0 && (
        <p className="text-xs text-gray-600">
          {filled.length} di {rows.size} compilate
          {specifics.some(field => Number.isFinite(field.search_count))
            ? " · Ricerche eBay negli ultimi 30 giorni"
            : " · eBay non ha comunicato i volumi di ricerca per questa categoria."}
        </p>
      )}
      <ManufacturerSource manufacturer={manufacturer} />
      {filled.length > 0 && (
        <dl className="divide-y border-y">
          {filled.map(field => (
            <div key={field.name} className="grid grid-cols-2 items-start gap-3 py-2">
              <dt className="flex flex-col items-start gap-0.5 text-gray-700">
                {field.name}
                <AspectPriority aspect={field} />
              </dt>
              <dd className="font-medium">
                {field.values.join(", ")}
                <span className="block text-xs font-normal text-gray-600">
                  {sources[field.source] || "Fonte non indicata"}
                </span>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {optional.length > 0 && (
        <details className="rounded-md bg-gray-50 px-3 py-2 text-xs">
          <summary className="cursor-pointer font-semibold text-[#0053A0]">Facoltative non trovate ({optional.length})</summary>
          <p className="my-2 text-gray-600">Questi campi non bloccano la pubblicazione.</p>
          <ul className="divide-y">
            {optional.map(field => (
              <li key={field.name} className="flex flex-wrap items-center justify-between gap-1 py-1">
                {field.name}<AspectPriority aspect={field} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function ProductPhoto({ item, expanded, onPhotoReady, onPhotoError }) {
  const [unavailable, setUnavailable] = useState(false);
  if (unavailable) return <ImageOff className="m-2 text-gray-500" aria-label="Foto non disponibile" role="img" />;
  return (
    <img src={item.draft.image} alt={`Foto di ${item.sku}`} referrerPolicy="no-referrer"
      className={`shrink-0 rounded-md border bg-white object-contain ${expanded ? "h-20 w-20" : "h-12 w-12"}`}
      onLoad={({ currentTarget: photo }) => {
        if (Math.max(photo.naturalWidth, photo.naturalHeight) < 500) {
          onPhotoError(item.id, "La foto deve misurare almeno 500 pixel sul lato più lungo.");
        } else {
          onPhotoReady(item.id);
        }
      }}
      onError={() => {
        setUnavailable(true);
        onPhotoError(item.id, "Impossibile caricare la foto del prodotto.");
      }} />
  );
}

function MissingAspects({ item, expanded, fixing, onFix }) {
  const prefix = useId();
  const [values, setValues] = useState({});
  if (!expanded) return null;
  const fields = item.draft.missing_detail;
  const aspects = Object.fromEntries(fields.map(({ name }) => [name, (values[name] || "").trim()]));
  return (
    <fieldset disabled={fixing} className="min-w-0 space-y-2">
      <legend className="font-semibold">Caratteristiche da completare</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {fields.map(({ name, mode, values: options = [] }, index) => {
          const id = `${prefix}-${index}`;
          const control = {
            id, required: true, value: values[name] || "",
            onChange: event => setValues({ ...values, [name]: event.target.value }),
          };
          const choices = options.map(v => <option key={v} value={v}>{v}</option>);
          return (
            <div key={name} className="min-w-0">
              <div className="mb-1 flex flex-wrap items-center gap-1">
                <label htmlFor={id} className="text-xs font-medium">{name}</label>
                <AspectPriority aspect={item.draft.specifics?.find(field => field.name === name)} />
              </div>
              {mode === "SELECTION_ONLY" ? (
                <select {...control} className="h-9 w-full rounded-md border bg-white px-2 text-sm">
                  <option value="">Scegli un valore</option>
                  {choices}
                </select>
              ) : (
                <>
                  <Input {...control} className="bg-white" maxLength={65} list={options.length ? `${id}-values` : undefined} />
                  {options.length > 0 && <datalist id={`${id}-values`}>{choices}</datalist>}
                </>
              )}
            </div>
          );
        })}
      </div>
      <Button type="button" size="sm" variant="outline" data-testid={`draft-aspects-${item.id}`}
        disabled={fixing || Object.values(aspects).some(value => !value)}
        onClick={() => onFix(item, { aspects })}>Salva e verifica</Button>
    </fieldset>
  );
}

export function ListingDraft({ item, onFix, fixing, expanded, onExpand, onPhotoError, onPhotoReady, single }) {
  const panel = useId();
  const { draft, id } = item;
  if (!draft) return null;
  const { title, category_id, category_name, suggested_category: suggestion, missing_detail: fields = [],
    warnings = [], image, description } = draft;
  const length = Array.from(title || "").length;
  return (
    <div className="mt-2 min-w-0 text-sm [overflow-wrap:anywhere]">
      <div className="flex items-center gap-3">
        {image && <ProductPhoto key={image} item={item} expanded={expanded}
          onPhotoError={onPhotoError} onPhotoReady={onPhotoReady} />}
        <div className="flex min-w-0 flex-1 items-center flex-wrap gap-2">
          <div className="min-w-0">
            <Badge variant="outline" className="max-w-full bg-[#EEF5FC] text-[#163C61]">
              {category_id ? `${category_name || "Categoria eBay"} · #${category_id}` : "Categoria da verificare"}
            </Badge>
            <div className={`mt-1 text-xs ${length > 80 ? "text-red-700" : "text-gray-600"}`}>Titolo eBay · {length}/80 caratteri</div>
          </div>
          {!single && (
            <Button type="button" variant="ghost" size="sm" className="text-[#0053A0] sm:ml-auto"
              data-testid={`draft-open-${id}`} aria-expanded={expanded} aria-controls={panel} onClick={() => onExpand()}>
              {expanded ? "Chiudi anteprima" : "Apri anteprima"}<span className="sr-only"> per {item.sku}</span>
              <ChevronDown aria-hidden="true" className={expanded ? "rotate-180" : ""} />
            </Button>
          )}
        </div>
      </div>
      <div id={panel} hidden={!expanded} className="mt-3 space-y-3">
        {expanded && (
          <>
            {warnings.length > 0 && (
              <ul className="list-disc space-y-1 rounded-md bg-amber-50 p-2 pl-6 text-amber-900">
                {warnings.map(warning => <li key={warning}>{warning}</li>)}
              </ul>
            )}
            {suggestion?.id && suggestion.id !== category_id && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-blue-50 p-2">
                <span>Categoria suggerita <strong>{suggestion.name} · #{suggestion.id}</strong></span>
                <Button type="button" size="sm" variant="outline" data-testid={`draft-category-${id}`} disabled={fixing}
                  onClick={() => onFix(item, { category_id: suggestion.id, category_name: suggestion.name })}>
                  Applica categoria
                </Button>
              </div>
            )}
          </>
        )}
        {fields.length > 0 && <MissingAspects key={category_id} item={item} expanded={expanded} fixing={fixing} onFix={onFix} />}
        {expanded && (
          <>
            {description && <iframe title={`Descrizione eBay di ${item.sku}`} sandbox="" referrerPolicy="no-referrer"
              className="h-80 w-full rounded-md border bg-white" srcDoc={descriptionPage(description)} />}
            <DraftSpecifics draft={draft} />
          </>
        )}
      </div>
    </div>
  );
}
