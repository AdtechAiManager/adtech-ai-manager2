import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { UpdateEbayListing } from "./UpdateEbayListing";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({
  api: { post: jest.fn() },
  formatApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));

const product = { id: "p", sku: "50441", title: "Samsung 43" };
const match = { listing_id: "123", sku: "50441", variation_specifics: [{ name: "Colore", values: ["Blu"] }] };
const body = { product_id: "p", sku: "50441", listing_id: "123", fields: ["quantity"] };
const verified = { ...body, currency: "EUR", before: { price: "299.90", quantity: 3 }, after: { price: "299.90", quantity: 0 }, fingerprint: "token-test", changed_fields: ["quantity"] };
const button = text => Array.from(document.querySelectorAll("button")).find(el => el.textContent === text);
const click = el => act(async () => { el.click(); });
let root;
let host;
let onUpdated;
beforeEach(async () => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.resetAllMocks();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  onUpdated = jest.fn();
  await act(async () => { root.render(<UpdateEbayListing product={product} match={match} onClose={jest.fn()} onUpdated={onUpdated} />); });
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
});

async function previewQuantity() {
  api.post.mockResolvedValueOnce({ data: verified });
  await click(document.querySelectorAll('input[type="checkbox"]')[1]);
  await click(button("Verifica anteprima"));
}

test("quantity-only choice previews the identified variation, preserves price, and needs separate confirmation", async () => {
  expect(button("Verifica anteprima").disabled).toBe(true);
  expect(document.querySelector('[role="alertdialog"]').textContent).toContain("Colore · Blu");
  expect(api.post).not.toHaveBeenCalled();
  await previewQuantity();
  expect(api.post.mock.calls).toEqual([["/catalog/reconciliation/preview", body]]);
  expect(document.querySelector("tbody").textContent).toContain("Disponibilità30");
  expect(document.querySelector("tbody").textContent).not.toContain("Prezzo");
  expect(document.body.textContent).toContain("passerà a zero");
  api.post.mockResolvedValueOnce({ data: { ...verified, applied: true } });
  await click(button("Conferma aggiornamento su eBay"));
  expect(api.post).toHaveBeenLastCalledWith("/catalog/reconciliation/apply", { ...body, fingerprint: "token-test" });
  expect(onUpdated).toHaveBeenCalledTimes(1);
});

test("changing the field selection invalidates the displayed confirmation", async () => {
  await previewQuantity();
  await click(document.querySelectorAll('input[type="checkbox"]')[0]);
  expect(button("Conferma aggiornamento su eBay")).toBeUndefined();
  expect(api.post).toHaveBeenCalledTimes(1);
});

test("an uncertain application stops without automatically submitting again", async () => {
  await previewQuantity();
  api.post.mockRejectedValueOnce(new Error("network"));
  await click(button("Conferma aggiornamento su eBay"));
  expect(button("Verifica anteprima").disabled).toBe(true);
  expect(document.querySelector('[role="alert"]').textContent).toContain("Esito incerto");
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(onUpdated).not.toHaveBeenCalled();
});
