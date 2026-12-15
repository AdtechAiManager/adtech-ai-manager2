import { useId, useState } from "react";
import { ChevronDown, ImageOff } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

// Keep the generated inline styles, but prevent the preview from loading any external resources.
const descriptionPage = html => `<!doctype html><html lang="it"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<style>body{background:white;margin:8px;overflow-wrap:anywhere}</style></head><body>${html}</body></html>`;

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
              <label htmlFor={id} className="mb-1 block text-xs font-medium">{name}</label>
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
    warnings = [], image, description, aspects = {} } = draft;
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
            {Object.keys(aspects).length > 0 && (
              <div>
                <strong>Caratteristiche eBay</strong>
                <dl className="mt-1 grid grid-cols-[2fr_3fr] gap-x-3 gap-y-1">
                  {Object.entries(aspects).map(([name, values]) => (
                    <div className="contents" key={name}><dt className="text-gray-600">{name}</dt><dd>{values.join(", ")}</dd></div>
                  ))}
                </dl>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
