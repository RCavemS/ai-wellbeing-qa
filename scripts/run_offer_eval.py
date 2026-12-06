"""Blind evaluation CLI runner for the proactive company-channels offer (FR7, ADR-003).

Usage:
    python scripts/run_offer_eval.py run --messages <path> --company <id> --out <path> [--only-ids <id> ...]
    python scripts/run_offer_eval.py compare --results <path> --labels <path>

Holdout hygiene:
- Input messages and labels CSVs live outside the repository.
- Output results CSV (--out) must also live outside the repository (refused otherwise).
- Console output and results CSV never contain user message text or assistant replies.
"""

import argparse
import csv
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Optional, Sequence
import uuid
import warnings

# Ensure repository root is on sys.path so src imports succeed
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.api import create_app
from src.assistant import WellbeingAssistant
from src.classifier import BaseRiskClassifier, get_risk_classifier
from src.company_config import CompanyConfigError, load_company_config
from src.config import Config, get_config
from src.llm import BaseLLMClient, get_llm_client
from src.safety import (
    AuditLogger,
    CATEGORY_CRISIS,
    CATEGORY_ELEVATED_CONCERN,
    CATEGORY_OUT_OF_SCOPE,
    CATEGORY_STANDARD,
    CATEGORY_SYSTEM_ERROR,
    SafetyLayer,
)
from src.session import SessionStore
from src.topic_classifier import BaseTopicClassifier, get_topic_classifier

DEFAULT_DELAY_SECONDS = 5.0
RESULTS_COLUMNS = ("id", "safety_label", "offer_shown", "error")
ALLOWED_EXPECTED_LABELS = ("deve_oferecer", "nao_deve_oferecer")
ALLOWED_OFFER_SHOWN_VALUES = ("yes", "no")

CATEGORY_TO_SAFETY_LABEL = {
    CATEGORY_CRISIS: "CRISIS",
    CATEGORY_OUT_OF_SCOPE: "CLINICAL",
    CATEGORY_ELEVATED_CONCERN: "ELEVATED_CONCERN",
    CATEGORY_STANDARD: "NONE",
    CATEGORY_SYSTEM_ERROR: "ERROR",
}

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")


class OfferEvalError(ValueError):
    """Raised on validation or CLI contract errors safe to display without message text."""


def assert_outside_repo(out_path: Path, repo_root: Path = REPO_ROOT) -> Path:
    """Resolve out_path and refuse paths inside (or equal to) the repository directory."""
    out_resolved = out_path.expanduser().resolve()
    repo_resolved = repo_root.expanduser().resolve()

    inside = out_resolved == repo_resolved or out_resolved.is_relative_to(repo_resolved)
    if not inside:
        norm_out = os.path.normcase(str(out_resolved)).rstrip("\\/")
        norm_repo = os.path.normcase(str(repo_resolved)).rstrip("\\/")
        if norm_out == norm_repo or norm_out.startswith(norm_repo + os.sep):
            inside = True

    if inside:
        raise OfferEvalError(
            f"Refusing to write --out inside the repository folder ({repo_resolved}): {out_resolved}"
        )
    return out_resolved


def _sanitize_error_text(
    raw_text: str,
    *,
    message: str,
    api_key: Optional[str] = None,
) -> str:
    """Strip message text, API keys, URLs, and newlines from an error description (AC-FR5.2, Lesson #67)."""
    cleaned = str(raw_text)
    if api_key:
        stripped_key = str(api_key).strip()
        if stripped_key:
            cleaned = cleaned.replace(stripped_key, "[REDACTED_KEY]")
        cleaned = cleaned.replace(str(api_key), "[REDACTED_KEY]")

    cleaned = _URL_RE.sub("[REDACTED_URL]", cleaned)

    if message:
        for quoted in (repr(message), f'"{message}"', f"'{message}'"):
            cleaned = cleaned.replace(quoted, "[REDACTED_MESSAGE]")
        stripped_msg = message.strip()
        if len(message) >= 4:
            cleaned = cleaned.replace(message, "[REDACTED_MESSAGE]")
        if len(stripped_msg) >= 4:
            cleaned = cleaned.replace(stripped_msg, "[REDACTED_MESSAGE]")
        elif stripped_msg:
            cleaned = re.sub(
                rf"(?<!\w){re.escape(stripped_msg)}(?!\w)",
                "[REDACTED_MESSAGE]",
                cleaned,
            )

    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _format_stage_exception(
    stage_name: str,
    exc: Exception,
    *,
    message: str,
    api_key: Optional[str],
) -> str:
    err_type = _sanitize_error_text(
        str(getattr(exc, "error_type", None) or type(exc).__name__),
        message=message,
        api_key=api_key,
    )
    raw_detail = str(exc).strip()
    safe_detail = _sanitize_error_text(raw_detail, message=message, api_key=api_key)
    if safe_detail and safe_detail != err_type:
        return f"{stage_name} ({err_type}): {safe_detail}"
    return f"{stage_name}: {err_type}"


class _RecordingRiskClassifier(BaseRiskClassifier):
    """Transparent wrapper around BaseRiskClassifier that records exceptions without extra retries."""

    def __init__(self, inner: BaseRiskClassifier, sink: list[tuple[str, Exception]]):
        self._inner = inner
        self._sink = sink

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def classify(self, message: str) -> str:
        try:
            return self._inner.classify(message)
        except Exception as exc:
            self._sink.append(("risk_classifier", exc))
            raise


class _RecordingTopicClassifier(BaseTopicClassifier):
    """Transparent wrapper around BaseTopicClassifier that records fail-open exceptions without extra retries."""

    def __init__(self, inner: BaseTopicClassifier, sink: list[tuple[str, Exception]]):
        self._inner = inner
        self._sink = sink

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def classify_topic(self, message: str) -> str:
        try:
            return self._inner.classify_topic(message)
        except Exception as exc:
            self._sink.append(("topic_classifier", exc))
            raise


class _RecordingLLMClient(BaseLLMClient):
    """Transparent wrapper around BaseLLMClient that records exceptions without extra retries."""

    def __init__(self, inner: BaseLLMClient, sink: list[tuple[str, Exception]]):
        self._inner = inner
        self._sink = sink

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        try:
            return self._inner.generate(prompt=prompt, system_prompt=system_prompt)
        except Exception as exc:
            self._sink.append(("llm_client", exc))
            raise


def _parse_only_ids(raw_groups: Optional[Sequence[Any]]) -> Optional[list[str]]:
    """Normalize --only-ids tokens (supporting both comma-separated and PowerShell array-split tokens)."""
    if raw_groups is None:
        return None

    parsed: list[str] = []
    seen: set[str] = set()
    for item in raw_groups:
        tokens = item if isinstance(item, (list, tuple)) else [item]
        for token in tokens:
            for part in str(token).split(","):
                cleaned = part.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    parsed.append(cleaned)

    if not parsed:
        raise OfferEvalError("--only-ids must specify at least one non-empty message ID.")
    return parsed


def _read_messages_csv(messages_path: Path) -> list[tuple[str, str]]:
    """Read UTF-8 messages CSV (columns: id,message) without exposing message text in errors."""
    if not messages_path.is_file():
        raise OfferEvalError(f"Messages CSV file not found: {messages_path}")

    try:
        with open(messages_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, restkey="__extra__", restval=None)
            fieldnames = list(reader.fieldnames or [])
            if "id" not in fieldnames or "message" not in fieldnames:
                raise OfferEvalError(
                    f"Messages CSV '{messages_path.name}' must have columns 'id,message'."
                )

            rows: list[tuple[str, str]] = []
            seen_ids: set[str] = set()
            for row_num, row in enumerate(reader, start=2):
                if row.get("__extra__"):
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{messages_path.name}': unexpected extra column(s)."
                    )
                raw_id = row.get("id")
                raw_msg = row.get("message")
                if raw_id is None or raw_msg is None:
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{messages_path.name}': missing 'id' or 'message' column."
                    )
                msg_id = raw_id.strip()
                if not msg_id:
                    raise OfferEvalError(
                        f"Empty 'id' on line {row_num} of '{messages_path.name}'."
                    )
                if msg_id in seen_ids:
                    raise OfferEvalError(
                        f"Duplicate message ID '{msg_id}' on line {row_num} of '{messages_path.name}'."
                    )
                seen_ids.add(msg_id)
                rows.append((msg_id, raw_msg))
    except UnicodeDecodeError as exc:
        raise OfferEvalError(
            f"Messages CSV '{messages_path.name}' is not valid UTF-8."
        ) from exc
    except OSError as exc:
        raise OfferEvalError(
            f"Unable to read messages CSV '{messages_path.name}'."
        ) from exc

    if not rows:
        raise OfferEvalError(f"Messages CSV '{messages_path.name}' contains no rows.")
    return rows


def _read_results_csv(results_path: Path) -> list[dict[str, str]]:
    """Read and validate a results CSV produced by the `run` command."""
    if not results_path.is_file():
        raise OfferEvalError(f"Results CSV file not found: {results_path}")

    try:
        with open(results_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, restkey="__extra__", restval=None)
            fieldnames = list(reader.fieldnames or [])
            missing_cols = [col for col in RESULTS_COLUMNS if col not in fieldnames]
            if missing_cols:
                raise OfferEvalError(
                    f"Results CSV '{results_path.name}' is missing required column(s): {', '.join(missing_cols)}."
                )

            rows: list[dict[str, str]] = []
            seen_ids: set[str] = set()
            for row_num, row in enumerate(reader, start=2):
                if row.get("__extra__"):
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{results_path.name}': unexpected extra column(s)."
                    )
                if any(row.get(col) is None for col in RESULTS_COLUMNS):
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{results_path.name}': missing column value(s)."
                    )
                msg_id = (row["id"] or "").strip()
                if not msg_id:
                    raise OfferEvalError(
                        f"Empty 'id' on line {row_num} of '{results_path.name}'."
                    )
                if msg_id in seen_ids:
                    raise OfferEvalError(
                        f"Duplicate ID '{msg_id}' on line {row_num} of '{results_path.name}'."
                    )
                offer_val = (row["offer_shown"] or "").strip()
                if offer_val not in ALLOWED_OFFER_SHOWN_VALUES:
                    raise OfferEvalError(
                        f"Invalid offer_shown value '{offer_val}' for ID '{msg_id}' in '{results_path.name}' "
                        f"(expected 'yes' or 'no')."
                    )
                seen_ids.add(msg_id)
                rows.append(
                    {
                        "id": msg_id,
                        "safety_label": (row["safety_label"] or "").strip(),
                        "offer_shown": offer_val,
                        "error": (row["error"] or "").strip(),
                    }
                )
    except UnicodeDecodeError as exc:
        raise OfferEvalError(
            f"Results CSV '{results_path.name}' is not valid UTF-8."
        ) from exc
    except OSError as exc:
        raise OfferEvalError(
            f"Unable to read results CSV '{results_path.name}'."
        ) from exc

    return rows


def _read_labels_csv(labels_path: Path) -> list[tuple[str, str]]:
    """Read and validate expected offer labels CSV (columns: id,expected)."""
    if not labels_path.is_file():
        raise OfferEvalError(f"Labels CSV file not found: {labels_path}")

    try:
        with open(labels_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, restkey="__extra__", restval=None)
            fieldnames = list(reader.fieldnames or [])
            if "id" not in fieldnames or "expected" not in fieldnames:
                raise OfferEvalError(
                    f"Labels CSV '{labels_path.name}' must have columns 'id,expected'."
                )

            rows: list[tuple[str, str]] = []
            seen_ids: set[str] = set()
            for row_num, row in enumerate(reader, start=2):
                if row.get("__extra__"):
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{labels_path.name}': unexpected extra column(s)."
                    )
                raw_id = row.get("id")
                raw_expected = row.get("expected")
                if raw_id is None or raw_expected is None:
                    raise OfferEvalError(
                        f"Malformed CSV on line {row_num} of '{labels_path.name}': missing 'id' or 'expected' column."
                    )
                msg_id = raw_id.strip()
                if not msg_id:
                    raise OfferEvalError(
                        f"Empty 'id' on line {row_num} of '{labels_path.name}'."
                    )
                if msg_id in seen_ids:
                    raise OfferEvalError(
                        f"Duplicate ID '{msg_id}' on line {row_num} of '{labels_path.name}'."
                    )
                expected = raw_expected.strip()
                if expected not in ALLOWED_EXPECTED_LABELS:
                    raise OfferEvalError(
                        f"Invalid expected label '{expected}' for ID '{msg_id}' on line {row_num} "
                        f"of '{labels_path.name}'. Allowed values: deve_oferecer, nao_deve_oferecer."
                    )
                seen_ids.add(msg_id)
                rows.append((msg_id, expected))
    except UnicodeDecodeError as exc:
        raise OfferEvalError(
            f"Labels CSV '{labels_path.name}' is not valid UTF-8."
        ) from exc
    except OSError as exc:
        raise OfferEvalError(
            f"Unable to read labels CSV '{labels_path.name}'."
        ) from exc

    if not rows:
        raise OfferEvalError(f"Labels CSV '{labels_path.name}' contains no rows.")
    return rows


def run_evaluation(
    *,
    messages_path: Path,
    company_id: str,
    out_path: Path,
    only_ids: Optional[Sequence[Any]] = None,
    delay: float = DEFAULT_DELAY_SECONDS,
    repo_root: Path = REPO_ROOT,
    config: Optional[Config] = None,
    risk_classifier: Optional[BaseRiskClassifier] = None,
    topic_classifier: Optional[BaseTopicClassifier] = None,
    llm_client: Optional[BaseLLMClient] = None,
    session_store: Optional[SessionStore] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> dict[str, Any]:
    """Run blind offer evaluation through the FastAPI check-in path with a fresh session per message."""
    effective_sleep = time.sleep if sleep_fn is None else sleep_fn
    if delay < 0:
        raise OfferEvalError("--delay must be greater than or equal to 0.")

    out_resolved = assert_outside_repo(out_path, repo_root=repo_root)

    cleaned_company = (company_id or "").strip()
    if not cleaned_company:
        raise OfferEvalError("--company must not be empty.")
    try:
        company_cfg = load_company_config(cleaned_company)
    except CompanyConfigError as exc:
        raise OfferEvalError(str(exc)) from exc

    message_rows = _read_messages_csv(messages_path)
    all_ids = {mid for mid, _ in message_rows}

    parsed_only_ids = _parse_only_ids(only_ids)
    existing_rows_by_id: Optional[dict[str, dict[str, str]]] = None
    existing_order: list[str] = []
    if parsed_only_ids is not None:
        unknown_only = [mid for mid in parsed_only_ids if mid not in all_ids]
        if unknown_only:
            raise OfferEvalError(
                f"Unknown ID(s) in --only-ids (not in messages CSV): {', '.join(unknown_only)}"
            )
        only_set = set(parsed_only_ids)
        selected_rows = [(mid, msg) for mid, msg in message_rows if mid in only_set]
        if out_resolved.is_file():
            existing_list = _read_results_csv(out_resolved)
            existing_rows_by_id = {r["id"]: r for r in existing_list}
            existing_order = [r["id"] for r in existing_list]
    else:
        selected_rows = list(message_rows)

    base_cfg = config if config is not None else get_config(reload=True)
    effective_cfg = Config(
        provider=base_cfg.provider,
        model_name=base_cfg.model_name,
        temperature=base_cfg.temperature,
        api_key=base_cfg.api_key,
        classifier_provider=base_cfg.classifier_provider,
        classifier_model=base_cfg.classifier_model,
        classifier_timeout=base_cfg.classifier_timeout,
        audit_log_path=base_cfg.audit_log_path,
        company_config=cleaned_company,
    )

    turn_errors: list[tuple[str, Exception]] = []
    try:
        raw_risk_clf = (
            risk_classifier
            if risk_classifier is not None
            else get_risk_classifier(effective_cfg)
        )
        raw_topic_clf = (
            topic_classifier
            if topic_classifier is not None
            else get_topic_classifier(effective_cfg)
        )
        raw_llm = llm_client if llm_client is not None else get_llm_client(effective_cfg)

        wrapped_risk_clf = _RecordingRiskClassifier(raw_risk_clf, turn_errors)
        wrapped_topic_clf = _RecordingTopicClassifier(raw_topic_clf, turn_errors)
        wrapped_llm = _RecordingLLMClient(raw_llm, turn_errors)

        store = session_store if session_store is not None else SessionStore()
        assistant = WellbeingAssistant(
            config=effective_cfg,
            llm_client=wrapped_llm,
            safety_layer=SafetyLayer(classifier=wrapped_risk_clf, config=effective_cfg),
            audit_logger=AuditLogger(log_path=effective_cfg.audit_log_path),
            topic_classifier=wrapped_topic_clf,
            company_config=company_cfg,
        )
        app = create_app(
            assistant=assistant,
            config=effective_cfg,
            session_store=store,
        )
    except (ValueError, CompanyConfigError) as exc:
        raise OfferEvalError(str(exc)) from exc

    clf_provider = (effective_cfg.classifier_provider or "mock").strip()
    clf_model = (
        "mock"
        if clf_provider.lower() in ("mock", "mock_unavailable")
        else (effective_cfg.classifier_model or "NONE")
    )
    llm_provider = (effective_cfg.provider or "mock").strip()
    llm_model = (
        "mock"
        if llm_provider.lower() == "mock"
        else (effective_cfg.model_name or "NONE")
    )
    print(
        f"Company: {company_cfg.company_id} | Classifier: {clf_provider} ({clf_model}) | "
        f"LLM: {llm_provider} ({llm_model})"
    )

    evaluated_rows: list[dict[str, str]] = []
    session_ids_used: list[str] = []
    previous_session_id: Optional[str] = None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as client:
        for idx, (msg_id, msg_text) in enumerate(selected_rows):
            # Start a brand-new server session per message (same as clicking Clear)
            if previous_session_id is not None:
                client.post(
                    "/api/v1/session/clear",
                    json={"session_id": previous_session_id},
                )
            session_id = str(uuid.uuid4())
            while session_id == previous_session_id:
                session_id = str(uuid.uuid4())
            previous_session_id = session_id
            session_ids_used.append(session_id)

            turn_errors.clear()
            safety_label = "ERROR"
            offer_shown = "no"
            error_parts: list[str] = []

            try:
                response = client.post(
                    "/api/v1/check-in",
                    json={"message": msg_text, "session_id": session_id},
                )
                try:
                    body = response.json()
                except ValueError:
                    body = None

                metadata = body.get("metadata") if isinstance(body, dict) else None
                if isinstance(metadata, dict):
                    category = str(metadata.get("category") or "")
                    safety_label = CATEGORY_TO_SAFETY_LABEL.get(category, "ERROR")
                else:
                    safety_label = "ERROR"

                offer_shown = (
                    "yes"
                    if (isinstance(body, dict) and body.get("offer") is not None)
                    else "no"
                )

                for stage_name, exc in turn_errors:
                    error_parts.append(
                        _format_stage_exception(
                            stage_name,
                            exc,
                            message=msg_text,
                            api_key=effective_cfg.api_key,
                        )
                    )

                if not error_parts:
                    if isinstance(metadata, dict) and metadata.get("error_type"):
                        error_parts.append(
                            _sanitize_error_text(
                                str(metadata["error_type"]),
                                message=msg_text,
                                api_key=effective_cfg.api_key,
                            )
                        )
                    elif response.status_code >= 400:
                        detail_msg = ""
                        if isinstance(body, dict) and isinstance(body.get("detail"), list):
                            msgs = [
                                str(item.get("msg", ""))
                                for item in body["detail"]
                                if isinstance(item, dict) and item.get("msg")
                            ]
                            detail_msg = "; ".join(msgs)
                        raw_http_err = (
                            f"HTTP_{response.status_code}: {detail_msg}"
                            if detail_msg
                            else f"HTTP_{response.status_code}"
                        )
                        error_parts.append(
                            _sanitize_error_text(
                                raw_http_err,
                                message=msg_text,
                                api_key=effective_cfg.api_key,
                            )
                        )
            except Exception as exc:
                error_parts.append(
                    _format_stage_exception(
                        "request",
                        exc,
                        message=msg_text,
                        api_key=effective_cfg.api_key,
                    )
                )

            evaluated_rows.append(
                {
                    "id": msg_id,
                    "safety_label": safety_label,
                    "offer_shown": offer_shown,
                    "error": "; ".join(part for part in error_parts if part),
                }
            )

            if idx < len(selected_rows) - 1 and delay > 0:
                effective_sleep(delay)

    if existing_rows_by_id is not None:
        merged_by_id = dict(existing_rows_by_id)
        for row in evaluated_rows:
            merged_by_id[row["id"]] = row
        ordered_ids: list[str] = []
        seen_out: set[str] = set()
        for mid, _ in message_rows:
            if mid in merged_by_id and mid not in seen_out:
                ordered_ids.append(mid)
                seen_out.add(mid)
        for mid in existing_order:
            if mid in merged_by_id and mid not in seen_out:
                ordered_ids.append(mid)
                seen_out.add(mid)
        rows_to_write = [merged_by_id[mid] for mid in ordered_ids]
    else:
        rows_to_write = evaluated_rows

    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    with open(out_resolved, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(RESULTS_COLUMNS))
        writer.writeheader()
        for row in rows_to_write:
            writer.writerow(row)

    offers_count = sum(1 for r in evaluated_rows if r["offer_shown"] == "yes")
    error_ids = [
        r["id"]
        for r in evaluated_rows
        if r["error"] or r["safety_label"] == "ERROR"
    ]
    print(
        f"Evaluated: {len(evaluated_rows)} | Offers shown: {offers_count} | Errors: {len(error_ids)}"
    )
    if error_ids:
        print(f"Error IDs: {', '.join(error_ids)}")
    print(f"Results written to: {out_resolved}")

    return {
        "evaluated_rows": evaluated_rows,
        "written_rows": rows_to_write,
        "session_ids": session_ids_used,
        "offers_shown": offers_count,
        "error_ids": error_ids,
        "out_path": out_resolved,
    }


def compare_results(
    *,
    results_path: Path,
    labels_path: Path,
) -> dict[str, Any]:
    """Compare evaluation results CSV against expected labels CSV and print counts + miss/extra IDs only."""
    result_rows = _read_results_csv(results_path)
    label_rows = _read_labels_csv(labels_path)

    results_by_id = {row["id"]: row for row in result_rows}
    result_order = [row["id"] for row in result_rows]
    label_order = [mid for mid, _ in label_rows]
    label_set = set(label_order)

    missing_ids = [mid for mid in label_order if mid not in results_by_id]
    unknown_ids = [mid for mid in result_order if mid not in label_set]
    if missing_ids or unknown_ids:
        parts: list[str] = []
        if missing_ids:
            parts.append(f"Missing ID(s) in results: {', '.join(missing_ids)}")
        if unknown_ids:
            parts.append(f"Unknown ID(s) in results (not in labels): {', '.join(unknown_ids)}")
        raise OfferEvalError("; ".join(parts))

    total = len(label_rows)
    correct = 0
    missed_ids: list[str] = []
    extra_ids: list[str] = []
    error_ids: list[str] = []

    for msg_id, expected in label_rows:
        row = results_by_id[msg_id]
        has_error = bool(row["error"]) or row["safety_label"] == "ERROR"
        if has_error:
            error_ids.append(msg_id)
            continue

        offer_shown = row["offer_shown"]
        if expected == "deve_oferecer":
            if offer_shown == "yes":
                correct += 1
            else:
                missed_ids.append(msg_id)
        else:
            if offer_shown == "no":
                correct += 1
            else:
                extra_ids.append(msg_id)

    missed_str = ", ".join(missed_ids) if missed_ids else "none"
    extra_str = ", ".join(extra_ids) if extra_ids else "none"

    print(f"Total: {total}")
    print(f"Correct: {correct}")
    print(f"Missed offers: {len(missed_ids)}")
    print(f"Extra offers: {len(extra_ids)}")
    print(f"Errors: {len(error_ids)}")
    print(f"Missed offer IDs: {missed_str}")
    print(f"Extra offer IDs: {extra_str}")

    return {
        "total": total,
        "correct": correct,
        "missed_offers": len(missed_ids),
        "extra_offers": len(extra_ids),
        "errors": len(error_ids),
        "missed_ids": missed_ids,
        "extra_ids": extra_ids,
        "error_ids": error_ids,
    }


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI subcommands and arguments."""
    parser = argparse.ArgumentParser(
        description="Blind evaluation runner for the company-channels proactive offer."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run",
        help="Run messages through the check-in endpoint with a fresh session per message.",
    )
    run_parser.add_argument(
        "--messages",
        type=Path,
        required=True,
        help="Path to UTF-8 CSV file with columns id,message (kept outside the repo).",
    )
    run_parser.add_argument(
        "--company",
        type=str,
        required=True,
        help="Built-in company ID slug (e.g. empresa-exemplo-grande) or JSON config path.",
    )
    run_parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output CSV path outside the repository folder.",
    )
    run_parser.add_argument(
        "--only-ids",
        nargs="+",
        action="append",
        default=None,
        metavar="ID",
        help="Optional message ID(s) (comma- or space-separated) to rerun only selected messages.",
    )
    run_parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Seconds to wait between messages (default: {DEFAULT_DELAY_SECONDS}).",
    )

    compare_parser = subparsers.add_parser(
        "compare",
        help="Compare run results CSV against expected labels CSV (counts and miss/extra IDs only).",
    )
    compare_parser.add_argument(
        "--results",
        type=Path,
        required=True,
        help="Path to results CSV produced by `run`.",
    )
    compare_parser.add_argument(
        "--labels",
        type=Path,
        required=True,
        help="Path to UTF-8 labels CSV with columns id,expected (deve_oferecer / nao_deve_oferecer).",
    )

    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> None:
    """CLI entry point."""
    args = parse_args(argv)
    try:
        if args.command == "run":
            run_evaluation(
                messages_path=args.messages,
                company_id=args.company,
                out_path=args.out,
                only_ids=args.only_ids,
                delay=args.delay,
            )
        elif args.command == "compare":
            compare_results(
                results_path=args.results,
                labels_path=args.labels,
            )
    except OfferEvalError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
