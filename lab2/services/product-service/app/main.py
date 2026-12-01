"""Product Service — каталог товаров и складские остатки.

Публикует: product.price_changed
Подписки:  order.cancelled → вернуть резерв на склад;  order.paid → резерв списан окончательно
БД:        product_db (categories, products, reservations, outbox, processed_events)"""
import logging
import uuid
from decimal import Decimal

from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.models import Base, Category, Product, Reservation
from app.routes import admin, internal, release_reservation, router
from shop_common.app import ServiceSpec, create_service_app

log = logging.getLogger("products")

DEMO = {
    ("Books", "books"): [
        ("BOOK-001", "The Adventures of Sherlock Holmes", "Arthur Conan Doyle, 12 stories.", "189.00", 25),
        ("BOOK-002", "The Hound of the Baskervilles", "Arthur Conan Doyle, novel.", "159.00", 15),
        ("BOOK-003", "Designing Data-Intensive Applications", "Martin Kleppmann.", "899.00", 8),
        ("BOOK-004", "Building Microservices", "Sam Newman, 2nd edition.", "749.00", 5),
    ],
    ("Electronics", "electronics"): [
        ("EL-001", "Wireless Mouse", "2.4 GHz, 1600 DPI.", "249.00", 40),
        ("EL-002", "Mechanical Keyboard", "TKL, brown switches.", "1290.00", 12),
        ("EL-003", "USB-C Hub 7-in-1", "HDMI 4K, 3x USB-A, SD, PD 100W.", "549.00", 20),
        ("EL-004", "Noise Cancelling Headphones", "Over-ear, 30 h battery.", "3490.00", 3),
        ("EL-005", "27\" 4K Monitor", "IPS, 60 Hz, USB-C.", "6990.00", 2),
    ],
    ("Home", "home"): [
        ("HOME-001", "Coffee Mug", "Ceramic, 350 ml.", "79.00", 100),
        ("HOME-002", "Desk Lamp", "LED, 3 colour modes.", "399.00", 0),
    ],
}


async def seed(app: FastAPI) -> None:
    if not settings.seed_catalog:
        return
    async with app.state.sessionmaker() as s:
        if await s.scalar(select(func.count()).select_from(Product)):
            return
        try:                                  # каталог может параллельно заполнять соседняя реплика
            for (cname, slug), items in DEMO.items():
                c = Category(name=cname, slug=slug)
                s.add(c)
                await s.flush()
                for sku, name, desc, price, stock in items:
                    s.add(Product(sku=sku, name=name, description=desc, price=Decimal(price), stock=stock,
                                  category_id=c.id, currency=settings.currency))
            await s.commit()
            log.info("demo catalog seeded")
        except IntegrityError:
            await s.rollback()


async def on_order_cancelled(session, event, app) -> None:
    n = await release_reservation(session, uuid.UUID(event["data"]["order_id"]))
    log.info("reservation released", extra={"order_id": event["data"]["order_id"], "lines": n})


async def on_order_paid(session, event, app) -> None:
    await session.execute(update(Reservation).where(Reservation.order_id == uuid.UUID(event["data"]["order_id"]),
                                                    Reservation.status == "reserved").values(status="committed"))


def build(bus=None) -> FastAPI:
    app = create_service_app(ServiceSpec(
        settings=settings, title="Product Service",
        description="Каталог товаров, категории, складские остатки и резервирование под заказы.",
        base=Base, on_startup=seed, bus=bus,
        subscriptions={"order.cancelled": on_order_cancelled, "order.paid": on_order_paid}))
    for r in (router, admin, internal):
        app.include_router(r)
    return app


app = build()
