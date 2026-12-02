"""Демонстрация работы магазина через API Gateway — сценарий покупки по шагам (для защиты).

    docker compose up -d
    python scripts/demo.py                 # только стандартная библиотека Python, ничего ставить не нужно

Параллельно откройте: http://localhost:15672 (RabbitMQ, shop / shop_pass) и http://localhost:8025 (письма)."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

GW = os.environ.get("GATEWAY_URL", "http://localhost:8000")
if os.name == "nt":
    os.system("")                                   # включить цвета в консоли Windows
    sys.stdout.reconfigure(encoding="utf-8")
CYAN, GREEN, YELLOW, RED, GRAY, END = "\033[96m", "\033[92m", "\033[93m", "\033[91m", "\033[90m", "\033[0m"


def api(method: str, path: str, body=None, token: str | None = None) -> tuple[int, object]:
    req = urllib.request.Request(GW + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else None


def step(n: int, text: str) -> None:
    print(f"\n{CYAN}[{n}] {text}{END}")


def say(text: str, color: str = "") -> None:
    print(f"   {color}{text}{END if color else ''}")


def wait_for(what: str, fn, timeout: float = 20):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            say(f"ok: {what}", GREEN)
            return v
        time.sleep(0.4)
    say(f"не дождались: {what}", RED)


def product(sku: str) -> dict:
    return next(p for p in api("GET", "/api/products?limit=100")[1]["items"] if p["sku"] == sku)


def main() -> None:
    step(1, "Состояние всех сервисов (gateway опрашивает /ready каждого)")
    code, s = api("GET", "/api/status")
    if code not in (200, 503):
        sys.exit(f"Gateway {GW} не отвечает — запустите: docker compose up -d")
    for name, v in s["services"].items():
        say(f"{name:13s} {v['status']}", GREEN if v["status"] == "ready" else RED)

    step(2, "Регистрация (auth-service) → событие user.registered → профиль (user-service) и письмо (notification)")
    email = f"demo-{uuid.uuid4().hex[:6]}@example.com"
    code, r = api("POST", "/api/auth/register", {"email": email, "password": "Secret123!", "full_name": "Demo Buyer"})
    if code == 429:
        sys.exit("Сработал rate limit на регистрацию/вход (10 в минуту с одного IP) — подождите минуту и повторите.")
    say(f"{code} id={r['id']} email={email}")
    code, r = api("POST", "/api/auth/register", {"email": email, "password": "Secret123!", "full_name": "Demo Buyer"})
    say(f"повторная регистрация: {code} {r['error']['code']}", YELLOW)
    code, r = api("POST", "/api/auth/register", {"email": "not-an-email", "password": "1", "full_name": ""})
    say(f"неверные данные: {code} {r['error']['code']}, поля: {[d['field'] for d in r['error']['details']]}", YELLOW)

    step(3, "Вход → JWT (RS256, подписан auth-service)")
    tok = api("POST", "/api/auth/login", {"email": email, "password": "Secret123!"})[1]
    T = tok["access_token"]
    say(f"access_token: {T[:40]}…  (живёт {tok['expires_in']} с)")
    code, r = api("GET", "/api/orders")
    say(f"без токена: {code} {r['error']['code']}", YELLOW)

    step(4, "Профиль создан асинхронно; добавляем адрес доставки (user-service)")
    wait_for("профиль создан по событию", lambda: api("GET", "/api/users/me", token=T)[0] == 200)
    _, p = api("PATCH", "/api/users/me", {"phone": "+373 69 123456", "address": {
        "country": "Moldova", "city": "Chisinau", "street": "Stefan cel Mare 1", "postal_code": "MD-2001"}}, T)
    say(f"адрес: {p['address']['city']}, {p['address']['street']}")

    step(5, "Каталог (product-service, публичный)")
    for it in api("GET", "/api/products?category=books")[1]["items"]:
        say(f"{it['sku']:9s} {it['name']:40s} {it['price']:>8} {it['currency']}  остаток {it['stock']}")

    step(6, "Заказ: order-service → user-service (адрес, REST) → product-service (резерв, REST) → order.created")
    book, mug = product("BOOK-001"), product("HOME-001")
    _, o = api("POST", "/api/orders", {"items": [{"product_id": book["id"], "quantity": 2},
                                                 {"product_id": mug["id"], "quantity": 1}]}, T)
    say(f"заказ {o['id']}: {o['status']}, сумма {o['total']} {o['currency']}")
    say(f"остаток BOOK-001: {book['stock']} → {product('BOOK-001')['stock']} (зарезервировано)")
    code, r = api("POST", "/api/orders", {"items": [{"product_id": product("EL-005")["id"], "quantity": 99}]}, T)
    say(f"заказ 99 мониторов: {code} {r['error']['code']}", YELLOW)

    step(7, "Оплата (платёж создан payment-service по событию order.created)")
    wait_for("платёж создан", lambda: api("GET", f"/api/payments/{o['id']}", token=T)[0] == 200)
    _, pay = api("POST", f"/api/payments/{o['id']}/pay", {"card_token": "tok_visa"}, T)
    say(f"оплата: {pay['status']} ref={pay['provider_ref']}")
    wait_for("заказ стал paid (payment.succeeded → order-service)",
             lambda: api("GET", f"/api/orders/{o['id']}", token=T)[1]["status"] == "paid")
    summary = api("GET", f"/api/orders/{o['id']}/summary", token=T)[1]
    say(f"агрегация в gateway: заказ={summary['order']['status']}, платёж={summary['payment']['status']}")

    step(8, "Неуспешная оплата → заказ отменён → товар вернулся на склад (saga через события)")
    kb = product("EL-002")
    _, o2 = api("POST", "/api/orders", {"items": [{"product_id": kb["id"], "quantity": 1}]}, T)
    say(f"остаток EL-002 после заказа: {product('EL-002')['stock']} (было {kb['stock']})")
    code, r = api("POST", f"/api/payments/{o2['id']}/pay", {"card_token": "tok_declined"}, T)
    say(f"оплата: {code} {r['error']['code']} ({r['error']['details']['reason']})", YELLOW)
    wait_for("заказ отменён", lambda: api("GET", f"/api/orders/{o2['id']}", token=T)[1]["status"] == "cancelled")
    wait_for(f"остаток EL-002 вернулся к {kb['stock']}", lambda: product("EL-002")["stock"] == kb["stock"])

    step(9, "Админ отгружает оплаченный заказ")
    A = api("POST", "/api/auth/login", {"email": os.environ.get("ADMIN_EMAIL", "admin@example.com"),
                                        "password": os.environ.get("ADMIN_PASSWORD", "Admin123!")})[1]["access_token"]
    code, r = api("PATCH", f"/api/orders/{o['id']}/status", {"status": "shipped"}, T)
    say(f"покупатель пытается: {code} {r['error']['code']}", YELLOW)
    _, shipped = api("PATCH", f"/api/orders/{o['id']}/status", {"status": "shipped"}, A)
    say(f"админ: {shipped['status']}")

    step(10, "Уведомления покупателя (notification-service, все — по событиям)")
    time.sleep(1)
    for n in sorted(api("GET", "/api/notifications", token=T)[1], key=lambda n: n["created_at"]):
        say(f"{n['type']:16s} {n['subject']}")

    print(f"\n{GREEN}Готово. Письма: http://localhost:8025   Очереди: http://localhost:15672   API: {GW}/docs{END}")


if __name__ == "__main__":
    main()
