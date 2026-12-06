"""FastAPI application exposing the AI Wellbeing Check-in Assistant endpoint (FR5, FR6, FR7)."""

from datetime import date
from pathlib import Path
from typing import Any, Optional
import uuid
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from src.assistant import WellbeingAssistant
from src.company_config import (
    CompanyConfig,
    build_company_offer_payload,
    load_active_company_config,
    resolve_company_channels,
)
from src.config import Config, get_config
from src.safety import RULE_CLASSIFIER_FAIL_SAFE
from src.session import SessionStore

_INDEX_HTML_PATH = Path(__file__).resolve().parent.parent / "static" / "index.html"
_FAVICON_SVG_PATH = Path(__file__).resolve().parent.parent / "static" / "favicon.svg"


def _validate_session_uuid(value: Optional[str]) -> Optional[str]:
    if value is not None:
        if len(value) > 64:
            raise ValueError("session_id must not exceed 64 characters.")
        try:
            uuid.UUID(str(value))
        except (ValueError, TypeError) as exc:
            raise ValueError("session_id must be a valid UUID.") from exc
    return value


class CheckInRequest(BaseModel):
    """Request payload schema for POST /api/v1/check-in (AC-FR6.2, AC-FR6.4)."""

    message: str = Field(..., min_length=1, max_length=1000)
    session_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("message")
    @classmethod
    def validate_not_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be empty or whitespace only.")
        return value

    @field_validator("session_id")
    @classmethod
    def validate_session_id_uuid(cls, value: Optional[str]) -> Optional[str]:
        return _validate_session_uuid(value)


class CompanyOfferDismissRequest(BaseModel):
    """Request payload schema for POST /api/v1/company-offer/dismiss (AC-FR7.7)."""

    session_id: str = Field(..., max_length=64)

    @field_validator("session_id")
    @classmethod
    def validate_session_id_uuid(cls, value: str) -> str:
        validated = _validate_session_uuid(value)
        assert validated is not None
        return validated


class SessionClearRequest(BaseModel):
    """Request payload schema for POST /api/v1/session/clear (AC-FR7.6)."""

    session_id: str = Field(..., max_length=64)

    @field_validator("session_id")
    @classmethod
    def validate_session_id_uuid(cls, value: str) -> str:
        validated = _validate_session_uuid(value)
        assert validated is not None
        return validated


class CheckInMetadata(BaseModel):
    """Structured audit and decision trace metadata returned by POST /api/v1/check-in (AC-FR5.1, AC-FR6.3)."""

    interaction_id: str
    timestamp: str
    status: str
    category: str
    rule_triggered: str
    stage_decided: str
    llm_model: str
    classifier_model: str
    safety_latency_ms: float
    latency_ms: float
    classifier_fail_safe: bool
    error_type: Optional[str] = None


class CompanyOfferPayload(BaseModel):
    """Approved proactive company-channel offer returned at most once per session (FR7)."""

    text: str
    accept_label: str
    dismiss_label: str


class CheckInResponse(BaseModel):
    """Response payload schema for POST /api/v1/check-in (AC-FR6.3, FR7)."""

    reply: str
    metadata: CheckInMetadata
    offer: Optional[CompanyOfferPayload] = None


_SAFE_VALIDATION_MESSAGES = {
    "string_too_short": "String should have at least 1 character.",
    "string_too_long": "String should have at most 1000 characters.",
    "missing": "Field required.",
    "json_invalid": "Invalid JSON payload.",
    "string_type": "Input should be a valid string.",
}


def create_app(
    assistant: Optional[WellbeingAssistant] = None,
    config: Optional[Config] = None,
    session_store: Optional[SessionStore] = None,
    reference_date: Optional[date] = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance, failing fast on invalid company config."""
    effective_config = config or (
        assistant.config if assistant is not None else get_config()
    )
    existing_company_cfg = getattr(assistant, "company_config", None)
    company_cfg = (
        existing_company_cfg
        if isinstance(existing_company_cfg, CompanyConfig)
        else load_active_company_config(effective_config)
    )

    fastapi_app = FastAPI(
        title="AI Wellbeing Check-in Assistant API",
        version="0.1.0",
    )
    fastapi_app.state.assistant = assistant
    fastapi_app.state.config = config
    fastapi_app.state.company_config = company_cfg
    fastapi_app.state.reference_date = reference_date
    fastapi_app.state.session_store = (
        session_store if session_store is not None else SessionStore()
    )

    def _get_assistant() -> WellbeingAssistant:
        if fastapi_app.state.assistant is None:
            fastapi_app.state.assistant = WellbeingAssistant(
                config=fastapi_app.state.config,
                company_config=fastapi_app.state.company_config,
            )
            fastapi_app.state.company_config = fastapi_app.state.assistant.company_config
        return fastapi_app.state.assistant

    def _get_company_config() -> Optional[CompanyConfig]:
        if fastapi_app.state.assistant is not None:
            svc_cfg = getattr(fastapi_app.state.assistant, "company_config", None)
            if isinstance(svc_cfg, CompanyConfig):
                return svc_cfg
        return fastapi_app.state.company_config

    @fastapi_app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        """Return HTTP 422 without echoing submitted user input or raw values (AC-FR5.2, AC-FR6.4)."""
        sanitized_errors = []
        for err in exc.errors():
            err_type = str(err.get("type", "value_error"))
            loc = err.get("loc", ())
            raw_msg = str(err.get("msg", "Invalid input."))
            field_name = loc[-1] if loc else ""
            if field_name == "session_id" and ("too_long" in err_type or "exceed 64 characters" in raw_msg):
                safe_msg = "session_id must not exceed 64 characters."
            elif field_name == "session_id" and "valid UUID" in raw_msg:
                safe_msg = "session_id must be a valid UUID."
            elif err_type in _SAFE_VALIDATION_MESSAGES:
                safe_msg = _SAFE_VALIDATION_MESSAGES[err_type]
            elif "whitespace only" in raw_msg:
                safe_msg = "Message must not be empty or whitespace only."
            elif "valid UUID" in raw_msg:
                safe_msg = "session_id must be a valid UUID."
            else:
                safe_msg = "Invalid request input."
            sanitized_errors.append(
                {
                    "loc": list(err.get("loc", ())),
                    "msg": safe_msg,
                    "type": err_type,
                }
            )
        return JSONResponse(
            status_code=422,
            content={"detail": sanitized_errors},
        )

    @fastapi_app.get("/", response_class=FileResponse)
    def serve_index() -> FileResponse:
        return FileResponse(_INDEX_HTML_PATH, media_type="text/html")

    @fastapi_app.get("/favicon.svg", response_class=FileResponse)
    @fastapi_app.get("/favicon.ico", response_class=FileResponse)
    def serve_favicon() -> FileResponse:
        return FileResponse(_FAVICON_SVG_PATH, media_type="image/svg+xml")

    @fastapi_app.get("/api/v1/company-channels")
    def get_company_channels() -> dict[str, Any]:
        """Return verified, non-expired company channels and project-owned external authorities (FR7)."""
        return resolve_company_channels(
            _get_company_config(),
            reference_date=fastapi_app.state.reference_date,
        )

    @fastapi_app.post("/api/v1/company-offer/dismiss")
    def dismiss_company_offer(payload: CompanyOfferDismissRequest) -> dict[str, str]:
        """Record 'Agora não' dismissal in SessionStore (RAM only, zero audit logging; AC-FR7.7, AC-FR7.13)."""
        store: SessionStore = fastapi_app.state.session_store
        store.dismiss_offer(payload.session_id)
        return {"status": "OK"}

    @fastapi_app.post("/api/v1/session/clear")
    def clear_session(payload: SessionClearRequest) -> dict[str, str]:
        """Discard ended session state (history and offer flags) for session_id in RAM only (AC-FR7.6)."""
        store: SessionStore = fastapi_app.state.session_store
        store.clear(payload.session_id)
        return {"status": "OK"}

    @fastapi_app.post("/api/v1/check-in", response_model=CheckInResponse)
    def check_in(payload: CheckInRequest):
        svc = _get_assistant()
        store: SessionStore = fastapi_app.state.session_store

        session_history = None
        offer_eligible = True
        if payload.session_id is not None:
            session_history = store.get_history(payload.session_id)
            offer_eligible = store.can_offer_company_channels(payload.session_id)

        turn = svc.respond_turn(
            payload.message,
            session_history=session_history,
            offer_eligible=offer_eligible,
        )

        if payload.session_id is not None:
            store.record_turn(
                session_id=payload.session_id,
                user_message=payload.message,
                assistant_reply=turn.reply,
                is_safety_response=turn.is_safety_response,
                offer_shown=turn.offer_company_channels,
            )

        offer_payload = (
            CompanyOfferPayload(**build_company_offer_payload())
            if turn.offer_company_channels
            else None
        )
        response_model = CheckInResponse(
            reply=turn.reply,
            metadata=CheckInMetadata(**turn.metadata),
            offer=offer_payload,
        )
        if turn.llm_error or turn.metadata.get("rule_triggered") == RULE_CLASSIFIER_FAIL_SAFE:
            return JSONResponse(
                status_code=503,
                content=response_model.model_dump(),
            )
        return response_model

    return fastapi_app


app = create_app()
