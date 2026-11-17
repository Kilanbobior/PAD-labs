import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OrderLineIn(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=100)


class OrderIn(BaseModel):
    items: list[OrderLineIn] = Field(min_length=1, max_length=50)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: uuid.UUID
    sku: str
    name: str
    unit_price: Decimal
    quantity: int


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    user_id: uuid.UUID
    status: str
    total: Decimal
    currency: str
    shipping_address: dict
    cancel_reason: str | None
    items: list[OrderItemOut]
    created_at: datetime
    updated_at: datetime


class StatusIn(BaseModel):
    status: Literal["shipped", "delivered"]
