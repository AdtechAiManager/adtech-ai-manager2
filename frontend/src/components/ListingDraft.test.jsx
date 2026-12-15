import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { ListingDraft } from "./ListingDraft";
import { AspectsSection } from "./AspectsSection";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({ api: { get: jest.fn(), post: jest.fn() } }));

const draft = {
  title: "Telefono blu", description: "<div><strong>Ad-tech store</strong></div>",
  category_id: "1", category_name: "Telefonia", image: "https://example.test/phone.jpg",
  aspects: { Colore: ["Blu", "Nero"] }, warnings: ["Controlla la categoria"],
  suggested_category: { id: "2", name: "Cellulari" },
  missing_detail: [
    { name: "Tipo", mode: "SELECTION_ONLY", values: ["Cellulare", "Smartphone"] },
    { name: "Modello", mode: "FREE_TEXT", values: ["ABC"] },
  ],
};
const item = { id: "p1", sku: "SKU-123", draft };
let host, root, props;
const find = selector => host.querySelector(selector);
const render = (options = {}) => act(async () => { root.render(<ListingDraft {...props} {...options} />); });
const click = button => act(async () => { button.click(); });
const fill = (selector, value) => act(async () => {
  const field = find(selector);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new Event("change", { bubbles: true }));
});

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  props = {
    item, expanded: true, fixing: false, onFix: jest.fn(), onExpand: jest.fn(),
    onPhotoReady: jest.fn(), onPhotoError: jest.fn(),
  };
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
});

test("the collapsed row shows the category and photo, while opening does not edit anything", async () => {
  await render({ expanded: false });
  const open = find('[data-testid="draft-open-p1"]');
  expect(open.getAttribute("aria-expanded")).toBe("false");
  expect(host.textContent).toContain("Telefonia");
  expect(find("img").getAttribute("src")).toBe(draft.image);
  expect(find("iframe")).toBeNull();
  await click(open);
  expect(props.onExpand).toHaveBeenCalledTimes(1);
  expect(props.onFix).not.toHaveBeenCalled();
});

test("the preview keeps the generated HTML in a sandbox and shows title length, aspects and warnings", async () => {
  await render();
  const frame = find("iframe");
  const source = frame.getAttribute("srcdoc");
  expect(frame.getAttribute("sandbox")).toBe("");
  expect(source).toContain("default-src 'none'");
  expect(source).toContain(draft.description);
  expect(host.textContent).not.toContain("Ad-tech store");
  expect(host.textContent).toContain("12/80");
  expect(host.textContent).toContain("Blu, Nero");
  expect(host.textContent).toContain(draft.warnings[0]);
});

const specifics = [
  { name: "Modello", required: true, source: "manual", usage: "RECOMMENDED", search_count: 7 },
  { name: "RAM", required: false, source: "manufacturer", usage: "OPTIONAL", search_count: 12500 },
  { name: "Colore", required: false, source: "csv", usage: "RECOMMENDED", search_count: null },
  { name: "Peso", required: false, source: null, usage: "RECOMMENDED", search_count: 0 },
  { name: "Bluetooth", required: false, source: null, usage: "OPTIONAL", search_count: 1 },
  { name: "Tipo", required: true, source: null, usage: "OPTIONAL", search_count: null },
];

test("the draft preserves eBay priority and displays each value with its own source", async () => {
  const manufacturer = { status: "found", url: "https://brand.example.test/model" };
  await render({ item: { ...item, draft: {
    ...draft, manufacturer, specifics, missing_detail: [draft.missing_detail[0]],
    aspects: { Colore: ["Blu"], RAM: ["8 GB"], Modello: ["ABC"] },
  } } });
  const rows = [...host.querySelectorAll("dl > div")].map(row => row.textContent);
  expect(rows).toEqual([
    expect.stringMatching(/Modello.*ABC.*Inserimento manuale/),
    expect.stringMatching(/RAM.*Di tendenza.*12\.500 ricerche.*8 GB.*Produttore/),
    expect.stringMatching(/Colore.*Consigliata.*Blu.*File CSV/),
  ]);
  expect(rows[2]).not.toContain("Di tendenza");
  expect(find("a").href).toBe(manufacturer.url);
  expect(find("a").rel).toContain("noreferrer");
  expect(find("summary").textContent).toContain("Facoltative non trovate (2)");
  expect(find("details").open).toBe(false);
  await click(find("summary"));
  expect(find("details").open).toBe(true);
  expect(find("details").textContent).toMatch(/Peso.*Consigliata.*Bluetooth.*Di tendenza.*1 ricerca/);
  expect(find("details").textContent).not.toContain("Tipo");
  expect(find("details input")).toBeNull();
  expect(props.onFix).not.toHaveBeenCalled();
});

test.each([
  ["no_match", "https://brand.example.test", "Nessuna scheda"],
  ["unknown_brand", "", "Marca non riconosciuta"],
  ["unavailable", "", "non disponibile"],
  ["not_needed", "", "non necessaria"],
  ["missing_id", "", "Manca il codice"],
  ["found", "http://brand.example.test", "Scheda ufficiale trovata"],
  ["found", "https://user@brand.example.test", "Scheda ufficiale trovata"],
])("manufacturer status %s on %s is displayed without an external link", async (status, url, text) => {
  await render({ item: { ...item, draft: { ...draft, manufacturer: { status, url } } } });
  expect(host.textContent).toContain(text);
  expect(find("a")).toBeNull();
  expect(host.textContent).not.toContain("Di tendenza");
});

test("CSV mapping shows positive counts even on optional fields and keeps required badges", async () => {
  api.get.mockResolvedValueOnce({ data: specifics.map(field => ({ ...field, values: [] })) });
  await act(async () => {
    root.render(<AspectsSection source={{ id: "s1", ebay_category_id: "1" }} headers={[]} />);
  });
  expect(find('[data-testid="aspect-row-Modello"]').textContent).toMatch(/Obbligatoria.*Di tendenza/);
  expect(find('[data-testid="aspect-row-RAM"]').textContent).toContain("12.500 ricerche");
  expect(find('[data-testid="aspect-row-Peso"]').textContent).toContain("Consigliata");
  expect(find('[data-testid="aspect-row-Peso"]').textContent).not.toContain("Di tendenza");
  expect(api.post).not.toHaveBeenCalled();
});

test.each([[300, 500, true], [501, 180, true], [499, 499, false]])(
  "a %i by %i photo is checked even when collapsed", async (width, height, ready) => {
    await render({ expanded: false });
    const photo = find("img");
    Object.defineProperties(photo, { naturalWidth: { value: width }, naturalHeight: { value: height } });
    await act(async () => { photo.dispatchEvent(new Event("load")); });
    if (ready) expect(props.onPhotoReady).toHaveBeenCalledWith(item.id);
    else expect(props.onPhotoError).toHaveBeenCalledWith(item.id, expect.stringContaining("500"));
    expect(ready ? props.onPhotoError : props.onPhotoReady).not.toHaveBeenCalled();
  }
);

test("an unavailable photo reports the affected product to the review", async () => {
  await render({ expanded: false });
  await act(async () => { find("img").dispatchEvent(new Event("error")); });
  expect(props.onPhotoError).toHaveBeenCalledWith(item.id, expect.any(String));
  expect(props.onPhotoReady).not.toHaveBeenCalled();
});

test("the suggested category is applied only on explicit request", async () => {
  await render({ fixing: true });
  const apply = find('[data-testid="draft-category-p1"]');
  await click(apply);
  expect(props.onFix).not.toHaveBeenCalled();
  await render();
  await click(apply);
  expect(props.onFix).toHaveBeenCalledWith(item, { category_id: "2", category_name: "Cellulari" });
});

test("required fields use the eBay value modes and submit only the seller's trimmed choices", async () => {
  await render();
  expect(find("input").list.querySelector("option").value).toBe("ABC");
  await fill("select", "Smartphone");
  await fill("input", "  ");
  expect(find('[data-testid="draft-aspects-p1"]').disabled).toBe(true);
  await fill("input", "  DEF  ");
  await render({ expanded: false });
  await render();
  expect(props.onFix).not.toHaveBeenCalled();
  await click(find('[data-testid="draft-aspects-p1"]'));
  expect(props.onFix).toHaveBeenCalledWith(item, { aspects: { Tipo: "Smartphone", Modello: "DEF" } });
});
