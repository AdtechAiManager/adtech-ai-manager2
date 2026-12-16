import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { ActiveEbayListings } from "./ActiveEbayListings";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  formatApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));

const endpoint = "/ebay/active-listings";
const item = {
  listing_id: "123456789", sku: "", title: "Samsung 43″", quantity: 0,
  price: "299.90", currency: "EUR", variations: [{
    sku: "50441", price: "299.90", currency: "EUR", quantity: 0,
    specifics: [{ name: "Colore", values: ["Nero"] }],
  }],
};
const empty = { items: [], total_entries: 0, total_pages: 0, imported_at: null };
const complete = { items: [item], total_entries: 1, total_pages: 1, imported_at: "2026-12-16T00:00:00Z" };
let host;
let root;

const show = async (connected = true) => {
  await act(async () => { root.render(<ActiveEbayListings connected={connected} />); });
};
const importButton = () => [...host.querySelectorAll("button")].find((button) => button.textContent.includes("Importa"));
const click = async (element) => { await act(async () => { element.click(); }); };

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.resetAllMocks();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
});

test("disconnected view requires a connection and makes no marketplace or snapshot request", async () => {
  await show(false);
  expect(importButton().disabled).toBe(true);
  expect(api.get).not.toHaveBeenCalled();
  expect(api.post).not.toHaveBeenCalled();
});

test("opening the view reads the saved copy; importing follows each page and then reloads the copy", async () => {
  api.get.mockResolvedValueOnce({ data: empty }).mockResolvedValueOnce({ data: complete });
  api.post.mockResolvedValueOnce({ data: { import_id: "run", next_page: 2, total_pages: 2 } })
    .mockResolvedValueOnce({ data: { import_id: "run", next_page: null } });
  await show();
  expect(api.post).not.toHaveBeenCalled();
  expect(host.textContent).toContain("Nessuna importazione completata");
  await click(importButton());
  expect(api.post.mock.calls.map(([url, body]) => [url, body])).toEqual([
    [endpoint + "/import", undefined], [endpoint + "/import", { import_id: "run", page: 2 }],
  ]);
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(host.textContent).toContain(item.title);
  expect(host.textContent).toContain("299,90 EUR");
  expect(host.textContent).toContain("SKU 50441");
  expect(host.textContent).toContain("Disponibili 0");
});

test("an interrupted import leaves the previous complete listing visible and displays the failure", async () => {
  api.get.mockResolvedValue({ data: complete });
  api.post.mockResolvedValueOnce({ data: { import_id: "run", next_page: 2, total_pages: 2 } })
    .mockRejectedValueOnce({ response: { data: { detail: "Importazione interrotta da eBay" } } });
  await show();
  await click(importButton());
  expect(host.querySelector('[role="alert"]').textContent).toContain("interrotta da eBay");
  expect(host.textContent).toContain(item.title);
  expect(api.get).toHaveBeenCalledTimes(1);
});

test("search sends the trimmed SKU to the complete snapshot without starting another import", async () => {
  api.get.mockResolvedValue({ data: complete });
  await show();
  const input = host.querySelector('input[type="search"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, " 50441 ");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => { host.querySelector("form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
  expect(api.get).toHaveBeenLastCalledWith(endpoint, expect.objectContaining({ params: { q: "50441", page: 1, page_size: 25 } }));
  expect(api.post).not.toHaveBeenCalled();
});
