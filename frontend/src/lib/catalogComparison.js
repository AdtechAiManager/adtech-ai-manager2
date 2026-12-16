import { api } from "@/lib/api";

const LIMIT = 500;

function waitForPage(ms, signal) {
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, ms);
    signal.addEventListener("abort", finish, { once: true });
    if (signal.aborted) finish();
  });
}

export async function compareCatalog(ids, signal, onProgress) {
  const rows = new Map();
  let importedAt;
  let unidentified = 0;
  for (let offset = 0; offset < ids.length; offset += LIMIT) {
    const productIds = ids.slice(offset, offset + LIMIT);
    while (!signal.aborted) {
      const { data } = await api.post("/ebay/active-listings/check", { product_ids: productIds }, { signal });
      if (data.status === "refreshing") {
        onProgress(data.total_pages ? `Lettura da eBay · pagina ${data.next_page} di ${data.total_pages}` : "Lettura delle inserzioni attive da eBay…");
        if (data.retry_after_ms > 0) await waitForPage(data.retry_after_ms, signal);
        continue;
      }
      if (data.status !== "ready" || !Array.isArray(data.items)) throw new Error("Confronto incompleto");
      for (const result of data.items) rows.set(result.id, result);
      importedAt = data.imported_at;
      unidentified = Math.max(unidentified, data.unidentified_listings || 0);
      break;
    }
    if (signal.aborted) break;
  }
  return { rows, importedAt, unidentified };
}
