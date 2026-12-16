import { useEffect, useRef, useState } from "react";
import { Download } from "lucide-react";
import { api, formatApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const ENDPOINT = "/ebay/active-listings";
const PAGE_SIZE = 25;

function priceLabel(amount, currency) {
  if (amount == null || amount === "" || !Number.isFinite(Number(amount))) return "—";
  const formatted = Number(amount).toLocaleString("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  return currency ? `${formatted} ${currency}` : formatted;
}

function Variations({ variations }) {
  if (!variations?.length) return null;
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer font-semibold text-[#0053A0]">Varianti ({variations.length})</summary>
      <ul className="mt-2 space-y-2 border-l-2 pl-3">
        {variations.map((variant, index) => (
          <li key={index}>
            <div className="font-medium">{variant.specifics?.map((field) => `${field.name}: ${field.values.join(", ")}`).join(" · ")}</div>
            <div>SKU {variant.sku || "—"} · {priceLabel(variant.price, variant.currency)} · Disponibili {variant.quantity ?? "—"}</div>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function ActiveEbayListings({ connected }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [readError, setReadError] = useState("");
  const [importError, setImportError] = useState("");
  const [progress, setProgress] = useState("");
  const activeImport = useRef(null);

  useEffect(() => () => activeImport.current?.abort(), []);

  useEffect(() => {
    if (!connected) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setReadError("");
    api.get(ENDPOINT, { params: { q: query, page, page_size: PAGE_SIZE }, signal: controller.signal })
      .then(({ data }) => {
        if (controller.signal.aborted) return;
        if (page > Math.max(1, data.total_pages)) setPage(Math.max(1, data.total_pages));
        else setSnapshot(data);
      })
      .catch((error) => {
        if (!controller.signal.aborted) setReadError(formatApiError(error, "Impossibile leggere le inserzioni importate."));
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [connected, page, query, revision]);

  const importListings = async () => {
    if (!connected || activeImport.current) return;
    const controller = new AbortController();
    activeImport.current = controller;
    setProgress("Lettura della prima pagina…");
    setImportError("");
    try {
      let request;
      let nextPage = 1;
      while (!controller.signal.aborted) {
        const { data } = await api.post(`${ENDPOINT}/import`, request, { signal: controller.signal });
        if (controller.signal.aborted) break;
        if (data.next_page === null) {
          setPage(1);
          setRevision((value) => value + 1);
          break;
        }
        if (!data.import_id || data.next_page !== nextPage + 1) {
          throw new Error("Pagina di importazione inattesa");
        }
        nextPage = data.next_page;
        setProgress(`Lettura pagina ${nextPage} di ${data.total_pages}…`);
        request = { import_id: data.import_id, page: nextPage };
      }
    } catch (error) {
      if (!controller.signal.aborted) setImportError(formatApiError(error, "Importazione interrotta. Riprova per aggiornare la copia."));
    } finally {
      if (!controller.signal.aborted) setProgress("");
      activeImport.current = null;
    }
  };

  const submitSearch = (event) => {
    event.preventDefault();
    setPage(1);
    setQuery(search.trim());
  };

  return (
    <section id="inserzioni-attive" aria-labelledby="attive-title" className="scroll-mt-20 space-y-4 rounded-xl border border-[#E5E7EB] bg-white p-4 sm:p-6">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h3 id="attive-title" className="font-heading text-lg font-semibold">Inserzioni attive su eBay</h3>
          <p className="mt-1 text-sm text-[#4B5563]">Importa una copia in sola lettura delle inserzioni del negozio.</p>
        </div>
        <Button type="button" disabled={!connected || !!progress} onClick={importListings} className="bg-[#0053A0] text-white hover:bg-[#003F7D]">
          <Download className="mr-2 h-4 w-4" /> {progress ? "Importazione…" : "Importa da eBay"}
        </Button>
      </div>
      {connected === false && <p className="text-sm text-[#92400E]">Collega l’account venditore per importare da eBay.</p>}
      {progress && <p role="status" className="text-sm text-[#0053A0]">{progress}</p>}
      {importError && <p role="alert" className="text-sm text-[#991B1B]">{importError}</p>}
      {snapshot?.imported_at && (
        <>
          <p className="text-xs text-[#4B5563]">Ultima importazione completa · {new Date(snapshot.imported_at).toLocaleString("it-IT")}</p>
          <form onSubmit={submitSearch} className="flex items-end gap-2">
            <label htmlFor="active-listings-query" className="min-w-0 flex-1 text-sm font-medium">
              Cerca per SKU, numero oggetto o titolo
              <Input type="search" id="active-listings-query" className="mt-1" maxLength={150} value={search} onChange={(event) => setSearch(event.target.value)} />
            </label>
            <Button type="submit" variant="outline">Cerca</Button>
          </form>
        </>
      )}
      {!connected ? null : readError ? (
        <div role="alert" className="flex items-center gap-2 text-sm text-[#991B1B]">
          {readError}
          <Button type="button" variant="outline" size="sm" onClick={() => setRevision((value) => value + 1)}>Riprova</Button>
        </div>
      ) : loading ? (
        <p role="status" className="text-sm text-[#4B5563]">Caricamento delle inserzioni…</p>
      ) : !snapshot?.imported_at ? (
        <p className="text-sm text-[#4B5563]">Nessuna importazione completata.</p>
      ) : !snapshot.items.length ? (
        <p role="status" className="text-sm text-[#4B5563]">{query ? "Nessuna inserzione corrisponde alla ricerca." : "Al momento dell’importazione il negozio non aveva inserzioni attive."}</p>
      ) : (
        <>
          <p className="text-sm text-[#4B5563]" role="status">{snapshot.total_entries} {snapshot.total_entries === 1 ? "inserzione" : "inserzioni"}</p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Copia delle inserzioni attive su eBay</caption>
              <thead className="bg-[#F9FAFB]">
                <tr>{["Oggetto", "SKU", "Prezzo", "Disponibili"].map((label) => <th key={label} scope="col" className="px-3 py-2">{label}</th>)}</tr>
              </thead>
              <tbody>
                {snapshot.items.map((listing) => (
                  <tr key={listing.listing_id} className="border-t border-[#E5E7EB] align-top">
                    <td className="min-w-48 px-3 py-2">
                      <div className="font-medium">{listing.title || "Titolo non disponibile"}</div>
                      <div className="mt-1 text-xs text-[#4B5563]">Oggetto {listing.listing_id}</div>
                      <Variations variations={listing.variations} />
                    </td>
                    <td className="px-3 py-2 font-mono text-xs">{listing.sku || "—"}</td>
                    <td className="whitespace-nowrap px-3 py-2">{priceLabel(listing.price, listing.currency)}</td>
                    <td className="px-3 py-2">{listing.quantity ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {snapshot.total_pages > 1 && (
            <nav aria-label="Pagine delle inserzioni attive" className="flex flex-wrap items-center justify-between gap-2">
              <Button variant="outline" size="sm" disabled={page === 1} onClick={() => setPage(page - 1)}>Precedente</Button>
              <span className="text-sm">Pagina {page} di {snapshot.total_pages}</span>
              <Button variant="outline" size="sm" disabled={page >= snapshot.total_pages} onClick={() => setPage(page + 1)}>Successiva</Button>
            </nav>
          )}
        </>
      )}
    </section>
  );
}
