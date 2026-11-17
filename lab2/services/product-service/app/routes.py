"""Product Service: каталог (публичный), управление товарами (admin), резервирование остатков (internal)."""
import logging
import uuid
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category, Product, Reservation
from app.schemas import (CategoryIn, CategoryOut, ProductIn, ProductOut, ProductPage, ProductUpdate, ReserveIn,
                         ReserveOut)
from shop_common.db import get_session
from shop_common.errors import BadRequest, Conflict, NotFound
from shop_common.security import Principal, require_admin, require_internal

log = logging.getLogger("products")
router = APIRouter(prefix="/api", tags=["catalog"])
admin = APIRouter(prefix="/api", tags=["catalog admin"])
internal = APIRouter(prefix="/internal", tags=["internal"], dependencies=[Depends(require_internal)])


# ── публичный каталог ───────────────────────────────────────────────────────────────────────────────
@router.get("/products", response_model=ProductPage, summary="Каталог: поиск, фильтры, пагинация")
async def list_products(session: AsyncSession = Depends(get_session),
                        search: str | None = Query(None, max_length=100, description="по названию и описанию"),
                        category: str | None = Query(None, description="slug категории"),
                        min_price: Decimal | None = Query(None, ge=0), max_price: Decimal | None = Query(None, ge=0),
                        in_stock: bool = False, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    if min_price is not None and max_price is not None and min_price > max_price:
        raise BadRequest("min_price must be <= max_price")
    q = select(Product).where(Product.is_active.is_(True))
    if search:
        like = f"%{search.lower()}%"
        q = q.where(or_(func.lower(Product.name).like(like), func.lower(Product.description).like(like)))
    if category:
        q = q.join(Category).where(Category.slug == category)
    if min_price is not None:
        q = q.where(Product.price >= min_price)
    if max_price is not None:
        q = q.where(Product.price <= max_price)
    if in_stock:
        q = q.where(Product.stock > 0)
    total = await session.scalar(select(func.count()).select_from(q.subquery()))
    items = (await session.execute(q.order_by(Product.name).limit(limit).offset(offset))).scalars().all()
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def _product(session: AsyncSession, pid: uuid.UUID, active_only: bool = True) -> Product:
    p = await session.get(Product, pid)
    if not p or (active_only and not p.is_active):
        raise NotFound("Product not found", code="product_not_found")
    return p


@router.get("/products/{product_id}", response_model=ProductOut, summary="Карточка товара")
async def get_product(product_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await _product(session, product_id)


@router.get("/categories", response_model=list[CategoryOut], summary="Категории")
async def list_categories(session: AsyncSession = Depends(get_session)):
    return (await session.execute(select(Category).order_by(Category.name))).scalars().all()


# ── администрирование ───────────────────────────────────────────────────────────────────────────────
@admin.post("/categories", response_model=CategoryOut, status_code=201, summary="Создать категорию (admin)")
async def create_category(body: CategoryIn, _: Principal = Depends(require_admin),
                          session: AsyncSession = Depends(get_session)):
    c = Category(**body.model_dump())
    session.add(c)
    await session.commit()
    return c


async def _fresh(session: AsyncSession, pid: uuid.UUID) -> Product:
    """Перечитать товар вместе с категорией после изменения (для ответа)."""
    q = select(Product).where(Product.id == pid).execution_options(populate_existing=True)
    return (await session.execute(q)).scalar_one()


async def _check_category(session: AsyncSession, category_id: int | None) -> None:
    if category_id is not None and not await session.get(Category, category_id):
        raise BadRequest("Category does not exist", code="category_not_found")


@admin.post("/products", response_model=ProductOut, status_code=201, summary="Создать товар (admin)")
async def create_product(body: ProductIn, request: Request, _: Principal = Depends(require_admin),
                         session: AsyncSession = Depends(get_session)):
    await _check_category(session, body.category_id)
    if await session.scalar(select(Product.id).where(Product.sku == body.sku)):
        raise Conflict("SKU already exists", code="sku_taken")
    p = Product(**body.model_dump(), currency=request.app.state.settings.currency)
    session.add(p)
    await session.commit()
    return await _fresh(session, p.id)


@admin.patch("/products/{product_id}", response_model=ProductOut, summary="Изменить товар / остаток (admin)")
async def update_product(product_id: uuid.UUID, body: ProductUpdate, request: Request,
                         _: Principal = Depends(require_admin), session: AsyncSession = Depends(get_session)):
    p = await _product(session, product_id, active_only=False)
    data = body.model_dump(exclude_unset=True)
    if "category_id" in data:
        await _check_category(session, data["category_id"])
    old_price = p.price
    for k, v in data.items():
        setattr(p, k, v)
    if "price" in data and data["price"] != old_price:
        request.app.state.outbox.add(session, "product.price_changed",
                                     {"product_id": str(p.id), "old_price": str(old_price), "new_price": str(p.price)})
    await session.commit()
    return await _fresh(session, p.id)


@admin.delete("/products/{product_id}", status_code=204, summary="Снять товар с продажи (admin, мягкое удаление)")
async def delete_product(product_id: uuid.UUID, _: Principal = Depends(require_admin),
                         session: AsyncSession = Depends(get_session)):
    p = await _product(session, product_id, active_only=False)
    p.is_active = False                    # история заказов ссылается на товар — физически не удаляем
    await session.commit()
    return Response(status_code=204)


# ── резервирование (вызывает order-service) ─────────────────────────────────────────────────────────
async def _reservation_view(session: AsyncSession, order_id: uuid.UUID, rows: list[Reservation]) -> dict:
    items, total, currency = [], Decimal("0"), "MDL"
    for r in rows:
        p = await session.get(Product, r.product_id)
        currency = p.currency
        items.append({"product_id": p.id, "sku": p.sku, "name": p.name, "quantity": r.quantity,
                      "unit_price": r.unit_price, "currency": p.currency})
        total += r.unit_price * r.quantity
    return {"order_id": order_id, "items": items, "total": total, "currency": currency}


@internal.post("/reservations", response_model=ReserveOut, status_code=201,
               summary="Атомарно зарезервировать товары под заказ (все или ничего)")
async def reserve(body: ReserveIn, session: AsyncSession = Depends(get_session)):
    existing = (await session.execute(select(Reservation).where(Reservation.order_id == body.order_id))).scalars().all()
    if existing:                                        # повторный вызов (retry) — тот же результат
        return await _reservation_view(session, body.order_id, list(existing))
    wanted: dict[uuid.UUID, int] = defaultdict(int)
    for it in body.items:
        wanted[it.product_id] += it.quantity
    # блокируем строки товаров (SELECT … FOR UPDATE) в порядке id — без гонок и взаимоблокировок
    rows = (await session.execute(select(Product).where(Product.id.in_(wanted)).order_by(Product.id)
                                  .with_for_update(of=Product))).scalars().all()
    found = {p.id: p for p in rows}
    missing = [str(pid) for pid in wanted if pid not in found or not found[pid].is_active]
    if missing:
        raise NotFound("Some products do not exist", code="product_not_found", details={"product_ids": missing})
    short = [{"product_id": str(pid), "requested": q, "available": found[pid].stock}
             for pid, q in wanted.items() if found[pid].stock < q]
    if short:
        raise Conflict("Not enough stock", code="insufficient_stock", details=short)
    created = []
    for pid, q in wanted.items():
        found[pid].stock -= q
        r = Reservation(order_id=body.order_id, product_id=pid, quantity=q, unit_price=found[pid].price)
        session.add(r)
        created.append(r)
    await session.commit()
    log.info("stock reserved", extra={"order_id": str(body.order_id), "lines": len(created)})
    return await _reservation_view(session, body.order_id, created)


async def release_reservation(session: AsyncSession, order_id: uuid.UUID) -> int:
    rows = (await session.execute(select(Reservation).where(Reservation.order_id == order_id,
                                                            Reservation.status == "reserved"))).scalars().all()
    for r in rows:
        p = (await session.execute(select(Product).where(Product.id == r.product_id)
                                   .with_for_update(of=Product))).scalar_one()
        p.stock += r.quantity
        r.status = "released"
    return len(rows)


@internal.post("/reservations/{order_id}/release", summary="Вернуть резерв на склад (компенсация)")
async def release(order_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    n = await release_reservation(session, order_id)
    await session.commit()
    return {"order_id": order_id, "released_lines": n}
