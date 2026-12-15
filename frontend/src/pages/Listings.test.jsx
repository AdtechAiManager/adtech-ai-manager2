import React, { act } from "react";
import { createRoot } from "react-dom/client";
import Listings from "./Listings";
import { api } from "@/lib/api";
import { toast } from "sonner";

jest.mock("@/lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  formatApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const live = { id: "live-1", product_id: "product-1", offer_id: "offer-1", ebay_item_id: "123456", sku: "SKU-1", title: "Prodotto di prova", price: 19.9, quantity: 3, mode: "live", status: "ACTIVE", last_synced_at: "2026-12-15T12:00:00Z" };
let root;
let host;
const click = async (element) => { await act(async () => { element.dispatchEvent(new MouseEvent("click", { bubbles: true })); }); };
const openDialog = async () => click(document.querySelector('[data-testid="listing-end-live-1"]'));

beforeEach(async () => {
  jest.clearAllMocks();
  global.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  api.get.mockResolvedValue({ data: [live, { ...live, id: "ended-1", status: "ENDED" }] });
  api.post.mockResolvedValue({ data: { ok: true } });
  await act(async () => { root.render(<Listings />); });
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
});

test("opening and cancelling confirmation never sends the termination request", async () => {
  await openDialog();
  expect(document.querySelector('[role="alertdialog"]').textContent).toContain("SKU-1");
  expect(document.querySelector('[role="alertdialog"]').textContent).toContain("non sarà più acquistabile");
  const cancel = Array.from(document.querySelectorAll("button")).find(button => button.textContent === "Annulla");
  await click(cancel);
  expect(api.post).not.toHaveBeenCalled();
  expect(document.querySelector('[role="alertdialog"]')).toBeNull();
});

test("confirmation terminates the selected product and removes its action", async () => {
  expect(document.querySelector('[data-testid="listing-end-ended-1"]')).toBeNull();
  await openDialog();
  await click(document.querySelector('[data-testid="listing-end-confirm"]'));
  expect(api.post).toHaveBeenCalledWith("/products/product-1/unpublish");
  expect(document.querySelector('[data-testid="listing-row-live-1"]').textContent).toContain("Terminata");
  expect(document.querySelector('[data-testid="listing-end-live-1"]')).toBeNull();
  expect(toast.success).toHaveBeenCalledWith("Inserzione terminata su eBay");
});

test("an eBay refusal keeps the listing active and the confirmation available", async () => {
  api.post.mockRejectedValue({ response: { data: { detail: "Chiusura rifiutata da eBay" } } });
  await openDialog();
  await click(document.querySelector('[data-testid="listing-end-confirm"]'));
  expect(toast.error).toHaveBeenCalledWith("Chiusura rifiutata da eBay");
  expect(document.querySelector('[data-testid="listing-row-live-1"]').textContent).toContain("Attiva");
  expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
});

test("pending termination disables the confirmation and prevents duplicate requests", async () => {
  let finish;
  api.post.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  await openDialog();
  await click(document.querySelector('[data-testid="listing-end-confirm"]'));
  const confirm = document.querySelector('[data-testid="listing-end-confirm"]');
  expect(confirm.disabled).toBe(true);
  await click(confirm);
  expect(api.post).toHaveBeenCalledTimes(1);
  await act(async () => { finish({ data: { ok: true } }); });
});

test("a failed publication without an eBay offer has no termination action", async () => {
  await act(async () => { root.unmount(); });
  api.get.mockResolvedValue({ data: [{ ...live, offer_id: null, status: "ERROR" }] });
  root = createRoot(host);
  await act(async () => { root.render(<Listings />); });
  expect(document.querySelector('[data-testid="listing-end-live-1"]')).toBeNull();
});
