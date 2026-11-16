# Iteration 3: auth (login/me/refresh/logout/change-password/brute force), route protection, eBay item specifics + aspect mapping
import os
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
ADMIN_EMAIL = "all_business_12@outlook.it"
ADMIN_PW = "ePzAJuRc4zsz3aM_"


def _cron_secret():
    for line in open("/app/backend/.env"):
        if line.startswith("WEBHOOK_CRON_SECRET="):
            return line.split("=", 1)[1].strip().strip('"')


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
    if r.status_code != 200:
        pytest.skip(f"login failed {r.status_code}")
    return sess


# --- Auth ---
class TestAuth:
    def test_login_sets_httponly_cookies(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
        assert r.status_code == 200
        d = r.json()
        assert d["email"] == ADMIN_EMAIL and d["role"] == "admin" and "name" in d
        sc = r.headers.get("set-cookie", "")
        assert "access_token=" in sc and "refresh_token=" in sc
        assert "HttpOnly" in sc and "Secure" in sc and "samesite=" in sc.lower()  # ingress rewrites Lax->None; backend sets lax (verified on localhost)
        assert "password_hash" not in d

    def test_login_case_insensitive(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": "All_business_12@outlook.it", "password": ADMIN_PW})
        assert r.status_code == 200
        assert r.json()["email"] == ADMIN_EMAIL

    def test_wrong_password_401_italian(self):
        # use fake email so admin is never locked
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": f"TEST_wp_{uuid.uuid4().hex[:6]}@example.com", "password": "x"})
        assert r.status_code == 401
        assert r.json()["detail"] == "Email o password non corretti"

    def test_me_refresh_logout(self):
        sess = requests.Session()
        sess.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
        me = sess.get(f"{BASE_URL}/api/auth/me")
        assert me.status_code == 200 and me.json()["email"] == ADMIN_EMAIL
        rf = sess.post(f"{BASE_URL}/api/auth/refresh")
        assert rf.status_code == 200
        assert "access_token=" in rf.headers.get("set-cookie", "")
        lo = sess.post(f"{BASE_URL}/api/auth/logout")
        assert lo.status_code == 200
        sc = lo.headers.get("set-cookie", "")
        assert "access_token=" in sc and "refresh_token=" in sc
        assert sess.get(f"{BASE_URL}/api/auth/me").status_code == 401

    def test_me_without_cookie(self):
        assert requests.get(f"{BASE_URL}/api/auth/me").status_code == 401

    def test_no_register(self):
        r = requests.post(f"{BASE_URL}/api/auth/register", json={"email": "TEST_x@example.com", "password": "abcdefghijk"})
        assert r.status_code in (404, 405)

    def test_brute_force_fake_email(self):
        email = f"TEST_nobody_{uuid.uuid4().hex[:6]}@example.com"
        codes = [requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": "bad"}).status_code for _ in range(6)]
        assert codes[:5] == [401] * 5, codes
        assert codes[5] == 429, codes

    def test_change_password_wrong_current(self, s):
        r = s.post(f"{BASE_URL}/api/auth/change-password", json={"current_password": "wrong-wrong", "new_password": "abcdefghijkl"})
        assert r.status_code == 400

    def test_change_password_too_short(self, s):
        r = s.post(f"{BASE_URL}/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": "short"})
        assert r.status_code == 422

    def test_change_password_and_revert(self, s):
        new_pw = "TEST_tempPw_123456"
        r = s.post(f"{BASE_URL}/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": new_pw})
        assert r.status_code == 200
        try:
            ok = requests.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": new_pw})
            assert ok.status_code == 200
        finally:
            back = s.post(f"{BASE_URL}/api/auth/change-password", json={"current_password": new_pw, "new_password": ADMIN_PW})
            assert back.status_code == 200
        r2 = requests.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
        assert r2.status_code == 200


# --- Route protection ---
PROTECTED = [
    ("get", "/api/products"), ("get", "/api/csv-sources"), ("get", "/api/listings"),
    ("get", "/api/dashboard/stats"), ("get", "/api/sync/logs"), ("get", "/api/ebay/status"),
    ("post", "/api/ebay/settings"), ("post", "/api/products/bulk-publish"), ("post", "/api/csv-sources/upload"),
    ("get", "/api/ebay/categories/suggest?q=olio"), ("get", "/api/ebay/aspects?category_id=257989"),
    ("post", "/api/sync/stock"), ("post", "/api/csv-sources"),
]


class TestProtection:
    @pytest.mark.parametrize("method,path", PROTECTED)
    def test_requires_login(self, method, path):
        r = getattr(requests, method)(f"{BASE_URL}{path}", json={})
        assert r.status_code == 401, f"{path} -> {r.status_code}"

    def test_public_routes(self):
        assert requests.get(f"{BASE_URL}/api/").status_code == 200
        assert requests.get(f"{BASE_URL}/api/sample-csv").status_code == 200
        cb = requests.get(f"{BASE_URL}/api/ebay/callback", allow_redirects=False)
        assert cb.status_code == 307 and "/ebay?status=denied" in cb.headers["location"]

    def test_cron_bearer(self):
        assert requests.post(f"{BASE_URL}/api/cron/sync-stock").status_code == 401
        r = requests.post(f"{BASE_URL}/api/cron/sync-stock", headers={"Authorization": f"Bearer {_cron_secret()}"})
        assert r.status_code == 200 and r.json()["accepted"] is True


# --- eBay taxonomy (live) ---
class TestTaxonomy:
    def test_suggest(self, s):
        r = s.get(f"{BASE_URL}/api/ebay/categories/suggest", params={"q": "olio extravergine"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert isinstance(data, list) and data
        assert all({"id", "name", "path"} <= set(c) for c in data)
        print([(c["id"], c["name"]) for c in data[:5]])

    def test_aspects(self, s):
        r = s.get(f"{BASE_URL}/api/ebay/aspects", params={"category_id": "257989"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data and {"name", "required", "usage", "mode", "values"} <= set(data[0])
        req = [a["name"] for a in data if a["required"]]
        assert "Marca" in req and "Prodotto" in req, req
        # required first
        flags = [a["required"] for a in data]
        assert flags == sorted(flags, reverse=True)

    def test_aspects_invalid(self, s):
        assert s.get(f"{BASE_URL}/api/ebay/aspects", params={"category_id": "abc"}).status_code == 422


# --- Aspect mapping on TEST_ source ---
class TestAspectMapping:
    def test_full_flow(self, s):
        src = s.post(f"{BASE_URL}/api/csv-sources", json={"name": "TEST_Aspects", "url": "http://localhost:8001/api/sample-csv"})
        assert src.status_code == 200
        sid = src.json()["id"]
        try:
            bad = s.post(f"{BASE_URL}/api/csv-sources/{sid}/aspects", json={"ebay_category_id": "abc", "aspect_mapping": {}})
            assert bad.status_code == 400
            r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/aspects", json={
                "ebay_category_id": "257989",
                "aspect_mapping": {"Marca": {"column": None, "value": "TEST_Marca"},
                                   "Prodotto": {"column": "name", "value": None},
                                   "Vuoto": {"column": None, "value": ""}}})
            assert r.status_code == 200, r.text
            d = r.json()
            assert d["ebay_category_id"] == "257989"
            assert set(d["aspect_mapping"]) == {"Marca", "Prodotto"}
            lst = s.get(f"{BASE_URL}/api/csv-sources").json()
            saved = next(x for x in lst if x["id"] == sid)
            assert set(saved["aspect_mapping"]) == {"Marca", "Prodotto"}
            m = s.post(f"{BASE_URL}/api/csv-sources/{sid}/mapping", json={"sku": "sku", "title": "name", "price": "price", "quantity": "stock"})
            assert m.status_code == 200
            f = s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch")
            assert f.status_code == 200, f.text
            prods = s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json()
            assert len(prods) == 12
            for p in prods:
                assert p["ebay_category_id"] == "257989"
                assert p["aspects"] == {"Marca": ["TEST_Marca"], "Prodotto": [p["title"]]}, p["aspects"]
            nf = s.post(f"{BASE_URL}/api/csv-sources/nonexistent-id/aspects", json={"ebay_category_id": "1", "aspect_mapping": {}})
            assert nf.status_code == 404
        finally:
            s.delete(f"{BASE_URL}/api/csv-sources/{sid}")
        assert s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json() == []
