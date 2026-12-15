import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { ListingDraft } from "./ListingDraft";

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
