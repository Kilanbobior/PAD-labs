"""Order Service: оформление и жизненный цикл заказа.

Оформление (POST /api/orders) — пример синхронного взаимодействия и компенсации:
  1. user-service   GET  /internal/users/{id}        → email и адрес доставки
  2. product-service POST /internal/reservations     → цены и резерв остатков (всё или ничего)
  3. сохранить заказ + событие order.created (outbox, одна транзакция)
  если шаг 3 упал — product-service POST /internal/reservations/{id}/release (компенсация)
Дальше — асинхронно: payment-service создаёт платёж, notification-service пишет письмо."""
import logging
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem
from app.schemas import OrderIn, OrderOut, StatusIn
from shop_common.db import get_session
from shop_common.errors import AppError, BadRequest, Conflict, NotFound
from shop_common.security import Principal, current_user, ensure_owner_or_admin, require_admin, require_internal

log = logging.getLogger("orders")
router = APIRouter(prefix="/api/orders", tags=["orders"])
internal = APIRouter(prefix="/internal/orders", tags=["internal"], dependencies=[Depends(require_internal)])

TRANSITIONS = {"shipped": {"paid"}, "delivered": {"shipped"}}


def order_event(o: Order, **extra) -> dict:
    return {"order_id": str(o.id), "user_id": str(o.user_id), "email": o.email, "status": o.status,
            "total": str(o.total), "currency": o.currency, **extra}


@router.post("", response_model=OrderOut, status_code=201, summary="Оформить заказ",
             responses={400: {"description": "Нет адреса доставки / неверные данные"},
                        404: {"description": "Товар не найден"}, 409: {"description": "Недостаточно товара"},
                        503: {"description": "Зависимый сервис недоступен"}})
async def create_order(body: OrderIn, request: Request, user: Principal = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):
    st = request.app.state
    order_id = uuid.uuid4()
    try:
        profile = await st.users.get(f"/internal/users/{user.user_id}")
    except AppError as e:
        if e.status_code == 404:
            raise Conflict("Your profile is not ready yet, retry in a second", code="profile_not_ready")
        raise
    if not profile.get("address"):
        raise BadRequest("Add a shipping address first: PATCH /api/users/me", code="address_required")

    reservation = await st.products.post("/internal/reservations", json={
        "order_id": str(order_id), "items": [{"product_id": str(i.product_id), "quantity": i.quantity}
                                             for i in body.items]})
    try:
        order = Order(id=order_id, user_id=uuid.UUID(user.user_id), email=profile["email"],
                      total=Decimal(str(reservation["total"])), currency=reservation["currency"],
                      shipping_address=profile["address"],
                      items=[OrderItem(product_id=uuid.UUID(i["product_id"]), sku=i["sku"], name=i["name"],
                                       unit_price=Decimal(str(i["unit_price"])), quantity=i["quantity"])
                             for i in reservation["items"]])
        session.add(order)
        st.outbox.add(session, "order.created", order_event(
            order, full_name=profile["full_name"],
            items=[{"name": i["name"], "quantity": i["quantity"], "unit_price": str(i["unit_price"])}
                   for i in reservation["items"]]))
        await session.commit()
    except Exception:
        log.exception("order save failed, releasing reservation", extra={"order_id": str(order_id)})
        await session.rollback()
        try:
            await st.products.post(f"/internal/reservations/{order_id}/release")
        except AppError:
            log.error("compensation failed; reservation will stay until order.cancelled",
                      extra={"order_id": str(order_id)})
        raise
    log.info("order created", extra={"order_id": str(order_id), "total": str(order.total)})
    return await session.get(Order, order_id)


@router.get("", response_model=list[OrderOut], summary="Мои заказы (admin: all=true — все)")
async def list_orders(user: Principal = Depends(current_user), session: AsyncSession = Depends(get_session),
                      status: str | None = Query(None), all: bool = Query(False, description="только для admin"),
                      limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    q = select(Order)
    if not (all and user.is_admin):
        q = q.where(Order.user_id == uuid.UUID(user.user_id))
    if status:
        q = q.where(Order.status == status)
    q = q.order_by(Order.created_at.desc()).limit(limit).offset(offset)
    return (await session.execute(q)).scalars().all()


async def _order(session: AsyncSession, order_id: uuid.UUID) -> Order:
    o = await session.get(Order, order_id)
    if not o:
        raise NotFound("Order not found", code="order_not_found")
    return o


@router.get("/{order_id}", response_model=OrderOut, summary="Заказ (свой или admin)")
async def get_order(order_id: uuid.UUID, user: Principal = Depends(current_user),
                    session: AsyncSession = Depends(get_session)):
    o = await _order(session, order_id)
    ensure_owner_or_admin(user, str(o.user_id))
    return o


@router.post("/{order_id}/cancel", response_model=OrderOut, summary="Отменить неоплаченный заказ")
async def cancel_order(order_id: uuid.UUID, request: Request, user: Principal = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):
    o = await _order(session, order_id)
    ensure_owner_or_admin(user, str(o.user_id))
    if o.status != "pending_payment":
        raise Conflict(f"Order in status '{o.status}' cannot be cancelled", code="invalid_status")
    o.status, o.cancel_reason = "cancelled", "customer"
    request.app.state.outbox.add(session, "order.cancelled", order_event(o, reason="customer"))
    await session.commit()
    return o


@router.patch("/{order_id}/status", response_model=OrderOut, summary="Отгрузка / доставка (admin)")
async def set_status(order_id: uuid.UUID, body: StatusIn, request: Request, _: Principal = Depends(require_admin),
                     session: AsyncSession = Depends(get_session)):
    o = await _order(session, order_id)
    if o.status not in TRANSITIONS[body.status]:
        raise Conflict(f"Cannot change status from '{o.status}' to '{body.status}'", code="invalid_status")
    o.status = body.status
    request.app.state.outbox.add(session, f"order.{body.status}", order_event(o))
    await session.commit()
    return o


@internal.get("/{order_id}", response_model=OrderOut, summary="Заказ для других сервисов (payment-service)")
async def internal_get(order_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await _order(session, order_id)
