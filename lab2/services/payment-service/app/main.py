"""Payment Service — платежи по заказам.

Публикует: payment.succeeded, payment.failed
Подписки:  order.created → создать платёж (pending);  order.cancelled → отменить неоплаченный платёж
Вызывает:  order-service (если событие ещё не дошло) — REST;  внешний провайдер (имитация)
БД:        payment_db (payments, outbox, processed_events)"""
import logging
import uuid
from decimal import Decimal

from fastapi import FastAPI
from sqlalchemy import select

from app.config import settings
from app.models import Base, Payment
from app.provider import FakeProvider
from app.routes import router
from shop_common.app import ServiceSpec, create_service_app
from shop_common.http import ServiceClient

log = logging.getLogger("payments")


async def startup(app: FastAPI) -> None:
    s = app.state.settings
    app.state.orders = ServiceClient("order-service", s.order_service_url, s.internal_token, s.http_timeout,
                                     s.http_retries)
    app.state.provider = FakeProvider(s.provider_latency_ms, Decimal(s.max_amount))


async def shutdown(app: FastAPI) -> None:
    await app.state.orders.close()


async def on_order_created(session, event, app) -> None:
    d = event["data"]
    oid = uuid.UUID(d["order_id"])
    if not await session.scalar(select(Payment.id).where(Payment.order_id == oid)):
        session.add(Payment(order_id=oid, user_id=uuid.UUID(d["user_id"]), amount=Decimal(d["total"]),
                            currency=d["currency"]))
        log.info("payment created", extra={"order_id": d["order_id"]})


async def on_order_cancelled(session, event, app) -> None:
    d = event["data"]
    p = await session.scalar(select(Payment).where(Payment.order_id == uuid.UUID(d["order_id"])))
    if p is None:
        # события из одной очереди могут обрабатываться параллельно, и order.cancelled иногда приходит раньше
        # order.created. Записываем платёж сразу отменённым — тогда опоздавший order.created его не «оживит».
        session.add(Payment(order_id=uuid.UUID(d["order_id"]), user_id=uuid.UUID(d["user_id"]),
                            amount=Decimal(d["total"]), currency=d["currency"], status="cancelled"))
        log.info("payment created as cancelled (order.cancelled arrived first)", extra={"order_id": d["order_id"]})
    elif p.status == "pending":
        p.status = "cancelled"


def build(bus=None) -> FastAPI:
    app = create_service_app(ServiceSpec(
        settings=settings, title="Payment Service",
        description="Оплата заказов через платёжного провайдера (тестовый режим: токены tok_visa, tok_declined, …).",
        base=Base, on_startup=startup, on_shutdown=shutdown, bus=bus,
        subscriptions={"order.created": on_order_created, "order.cancelled": on_order_cancelled}))
    app.include_router(router)
    return app


app = build()
