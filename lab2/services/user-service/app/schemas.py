import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Address(BaseModel):
    country: str = Field(min_length=2, max_length=64, examples=["Moldova"])
    city: str = Field(min_length=1, max_length=64, examples=["Chisinau"])
    street: str = Field(min_length=1, max_length=160, examples=["Stefan cel Mare 1"])
    postal_code: str | None = Field(default=None, max_length=16, examples=["MD-2001"])


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9 ()-]{6,20}$", examples=["+373 69 123456"])
    address: Address | None = None


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    user_id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    address: Address | None
    created_at: datetime
    updated_at: datetime
