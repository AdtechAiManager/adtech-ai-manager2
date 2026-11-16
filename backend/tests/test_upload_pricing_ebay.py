# Iteration 2: CSV upload sources, pricing rules, stock sync, eBay mock/OAuth status endpoints
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
FIXTURE = "/app/tests/fixtures/TEST_supplier.csv"
MAPPING = {"sku": "sku", "title": "name", "price": "price", "quantity": "stock",
           "description": "description", "image": "image", "category": "category"}


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    # iteration 3: all data routes require admin login
    sess.post(f"{BASE_URL}/api/auth/login", json={"email": "all_business_12@outlook.it", "password": "ePzAJuRc4zsz3aM_"})
    return sess


@pytest.fixture(scope="module")
def created(s):
    ids = []
    yield ids
    for sid in ids:
        s.delete(f"{BASE_URL}/api/csv-sources/{sid}")


@pytest.fixture(scope="module")
def upload_src(s, created):
    with open(FIXTURE, "rb") as f:
        r = s.post(f"{BASE_URL}/api/csv-sources/upload", data={"name": "TEST_Upload"},
                   files={"file": ("TEST_supplier.csv", f, "text/csv")})
    assert r.status_code == 200, r.text
    d = r.json()
    created.append(d["id"])
    return d


def products_by_sku(s, sid):
    r = s.get(f"{BASE_URL}/api/products", params={"source_id": sid})
    assert r.status_code == 200
    return {p["sku"]: p for p in r.json()}


# --- Upload source ---
class TestUpload:
    def test_create_upload(self, upload_src, s):
        assert upload_src["kind"] == "upload"
        assert upload_src["file_name"] == "TEST_supplier.csv"
        assert upload_src["rounding"] == ".90"
        lst = s.get(f"{BASE_URL}/api/csv-sources").json()
        assert any(x["id"] == upload_src["id"] for x in lst)

    def test_preview(self, upload_src, s):
        r = s.get(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/preview")
        assert r.status_code == 200
        d = r.json()
        assert d["total_rows"] == 12
        assert d["headers"][:3] == ["sku", "name", "price"]

    def test_mapping_and_fetch(self, upload_src, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/mapping", json=MAPPING)
        assert r.status_code == 200
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/fetch")
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == 12
        ps = products_by_sku(s, upload_src["id"])
        assert len(ps) == 12
        assert ps["SKU-012"]["cost_price"] == 9.40
        assert ps["SKU-012"]["price"] == 9.90  # 0% markup + .90 rounding

    def test_empty_file_400(self, s, created):
        r = s.post(f"{BASE_URL}/api/csv-sources/upload", data={"name": "TEST_Empty"},
                   files={"file": ("empty.csv", b"", "text/csv")})
        assert r.status_code == 400
        if r.status_code == 200:
            created.append(r.json()["id"])

    def test_replace_empty_400(self, upload_src, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/upload",
                   files={"file": ("e.csv", b"   ", "text/csv")})
        assert r.status_code == 400

    def test_replace_on_url_source_400(self, s, created):
        r = s.post(f"{BASE_URL}/api/csv-sources", json={"name": "TEST_Url", "url": f"{BASE_URL}/api/sample-csv"})
        assert r.status_code == 200
        sid = r.json()["id"]
        created.append(sid)
        r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/upload", files={"file": ("x.csv", b"a;b\n1;2\n", "text/csv")})
        assert r.status_code == 400

    def test_replace_404(self, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/nope-xyz/upload", files={"file": ("x.csv", b"a;b\n1;2\n", "text/csv")})
        assert r.status_code == 404


# --- Pricing ---
class TestPricing:
    @pytest.mark.parametrize("cost,m,r,exp", [
        (10, 25, ".90", 12.9), (12.95, 0, ".90", 13.9), (10, 25, ".99", 12.99),
        (12.45, 0, "integer", 13), (10, 25, "none", 12.5), (12.90, 0, ".90", 12.9),
    ])
    def test_preview(self, s, cost, m, r, exp):
        resp = s.get(f"{BASE_URL}/api/pricing/preview", params={"cost": cost, "markup_pct": m, "rounding": r})
        assert resp.status_code == 200
        assert resp.json()["price"] == exp

    def test_invalid_rounding(self, upload_src, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/pricing", json={"markup_pct": 10, "rounding": "abc"})
        assert r.status_code == 400

    def test_pricing_404(self, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/nope-xyz/pricing", json={"markup_pct": 10, "rounding": ".90"})
        assert r.status_code == 404

    def test_set_pricing_recompute(self, upload_src, s):
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/pricing", json={"markup_pct": 30, "rounding": ".90"})
        assert r.status_code == 200
        assert r.json()["markup_pct"] == 30
        ps = products_by_sku(s, upload_src["id"])
        assert ps["SKU-012"]["price"] == 12.90
        assert ps["SKU-011"]["price"] == 36.90
        assert ps["SKU-011"]["cost_price"] == 28.0

    def test_reupload_and_refetch_keeps_markup(self, upload_src, s):
        text = open(FIXTURE, encoding="utf-8").read().replace("SKU-001;Olio extravergine 500ml;9,90;120", "SKU-001;Olio extravergine 500ml;9,90;7")
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/upload",
                   files={"file": ("TEST_supplier_v2.csv", text.encode(), "text/csv")})
        assert r.status_code == 200
        assert r.json()["file_name"] == "TEST_supplier_v2.csv"
        r = s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/fetch")
        assert r.status_code == 200
        assert r.json()["updated"] == 12
        ps = products_by_sku(s, upload_src["id"])
        assert ps["SKU-001"]["quantity"] == 7
        assert ps["SKU-012"]["price"] == 12.90
        assert ps["SKU-012"]["cost_price"] == 9.40


# --- Publish + sync + delete ---
class TestPublishSync:
    def test_bulk_publish_mock_and_sync(self, upload_src, s):
        ps = products_by_sku(s, upload_src["id"])
        ids = [ps["SKU-001"]["id"], ps["SKU-012"]["id"]]
        r = s.post(f"{BASE_URL}/api/products/bulk-publish", json={"product_ids": ids})
        assert r.status_code == 200
        d = r.json()
        assert d["mode"] == "mock" and d["errors"] == [] and d["published"] == 2
        # change pricing -> listing price stale until sync
        s.post(f"{BASE_URL}/api/csv-sources/{upload_src['id']}/pricing", json={"markup_pct": 50, "rounding": "integer"})
        r = s.post(f"{BASE_URL}/api/sync/stock", timeout=90)
        assert r.status_code == 200, r.text
        assert r.json()["listings_mock"] >= 2
        lst = {l["product_id"]: l for l in s.get(f"{BASE_URL}/api/listings").json()}
        assert lst[ids[1]]["price"] == 15.0  # 9.40*1.5=14.1 -> 15
        assert lst[ids[1]]["mode"] == "mock"

    def test_delete_cascades(self, s):
        with open(FIXTURE, "rb") as f:
            r = s.post(f"{BASE_URL}/api/csv-sources/upload", data={"name": "TEST_Del"},
                       files={"file": ("TEST_supplier.csv", f, "text/csv")})
        sid = r.json()["id"]
        s.post(f"{BASE_URL}/api/csv-sources/{sid}/mapping", json=MAPPING)
        s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch")
        ps = products_by_sku(s, sid)
        pid = ps["SKU-002"]["id"]
        s.post(f"{BASE_URL}/api/products/{pid}/publish")
        r = s.delete(f"{BASE_URL}/api/csv-sources/{sid}")
        assert r.status_code == 200
        assert products_by_sku(s, sid) == {}
        assert all(l["product_id"] != pid for l in s.get(f"{BASE_URL}/api/listings").json())
        assert s.get(f"{BASE_URL}/api/csv-sources/{sid}/preview").status_code == 404


# --- eBay ---
class TestEbay:
    def test_status(self, s):
        d = s.get(f"{BASE_URL}/api/ebay/status").json()
        # iteration 3: Production credentials configured, no seller connected -> still mock
        assert d["configured"] is True and d["connected"] is False and d["mode"] == "mock"
        assert "merchant_location_key" in d["settings"]

    def test_connect_url(self, s):
        # credentials configured -> returns consent URL (do not follow it)
        r = s.get(f"{BASE_URL}/api/ebay/connect")
        assert r.status_code == 200
        assert r.json()["url"].startswith("https://auth.ebay.com")

    def test_callback_redirect(self, s):
        r = s.get(f"{BASE_URL}/api/ebay/callback", allow_redirects=False)
        assert r.status_code == 307
        assert r.headers["location"].endswith("/ebay?status=denied")

    def test_settings_roundtrip(self, s):
        orig = s.get(f"{BASE_URL}/api/ebay/status").json()["settings"]
        new = {**orig, "merchant_location_key": "TEST_loc", "category_id": "TEST_123"}
        try:
            r = s.post(f"{BASE_URL}/api/ebay/settings", json=new)
            assert r.status_code == 200
            got = s.get(f"{BASE_URL}/api/ebay/status").json()["settings"]
            assert got["merchant_location_key"] == "TEST_loc" and got["category_id"] == "TEST_123"
        finally:
            s.post(f"{BASE_URL}/api/ebay/settings", json=orig)
