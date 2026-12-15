import React, { act } from "react";
import { createRoot } from "react-dom/client";
import Catalog from "./Catalog";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  formatApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const products = (count) => Array.from({ length: count }, (_, i) => ({
  id: `p${i}`, sku: `SKU-${i}`, title: `Prodotto ${i}`, quantity: 3, price: 19.9,
}));
const preview = (items) => api.post.mockResolvedValueOnce({ data: {
  items: items.map(p => ({ reason: "", ...p, snapshot: p.reason ? "" : `check-${p.id}` })),
  condition: "NEW", merchant_location_key: "IT_CAVA_84013",
} });
const success = (items) => ({ data: {
  results: items.map(({ id }) => ({ id, status: "published", item_id: `item-${id}` })),
} });
const byId = id => document.querySelector(`[data-testid="${id}"]`);
const click = id => act(async () => { byId(id).click(); });
let root;
let host;

const renderCatalog = async (rows) => {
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

test("select all covers one page, selections persist across pages and cancel never publishes", async () => {
  const rows = products(301);
  await renderCatalog(rows);
  expect(byId("cat-row-p300")).toBeNull();
  await click("cat-select-all");
  await click("cat-next");
  expect(byId("cat-check-p300").getAttribute("aria-checked")).toBe("false");
  await click("cat-check-p300");
  preview(rows);
  await click("cat-bulk-upload");
  expect(api.post).toHaveBeenCalledWith("/products/bulk-preview", { product_ids: rows.map(p => p.id) });
  expect(byId("bulk-confirm").disabled).toBe(false);
  await click("bulk-cancel");
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(byId("bulk-confirm")).toBeNull();
});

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
  api.post.mockRejectedValueOnce(new Error("Timeout"));
  await click("bulk-confirm");
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(document.querySelector('[role="alert"]').textContent).toContain("Esito incerto");
});
