import os
import sys
from pathlib import Path

os.environ.update(RATE_LIMIT_ENABLED="false", LOG_LEVEL="WARNING", AUTH_SERVICE_URL="http://auth.test",
                  ORDER_SERVICE_URL="http://order.test", PAYMENT_SERVICE_URL="http://payment.test",
                  PRODUCT_SERVICE_URL="http://product.test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from shop_common.testing import headers, use_test_keys  # noqa: E402


class MemoryLimiter:
    def __init__(self):
        self.counts = {}

    async def hit(self, key, limit):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key] <= limit, limit - self.counts[key]

    @staticmethod
    def retry_after():
        return 42

    async def ping(self): ...
    async def start(self): ...
    async def close(self): ...


@pytest.fixture
def gw():
    use_test_keys(main.app)
    with TestClient(main.app) as c:
        main.app.state.limiter = MemoryLimiter()
        with respx.mock(assert_all_called=False) as m:
            yield c, m


def test_routing_table():
    assert main.resolve("/api/products/1") == "product" and main.resolve("/api/categories") == "product"
    assert main.resolve("/api/orders") == "order" and main.resolve("/api/ordersX") is None
    assert main.resolve("/internal/users/1") is None
    assert main.is_public("GET", "/api/products/1") and not main.is_public("POST", "/api/products")
    assert main.is_public("POST", "/api/auth/login") and not main.is_public("GET", "/api/auth/me")


def test_public_route_proxied_with_request_id(gw):
    c, m = gw
    route = m.get("http://product.test/api/products").respond(200, json={"items": []})
    r = c.get("/api/products", params={"search": "book"}, headers={"X-Request-ID": "trace-1"})
    assert r.status_code == 200 and r.headers["X-Request-ID"] == "trace-1"
    sent = route.calls[0].request
    assert sent.url.params["search"] == "book" and sent.headers["X-Request-ID"] == "trace-1"


def test_protected_route_requires_valid_token(gw):
    c, m = gw
    m.get("http://order.test/api/orders").respond(200, json=[])
    assert c.get("/api/orders").status_code == 401
    assert c.get("/api/orders", headers={"Authorization": "Bearer nope"}).json()["error"]["code"] == "invalid_token"
    r = c.get("/api/orders", headers={**headers("u1", role="admin"), "X-User-Role": "hacker"})
    assert r.status_code == 200
    assert m.calls[-1].request.headers["X-User-Id"] == "u1" and m.calls[-1].request.headers["X-User-Role"] == "admin"


def test_internal_and_unknown_paths_blocked(gw):
    c, _ = gw
    for p in ("/internal/users/1", "/api/unknown", "/"):
        r = c.get(p, headers=headers())
        assert r.status_code == 404 and r.json()["error"]["code"] == "route_not_found"


def test_upstream_down_and_timeout(gw):
    c, m = gw
    m.get("http://product.test/api/products").mock(side_effect=httpx.ConnectError("refused"))
    r = c.get("/api/products")
    assert r.status_code == 503 and r.json()["error"]["code"] == "service_unavailable"
    m.get("http://product.test/api/categories").mock(side_effect=httpx.ReadTimeout("slow"))
    assert c.get("/api/categories").status_code == 504


def test_upstream_errors_passed_through(gw):
    c, m = gw
    m.get(url__regex=r"http://product.test/api/products/.+").respond(
        404, json={"error": {"code": "product_not_found", "message": "Product not found"}})
    r = c.get("/api/products/abc")
    assert r.status_code == 404 and r.json()["error"]["code"] == "product_not_found"


def test_rate_limit_login(gw):
    c, m = gw
    m.post("http://auth.test/api/auth/login").respond(401, json={"error": {"code": "invalid_credentials"}})
    codes = [c.post("/api/auth/login", json={}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
    r = c.post("/api/auth/login", json={})
    assert r.headers["Retry-After"] == "42" and r.headers["X-RateLimit-Remaining"] == "0"


def test_order_summary_aggregation_and_partial_failure(gw):
    c, m = gw
    m.get("http://order.test/api/orders/o1").respond(200, json={"id": "o1", "status": "paid"})
    pay = m.get("http://payment.test/api/payments/o1").respond(200, json={"status": "succeeded"})
    r = c.get("/api/orders/o1/summary", headers=headers())
    assert r.json() == {"order": {"id": "o1", "status": "paid"}, "payment": {"status": "succeeded"}, "warnings": []}
    pay.mock(side_effect=httpx.ConnectError("down"))
    r = c.get("/api/orders/o1/summary", headers=headers())
    assert r.status_code == 200 and r.json()["payment"] is None and r.json()["warnings"]


def test_docs_page_lists_all_services(gw):
    c, _ = gw
    html = c.get("/docs").text
    for s in ("auth", "user", "product", "order", "payment", "notification"):
        assert f"/openapi/{s}.json" in html
