import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    slug: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9-]+$")


class CategoryOut(CategoryIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ProductIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40, examples=["BOOK-HOLMES-01"])
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2, examples=["199.00"])
    stock: int = Field(ge=0, default=0)
    category_id: int | None = None


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    stock: int | None = Field(default=None, ge=0)
    category_id: int | None = None
    is_active: bool | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    sku: str
    name: str
    description: str
    price: Decimal
    currency: str
    stock: int
    category: CategoryOut | None
    is_active: bool
    updated_at: datetime


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int


class ReserveItem(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=100)


class ReserveIn(BaseModel):
    order_id: uuid.UUID
    items: list[ReserveItem] = Field(min_length=1, max_length=50)


class ReservedItem(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    quantity: int
    unit_price: Decimal
    currency: str


class ReserveOut(BaseModel):
    order_id: uuid.UUID
    items: list[ReservedItem]
    total: Decimal
    currency: str
