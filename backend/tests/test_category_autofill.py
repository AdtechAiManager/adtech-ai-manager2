# Iteration 7: per-product eBay category auto-suggest, aspect autofill, per-product category/aspects,
# Power Tech re-fetch preservation, supplier category map (TEST_ upload source), readiness without category_id.
# NEVER calls publish/unpublish/bulk-publish or ebay/settings (owner account is LIVE).
import os
import re
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
PT = "5ebea1fb-b15e-45fe-8b1d-18648b31180e"
EMAIL, PW = "test_qa@example.com", "TestQa-2026!x"
MEM_CARD = "271e76e3-9674-4ed5-ae1a-1f2201c9ab7a"   # MEMORY CARD MICRO SD 64GB SANDISK
USB = "85aed0b9-7d2b-4252-b4f9-86b03434b3fd"        # MEMORIA USB V3 64GB VERBATIM
BATT = "53faf131-b4e4-427d-9f68-5f254ba17106"       # BATTERIA MINISTILO AAA DURACELL
KEYB = "f524a42d-62ed-4a51-b45c-cb58507efcf6"       # TASTIERA + MOUSE LOGITECH MK270
CHARGER = "68557be8-c19c-4e96-ada8-074eccf7996d"    # CARICABATTERIA SAMSUNG
IDS = [MEM_CARD, USB, BATT, KEYB, CHARGER]


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PW})
    if r.status_code != 200:
        pytest.skip(f"login failed {r.status_code}")
    return sess


def _prod(s, pid):
    return next(p for p in s.get(f"{BASE_URL}/api/products", params={"source_id": PT}).json() if p["id"] == pid)


@pytest.fixture(scope="module")
def suggested(s):
    r = s.post(f"{BASE_URL}/api/products/suggest-categories", json={"product_ids": IDS}, timeout=120)
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()}


# --- suggest-categories ---
class TestSuggest:
    def test_all_specific(self, suggested):
        for pid in IDS:
            x = suggested[pid]
            print(pid, x.get("ebay_category_id"), x.get("ebay_category_name"), x.get("missing_aspects"), x.get("error"))
            assert "error" not in x, x
            assert x["ebay_category_id"].isdigit()
            assert not x["ebay_category_name"].lower().startswith("altro"), x["ebay_category_name"]
            assert isinstance(x["alternatives"], list) and isinstance(x["missing_detail"], list)

    def test_memory_card(self, suggested):
        x = suggested[MEM_CARD]
        assert x["ebay_category_name"] == "Memory card"
        assert x["missing_aspects"] == []

    def test_usb(self, suggested):
        x = suggested[USB]
        assert x["ebay_category_name"] == "Chiavette USB"
        assert x["missing_aspects"] == ["Tipo"]
        d = x["missing_detail"][0]
        assert d["name"] == "Tipo" and isinstance(d["values"], list) and d["values"]

    def test_product_docs(self, s, suggested):
        p = _prod(s, MEM_CARD)
        assert p["brand"] == "SANDISK" and p["mpn"]
        assert re.fullmatch(r"\d+", p["ean"])
        assert p["aspects"]["Marca"] == ["SANDISK"] and "MPN" in p["aspects"]
        assert p["extra_aspects"].get("Capacità di memorizzazione") == ["64 GB"], p["extra_aspects"]
        assert p["ebay_category_id"] == suggested[MEM_CARD]["ebay_category_id"]
        assert p["ebay_category_name"] == "Memory card"

    def test_ean_digits_all(self, s):
        ps = s.get(f"{BASE_URL}/api/products", params={"source_id": PT}).json()
        bad = [p["ean"] for p in ps if p.get("ean") and not p["ean"].isdigit()]
        assert not bad, bad[:5]

    def test_validation(self, s):
        assert s.post(f"{BASE_URL}/api/products/suggest-categories", json={"product_ids": []}).status_code == 422
        r = s.post(f"{BASE_URL}/api/products/suggest-categories", json={"product_ids": ["nope"]})
        assert r.status_code == 200 and r.json() == []


# --- per-product aspects ---
class TestAspects:
    def test_add_and_remove(self, s, suggested):
        r = s.post(f"{BASE_URL}/api/products/{USB}/aspects", json={"aspects": {"Tipo": "TEST_value"}})
        assert r.status_code == 200 and r.json()["extra_aspects"]["Tipo"] == ["TEST_value"]
        try:
            x = s.post(f"{BASE_URL}/api/products/suggest-categories", json={"product_ids": [USB]}, timeout=60).json()[0]
            assert "Tipo" not in x["missing_aspects"]
            assert _prod(s, USB)["extra_aspects"]["Tipo"] == ["TEST_value"]
        finally:
            d = s.post(f"{BASE_URL}/api/products/{USB}/aspects", json={"aspects": {"Tipo": ""}})
            assert d.status_code == 200 and "Tipo" not in d.json()["extra_aspects"]
        assert "Tipo" not in _prod(s, USB)["extra_aspects"]

    def test_too_many_keys(self, s):
        r = s.post(f"{BASE_URL}/api/products/{USB}/aspects", json={"aspects": {f"k{i}": "v" for i in range(31)}})
        assert r.status_code == 422

    def test_unknown_product(self, s):
        assert s.post(f"{BASE_URL}/api/products/nope/aspects", json={"aspects": {"a": "b"}}).status_code == 404


# --- per-product category ---
class TestCategory:
    def test_set(self, s, suggested):
        r = s.post(f"{BASE_URL}/api/products/{USB}/category", json={"ebay_category_id": "51071", "ebay_category_name": "Chiavette USB"})
        assert r.status_code == 200 and r.json()["ebay_category_id"] == "51071"
        p = _prod(s, USB)
        assert p["ebay_category_id"] == "51071" and p["ebay_category_name"] == "Chiavette USB"

    def test_invalid(self, s):
        assert s.post(f"{BASE_URL}/api/products/{USB}/category", json={"ebay_category_id": "abc"}).status_code == 422
        assert s.post(f"{BASE_URL}/api/products/nope/category", json={"ebay_category_id": "1"}).status_code == 404


# --- re-fetch keeps per-product data ---
class TestRefetch:
    def test_refetch_preserves(self, s, suggested):
        before = {pid: _prod(s, pid) for pid in IDS}
        r = s.post(f"{BASE_URL}/api/csv-sources/{PT}/fetch", timeout=180)
        assert r.status_code == 200, r.text
        for pid in IDS:
            a = _prod(s, pid)
            b = before[pid]
            assert a["ebay_category_id"] == b["ebay_category_id"] and a["ebay_category_id"]
            assert a["ebay_category_name"] == b["ebay_category_name"]
            assert a.get("extra_aspects") == b.get("extra_aspects")

    def test_source_categories(self, s):
        r = s.get(f"{BASE_URL}/api/csv-sources/{PT}/categories")
        assert r.status_code == 200
        d = r.json()
        print("supplier categories:", len(d))
        assert 60 <= len(d) <= 100
        assert all({"supplier_category", "products", "in_stock", "ebay"} <= set(x) for x in d)
        assert sum(x["products"] for x in d) == 1921
        assert s.get(f"{BASE_URL}/api/csv-sources/nope/categories").status_code == 404


# --- readiness ---
class TestReadiness:
    def test_settings_step(self, s):
        d = s.get(f"{BASE_URL}/api/ebay/readiness").json()
        st = next(x for x in d["steps"] if x["key"] == "settings")
        assert st["done"] is True and "category_id" not in st["missing"]


# --- category map on TEST_ upload source ---
CSV = ("sku;name;price;stock;category\n"
       "TEST_C1;MEMORIA USB 32GB TEST;5,00;3;CAT-A\n"
       "TEST_C2;TASTIERA USB TEST;7,00;2;CAT-B\n")


class TestCategoryMap:
    def test_flow(self, s):
        up = s.post(f"{BASE_URL}/api/csv-sources/upload", data={"name": "TEST_CatMap"},
                    files={"file": ("t.csv", CSV.encode(), "text/csv")})
        assert up.status_code == 200, up.text
        sid = up.json()["id"]
        try:
            m = s.post(f"{BASE_URL}/api/csv-sources/{sid}/mapping",
                       json={"sku": "sku", "title": "name", "price": "price", "quantity": "stock", "category": "category"})
            assert m.status_code == 200
            assert s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch").status_code == 200
            cats = s.get(f"{BASE_URL}/api/csv-sources/{sid}/categories").json()
            assert {c["supplier_category"] for c in cats} == {"CAT-A", "CAT-B"}
            bad = s.post(f"{BASE_URL}/api/csv-sources/{sid}/category-map", json={"category_map": {"CAT-A": {"id": "x"}}})
            assert bad.status_code == 422
            prods = {p["sku"]: p for p in s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json()}
            # hand-pick a category for the CAT-B product first
            s.post(f"{BASE_URL}/api/products/{prods['TEST_C2']['id']}/category", json={"ebay_category_id": "33963", "ebay_category_name": "Tastiere e keypad"})
            r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/category-map", json={"category_map": {"CAT-A": {"id": "51071", "name": "Chiavette USB"}}})
            assert r.status_code == 200 and r.json()["category_map"]["CAT-A"]["id"] == "51071"
            prods = {p["sku"]: p for p in s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json()}
            assert prods["TEST_C1"]["ebay_category_id"] == "51071"
            cats = {c["supplier_category"]: c for c in s.get(f"{BASE_URL}/api/csv-sources/{sid}/categories").json()}
            assert cats["CAT-A"]["ebay"]["id"] == "51071"
            # refetch keeps map
            assert s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch").status_code == 200
            prods2 = {p["sku"]: p for p in s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json()}
            assert prods2["TEST_C1"]["ebay_category_id"] == "51071"
            print("C1 name after map:", repr(prods2["TEST_C1"].get("ebay_category_name")))
            print("C2 hand-picked after map of other category:", prods["TEST_C2"]["ebay_category_id"], prods2["TEST_C2"]["ebay_category_id"])
            # documented expectation: hand-picked per-product category on an UNMAPPED supplier category is kept
            assert prods["TEST_C2"]["ebay_category_id"] == "33963", "category-map POST wiped hand-picked category of unmapped supplier category"
        finally:
            s.delete(f"{BASE_URL}/api/csv-sources/{sid}")
        assert s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json() == []
