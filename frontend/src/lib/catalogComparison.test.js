import { compareCatalog } from "./catalogComparison";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({ api: { post: jest.fn() } }));
beforeEach(() => jest.resetAllMocks());

const ready = (ids) => ({ data: {
  status: "ready", imported_at: "2026-12-15T12:00:00Z", unidentified_listings: 0,
  items: ids.map(id => ({ id, status: "absent" })),
} });

test("polls a refresh, batches a large catalog and only calls the read comparison endpoint", async () => {
  const ids = Array.from({ length: 501 }, (_, i) => String(i));
  api.post.mockResolvedValueOnce({ data: { status: "refreshing", next_page: 2, total_pages: 2, retry_after_ms: 1 } })
    .mockResolvedValueOnce(ready(ids.slice(0, 500)))
    .mockResolvedValueOnce(ready(ids.slice(500)));
  const onProgress = jest.fn();
  const results = await compareCatalog(ids, new AbortController().signal, onProgress);
  expect(onProgress).toHaveBeenCalledWith(expect.stringContaining("2 di 2"));
  expect(results.rows.size).toBe(501);
  expect(api.post.mock.calls.map(([url, body]) => [url, body.product_ids.length])).toEqual([
    ["/ebay/active-listings/check", 500], ["/ebay/active-listings/check", 500], ["/ebay/active-listings/check", 1],
  ]);
});

test("aborting a wait does not send the next page", async () => {
  const controller = new AbortController();
  api.post.mockResolvedValue({ data: { status: "refreshing", retry_after_ms: 10000 } });
  await compareCatalog(["a"], controller.signal, () => controller.abort());
  expect(api.post).toHaveBeenCalledTimes(1);
});
