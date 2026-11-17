import uuid

from shop_common.testing import deliver, flush_events, headers

ADMIN = headers(role="admin")


def internal(c):
    return {"X-Internal-Token": c.app.state.settings.internal_token}


def product(c, sku):
    return next(p for p in c.get("/api/products", params={"limit": 100}).json()["items"] if p["sku"] == sku)


def reserve(c, order_id, *lines):
    return c.post("/internal/reservations", headers=internal(c), json={
        "order_id": str(order_id), "items": [{"product_id": p, "quantity": q} for p, q in lines]})


def test_catalog_seeded_and_filters(client):
    page = client.get("/api/products").json()
    assert page["total"] == 11
    books = client.get("/api/products", params={"category": "books"}).json()
    assert books["total"] == 4 and all(p["category"]["slug"] == "books" for p in books["items"])
    cheap = client.get("/api/products", params={"max_price": "200"}).json()["items"]
    assert all(float(p["price"]) <= 200 for p in cheap)
    assert client.get("/api/products", params={"search": "sherlock"}).json()["total"] == 1
    assert all(p["stock"] > 0 for p in client.get("/api/products", params={"in_stock": True}).json()["items"])
    assert client.get("/api/products", params={"limit": 1000}).status_code == 400


def test_reserve_decrements_stock_and_is_idempotent(client):
    p = product(client, "BOOK-001")
    oid = uuid.uuid4()
    r = reserve(client, oid, (p["id"], 2))
    assert r.status_code == 201 and float(r.json()["total"]) == 2 * float(p["price"])
    assert product(client, "BOOK-001")["stock"] == p["stock"] - 2
    assert reserve(client, oid, (p["id"], 2)).status_code == 201                # повтор (retry) — без второго списания
    assert product(client, "BOOK-001")["stock"] == p["stock"] - 2


def test_reserve_is_all_or_nothing(client):
    a, b = product(client, "BOOK-002"), product(client, "EL-005")
    r = reserve(client, uuid.uuid4(), (a["id"], 1), (b["id"], b["stock"] + 1))
    assert r.status_code == 409 and r.json()["error"]["code"] == "insufficient_stock"
    assert r.json()["error"]["details"][0]["available"] == b["stock"]
    assert product(client, "BOOK-002")["stock"] == a["stock"]                    # первая позиция не списана


def test_reserve_unknown_product(client):
    r = reserve(client, uuid.uuid4(), (str(uuid.uuid4()), 1))
    assert r.status_code == 404 and r.json()["error"]["code"] == "product_not_found"


def test_order_cancelled_event_returns_stock(client):
    p = product(client, "EL-001")
    oid = uuid.uuid4()
    reserve(client, oid, (p["id"], 5))
    deliver(client, "order.cancelled", {"order_id": str(oid), "reason": "customer"})
    assert product(client, "EL-001")["stock"] == p["stock"]


def test_internal_requires_token(client):
    r = client.post("/internal/reservations", json={"order_id": str(uuid.uuid4()), "items": []})
    assert r.status_code == 403


def test_admin_crud_and_price_event(client):
    cats = {c["slug"]: c["id"] for c in client.get("/api/categories").json()}
    body = {"sku": "NEW-1", "name": "Notebook", "price": "49.90", "stock": 3, "category_id": cats["home"]}
    assert client.post("/api/products", json=body, headers=headers()).status_code == 403
    assert client.post("/api/products", json=body).status_code == 401
    r = client.post("/api/products", json=body, headers=ADMIN)
    assert r.status_code == 201 and r.json()["category"]["slug"] == "home"
    assert client.post("/api/products", json=body, headers=ADMIN).status_code == 409
    assert client.post("/api/products", json={**body, "sku": "NEW-2", "category_id": 999}, headers=ADMIN).status_code == 400
    pid = r.json()["id"]
    r = client.patch(f"/api/products/{pid}", json={"price": "59.90"}, headers=ADMIN)
    assert r.json()["price"] == "59.90"
    assert any(e["type"] == "product.price_changed" for e in flush_events(client))
    assert client.delete(f"/api/products/{pid}", headers=ADMIN).status_code == 204
    assert client.get(f"/api/products/{pid}").status_code == 404


def test_negative_price_rejected(client):
    r = client.post("/api/products", json={"sku": "N", "name": "N", "price": "-1"}, headers=ADMIN)
    assert r.status_code == 400
