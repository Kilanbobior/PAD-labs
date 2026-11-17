"""Payment Service: оплата заказа через (имитируемого) внешнего провайдера."""
import asyncio
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Payment
from app.schemas import PaymentOut, PayIn
from shop_common.db import get_session
from shop_common.errors import AppError, Conflict, NotFound, UpstreamError
from shop_common.security import Principal, current_user, ensure_owner_or_admin

log = logging.getLogger("payments")
router = APIRouter(prefix="/api/payments", tags=["payments"])


def payment_event(p: Payment, **extra) -> dict:
    return {"payment_id": str(p.id), "order_id": str(p.order_id), "user_id": str(p.user_id),
            "amount": str(p.amount), "currency": p.currency, "status": p.status, **extra}


async def get_or_create(request: Request, session: AsyncSession, order_id: uuid.UUID) -> Payment:
    """Обычно платёж уже создан по событию order.created. Если событие ещё не дошло (покупатель очень быстрый) —
    берём заказ у order-service синхронно и создаём платёж сами."""
    p = await session.scalar(select(Payment).where(Payment.order_id == order_id))
    if p:
        return p
    try:
        order = await request.app.state.orders.get(f"/internal/orders/{order_id}")
    except AppError as e:
        if e.status_code == 404:
            raise NotFound("Order not found", code="order_not_found")
        raise
    if order["status"] != "pending_payment":
        raise Conflict(f"Order is '{order['status']}', nothing to pay", code="invalid_status")
    p = Payment(order_id=order_id, user_id=uuid.UUID(order["user_id"]), amount=Decimal(str(order["total"])),
                currency=order["currency"])
    session.add(p)
    try:
        await session.commit()
    except IntegrityError:                     # событие пришло одновременно с запросом
        await session.rollback()
        p = await session.scalar(select(Payment).where(Payment.order_id == order_id))
    return p


@router.get("/{order_id}", response_model=PaymentOut, summary="Платёж по заказу")
async def get_payment(order_id: uuid.UUID, request: Request, user: Principal = Depends(current_user),
                      session: AsyncSession = Depends(get_session)):
    p = await get_or_create(request, session, order_id)
    ensure_owner_or_admin(user, str(p.user_id))
    return p


@router.post("/{order_id}/pay", response_model=PaymentOut, summary="Оплатить заказ (тестовый токен карты)",
             responses={402: {"description": "Платёж отклонён"}, 409: {"description": "Уже оплачен / отменён"},
                        504: {"description": "Платёжный провайдер не ответил"}})
async def pay(order_id: uuid.UUID, body: PayIn, request: Request, user: Principal = Depends(current_user),
              session: AsyncSession = Depends(get_session)):
    st = request.app.state
    p = await get_or_create(request, session, order_id)
    ensure_owner_or_admin(user, str(p.user_id))
    if p.status != "pending":
        raise Conflict(f"Payment is already '{p.status}'", code="invalid_status")
    try:
        res = await asyncio.wait_for(st.provider.charge(body.card_token, p.amount, p.currency),
                                     timeout=st.settings.provider_timeout_s)
    except asyncio.TimeoutError:
        # платёж остаётся pending — можно повторить; заказ не отменяем
        log.warning("payment provider timeout", extra={"order_id": str(order_id)})
        raise UpstreamError("Payment provider did not respond, try again", status_code=504, code="provider_timeout")
    p.method = "card"
    if res.ok:
        p.status, p.provider_ref, p.paid_at = "succeeded", res.reference, datetime.now(timezone.utc)
        st.outbox.add(session, "payment.succeeded", payment_event(p))
    else:
        p.status, p.failure_reason = "failed", res.reason
        st.outbox.add(session, "payment.failed", payment_event(p, reason=res.reason))
    await session.commit()
    log.info("payment processed", extra={"order_id": str(order_id), "status": p.status})
    if not res.ok:
        raise AppError("Payment declined", status_code=402, code="payment_declined",
                       details={"reason": res.reason, "payment": PaymentOut.model_validate(p).model_dump(mode="json")})
    return p


@router.get("", response_model=list[PaymentOut], summary="Мои платежи (admin: все)")
async def list_payments(user: Principal = Depends(current_user), session: AsyncSession = Depends(get_session),
                        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    q = select(Payment)
    if not user.is_admin:
        q = q.where(Payment.user_id == uuid.UUID(user.user_id))
    q = q.order_by(Payment.created_at.desc()).limit(limit).offset(offset)
    return (await session.execute(q)).scalars().all()
