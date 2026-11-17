import uuid

from shop_common.testing import deliver, flush_events, headers

UID = str(uuid.uuid4())
ADDR = {"country": "Moldova", "city": "Chisinau", "street": "Stefan cel Mare 1", "postal_code": "MD-2001"}


def register(c, uid=UID, email="ann@example.com"):
    return deliver(c, "user.registered", {"user_id": uid, "email": email, "full_name": "Ann", "role": "customer"},
                   producer="auth-service")


def test_profile_created_from_event(client):
    assert client.get("/api/users/me", headers=headers(UID)).status_code == 404   # ещё не было события
    register(client)
    r = client.get("/api/users/me", headers=headers(UID))
    assert r.status_code == 200 and r.json()["full_name"] == "Ann" and r.json()["address"] is None


def test_duplicate_event_is_processed_once(client):
    ev = register(client)
    client.portal.call(client.app.state.bus.publish, ev)          # тот же event_id ещё раз (at-least-once)
    r = client.get("/api/users", headers=headers(role="admin"))
    assert [p["user_id"] for p in r.json()].count(UID) == 1


def test_update_address_and_name_publishes_event(client):
    register(client)
    r = client.patch("/api/users/me", headers=headers(UID), json={"full_name": "Ann Smith", "address": ADDR})
    assert r.status_code == 200 and r.json()["address"]["city"] == "Chisinau"
    ev = [e for e in flush_events(client) if e["type"] == "user.profile_updated"]
    assert ev and ev[-1]["data"]["full_name"] == "Ann Smith"


def test_update_validation(client):
    register(client)
    r = client.patch("/api/users/me", headers=headers(UID), json={"phone": "call me", "address": {"city": ""}})
    assert r.status_code == 400
    assert {"phone", "address.country", "address.city", "address.street"} <= {d["field"] for d in r.json()["error"]["details"]}


def test_other_profile_hidden_admin_allowed(client):
    register(client)
    assert client.get(f"/api/users/{UID}", headers=headers()).status_code == 404
    assert client.get(f"/api/users/{UID}", headers=headers(role="admin")).status_code == 200
    assert client.get("/api/users", headers=headers()).status_code == 403


def test_internal_endpoint_requires_internal_token(client):
    register(client)
    assert client.get(f"/internal/users/{UID}").status_code == 403
    tok = client.app.state.settings.internal_token
    r = client.get(f"/internal/users/{UID}", headers={"X-Internal-Token": tok})
    assert r.status_code == 200 and r.json()["email"] == "ann@example.com"


def test_expired_token_rejected(client):
    r = client.get("/api/users/me", headers=headers(UID, ttl_min=-1))
    assert r.status_code == 401 and r.json()["error"]["code"] == "token_expired"
