import uuid

import pytest

from shop_common.testing import deliver, headers

UID = str(uuid.uuid4())


def registered(c, uid=UID):
    deliver(c, "user.registered", {"user_id": uid, "email": "ann@example.com", "full_name": "Ann", "role": "customer"})


def mine(c, uid=UID):
    return c.get("/api/notifications", headers=headers(uid)).json()


def order_event(type_, **extra):
    return {"order_id": str(uuid.uuid4()), "user_id": UID, "total": "100.00", "currency": "MDL",
            "items": [{"name": "Book", "quantity": 1, "unit_price": "100.00"}], **extra}


def test_welcome_email(client):
    registered(client)
    n = mine(client)
    assert len(n) == 1 and n[0]["type"] == "user.registered" and "Ann" in n[0]["body"]
    assert n[0]["status"] == "logged"                         # SMTP в тестах выключен


def test_order_lifecycle_emails(client):
    registered(client)
    for t in ("order.created", "order.paid", "order.shipped"):
        deliver(client, t, order_event(t))
    assert {x["type"] for x in mine(client)} == {"user.registered", "order.created", "order.paid", "order.shipped"}
    created = next(x for x in mine(client) if x["type"] == "order.created")
    assert "Book × 1" in created["body"] and "100.00 MDL" in created["body"]


def test_no_duplicate_email_for_cancel_after_failed_payment(client):
    registered(client)
    deliver(client, "payment.failed", order_event("payment.failed", reason="card_declined"))
    deliver(client, "order.cancelled", order_event("order.cancelled", reason="payment_failed"))
    assert [x["type"] for x in mine(client) if x["type"] != "user.registered"] == ["payment.failed"]


def test_profile_update_changes_name_used_in_emails(client):
    registered(client)
    deliver(client, "user.profile_updated", {"user_id": UID, "email": "ann@example.com", "full_name": "Anna K."})
    deliver(client, "order.paid", order_event("order.paid"))
    assert "Anna K." in next(x for x in mine(client) if x["type"] == "order.paid")["body"]


def test_duplicate_event_ignored(client):
    registered(client)
    ev = deliver(client, "order.paid", order_event("order.paid"))
    client.portal.call(client.app.state.bus.publish, ev)
    assert len([x for x in mine(client) if x["type"] == "order.paid"]) == 1


def test_smtp_failure_raises_for_retry(client, monkeypatch):
    m = client.app.state.mailer
    monkeypatch.setattr(m, "host", "127.0.0.1")
    monkeypatch.setattr(m, "port", 1)                          # никто не слушает
    with pytest.raises(OSError):
        registered(client)                                     # брокер повторит, потом — DLQ
    assert mine(client) == []                                  # транзакция откатилась целиком


def test_users_see_only_their_notifications(client):
    registered(client)
    other = str(uuid.uuid4())
    assert mine(client, other) == []
    r = client.get("/api/notifications", params={"all": True}, headers=headers(role="admin"))
    assert len(r.json()) == 1
