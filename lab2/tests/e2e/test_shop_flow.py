"""Сквозные (end-to-end) тесты: вся система поднята (docker compose up), запросы идут только через API Gateway.

    pip install pytest httpx
    pytest tests/e2e -v                       # GATEWAY_URL=http://localhost:8000 по умолчанию

Проверяют сценарий покупки целиком, включая асинхронную часть (RabbitMQ): профиль создаётся по событию,
платёж — по событию, статус заказа меняется по событию, письма приходят по событиям. Поэтому часть проверок
ждёт результата (wait_for) — это и есть eventual consistency.
Тест rate limiting — последний: после него вход с этого IP заблокирован до конца минуты."""
from __future__ import annotations

import os
import time
import uuid

import httpx
import pytest

GW = os.environ.get("GATEWAY_URL", "http://localhost:8000")
ADMIN = (os.environ.get("ADMIN_EMAIL", "admin@example.com"), os.environ.get("ADMIN_PASSWORD", "Admin123!"))
ADDRESS = {"country": "Moldova", "city": "Chisinau", "street": "Stefan cel Mare 1", "postal_code": "MD-2001"}


def wait_for(fn, timeout: float = 15.0, step: float = 0.3):
    """Повторять fn, пока она не вернёт truthy (асинхронные события доходят не мгновенно)."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"condition not met in {timeout}s, last={last!r}")


@pytest.fixture(scope="session")
def api():
    with httpx.Client(base_url=GW, timeout=20.0) as c:
        wait_for(lambda: c.get("/api/status").status_code == 200, timeout=120, step=2)
        yield c


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def register_and_login(api, name="Test Buyer") -> dict:
    email = f"buyer-{uuid.uuid4().hex[:8]}@example.com"
    r = api.post("/api/auth/register", json={"email": email, "password": "Secret123!", "full_name": name})
    assert r.status_code == 201, r.text
    t = api.post("/api/auth/login", json={"email": email, "password": "Secret123!"}).json()
    h = auth(t["access_token"])
    wait_for(lambda: api.get("/api/users/me", headers=h).status_code == 200)       # профиль — по событию
    return {"email": email, "headers": h, "tokens": t, "id": r.json()["id"]}


@pytest.fixture(scope="session")
def buyer(api):
    b = register_and_login(api)
    r = api.patch("/api/users/me", headers=b["headers"], json={"address": ADDRESS, "phone": "+373 69 123456"})
    assert r.status_code == 200, r.text
    return b


@pytest.fixture(scope="session")
def admin(api):
    t = api.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).json()
    return auth(t["access_token"])


def product_by_sku(api, sku: str) -> dict:
    items = api.get("/api/products", params={"search": "", "limit": 100}).json()["items"]
    return next(p for p in items if p["sku"] == sku)


def order(api, headers, items) -> httpx.Response:
    return api.post("/api/orders", headers=headers, json={"items": items})


# ── инфраструктура ──────────────────────────────────────────────────────────────────────────────────
def test_all_services_ready(api):
    s = api.get("/api/status").json()
    assert s["status"] == "ok"
    assert set(s["services"]) == {"auth", "user", "product", "order", "payment", "notification"}


def test_request_id_is_returned_and_propagated(api):
    r = api.get("/api/products", headers={"X-Request-ID": "e2e-trace-123"})
    assert r.headers["X-Request-ID"] == "e2e-trace-123"


def test_internal_endpoints_are_not_exposed(api, buyer):
    r = api.get(f"/internal/users/{buyer['id']}", headers=buyer["headers"])
    assert r.status_code == 404 and r.json()["error"]["code"] == "route_not_found"


# ── auth ────────────────────────────────────────────────────────────────────────────────────────────
def test_register_validation_and_duplicates(api, buyer):
    r = api.post("/api/auth/register", json={"email": "not-an-email", "password": "1", "full_name": ""})
    assert r.status_code == 400
    assert {d["field"] for d in r.json()["error"]["details"]} == {"email", "password", "full_name"}
    r = api.post("/api/auth/register", json={"email": buyer["email"], "password": "Secret123!", "full_name": "X"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


def test_wrong_password_and_missing_token(api, buyer):
    assert api.post("/api/auth/login", json={"email": buyer["email"], "password": "wrong"}).status_code == 401
    r = api.get("/api/orders")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    r = api.get("/api/orders", headers=auth("garbage.token.value"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_token"


def test_refresh_token_rotation(api, buyer):
    rt = buyer["tokens"]["refresh_token"]
    r = api.post("/api/auth/refresh", json={"refresh_token": rt})
    assert r.status_code == 200
    assert api.post("/api/auth/refresh", json={"refresh_token": rt}).status_code == 401   # одноразовый


def test_customer_is_not_admin(api, buyer):
    assert api.get("/api/auth/users", headers=buyer["headers"]).status_code == 403
    r = api.post("/api/products", headers=buyer["headers"],
                 json={"sku": "X-1", "name": "Hack", "price": "1.00", "stock": 1})
    assert r.status_code == 403


# ── каталог ─────────────────────────────────────────────────────────────────────────────────────────
def test_catalog_is_public_and_filterable(api):
    r = api.get("/api/products", params={"category": "books", "max_price": "500"})
    assert r.status_code == 200
    assert r.json()["total"] >= 2 and all(float(p["price"]) <= 500 for p in r.json()["items"])
    assert api.get(f"/api/products/{uuid.uuid4()}").status_code == 404
    assert api.get("/api/products", params={"min_price": "10", "max_price": "1"}).status_code == 400


# ── заказ и оплата ──────────────────────────────────────────────────────────────────────────────────
def test_order_requires_address(api):
    b = register_and_login(api, "No Address")
    p = product_by_sku(api, "HOME-001")
    r = order(api, b["headers"], [{"product_id": p["id"], "quantity": 1}])
    assert r.status_code == 400 and r.json()["error"]["code"] == "address_required"


def test_order_stock_and_unknown_product(api, buyer):
    p = product_by_sku(api, "EL-005")
    r = order(api, buyer["headers"], [{"product_id": p["id"], "quantity": p["stock"] + 1}])
    assert r.status_code == 409 and r.json()["error"]["code"] == "insufficient_stock"
    r = order(api, buyer["headers"], [{"product_id": str(uuid.uuid4()), "quantity": 1}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "product_not_found"


def test_happy_path_order_paid_and_notified(api, buyer, admin):
    book = product_by_sku(api, "BOOK-001")
    mug = product_by_sku(api, "HOME-001")
    r = order(api, buyer["headers"], [{"product_id": book["id"], "quantity": 2},
                                      {"product_id": mug["id"], "quantity": 1}])
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "pending_payment"
    assert float(o["total"]) == pytest.approx(2 * float(book["price"]) + float(mug["price"]))
    assert product_by_sku(api, "BOOK-001")["stock"] == book["stock"] - 2          # резерв на складе

    # платёж создаётся асинхронно по order.created
    pay = wait_for(lambda: (x := api.get(f"/api/payments/{o['id']}", headers=buyer["headers"])).status_code == 200
                   and x.json())
    assert pay["status"] == "pending" and pay["amount"] == o["total"]
    r = api.post(f"/api/payments/{o['id']}/pay", headers=buyer["headers"], json={"card_token": "tok_visa"})
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    assert api.post(f"/api/payments/{o['id']}/pay", headers=buyer["headers"],
                    json={"card_token": "tok_visa"}).status_code == 409               # двойная оплата невозможна

    # order-service узнаёт об оплате из payment.succeeded
    wait_for(lambda: api.get(f"/api/orders/{o['id']}", headers=buyer["headers"]).json()["status"] == "paid")
    summary = api.get(f"/api/orders/{o['id']}/summary", headers=buyer["headers"]).json()   # aggregation в gateway
    assert summary["order"]["status"] == "paid" and summary["payment"]["status"] == "succeeded"

    # admin отгружает заказ
    r = api.patch(f"/api/orders/{o['id']}/status", headers=admin, json={"status": "shipped"})
    assert r.status_code == 200 and r.json()["status"] == "shipped"
    r = api.patch(f"/api/orders/{o['id']}/status", headers=admin, json={"status": "shipped"})
    assert r.status_code == 409

    # письма: регистрация, заказ, оплата, отгрузка
    def types():
        return {n["type"] for n in api.get("/api/notifications", headers=buyer["headers"]).json()}
    wait_for(lambda: {"user.registered", "order.created", "order.paid", "order.shipped"} <= types())


def test_declined_payment_cancels_order_and_returns_stock(api, buyer):
    kb = product_by_sku(api, "EL-002")
    o = order(api, buyer["headers"], [{"product_id": kb["id"], "quantity": 1}]).json()
    assert product_by_sku(api, "EL-002")["stock"] == kb["stock"] - 1
    r = api.post(f"/api/payments/{o['id']}/pay", headers=buyer["headers"], json={"card_token": "tok_declined"})
    assert r.status_code == 402 and r.json()["error"]["details"]["reason"] == "card_declined"
    wait_for(lambda: api.get(f"/api/orders/{o['id']}", headers=buyer["headers"]).json()["status"] == "cancelled")
    wait_for(lambda: product_by_sku(api, "EL-002")["stock"] == kb["stock"])       # резерв вернулся (saga)


def test_customer_cancel_returns_stock(api, buyer):
    hub = product_by_sku(api, "EL-003")
    o = order(api, buyer["headers"], [{"product_id": hub["id"], "quantity": 3}]).json()
    r = api.post(f"/api/orders/{o['id']}/cancel", headers=buyer["headers"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    wait_for(lambda: product_by_sku(api, "EL-003")["stock"] == hub["stock"])
    wait_for(lambda: api.get(f"/api/payments/{o['id']}", headers=buyer["headers"]).json()["status"] == "cancelled")
    assert api.post(f"/api/payments/{o['id']}/pay", headers=buyer["headers"],
                    json={"card_token": "tok_visa"}).status_code == 409


def test_payment_provider_timeout(api, buyer):
    p = product_by_sku(api, "HOME-001")
    o = order(api, buyer["headers"], [{"product_id": p["id"], "quantity": 1}]).json()
    r = api.post(f"/api/payments/{o['id']}/pay", headers=buyer["headers"], json={"card_token": "tok_timeout"})
    assert r.status_code == 504 and r.json()["error"]["code"] == "provider_timeout"
    assert api.get(f"/api/payments/{o['id']}", headers=buyer["headers"]).json()["status"] == "pending"   # можно повторить


def test_other_users_order_is_hidden(api, buyer):
    p = product_by_sku(api, "HOME-001")
    o = order(api, buyer["headers"], [{"product_id": p["id"], "quantity": 1}]).json()
    stranger = register_and_login(api, "Stranger")
    assert api.get(f"/api/orders/{o['id']}", headers=stranger["headers"]).status_code == 404
    assert api.post(f"/api/orders/{o['id']}/cancel", headers=stranger["headers"]).status_code == 404


def test_admin_creates_product(api, admin):
    cats = {c["slug"]: c["id"] for c in api.get("/api/categories").json()}
    sku = f"E2E-{uuid.uuid4().hex[:6]}"
    r = api.post("/api/products", headers=admin, json={"sku": sku, "name": "E2E Gadget", "price": "99.90",
                                                       "stock": 5, "category_id": cats["electronics"]})
    assert r.status_code == 201, r.text
    assert api.post("/api/products", headers=admin, json={"sku": sku, "name": "dup", "price": "1.00"}).status_code == 409
    assert api.get(f"/api/products/{r.json()['id']}").json()["sku"] == sku


# ── rate limiting (последним!) ──────────────────────────────────────────────────────────────────────
def test_login_rate_limited(api):
    codes = [api.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"}).status_code
             for _ in range(15)]
    assert 429 in codes
    r = api.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"})
    assert r.status_code == 429 and "Retry-After" in r.headers
