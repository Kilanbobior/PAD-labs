import uuid

import httpx
import pytest
import respx

from shop_common.testing import deliver, flush_events, headers

UID = str(uuid.uuid4())
PID = str(uuid.uuid4())
USERS = "http://localhost:8002"
PRODUCTS = "http://localhost:8003"
PROFILE = {"user_id": UID, "email": "ann@example.com", "full_name": "Ann", "phone": None,
           "address": {"country": "Moldova", "city": "Chisinau", "street": "Main 1", "postal_code": None},
           "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}


def reservation(request):
    body = __import__("json").loads(request.content)
    return httpx.Response(201, json={"order_id": body["order_id"], "currency": "MDL", "total": "378.00", "items": [
        {"product_id": PID, "sku": "BOOK-001", "name": "Book", "quantity": 2, "unit_price": "189.00", "currency": "MDL"}]})


@pytest.fixture
def deps():
    with respx.mock(assert_all_called=False) as m:
        m.get(f"{USERS}/internal/users/{UID}").respond(200, json=PROFILE)
        m.post(f"{PRODUCTS}/internal/reservations").mock(side_effect=reservation)
        m.post(url__regex=rf"{PRODUCTS}/internal/reservations/.+/release").respond(200, json={})
        yield m


def create(c, qty=2):
    return c.post("/api/orders", headers=headers(UID), json={"items": [{"product_id": PID, "quantity": qty}]})


def test_create_order_snapshot_and_event(client, deps):
    r = create(client)
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "pending_payment" and o["total"] == "378.00" and o["items"][0]["name"] == "Book"
    assert o["shipping_address"]["city"] == "Chisinau"
    sent = deps.calls[0].request
    assert sent.headers["X-Internal-Token"] and sent.headers["X-Request-ID"]     # трассировка и доступ к /internal
    ev = [e for e in flush_events(client) if e["type"] == "order.created"]
    assert ev[0]["data"]["order_id"] == o["id"] and ev[0]["data"]["email"] == "ann@example.com"


def test_address_required(client, deps):
    deps.get(f"{USERS}/internal/users/{UID}").respond(200, json={**PROFILE, "address": None})
    r = create(client)
    assert r.status_code == 400 and r.json()["error"]["code"] == "address_required"


def test_insufficient_stock_passed_through(client, deps):
    deps.post(f"{PRODUCTS}/internal/reservations").respond(409, json={"error": {
        "code": "insufficient_stock", "message": "Not enough stock", "details": [{"available": 1}]}})
    r = create(client, 5)
    assert r.status_code == 409 and r.json()["error"]["details"] == [{"available": 1}]


def test_product_service_down_gives_503(client, deps):
    deps.post(f"{PRODUCTS}/internal/reservations").mock(side_effect=httpx.ConnectError("refused"))
    r = create(client)
    assert r.status_code == 503 and r.json()["error"]["code"] == "upstream_unavailable"
    assert client.get("/api/orders", headers=headers(UID)).json() == []          # заказ не создан


def test_user_service_timeout_gives_504_after_retries(client, deps):
    route = deps.get(f"{USERS}/internal/users/{UID}").mock(side_effect=httpx.ReadTimeout("slow"))
    r = create(client)
    assert r.status_code == 504 and r.json()["error"]["code"] == "upstream_timeout"
    assert route.call_count == 3                                                 # GET повторяется (идемпотентный)


def test_payment_events_drive_status(client, deps):
    paid = create(client).json()
    deliver(client, "payment.succeeded", {"order_id": paid["id"], "payment_id": "p1"})
    assert client.get(f"/api/orders/{paid['id']}", headers=headers(UID)).json()["status"] == "paid"
    failed = create(client).json()
    deliver(client, "payment.failed", {"order_id": failed["id"], "payment_id": "p2", "reason": "card_declined"})
    o = client.get(f"/api/orders/{failed['id']}", headers=headers(UID)).json()
    assert o["status"] == "cancelled" and o["cancel_reason"] == "payment_failed"
    types = [e["type"] for e in flush_events(client)]
    assert "order.paid" in types and "order.cancelled" in types


def test_cancel_and_transitions(client, deps):
    o = create(client).json()
    assert client.post(f"/api/orders/{o['id']}/cancel", headers=headers()).status_code == 404     # чужой
    assert client.post(f"/api/orders/{o['id']}/cancel", headers=headers(UID)).json()["status"] == "cancelled"
    assert client.post(f"/api/orders/{o['id']}/cancel", headers=headers(UID)).status_code == 409
    admin = headers(role="admin")
    assert client.patch(f"/api/orders/{o['id']}/status", headers=admin, json={"status": "shipped"}).status_code == 409
    o2 = create(client).json()
    deliver(client, "payment.succeeded", {"order_id": o2["id"], "payment_id": "p"})
    assert client.patch(f"/api/orders/{o2['id']}/status", headers=headers(UID), json={"status": "shipped"}).status_code == 403
    assert client.patch(f"/api/orders/{o2['id']}/status", headers=admin, json={"status": "shipped"}).json()["status"] == "shipped"
    assert client.patch(f"/api/orders/{o2['id']}/status", headers=admin, json={"status": "delivered"}).status_code == 200


def test_list_own_vs_all(client, deps):
    create(client)
    assert len(client.get("/api/orders", headers=headers(UID)).json()) == 1
    assert client.get("/api/orders", headers=headers()).json() == []
    assert len(client.get("/api/orders", params={"all": True}, headers=headers(role="admin")).json()) == 1


def test_validation(client, deps):
    r = client.post("/api/orders", headers=headers(UID), json={"items": [{"product_id": "x", "quantity": 0}]})
    assert r.status_code == 400 and len(r.json()["error"]["details"]) == 2
