from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


Money = Annotated[Decimal, Field(max_digits=16, decimal_places=2)]
Quantity = Annotated[Decimal, Field(max_digits=16, decimal_places=4)]


class QuoteItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_name: str | None = None
    specification: str | None = None
    material: str | None = None
    quantity: Quantity | None = None
    unit: str | None = None
    unit_price: Money | None = None
    customer_total_price: Money | None = None
    surface_treatment: str | None = None
    evidence: dict[str, str] = Field(default_factory=dict)


class QuoteData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_name: str | None = None
    delivery_requirement: str | None = None
    customer_total_price: Money | None = None
    items: list[QuoteItem] = Field(default_factory=list)
    evidence: dict[str, str] = Field(default_factory=dict)


class CreateQuote(BaseModel):
    raw_text: str = Field(min_length=1, max_length=30000)


class ConfirmQuote(BaseModel):
    acknowledge_warnings: bool = False


class ExtractQuote(BaseModel):
    replace_draft: bool = False
