from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from .db import Base, Quote, utcnow
from .extractor import ExtractionError, OpenAICompatibleExtractor, MockExtractor, QuoteExtractor, validate_evidence
from .file_import import MAX_FILE_BYTES, FileImportError, extract_file
from .review import review
from .schemas import ConfirmQuote, CreateQuote, ExtractQuote, QuoteData, QuoteItem


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def has_manual_changes(quote: Quote) -> bool:
    baseline = quote.ai_result or QuoteData(items=[QuoteItem()]).model_dump(mode="json")
    return quote.draft_result != baseline


def serialize_quote(quote: Quote) -> dict:
    return {
        "id": quote.id,
        "raw_text": quote.raw_text,
        "status": quote.status,
        "ai_result": quote.ai_result,
        "draft_result": quote.draft_result,
        "final_result": quote.final_result,
        "review_result": review(QuoteData.model_validate(quote.draft_result)) if quote.status != "已确认" else quote.review_result,
        "extraction_error": quote.extraction_error,
        "extraction_status": "failed" if quote.extraction_error else "succeeded" if quote.ai_result else "not_started",
        "has_manual_changes": has_manual_changes(quote),
        "extraction_warnings": quote.extraction_warnings,
        "extraction_history": quote.extraction_history,
        "confirmed_acknowledge": quote.confirmed_acknowledge,
        "created_at": timestamp(quote.created_at),
        "updated_at": timestamp(quote.updated_at),
        "confirmed_at": timestamp(quote.confirmed_at),
        "source_quote_id": quote.source_quote_id,
    }


def create_app(database_url: str | None = None, extractor: QuoteExtractor | None = None) -> FastAPI:
    url = database_url or os.getenv("DATABASE_URL")
    if not url:
        instance = PROJECT_ROOT / "instance"
        instance.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{(instance / 'quotes.db').as_posix()}"
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(engine, expire_on_commit=False)

    provider = os.getenv("AI_PROVIDER", "mock").lower().strip()
    if extractor is None and provider not in {"mock", "openai", "minimax"}:
        raise ValueError("AI_PROVIDER 配置无效，请使用 mock 或 openai")
    chosen_extractor = extractor or (MockExtractor() if provider == "mock" else OpenAICompatibleExtractor())
    app = FastAPI(title="企业 AI 智能报价审核系统", version="1.0.0")
    app.state.provider = provider if extractor is None else "test"
    app.state.extractor = chosen_extractor
    app.mount("/static", StaticFiles(directory=PROJECT_ROOT / "static"), name="static")
    templates = Jinja2Templates(directory=PROJECT_ROOT / "templates")

    def get_quote(db: Session, quote_id: int) -> Quote:
        quote = db.get(Quote, quote_id)
        if quote is None:
            raise HTTPException(404, "报价记录不存在")
        return quote

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return templates.TemplateResponse(request, "index.html", {"provider": app.state.provider})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "ai_provider": app.state.provider}

    @app.post("/api/files/extract")
    async def extract_uploaded_file(file: UploadFile = File(...)):
        try:
            content = await file.read(MAX_FILE_BYTES + 1)
        finally:
            await file.close()
        try:
            return extract_file(file.filename, content)
        except FileImportError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.post("/api/quotes", status_code=201)
    def create_quote(payload: CreateQuote):
        raw = payload.raw_text.strip()
        if not raw:
            raise HTTPException(422, "客户原始需求不能为空")
        empty = QuoteData(items=[QuoteItem()])
        quote = Quote(raw_text=raw, draft_result=empty.model_dump(mode="json"), review_result=review(empty), extraction_history=[], extraction_warnings=[])
        with SessionLocal.begin() as db:
            db.add(quote)
        return serialize_quote(quote)

    @app.get("/api/quotes")
    def list_quotes():
        with SessionLocal() as db:
            quotes = db.scalars(select(Quote).order_by(Quote.id.desc())).all()
            return [{
                "id": quote.id,
                "customer_name": (quote.final_result or quote.draft_result).get("customer_name"),
                "status": quote.status,
                "extraction_status": "failed" if quote.extraction_error else "succeeded" if quote.ai_result else "not_started",
                "calculated_total": quote.review_result.get("calculated_total"),
                "anomaly_count": len(quote.review_result.get("anomalies", [])),
                "created_at": timestamp(quote.created_at),
            } for quote in quotes]

    @app.get("/api/quotes/{quote_id}")
    def read_quote(quote_id: int):
        with SessionLocal() as db:
            return serialize_quote(get_quote(db, quote_id))

    @app.delete("/api/quotes/{quote_id}", status_code=204)
    def delete_quote(quote_id: int):
        with SessionLocal.begin() as db:
            db.delete(get_quote(db, quote_id))

    @app.post("/api/quotes/{quote_id}/extract")
    def extract_quote(quote_id: int, payload: ExtractQuote | None = None):
        replace_draft = payload.replace_draft if payload else False
        with SessionLocal.begin() as db:
            quote = get_quote(db, quote_id)
            if quote.status == "已确认":
                raise HTTPException(409, "已确认记录不可重新识别，请先复制为新草稿")
            if has_manual_changes(quote) and not replace_draft:
                raise HTTPException(409, "草稿已有人工修改；重新识别会覆盖草稿，请先确认覆盖")
            try:
                result = app.state.extractor.extract(quote.raw_text)
                result, evidence_warnings = validate_evidence(result, quote.raw_text)
                if not any((result.customer_name, result.delivery_requirement, result.customer_total_price)) and not any(
                    any((item.product_name, item.specification, item.material, item.quantity, item.unit,
                         item.unit_price, item.customer_total_price, item.surface_treatment)) for item in result.items
                ):
                    raise ExtractionError("模型结果没有可用的原文证据，请重试或人工录入", "no_supported_fields")
                payload = result.model_dump(mode="json")
                quote.ai_result = payload
                quote.draft_result = payload
                quote.review_result = review(result)
                quote.extraction_warnings = evidence_warnings
                quote.extraction_error = None
                quote.extraction_history = [*(quote.extraction_history or []), {
                    "at": timestamp(utcnow()), "provider": app.state.provider, "result": payload,
                    "warnings": evidence_warnings,
                }]
                quote.updated_at = utcnow()
            except ExtractionError as exc:
                quote.extraction_error = str(exc)
                quote.extraction_history = [*(quote.extraction_history or []), {
                    "at": timestamp(utcnow()), "provider": app.state.provider, "error": str(exc),
                    "code": exc.code, "details": exc.details,
                }]
                quote.updated_at = utcnow()
                error = str(exc)
            else:
                error = None
        if error:
            raise HTTPException(502, error)
        return serialize_quote(quote)

    @app.put("/api/quotes/{quote_id}/draft")
    def save_draft(quote_id: int, payload: QuoteData):
        with SessionLocal.begin() as db:
            quote = get_quote(db, quote_id)
            if quote.status == "已确认":
                raise HTTPException(409, "已确认记录不可修改，请先复制为新草稿")
            quote.draft_result = payload.model_dump(mode="json")
            quote.review_result = review(payload)
            quote.updated_at = utcnow()
        return serialize_quote(quote)

    @app.post("/api/quotes/{quote_id}/confirm")
    def confirm_quote(quote_id: int, payload: ConfirmQuote):
        with SessionLocal.begin() as db:
            quote = get_quote(db, quote_id)
            if quote.status == "已确认":
                raise HTTPException(409, "该报价已经确认")
            data = QuoteData.model_validate(quote.draft_result)
            current_review = review(data)
            quote.review_result = current_review
            if current_review["blockers"]:
                raise HTTPException(409, {"message": "存在未解决的关键问题", "blockers": current_review["blockers"]})
            if current_review["warnings"] and not payload.acknowledge_warnings:
                raise HTTPException(409, {"message": "请勾选已知悉缺失提醒", "warnings": current_review["warnings"]})
            quote.final_result = data.model_dump(mode="json")
            quote.confirmed_acknowledge = payload.acknowledge_warnings
            quote.status = "已确认"
            quote.confirmed_at = utcnow()
            quote.updated_at = utcnow()
        return serialize_quote(quote)

    @app.post("/api/quotes/{quote_id}/clone", status_code=201)
    def clone_quote(quote_id: int):
        with SessionLocal.begin() as db:
            original = get_quote(db, quote_id)
            if original.status != "已确认":
                raise HTTPException(409, "只有已确认记录需要复制为新草稿")
            data = original.final_result or original.draft_result
            clone = Quote(
                raw_text=original.raw_text,
                draft_result=data,
                review_result=review(QuoteData.model_validate(data)),
                extraction_history=[],
                extraction_warnings=[],
                source_quote_id=original.id,
            )
            db.add(clone)
        return serialize_quote(clone)

    return app


app = create_app()
