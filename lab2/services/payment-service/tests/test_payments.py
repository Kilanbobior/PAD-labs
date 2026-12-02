import uuid

import respx

from shop_common.testing import deliver, flush_events, headers

UID = str(uuid.uuid4())
ORDERS = "http://localhost:8004"


def new_order(c, total="378.00"):
    oid = str(uuid.uuid4())
    deliver(c, "order.created", {"order_id": oid, "user_id": UID, "email": "a@example.com", "total": total,
                                 "currency": "MDL", "status": "pending_payment"})
    return oid


def pay(c, oid, tok="tok_visa", user=UID):
    return c.post(f"/api/payments/{oid}/pay", headers=headers(user), json={"card_token": tok})


def test_payment_created_from_event(client):
    oid = new_order(client)
    p = client.get(f"/api/payments/{oid}", headers=headers(UID)).json()
    assert p["status"] == "pending" and p["amount"] == "378.00"


def test_successful_payment(client):
    oid = new_order(client)
    r = pay(client, oid)
    assert r.status_code == 200 and r.json()["status"] == "succeeded" and r.json()["provider_ref"].startswith("ch_")
    assert pay(client, oid).status_code == 409                                    # повторная оплата
    assert any(e["type"] == "payment.succeeded" and e["data"]["order_id"] == oid for e in flush_events(client))


def test_declined_payment(client):
    oid = new_order(client)
    r = pay(client, oid, "tok_declined")
    assert r.status_code == 402 and r.json()["error"]["details"]["reason"] == "card_declined"
    assert client.get(f"/api/payments/{oid}", headers=headers(UID)).json()["status"] == "failed"
    ev = [e for e in flush_events(client) if e["type"] == "payment.failed"]
    assert ev and ev[0]["data"]["reason"] == "card_declined"


def test_amount_limit(client):
    oid = new_order(client, total="250000.00")
    assert pay(client, oid).json()["error"]["details"]["reason"] == "amount_limit_exceeded"


def test_provider_timeout_keeps_payment_pending(client, monkeypatch):
    monkeypatch.setattr(client.app.state.settings, "provider_timeout_s", 0.5)
    oid = new_order(client)
    r = pay(client, oid, "tok_timeout")
    assert r.status_code == 504 and r.json()["error"]["code"] == "provider_timeout"
    assert client.get(f"/api/payments/{oid}", headers=headers(UID)).json()["status"] == "pending"
    assert pay(client, oid).status_code == 200                                    # повтор проходит


def test_cancelled_order_cannot_be_paid(client):
    oid = new_order(client)
    deliver(client, "order.cancelled", {"order_id": oid, "reason": "customer"})
    assert pay(client, oid).status_code == 409


def test_foreign_payment_hidden(client):
    oid = new_order(client)
    assert pay(client, oid, user=str(uuid.uuid4())).status_code == 404


def test_fallback_to_order_service_when_event_not_yet_arrived(client):
    oid = str(uuid.uuid4())
    with respx.mock() as m:
        m.get(f"{ORDERS}/internal/orders/{oid}").respond(200, json={
            "id": oid, "user_id": UID, "status": "pending_payment", "total": "99.00", "currency": "MDL"})
        r = client.get(f"/api/payments/{oid}", headers=headers(UID))
    assert r.status_code == 200 and r.json()["amount"] == "99.00"
    deliver(client, "order.created", {"order_id": oid, "user_id": UID, "total": "99.00", "currency": "MDL"})
    assert len(client.get("/api/payments", headers=headers(UID)).json()) == 1      # событие не создало дубль


def test_unknown_order(client):
    oid = str(uuid.uuid4())
    with respx.mock() as m:
        m.get(f"{ORDERS}/internal/orders/{oid}").respond(404, json={"error": {"code": "order_not_found", "message": "x"}})
        r = client.get(f"/api/payments/{oid}", headers=headers(UID))
    assert r.status_code == 404


def test_invalid_card_token(client):
    oid = new_order(client)
    assert pay(client, oid, "4111111111111111").status_code == 400                # номера карт не принимаются


def test_cancel_before_created_is_not_revived(client):
    """order.cancelled может прийти раньше order.created (параллельная обработка очереди)."""
    oid = str(uuid.uuid4())
    data = {"order_id": oid, "user_id": UID, "email": "a@example.com", "total": "50.00", "currency": "MDL"}
    deliver(client, "order.cancelled", {**data, "reason": "customer"})
    deliver(client, "order.created", {**data, "status": "pending_payment"})
    assert client.get(f"/api/payments/{oid}", headers=headers(UID)).json()["status"] == "cancelled"
    assert pay(client, oid).status_code == 409
