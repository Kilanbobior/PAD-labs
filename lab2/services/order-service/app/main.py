"""Order Service — заказы и их жизненный цикл:
pending_payment → paid → shipped → delivered;  pending_payment → cancelled (покупатель / неуспешная оплата).

Публикует: order.created, order.paid, order.cancelled, order.shipped, order.delivered
Подписки:  payment.succeeded → paid;  payment.failed → cancelled
Вызывает:  user-service (адрес), product-service (резерв) — REST
БД:        order_db (orders, order_items, outbox, processed_events)"""
import logging
import uuid

from fastapi import FastAPI

from app.config import settings
from app.models import Base, Order
from app.routes import internal, order_event, router
from shop_common.app import ServiceSpec, create_service_app
from shop_common.http import ServiceClient

log = logging.getLogger("orders")


async def startup(app: FastAPI) -> None:
    s = app.state.settings
    app.state.users = ServiceClient("user-service", s.user_service_url, s.internal_token, s.http_timeout, s.http_retries)
    app.state.products = ServiceClient("product-service", s.product_service_url, s.internal_token, s.http_timeout,
                                       s.http_retries)
    app.state.ready_checks["user-service"] = lambda: app.state.users.get("/health")
    app.state.ready_checks["product-service"] = lambda: app.state.products.get("/health")


async def shutdown(app: FastAPI) -> None:
    await app.state.users.close()
    await app.state.products.close()


async def on_payment_succeeded(session, event, app) -> None:
    o = await session.get(Order, uuid.UUID(event["data"]["order_id"]))
    if o and o.status == "pending_payment":
        o.status = "paid"
        app.state.outbox.add(session, "order.paid", order_event(o, payment_id=event["data"]["payment_id"]))
        log.info("order paid", extra={"order_id": str(o.id)})


async def on_payment_failed(session, event, app) -> None:
    o = await session.get(Order, uuid.UUID(event["data"]["order_id"]))
    if o and o.status == "pending_payment":
        o.status, o.cancel_reason = "cancelled", "payment_failed"
        app.state.outbox.add(session, "order.cancelled", order_event(
            o, reason="payment_failed", detail=event["data"].get("reason")))
        log.info("order cancelled after failed payment", extra={"order_id": str(o.id)})


def build(bus=None) -> FastAPI:
    app = create_service_app(ServiceSpec(
        settings=settings, title="Order Service", description="Оформление заказов, статусы, отмена.",
        base=Base, on_startup=startup, on_shutdown=shutdown, bus=bus,
        subscriptions={"payment.succeeded": on_payment_succeeded, "payment.failed": on_payment_failed}))
    app.include_router(router)
    app.include_router(internal)
    return app


app = build()
