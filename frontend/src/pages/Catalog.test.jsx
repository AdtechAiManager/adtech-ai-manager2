import React, { act } from "react";
import { createRoot } from "react-dom/client";
import Catalog from "./Catalog";
import { api } from "@/lib/api";
import { compareCatalog } from "@/lib/catalogComparison";
jest.mock("@/lib/catalogComparison", () => ({ compareCatalog: jest.fn() }));

jest.mock("@/lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  formatApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const products = (count) => Array.from({ length: count }, (_, i) => ({
  id: `p${i}`, sku: `SKU-${i}`, title: `Prodotto ${i}`, quantity: 3, price: 19.9,
}));
const draft = p => ({
  title: p.title, description: "<div>Ad-tech store</div>", image: `https://example.test/${p.id}.jpg`,
  category_id: "9355", category_name: "Cellulari e smartphone", aspects: {}, missing_detail: [],
});
const preview = (items) => {
  for (let i = 0; i < items.length; i += 10) {
    api.post.mockResolvedValueOnce({ data: {
      items: items.slice(i, i + 10).map(p => ({
        reason: "", snapshot: p.reason ? "" : `check-${p.id}`, draft: p.reason ? null : draft(p), ...p,
      })),
      condition: "NEW", merchant_location_key: "IT_CAVA_84013",
    } });
  }
};
const success = (items) => ({ data: {
  results: items.map(({ id }) => ({ id, status: "published", item_id: `item-${id}` })),
} });
const byId = id => document.querySelector(`[data-testid="${id}"]`);
const click = id => act(async () => { byId(id).click(); });
const loadPhotos = () => act(async () => {
  for (const img of document.querySelectorAll('[role="alertdialog"] img')) {
    Object.defineProperty(img, "naturalWidth", { value: 800, configurable: true });
    img.dispatchEvent(new Event("load"));
  }
});
let root;
let host;

const comparisons = (rows) => ({
  importedAt: new Date().toISOString(), unidentified: 0,
  rows: new Map(rows.map((p) => [p.id, { id: p.id, status: p.published ? "present" : "absent" }])),
});
const renderCatalog = async (rows) => {
  compareCatalog.mockResolvedValue(comparisons(rows));
  api.get.mockResolvedValue({ data: rows });
  await act(async () => { root.render(<Catalog />); });
};

beforeEach(() => {
  jest.resetAllMocks();
  global.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
});

test("the bulk action requires an explicit selection", async () => {
  await renderCatalog(products(3));
  expect(byId("cat-bulk-upload").disabled).toBe(true);
  await click("cat-bulk-upload");
  expect(api.post).not.toHaveBeenCalled();
});

test("a single product opens its draft without selecting or publishing it", async () => {
  const rows = products(2);
  rows[1].published = true;
  await renderCatalog(rows);
  expect(byId("cat-preview-p1")).toBeNull();
  preview([rows[0]]);
  await click("cat-preview-p0");
  expect(api.post).toHaveBeenCalledWith("/products/bulk-preview", { product_ids: ["p0"], single: true });
  expect(document.querySelector("iframe").getAttribute("srcdoc")).toContain("Ad-tech store");
  expect(byId("bulk-confirm").disabled).toBe(true);
  await loadPhotos();
  expect(byId("bulk-confirm").disabled).toBe(false);
  await click("bulk-cancel");
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(byId("cat-check-p0").getAttribute("aria-checked")).toBe("false");
});

test("the single listing result remains readable until dismissal even if the product is now published", async () => {
  const rows = products(1);
  await renderCatalog(rows);
  preview(rows);
  await click("cat-preview-p0");
  await loadPhotos();
  api.post.mockResolvedValueOnce(success(rows));
  api.get.mockResolvedValueOnce({ data: [{ ...rows[0], published: true }] });
  await click("bulk-confirm");
  expect(document.querySelector('[role="alertdialog"]').textContent).toContain("item-p0");
  expect(api.get).toHaveBeenCalledTimes(1);
  compareCatalog.mockResolvedValue(comparisons([{ ...rows[0], published: true }]));
  await click("bulk-cancel");
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(byId("cat-preview-p0")).toBeNull();
  expect(byId("cat-row-p0").textContent).toContain("Già su eBay");
});

test("an unreadable photo blocks publication even for an otherwise valid draft", async () => {
  const rows = products(1);
  await renderCatalog(rows);
  preview(rows);
  await click("cat-preview-p0");
  const photo = document.querySelector('[role="alertdialog"] img');
  await act(async () => { photo.dispatchEvent(new Event("error")); });
  expect(byId("bulk-include-p0").disabled).toBe(true);
  expect(byId("bulk-confirm").disabled).toBe(true);
  expect(document.body.textContent).toContain("Impossibile caricare la foto");
  await click("bulk-confirm");
  expect(api.post).toHaveBeenCalledTimes(1);
});

test("saving a missing item specific rebuilds the draft and only confirmation publishes its new snapshot", async () => {
  const [row] = products(1);
  await renderCatalog([row]);
  preview([{ ...row, reason: "Completa il tipo", draft: {
    ...draft(row), missing_detail: [{ name: "Tipo", mode: "SELECTION_ONLY", values: ["Cellulare"] }],
  } }]);
  await click("cat-preview-p0");
  await loadPhotos();
  expect(byId("bulk-confirm").disabled).toBe(true);
  const field = document.querySelector('[role="alertdialog"] select');
  await act(async () => {
    field.value = "Cellulare";
    field.dispatchEvent(new Event("change", { bubbles: true }));
  });
  api.post.mockResolvedValueOnce({ data: { ok: true } });
  preview([{ ...row, snapshot: "corrected", draft: { ...draft(row), aspects: { Tipo: ["Cellulare"] } } }]);
  await click("draft-aspects-p0");
  expect(api.post.mock.calls.slice(1)).toEqual([
    ["/products/p0/aspects", { aspects: { Tipo: "Cellulare" } }],
    ["/products/bulk-preview", { product_ids: ["p0"], single: true }],
  ]);
  expect(byId("bulk-confirm").disabled).toBe(false);
  api.post.mockResolvedValueOnce(success([row]));
  await click("bulk-confirm");
  expect(api.post).toHaveBeenLastCalledWith("/products/bulk-publish-new", {
    single: true, items: [{ id: row.id, snapshot: "corrected" }],
  });
});

test("select all covers one page, selections persist across pages and cancel never publishes", async () => {
  const rows = products(301);
  await renderCatalog(rows);
  expect(byId("cat-row-p300")).toBeNull();
  await click("cat-select-all");
  await click("cat-next");
  expect(byId("cat-check-p300").getAttribute("aria-checked")).toBe("false");
  await click("cat-check-p300");
  preview(rows.map(p => p.id === "p300" ? p : { ...p, reason: "Esaurito" }));
  await click("cat-bulk-upload");
  expect(api.post.mock.calls).toEqual(Array.from({ length: 31 }, (_, i) => [
    "/products/bulk-preview", { product_ids: rows.slice(i * 10, i * 10 + 10).map(p => p.id) },
  ]));
  await loadPhotos();
  expect(byId("bulk-confirm").disabled).toBe(false);
  await click("bulk-cancel");
  expect(api.post).toHaveBeenCalledTimes(31);
  expect(byId("bulk-confirm")).toBeNull();
}, 15000);

test("only checked products still matching the filters enter the preview", async () => {
  const rows = products(3);
  rows[0].quantity = 0;
  await renderCatalog(rows);
  await click("cat-check-p0");
  await click("filter-available");
  expect(byId("cat-bulk-upload").disabled).toBe(true);
  await click("cat-check-p1");
  preview([rows[1]]);
  await click("cat-bulk-upload");
  expect(api.post).toHaveBeenCalledWith("/products/bulk-preview", { product_ids: ["p1"] });
});

test("an empty eligible set cannot be confirmed", async () => {
  const rows = products(1);
  await renderCatalog(rows);
  await click("cat-select-all");
  preview([{ ...rows[0], reason: "Già pubblicato" }]);
  await click("cat-bulk-upload");
  expect(byId("bulk-include-p0").disabled).toBe(true);
  expect(byId("bulk-confirm").disabled).toBe(true);
  await click("bulk-confirm");
  expect(api.post).toHaveBeenCalledTimes(1);
});

test("the seller can narrow the selection again before confirming", async () => {
  const rows = products(2);
  await renderCatalog(rows);
  await click("cat-select-all");
  preview(rows);
  await click("cat-bulk-upload");
  await loadPhotos();
  expect(byId("bulk-include-p0").checked).toBe(true);
  await click("bulk-include-p0");
  await click("bulk-include-p1");
  expect(byId("bulk-confirm").disabled).toBe(true);
  await click("bulk-include-p1");
  api.post.mockResolvedValueOnce(success([rows[1]]));
  await click("bulk-confirm");
  expect(api.post).toHaveBeenLastCalledWith("/products/bulk-publish-new", {
    items: [{ id: "p1", snapshot: "check-p1" }],
  });
});

test("confirmation sends only eligible snapshots in batches and reports individual failures", async () => {
  const rows = products(7);
  await renderCatalog(rows);
  await click("cat-select-all");
  preview(rows.map(p => p.id === "p2" ? { ...p, reason: "Esaurito" } : p));
  await click("cat-bulk-upload");
  await loadPhotos();
  const first = rows.filter(p => p.id !== "p2").slice(0, 5);
  api.post.mockResolvedValueOnce(success(first)).mockResolvedValueOnce({ data: {
    results: [{ id: "p6", status: "error", reason: "Categoria mancante" }],
  } });
  await click("bulk-confirm");
  expect(api.post.mock.calls.slice(1)).toEqual([
    ["/products/bulk-publish-new", { items: first.map(({ id }) => ({ id, snapshot: `check-${id}` })) }],
    ["/products/bulk-publish-new", { items: [{ id: "p6", snapshot: "check-p6" }] }],
  ]);
  expect(document.body.textContent).toContain("Categoria mancante");
});

test("stopping while a batch is pending prevents every subsequent batch", async () => {
  const rows = products(6);
  await renderCatalog(rows);
  await click("cat-select-all");
  preview(rows);
  await click("cat-bulk-upload");
  await loadPhotos();
  let finish;
  api.post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await click("bulk-confirm");
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(document.querySelector("progress").max).toBe(6);
  await click("bulk-stop");
  await act(async () => { finish(success(rows.slice(0, 5))); });
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(document.querySelector('[role="status"]').textContent).toContain("Non inviati 1");
});

test("a network failure neither retries the uncertain batch nor sends the next one", async () => {
  const rows = products(6);
  await renderCatalog(rows);
  await click("cat-select-all");
  preview(rows);
  await click("cat-bulk-upload");
  await loadPhotos();
  api.post.mockRejectedValueOnce(new Error("Timeout"));
  await click("bulk-confirm");
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(document.querySelector('[role="alert"]').textContent).toContain("Esito incerto");
});

test("the bulk preview receives only verified absent rows, including an old local simulation", async () => {
  const rows = products(4);
  rows[0].published = true;
  compareCatalog.mockResolvedValueOnce({
    importedAt: new Date().toISOString(), unidentified: 1,
    rows: new Map(["absent", "present", "ambiguous", "unknown"].map((status, i) => [rows[i].id, { id: rows[i].id, status, listing_ids: [] }])),
  });
  await renderCatalog(rows);
  expect(byId("cat-row-p0").textContent).toContain("Nuovo candidato");
  expect(byId("cat-preview-p0")).not.toBeNull();
  expect(byId("cat-preview-p1")).toBeNull();
  expect(byId("cat-row-p2").textContent).toContain("Da verificare");
  await click("cat-select-all");
  preview([rows[0]]);
  await click("cat-bulk-upload");
  expect(api.post).toHaveBeenCalledWith("/products/bulk-preview", { product_ids: ["p0"] });
});

test("a failed account check does not enable publication", async () => {
  compareCatalog.mockRejectedValueOnce({ response: { data: { detail: "Collega eBay" } } });
  await renderCatalog(products(1));
  await click("cat-select-all");
  expect(byId("cat-bulk-upload").disabled).toBe(true);
  expect(byId("cat-preview-p0").disabled).toBe(true);
  expect(document.querySelector('[role="alert"]').textContent).toContain("Collega eBay");
});
