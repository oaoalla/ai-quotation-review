from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Quote(Base):
    __tablename__ = "quotes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="待复核", nullable=False)
    ai_result: Mapped[dict | None] = mapped_column(JSON)
    draft_result: Mapped[dict] = mapped_column(JSON, nullable=False)
    final_result: Mapped[dict | None] = mapped_column(JSON)
    review_result: Mapped[dict] = mapped_column(JSON, nullable=False)
    extraction_error: Mapped[str | None] = mapped_column(Text)
    extraction_warnings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    extraction_history: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    confirmed_acknowledge: Mapped[bool] = mapped_column(default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_quote_id: Mapped[int | None] = mapped_column(Integer)
