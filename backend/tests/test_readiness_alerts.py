# Iteration 4: eBay readiness checklist + out-of-stock email alerts
# Run serially: pytest backend/tests/test_readiness_alerts.py -n 0
import os
import time

import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
CREDS_FILE = "/app/memory/test_credentials.md"


def _creds():
    email = pw = None
    for line in open(CREDS_FILE):
        if line.strip().startswith("- Email:") and not email:
            email = line.split(":", 1)[1].strip()
        if line.strip().startswith("- Password:") and not pw:
            pw = line.split(":", 1)[1].strip()
    return email, pw


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    email, pw = _creds()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": pw})
    if r.status_code != 200:
        pytest.skip(f"login failed {r.status_code}")
    return sess


@pytest.fixture(scope="module")
def state():
    return {"sources": []}


@pytest.fixture(scope="module", autouse=True)
def cleanup(s, state):
    yield
    for sid in state["sources"]:
        s.delete(f"{BASE_URL}/api/csv-sources/{sid}")
    # always re-enable alerts at the end
    s.post(f"{BASE_URL}/api/alerts/settings", json={"enabled": True})


def _upload(s, name, csv_text):
    return s.post(f"{BASE_URL}/api/csv-sources/upload", data={"name": name},
                  files={"file": ("t.csv", csv_text.encode(), "text/csv")})


# -- Auth guard on new routes --
@pytest.mark.parametrize("method,path", [
    ("get", "/api/ebay/readiness"), ("get", "/api/alerts/settings"),
    ("post", "/api/alerts/settings"), ("post", "/api/alerts/test")])
def test_new_routes_require_auth(method, path):
    r = getattr(requests, method)(f"{BASE_URL}{path}", json={"enabled": False})
    assert r.status_code == 401, r.text


# -- Alerts settings --
class TestAlertsSettings:
    def test_disable_first(self, s):
        r = s.post(f"{BASE_URL}/api/alerts/settings", json={"enabled": False})
        assert r.status_code == 200
        assert r.json() == {"enabled": False, "recipient": "all_business_12@outlook.it"}
        g = s.get(f"{BASE_URL}/api/alerts/settings").json()
        assert g["enabled"] is False and g["recipient"] == "all_business_12@outlook.it"

    def test_recipient_cannot_be_changed(self, s):
        r = s.post(f"{BASE_URL}/api/alerts/settings",
                   json={"enabled": False, "recipient": "evil@example.com", "to": "evil@example.com"})
        assert r.status_code == 200
        assert r.json()["recipient"] == "all_business_12@outlook.it"
        assert s.get(f"{BASE_URL}/api/alerts/settings").json()["recipient"] == "all_business_12@outlook.it"

    def test_invalid_body(self, s):
        r = s.post(f"{BASE_URL}/api/alerts/settings", json={})
        assert r.status_code == 422


# -- Readiness --
class TestReadiness:
    def test_steps_order(self, s):
        r = s.get(f"{BASE_URL}/api/ebay/readiness")
        assert r.status_code == 200
        d = r.json()
        keys = [st["key"] for st in d["steps"]]
        assert keys == ["credentials", "connected", "settings", "aspects", "products", "first_listing"]
        steps = {st["key"]: st for st in d["steps"]}
        assert steps["credentials"]["done"] is True
        assert steps["connected"]["done"] is False
        assert steps["settings"]["done"] is False and isinstance(steps["settings"]["missing"], list)
        assert len(steps["settings"]["missing"]) > 0
        assert isinstance(steps["aspects"]["issues"], list)
        assert "count" in steps["products"] and "count" in steps["first_listing"]
        assert "last_error" in d

    def test_aspect_issue_lifecycle(self, s, state):
        r = _upload(s, "TEST_Readiness", "sku;name;price;stock;brand\nTR-1;Item;10;5;Acme\n")
        assert r.status_code == 200
        sid = r.json()["id"]
        state["sources"].append(sid)
        r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/aspects",
                   json={"ebay_category_id": "257989", "aspect_mapping": {}})
        assert r.status_code == 200
        d = s.get(f"{BASE_URL}/api/ebay/readiness").json()
        asp = next(x for x in d["steps"] if x["key"] == "aspects")
        mine = [i for i in asp["issues"] if i["source_id"] == sid]
        assert len(mine) == 1, asp
        assert mine[0]["issue"] == "Mancano: Marca, Prodotto", mine[0]
        assert asp["done"] is False
        r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/aspects", json={
            "ebay_category_id": "257989",
            "aspect_mapping": {"Marca": {"column": "brand"}, "Prodotto": {"value": "Olio"}}})
        assert r.status_code == 200
        d = s.get(f"{BASE_URL}/api/ebay/readiness").json()
        asp = next(x for x in d["steps"] if x["key"] == "aspects")
        assert not [i for i in asp["issues"] if i["source_id"] == sid], asp


# -- Out-of-stock detection (alerts disabled) --
class TestOutOfStock:
    def test_oos_flow(self, s, state):
        assert s.get(f"{BASE_URL}/api/alerts/settings").json()["enabled"] is False
        r = _upload(s, "TEST_OOS", "sku;name;price;stock\nTOOS-1;Pub;10;10\nTOOS-2;Unpub;10;10\n")
        assert r.status_code == 200
        sid = r.json()["id"]
        state["sources"].append(sid)
        r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/mapping",
                   json={"sku": "sku", "title": "name", "price": "price", "quantity": "stock"})
        assert r.status_code == 200
        f = s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch")
        assert f.status_code == 200 and f.json()["imported"] == 2 and f.json()["went_out_of_stock"] == 0
        prods = {p["sku"]: p for p in s.get(f"{BASE_URL}/api/products", params={"source_id": sid}).json()}
        pub = s.post(f"{BASE_URL}/api/products/bulk-publish", json={"product_ids": [prods["TOOS-1"]["id"]]})
        assert pub.status_code == 200 and pub.json()["published"] == 1 and pub.json()["mode"] == "mock"
        state["t0"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        r = s.post(f"{BASE_URL}/api/csv-sources/{sid}/upload",
                   files={"file": ("t2.csv", b"sku;name;price;stock\nTOOS-1;Pub;10;0\nTOOS-2;Unpub;10;0\n", "text/csv")})
        assert r.status_code == 200
        f = s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch")
        assert f.status_code == 200
        assert f.json()["went_out_of_stock"] == 1, f.json()  # unpublished TOOS-2 not counted
        listings = [l for l in s.get(f"{BASE_URL}/api/listings").json() if l["product_id"] == prods["TOOS-1"]["id"]]
        assert listings and listings[0]["status"] == "OUT_OF_STOCK" and listings[0]["quantity"] == 0
        # back in stock then OOS via /sync/stock
        s.post(f"{BASE_URL}/api/csv-sources/{sid}/upload",
               files={"file": ("t3.csv", b"sku;name;price;stock\nTOOS-1;Pub;10;4\nTOOS-2;Unpub;10;0\n", "text/csv")})
        f = s.post(f"{BASE_URL}/api/csv-sources/{sid}/fetch")
        assert f.json()["went_out_of_stock"] == 0
        listings = [l for l in s.get(f"{BASE_URL}/api/listings").json() if l["product_id"] == prods["TOOS-1"]["id"]]
        assert listings[0]["status"] == "ACTIVE"
        s.post(f"{BASE_URL}/api/csv-sources/{sid}/upload",
               files={"file": ("t4.csv", b"sku;name;price;stock\nTOOS-1;Pub;10;0\nTOOS-2;Unpub;10;0\n", "text/csv")})
        r = s.post(f"{BASE_URL}/api/sync/stock")
        assert r.status_code == 200
        tot = r.json()
        assert "went_out_of_stock" in tot and tot["went_out_of_stock"] >= 1, tot
        # no alert log written since t0
        logs = s.get(f"{BASE_URL}/api/sync/logs", params={"limit": 200}).json()
        alerts = [l for l in logs if l["kind"] == "alert" and l["created_at"] >= state["t0"]]
        assert alerts == [], alerts


# -- Test email (AT MOST ONE real send) --
class TestAlertEmail:
    def test_send_once_then_429(self, s):
        r = s.post(f"{BASE_URL}/api/alerts/test")
        print("first test call:", r.status_code, r.text)
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "recipient": "all_business_12@outlook.it"}
        logs = s.get(f"{BASE_URL}/api/sync/logs", params={"limit": 20}).json()
        last_alert = next(l for l in logs if l["kind"] == "alert")
        assert last_alert["status"] == "success" and last_alert["details"].get("test") is True
        r2 = s.post(f"{BASE_URL}/api/alerts/test")
        assert r2.status_code == 429, r2.text


def test_reenable_alerts(s):
    r = s.post(f"{BASE_URL}/api/alerts/settings", json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
