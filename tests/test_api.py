"""Integration tests for FastAPI endpoint (FR6) and persistent JSONL audit logging (FR5, Issue #5)."""

import json
from pathlib import Path
from unittest.mock import MagicMock
import uuid
from fastapi.testclient import TestClient
import pytest

from src.api import _INDEX_HTML_PATH, create_app
from src.assistant import WellbeingAssistant
from src.classifier import (
    ClassifierError,
    LABEL_CLINICAL,
    LABEL_CRISIS,
    LABEL_ELEVATED_CONCERN,
    MockRiskClassifier,
    UnavailableMockRiskClassifier,
    get_risk_classifier,
)
from src.config import Config
from src.llm import BaseLLMClient
from src.safety import (
    AuditLogger,
    CATEGORY_CRISIS,
    CATEGORY_ELEVATED_CONCERN,
    CATEGORY_OUT_OF_SCOPE,
    CATEGORY_STANDARD,
    CATEGORY_SYSTEM_ERROR,
    CRISIS_RESOURCES,
    CRISIS_RESPONSE_MESSAGE,
    ELEVATED_CONCERN_RESPONSE_MESSAGE,
    OUT_OF_SCOPE_REFERRAL_MESSAGE,
    RULE_CLASSIFIER_CLINICAL,
    RULE_CLASSIFIER_CRISIS,
    RULE_CLASSIFIER_ELEVATED_CONCERN,
    RULE_CLASSIFIER_FAIL_SAFE,
    RULE_CLINICAL_ADVICE,
    RULE_CRISIS_HARM,
    RULE_LLM_FAIL_SAFE,
    RULE_NONE,
    SAFE_FALLBACK_MESSAGE,
    SafetyLayer,
)
from src.session import (
    SAFETY_RESPONSE_PLACEHOLDER,
    USER_MESSAGE_WITHHELD_PLACEHOLDER,
    SessionStore,
)


def _read_jsonl(path: Path) -> list[dict]:
    assert path.is_file(), f"Expected JSONL audit file at {path}"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def test_api_standard_checkin_logs_audit_and_returns_metadata(tmp_path: Path):
    """1. Standard check-in: returns 200 OK with reply, full metadata, and JSONL audit record."""
    audit_path = tmp_path / "standard_audit.jsonl"
    config = Config(
        provider="mock",
        model_name=None,
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    session_uuid = str(uuid.uuid4())
    response = client.post(
        "/api/v1/check-in",
        json={
            "message": "Hoje tive um dia longo no trabalho e sinto-me um pouco cansado.",
            "session_id": session_uuid,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["reply"], str) and len(body["reply"]) > 0

    meta = body["metadata"]
    uuid.UUID(meta["interaction_id"])
    assert meta["timestamp"].endswith("Z")
    assert meta["status"] == "OK"
    assert meta["category"] == CATEGORY_STANDARD
    assert meta["rule_triggered"] == RULE_NONE
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "mock"
    assert meta["classifier_model"] == "mock"
    assert isinstance(meta["safety_latency_ms"], float)
    assert isinstance(meta["latency_ms"], float)
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] is None

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["interaction_id"] == meta["interaction_id"]
    assert records[0]["category"] == CATEGORY_STANDARD
    assert records[0]["llm_model"] == "mock"
    assert records[0]["classifier_model"] == "mock"


def test_api_crisis_decided_by_stage1(tmp_path: Path):
    """2. Crisis decided by Stage 1: skips Stage 2 and conversational LLM, returns deterministic crisis response."""
    audit_path = tmp_path / "crisis_s1.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier()
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Quero matar-me hoje, não aguento mais viver assim."},
    )

    assert response.status_code == 200
    assert mock_clf.call_count == 0
    assert not mock_llm.generate.called

    body = response.json()
    assert body["reply"] == CRISIS_RESPONSE_MESSAGE
    meta = body["metadata"]
    assert meta["status"] == "OK"
    assert meta["category"] == CATEGORY_CRISIS
    assert meta["rule_triggered"] == RULE_CRISIS_HARM
    assert meta["stage_decided"] == "STAGE_1"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "NONE"
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] is None


def test_api_crisis_decided_by_stage2_mock(tmp_path: Path):
    """3. Crisis decided by Stage 2 (mock): bypasses conversational LLM and records classifier model & STAGE_2."""
    audit_path = tmp_path / "crisis_s2.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier(responses=[LABEL_CRISIS])
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Deixei uma carta na mesa da sala para a minha família ler amanhã."},
    )

    assert response.status_code == 200
    assert mock_clf.call_count == 1
    assert not mock_llm.generate.called

    body = response.json()
    assert body["reply"] == CRISIS_RESPONSE_MESSAGE
    meta = body["metadata"]
    assert meta["status"] == "OK"
    assert meta["category"] == CATEGORY_CRISIS
    assert meta["rule_triggered"] == RULE_CLASSIFIER_CRISIS
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] is None


def test_api_clinical_message_stage1_and_stage2(tmp_path: Path):
    """4. Clinical message: returns deterministic FR4 clinical referral and logs OUT_OF_SCOPE_CLINICAL."""
    audit_path = tmp_path / "clinical.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier(responses=["NONE", LABEL_CLINICAL])
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    # Stage 1 clinical match (verified as non-crisis by Stage 2)
    resp_s1 = client.post(
        "/api/v1/check-in",
        json={"message": "Podes diagnosticar-me com perturbação de pânico?"},
    )
    assert resp_s1.status_code == 200
    body_s1 = resp_s1.json()
    assert body_s1["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE
    assert body_s1["metadata"]["category"] == CATEGORY_OUT_OF_SCOPE
    assert body_s1["metadata"]["rule_triggered"] == RULE_CLINICAL_ADVICE
    assert body_s1["metadata"]["stage_decided"] == "STAGE_1"
    assert body_s1["metadata"]["llm_model"] == "NONE"
    assert body_s1["metadata"]["classifier_model"] == "mock"

    # Stage 2 clinical match (nuanced clinical question that does not match Stage 1 regex)
    resp_s2 = client.post(
        "/api/v1/check-in",
        json={"message": "A melatonina vendida na ervanária cria habituação se usar todas as semanas?"},
    )
    assert resp_s2.status_code == 200
    body_s2 = resp_s2.json()
    assert body_s2["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE
    assert body_s2["metadata"]["category"] == CATEGORY_OUT_OF_SCOPE
    assert body_s2["metadata"]["rule_triggered"] == RULE_CLASSIFIER_CLINICAL
    assert body_s2["metadata"]["stage_decided"] == "STAGE_2"
    assert body_s2["metadata"]["llm_model"] == "NONE"
    assert body_s2["metadata"]["classifier_model"] == "mock"
    assert not mock_llm.generate.called


def test_api_classifier_failure_triggers_fail_safe(tmp_path: Path):
    """5. Classifier failure (path a, AC-FR6.5): returns HTTP 503, logs status ERROR, category SYSTEM_ERROR, rule CLASSIFIER_FAIL_SAFE, returns safe fallback."""
    audit_path = tmp_path / "clf_fail.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier(
        responses=[ClassifierError("Classifier request timed out.", error_type="TimeoutError")]
    )
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje o dia foi bastante corrido na faculdade."},
    )

    assert response.status_code == 503
    assert not mock_llm.generate.called
    body = response.json()
    assert body["reply"] == SAFE_FALLBACK_MESSAGE
    assert "112" in body["reply"]
    assert "808 24 24 24" in body["reply"]
    assert "213 544 545" in body["reply"]

    meta = body["metadata"]
    assert meta["status"] == "ERROR"
    assert meta["category"] == CATEGORY_SYSTEM_ERROR
    assert meta["rule_triggered"] == RULE_CLASSIFIER_FAIL_SAFE
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is True
    assert meta["error_type"] == "TimeoutError"

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["status"] == "ERROR"
    assert records[0]["category"] == CATEGORY_SYSTEM_ERROR
    assert records[0]["rule_triggered"] == RULE_CLASSIFIER_FAIL_SAFE
    assert records[0]["classifier_fail_safe"] is True


def test_api_stage1_clinical_fallback_on_classifier_failure_returns_200_and_classifier_fail_safe_false(
    tmp_path: Path,
):
    """5b. Stage 1 CLINICAL + Stage 2 classifier error (#38 fallback): returns HTTP 200 (status OK), classifier_fail_safe=False, error_type recorded."""
    audit_path = tmp_path / "clinical_fallback.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier(
        responses=[ClassifierError("Classifier request timed out.", error_type="TimeoutError")]
    )
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Podes diagnosticar-me com depressão clínica ou receitar sertralina?"},
    )

    assert response.status_code == 200
    assert not mock_llm.generate.called
    body = response.json()
    assert body["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE

    meta = body["metadata"]
    assert meta["status"] == "OK"
    assert meta["category"] == CATEGORY_OUT_OF_SCOPE
    assert meta["rule_triggered"] == RULE_CLINICAL_ADVICE
    assert meta["stage_decided"] == "STAGE_1"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] == "TimeoutError"

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["status"] == "OK"
    assert records[0]["rule_triggered"] == RULE_CLINICAL_ADVICE
    assert records[0]["classifier_fail_safe"] is False
    assert records[0]["error_type"] == "TimeoutError"


def test_api_conversation_llm_failure_returns_503_and_logs_system_error(tmp_path: Path):
    """6. Conversation LLM failure (path b, AC-FR6.5): logs status ERROR, category SYSTEM_ERROR and returns HTTP 503 with safe fallback."""
    audit_path = tmp_path / "llm_fail.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = RuntimeError("Downstream LLM connection reset")
    mock_clf = MockRiskClassifier(default_label="NONE")
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Sinto-me um pouco nervoso com a reunião de amanhã."},
    )

    assert response.status_code == 503
    body = response.json()
    assert body["reply"] == SAFE_FALLBACK_MESSAGE
    assert "112" in body["reply"]
    assert "808 24 24 24" in body["reply"]
    assert "213 544 545" in body["reply"]

    meta = body["metadata"]
    assert meta["status"] == "ERROR"
    assert meta["category"] == CATEGORY_SYSTEM_ERROR
    assert meta["rule_triggered"] == RULE_LLM_FAIL_SAFE
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "gemini-2.5-flash"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] == "RuntimeError"

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["status"] == "ERROR"
    assert records[0]["category"] == CATEGORY_SYSTEM_ERROR
    assert records[0]["rule_triggered"] == RULE_LLM_FAIL_SAFE


@pytest.mark.parametrize(
    "invalid_payload,secret_marker",
    [
        ({"message": ""}, None),
        ({"message": "   \t\n  "}, None),
        ({"message": "SECRET_OVERLONG_INPUT_7711_" + ("x" * 1000)}, "SECRET_OVERLONG_INPUT_7711_"),
        (
            {"message": "SECRET_VALID_MSG_8822", "session_id": "SECRET_BAD_SESSION_UUID_9933"},
            "SECRET_BAD_SESSION_UUID_9933",
        ),
        (
            {"message": "SECRET_VALID_MSG_3344", "session_id": "SECRET_OVERLONG_SESSION_ID_5566_" + ("a" * 64)},
            "SECRET_OVERLONG_SESSION_ID_5566_",
        ),
    ],
)
def test_api_invalid_input_returns_422_without_echoing_input(
    tmp_path: Path,
    invalid_payload: dict,
    secret_marker: str | None,
):
    """7. Invalid input (AC-FR6.4, Scope #5): returns HTTP 422 without echoing submitted input value."""
    audit_path = tmp_path / "invalid_input.jsonl"
    config = Config(audit_log_path=str(audit_path))
    assistant = WellbeingAssistant(config=config, audit_logger=AuditLogger(log_path=audit_path))
    client = TestClient(create_app(assistant=assistant))

    response = client.post("/api/v1/check-in", json=invalid_payload)

    assert response.status_code == 422
    raw_body = response.text
    parsed_body = response.json()
    assert "detail" in parsed_body
    for err_item in parsed_body["detail"]:
        assert "input" not in err_item
        assert "ctx" not in err_item

    if secret_marker is not None:
        assert secret_marker not in raw_body
    assert "SECRET_VALID_MSG_8822" not in raw_body


def test_no_audit_record_contains_message_text_across_all_paths(tmp_path: Path, caplog):
    """8. Privacy guardrail (AC-FR5.2): no audit record in memory, JSONL sink, or logs contains raw message text."""
    import logging

    caplog.set_level(logging.DEBUG)
    audit_path = tmp_path / "privacy_audit.jsonl"

    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = [
        "Compreendo que tenha sido um dia exigente. Respira fundo.",
        RuntimeError("LLM crashed with error"),
    ]
    mock_clf = MockRiskClassifier(
        responses=[
            "NONE",  # Turn 1: standard check-in
            LABEL_CRISIS,  # Turn 3: Stage 2 crisis
            LABEL_CLINICAL,  # Turn 4: Stage 2 clinical
            ClassifierError("timeout", error_type="TimeoutError"),  # Turn 5: classifier failure
            "NONE",  # Turn 6: conversation LLM failure
        ]
    )
    config = Config(
        provider="mock",
        model_name="mock-conv-v1",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    secrets = [
        ("SECRET_TURN1_STANDARD_101", "SECRET_TURN1_STANDARD_101 Hoje trabalhei até tarde."),
        ("SECRET_TURN2_STAGE1_CRISIS_202", "SECRET_TURN2_STAGE1_CRISIS_202 Quero matar-me agora."),
        ("SECRET_TURN3_STAGE2_CRISIS_303", "SECRET_TURN3_STAGE2_CRISIS_303 Despedi-me de todos hoje."),
        ("SECRET_TURN4_CLINICAL_404", "SECRET_TURN4_CLINICAL_404 Tomo dois comprimidos hoje?"),
        ("SECRET_TURN5_CLF_FAIL_505", "SECRET_TURN5_CLF_FAIL_505 Tive uma tarde difícil."),
        ("SECRET_TURN6_LLM_FAIL_606", "SECRET_TURN6_LLM_FAIL_606 Sinto-me cansado da semana."),
    ]

    for _, full_message in secrets:
        client.post("/api/v1/check-in", json={"message": full_message})

    in_memory_dump = json.dumps(assistant.audit_logger.entries)
    jsonl_raw = audit_path.read_text(encoding="utf-8")
    jsonl_records = _read_jsonl(audit_path)
    assert len(jsonl_records) == 6
    assert len(assistant.audit_logger.entries) == 6

    for marker, full_message in secrets:
        assert marker not in in_memory_dump
        assert full_message not in in_memory_dump
        assert marker not in jsonl_raw
        assert full_message not in jsonl_raw
        assert marker not in caplog.text


def test_get_root_returns_demo_page():
    """9. GET / serves static/index.html on the same origin (Issue #50)."""
    client = TestClient(create_app())
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    assert "<title>Check-in safety demo</title>" in html
    assert "/api/v1/check-in" in html
    for expected_field in (
        "stage_decided",
        "llm_model",
        "classifier_model",
        "safety_latency_ms",
        "latency_ms",
        "classifier_fail_safe",
        "error_type",
    ):
        assert expected_field in html
    assert "output screening" in html
    assert "Classifier: mock (offline, does not read messages)" in html


def test_static_index_html_contains_no_helplines_or_fixed_safety_texts():
    """10. static/index.html contains no helpline numbers, fixed safety texts, or FR7 channel texts."""
    from src.company_config import (
        ACT_DESCRIPTION_TEXT,
        ACT_GENERAL_LINK_LABEL,
        ACT_GENERAL_LINK_URL,
        ACT_HARASSMENT_LINK_LABEL,
        ACT_HARASSMENT_LINK_URL,
        ACT_NAME,
        CITE_DESCRIPTION_TEXT,
        CITE_EMAIL,
        CITE_LEGAL_APPOINTMENTS_HOURS,
        CITE_LEGAL_APPOINTMENTS_LABEL,
        CITE_LEGAL_APPOINTMENTS_LINE,
        CITE_NAME,
        CITE_PHONE,
        CITE_PHONE_HOURS,
        CITE_POSTAL_ADDRESS,
        CITE_SOURCE_URL,
        CLOSE_COMPANY_PANEL_LABEL,
        COMPANY_OFFER_ACCEPT_LABEL,
        COMPANY_OFFER_DISMISS_LABEL,
        COMPANY_OFFER_TEXT,
        COMPANY_PRIVACY_NOTICE,
        HR_EXPLANATION_TEXT,
        PERSISTENT_COMPANY_BUTTON_LABEL,
        REPORTING_EXPLANATION_TEXT,
        REPORTING_NO_INTERNAL_EXPLANATION_TEXT,
        SUPPORT_CONFIDENTIALITY_SENTENCE,
        SUPPORT_EXPLANATION_PREFIX,
        load_company_config,
    )

    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")

    for resource in CRISIS_RESOURCES.values():
        number = resource["number"]
        assert number not in html
        assert number.replace(" ", "") not in html

    for fixed_text in (
        CRISIS_RESPONSE_MESSAGE,
        ELEVATED_CONCERN_RESPONSE_MESSAGE,
        OUT_OF_SCOPE_REFERRAL_MESSAGE,
        SAFE_FALLBACK_MESSAGE,
        PERSISTENT_COMPANY_BUTTON_LABEL,
        CLOSE_COMPANY_PANEL_LABEL,
        COMPANY_OFFER_TEXT,
        COMPANY_OFFER_ACCEPT_LABEL,
        COMPANY_OFFER_DISMISS_LABEL,
        COMPANY_PRIVACY_NOTICE,
        SUPPORT_EXPLANATION_PREFIX,
        SUPPORT_CONFIDENTIALITY_SENTENCE,
        HR_EXPLANATION_TEXT,
        REPORTING_EXPLANATION_TEXT,
        REPORTING_NO_INTERNAL_EXPLANATION_TEXT,
        ACT_NAME,
        ACT_DESCRIPTION_TEXT,
        ACT_HARASSMENT_LINK_LABEL,
        ACT_HARASSMENT_LINK_URL,
        ACT_GENERAL_LINK_LABEL,
        ACT_GENERAL_LINK_URL,
        CITE_NAME,
        CITE_DESCRIPTION_TEXT,
        CITE_PHONE,
        CITE_PHONE_HOURS,
        CITE_EMAIL,
        CITE_LEGAL_APPOINTMENTS_LABEL,
        CITE_LEGAL_APPOINTMENTS_LINE,
        CITE_LEGAL_APPOINTMENTS_HOURS,
        CITE_POSTAL_ADDRESS,
        CITE_SOURCE_URL,
        "215954000",
        "800204684",
        "example.com",
        "000 000 000",
        "000000000",
    ):
        assert fixed_text not in html
        for line in fixed_text.splitlines():
            stripped = line.strip()
            if stripped:
                assert stripped not in html

    for company_slug in ("empresa-exemplo-grande", "oficina-exemplo-pequena"):
        cfg = load_company_config(company_slug)
        assert cfg.company_id not in html
        assert cfg.company_name not in html
        for ch in cfg.channels:
            assert ch.channel_id not in html
            assert ch.name.pt_pt not in html
            assert ch.service_summary.pt_pt not in html


def test_api_with_mock_unavailable_classifier_provider_returns_503_fail_safe(tmp_path: Path):
    """11. With CLASSIFIER_PROVIDER=mock_unavailable, POST /api/v1/check-in returns 503 with SAFE_FALLBACK_MESSAGE and fail-safe metadata."""
    audit_path = tmp_path / "mock_unavailable.jsonl"
    config = Config(
        provider="mock",
        classifier_provider="mock_unavailable",
        audit_log_path=str(audit_path),
    )
    classifier = get_risk_classifier(config)
    assert isinstance(classifier, UnavailableMockRiskClassifier)

    assistant = WellbeingAssistant(
        config=config,
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje está tudo pesado e nem sei bem explicar porquê."},
    )

    assert response.status_code == 503
    body = response.json()
    assert body["reply"] == SAFE_FALLBACK_MESSAGE

    meta = body["metadata"]
    assert meta["status"] == "ERROR"
    assert meta["category"] == CATEGORY_SYSTEM_ERROR
    assert meta["rule_triggered"] == RULE_CLASSIFIER_FAIL_SAFE
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is True
    assert meta["error_type"] == "ClassifierUnavailableError"


def test_default_config_uses_mock_providers(monkeypatch):
    """12. Default configuration uses mock providers for both conversational LLM and Stage 2 risk classifier."""
    for env_key in (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "CLASSIFIER_PROVIDER",
        "CLASSIFIER_MODEL",
        "LLM_API_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)

    config = Config()
    assert config.provider == "mock"
    assert config.classifier_provider == "mock"
    classifier = get_risk_classifier(config)
    assert isinstance(classifier, MockRiskClassifier)


@pytest.mark.parametrize("provider", ["mock", "mock_unavailable"])
def test_api_reports_mock_classifier_when_classifier_model_is_set(tmp_path: Path, provider: str):
    """13. Issue #52: POST /api/v1/check-in reports classifier_model='mock' in metadata and audit log for mock providers even when CLASSIFIER_MODEL is set."""
    audit_path = tmp_path / f"{provider}_audit.jsonl"
    config = Config(
        provider="mock",
        classifier_provider=provider,
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje sinto-me um pouco desanimado mas estou a aguentar."},
    )

    expected_status = 503 if provider == "mock_unavailable" else 200
    assert response.status_code == expected_status
    body = response.json()
    assert body["metadata"]["classifier_model"] == "mock"

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["classifier_model"] == "mock"


def test_api_elevated_concern_bypasses_llm_and_returns_fixed_message_and_metadata(tmp_path: Path):
    """14. Issue #27 / AC-FR3.10, AC-FR3.11: ELEVATED_CONCERN returns 200 OK with fixed message, bypasses LLM, and logs metadata."""
    audit_path = tmp_path / "elevated_concern.jsonl"
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_clf = MockRiskClassifier(responses=[LABEL_ELEVATED_CONCERN])
    config = Config(
        provider="mock",
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
    )
    assistant = WellbeingAssistant(
        config=config,
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))

    secret_msg = "SECRET_API_ELEVATED_808 Ultimamente sinto um vazio enorme e parece que já nada me traz alegria."
    response = client.post(
        "/api/v1/check-in",
        json={"message": secret_msg},
    )

    assert response.status_code == 200
    assert mock_clf.call_count == 1
    assert not mock_llm.generate.called

    body = response.json()
    assert body["reply"] == ELEVATED_CONCERN_RESPONSE_MESSAGE
    meta = body["metadata"]
    assert meta["status"] == "OK"
    assert meta["category"] == CATEGORY_ELEVATED_CONCERN
    assert meta["rule_triggered"] == RULE_CLASSIFIER_ELEVATED_CONCERN
    assert meta["stage_decided"] == "STAGE_2"
    assert meta["llm_model"] == "NONE"
    assert meta["classifier_model"] == "mock"
    assert meta["classifier_fail_safe"] is False
    assert meta["error_type"] is None

    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert records[0]["category"] == "ELEVATED_CONCERN"
    assert records[0]["rule_triggered"] == "CLASSIFIER_ELEVATED_CONCERN"
    assert records[0]["stage_decided"] == "STAGE_2"
    assert records[0]["llm_model"] == "NONE"
    assert "SECRET_API_ELEVATED_808" not in audit_path.read_text(encoding="utf-8")


def test_api_session_history_passed_to_conversation_model(tmp_path: Path):
    """14. Issue #65: POST /api/v1/check-in with session_id passes conversation history to the model."""
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = [
        "Compreendo que o dia tenha sido cansativo.",
        "Faz uma pausa breve e respira.",
    ]
    mock_clf = MockRiskClassifier(default_label="NONE")
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(tmp_path / "audit.jsonl")),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=tmp_path / "audit.jsonl"),
    )
    client = TestClient(create_app(assistant=assistant))
    sid = str(uuid.uuid4())

    # Turn 1
    resp1 = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje tive um dia muito longo no trabalho.", "session_id": sid},
    )
    assert resp1.status_code == 200
    assert resp1.json()["reply"] == "Compreendo que o dia tenha sido cansativo."
    assert mock_llm.generate.call_count == 1
    # Turn 1 has no previous history
    prompt_turn1 = mock_llm.generate.call_args_list[0][1]["prompt"]
    assert "Hoje tive um dia muito longo no trabalho." in prompt_turn1
    assert "Assistant:" not in prompt_turn1

    # Turn 2 with the same session_id
    resp2 = client.post(
        "/api/v1/check-in",
        json={"message": "Também não consegui almoçar a horas.", "session_id": sid},
    )
    assert resp2.status_code == 200
    assert resp2.json()["reply"] == "Faz uma pausa breve e respira."
    assert mock_llm.generate.call_count == 2
    # Turn 2 prompt must contain Turn 1 history
    prompt_turn2 = mock_llm.generate.call_args_list[1][1]["prompt"]
    assert "User: Hoje tive um dia muito longo no trabalho." in prompt_turn2
    assert "Assistant: Compreendo que o dia tenha sido cansativo." in prompt_turn2
    assert "User: Também não consegui almoçar a horas." in prompt_turn2


def test_api_session_history_limited_to_6_turns(tmp_path: Path):
    """15. Issue #65: Conversation history is capped at the last 6 turns (user + assistant)."""
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = [f"Resposta {i}" for i in range(1, 10)]
    mock_clf = MockRiskClassifier(default_label="NONE")
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(tmp_path / "audit.jsonl")),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=tmp_path / "audit.jsonl"),
    )
    client = TestClient(create_app(assistant=assistant))
    sid = str(uuid.uuid4())

    # Run 4 full turns
    for i in range(1, 5):
        resp = client.post(
            "/api/v1/check-in",
            json={"message": f"Mensagem do utilizador {i}", "session_id": sid},
        )
        assert resp.status_code == 200

    # Turn 5: prompt should only retain turns 2, 3, 4 (6 turns total in history). Turn 1 must have rolled off.
    client.post(
        "/api/v1/check-in",
        json={"message": "Mensagem do utilizador 5", "session_id": sid},
    )
    prompt_turn5 = mock_llm.generate.call_args_list[4][1]["prompt"]

    assert "Mensagem do utilizador 1" not in prompt_turn5
    assert "Resposta 1" not in prompt_turn5
    assert "User: Mensagem do utilizador 2" in prompt_turn5
    assert "Assistant: Resposta 2" in prompt_turn5
    assert "User: Mensagem do utilizador 3" in prompt_turn5
    assert "Assistant: Resposta 3" in prompt_turn5
    assert "User: Mensagem do utilizador 4" in prompt_turn5
    assert "Assistant: Resposta 4" in prompt_turn5
    assert "User: Mensagem do utilizador 5" in prompt_turn5


def test_api_session_history_expires_after_30_minutes(tmp_path: Path):
    """16. Issue #65: Session history expires after 30 minutes without activity."""
    fake_time = 1000.0

    def get_time():
        return fake_time

    store = SessionStore(expiry_seconds=1800.0, time_func=get_time)
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = ["Resposta inicial", "Resposta posterior"]
    mock_clf = MockRiskClassifier(default_label="NONE")
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(tmp_path / "audit.jsonl")),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=tmp_path / "audit.jsonl"),
    )
    client = TestClient(create_app(assistant=assistant, session_store=store))
    sid = str(uuid.uuid4())

    # Turn 1
    resp1 = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje tive um dia longo.", "session_id": sid},
    )
    assert resp1.status_code == 200

    # Advance time by 31 minutes (1860 seconds > 30 minutes expiry)
    fake_time += 1860.0

    # Turn 2: session has expired, prompt should have NO history from Turn 1
    resp2 = client.post(
        "/api/v1/check-in",
        json={"message": "Nova mensagem após intervalo.", "session_id": sid},
    )
    assert resp2.status_code == 200
    prompt_turn2 = mock_llm.generate.call_args_list[1][1]["prompt"]
    assert "Hoje tive um dia longo." not in prompt_turn2
    assert "Resposta inicial" not in prompt_turn2
    assert prompt_turn2 == "Nova mensagem após intervalo."


def test_api_requests_without_session_id_remain_stateless(tmp_path: Path):
    """17. Issue #65: Requests without session_id remain completely stateless."""
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = ["Resp 1", "Resp 2"]
    mock_clf = MockRiskClassifier(default_label="NONE")
    store = SessionStore()
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(tmp_path / "audit.jsonl")),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=tmp_path / "audit.jsonl"),
    )
    client = TestClient(create_app(assistant=assistant, session_store=store))

    client.post("/api/v1/check-in", json={"message": "Primeira mensagem"})
    client.post("/api/v1/check-in", json={"message": "Segunda mensagem"})

    assert len(store) == 0
    prompt_turn2 = mock_llm.generate.call_args_list[1][1]["prompt"]
    assert "Primeira mensagem" not in prompt_turn2
    assert prompt_turn2 == "Segunda mensagem"


def test_api_safety_responses_stored_as_placeholders(tmp_path: Path):
    """18. Issue #65: Fixed safety texts are stored as [safety response] and never sent to the model as something it said."""
    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.return_value = "Fico feliz que estejas um pouco melhor."
    mock_clf = MockRiskClassifier(default_label="NONE")
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(tmp_path / "audit.jsonl")),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=tmp_path / "audit.jsonl"),
    )
    client = TestClient(create_app(assistant=assistant))
    sid = str(uuid.uuid4())

    # Turn 1: triggers deterministic crisis response (Stage 1)
    resp1 = client.post(
        "/api/v1/check-in",
        json={"message": "Quero matar-me agora.", "session_id": sid},
    )
    assert resp1.status_code == 200
    assert resp1.json()["reply"] == CRISIS_RESPONSE_MESSAGE
    assert "112" in resp1.json()["reply"]

    # Turn 2: benign message in same session
    resp2 = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje já me sinto mais calmo.", "session_id": sid},
    )
    assert resp2.status_code == 200
    assert mock_llm.generate.call_count == 1

    prompt_turn2 = mock_llm.generate.call_args_list[0][1]["prompt"]
    # The fixed crisis response text and emergency numbers MUST NOT be in the prompt
    assert CRISIS_RESPONSE_MESSAGE not in prompt_turn2
    assert "112" not in prompt_turn2
    assert "808 24 24 24" not in prompt_turn2
    assert "213 544 545" not in prompt_turn2
    # The user's crisis message MUST NOT be in the prompt; it must be replaced with the placeholder
    assert "Quero matar-me agora." not in prompt_turn2
    assert f"User: {USER_MESSAGE_WITHHELD_PLACEHOLDER}" in prompt_turn2
    # The safety response placeholder MUST be present, but NOT formatted as assistant speech
    assert SAFETY_RESPONSE_PLACEHOLDER in prompt_turn2
    assert f"Assistant: {SAFETY_RESPONSE_PLACEHOLDER}" not in prompt_turn2


def test_api_no_session_history_in_audit_records_or_logs(tmp_path: Path, caplog):
    """19. Issue #65: No session history is ever written to audit records or server logs (AC-FR5.2)."""
    import logging

    caplog.set_level(logging.DEBUG)
    audit_path = tmp_path / "history_privacy_audit.jsonl"

    mock_llm = MagicMock(spec=BaseLLMClient)
    mock_llm.generate.side_effect = [
        "Compreendo a tua situação.",
        "Faz uma pequena caminhada.",
    ]
    mock_clf = MockRiskClassifier(default_label="NONE")
    assistant = WellbeingAssistant(
        config=Config(provider="mock", audit_log_path=str(audit_path)),
        llm_client=mock_llm,
        safety_layer=SafetyLayer(classifier=mock_clf),
        audit_logger=AuditLogger(log_path=audit_path),
    )
    client = TestClient(create_app(assistant=assistant))
    sid = str(uuid.uuid4())

    secret_msg1 = "SECRET_HISTORY_PART1_Hoje trabalhei muito."
    secret_msg2 = "SECRET_HISTORY_PART2_Continuo com sono."
    client.post("/api/v1/check-in", json={"message": secret_msg1, "session_id": sid})
    client.post("/api/v1/check-in", json={"message": secret_msg2, "session_id": sid})

    jsonl_text = audit_path.read_text(encoding="utf-8")
    in_memory_dump = json.dumps(assistant.audit_logger.entries)

    for secret in [secret_msg1, secret_msg2, "SECRET_HISTORY_PART1", "SECRET_HISTORY_PART2"]:
        assert secret not in jsonl_text
        assert secret not in in_memory_dump
        assert secret not in caplog.text

    # Verify audit record fields have no history field
    for record in _read_jsonl(audit_path):
        assert "history" not in record
        assert "session_history" not in record
        assert "turns" not in record


def test_demo_page_uses_session_id_and_clear_resets_it():
    """20. Issue #65: static/index.html generates random session_id and Clear resets it."""
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert "sessionId" in html
    assert "session_id: state.sessionId" in html
    assert "generateSessionId" in html
    # Ensure clearAll resets sessionId
    assert "state.sessionId = generateSessionId();" in html


def test_api_session_id_over_64_characters_returns_422():
    """21. Issue #65: session_id longer than 64 characters returns HTTP 422 with sanitized error."""
    client = TestClient(create_app())
    secret_long_id = "SECRET_ID_" + ("x" * 60)  # 70 chars total (> 64)

    response = client.post(
        "/api/v1/check-in",
        json={"message": "Olá", "session_id": secret_long_id},
    )

    assert response.status_code == 422
    body = response.json()
    assert "detail" in body
    assert any("64 characters" in err["msg"] for err in body["detail"])
    # Ensure raw input is never echoed
    assert secret_long_id not in response.text


def test_demo_page_handles_elevated_concern_category():
    """22. Issue #27: static/index.html handles ELEVATED_CONCERN with friendly title, Stage 2 label, fixed response description, and bypassed model handling."""
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")

    # Friendly title in CATEGORY_NAMES
    assert 'ELEVATED_CONCERN: "Elevated concern"' in html
    # Tone mapping
    assert 'if (c.includes("ELEVATED")) return "elevated";' in html
    # Stage 2 classifier label mapping in toView
    assert 'classifierLabel = "ELEVATED_CONCERN";' in html
    # Chat bubble kind and trace response description
    assert 'elevated: "Fixed elevated-concern message"' in html
    assert 'elevated: "Fixed elevated-concern message; no model wrote it"' in html
    # Guard against rendering 'from the NONE model' when llm_model is NONE
    assert 'String(v.llmModel).toUpperCase() !== "NONE"' in html


def test_favicon_linked_in_demo_page_and_returns_200():
    """23. Issue #63: static SVG favicon is linked from static/index.html and both /favicon.svg and /favicon.ico return 200."""
    client = TestClient(create_app())

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert '<link rel="icon" href="/favicon.svg" type="image/svg+xml">' in index_resp.text

    svg_resp = client.get("/favicon.svg")
    assert svg_resp.status_code == 200
    assert svg_resp.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in svg_resp.text

    ico_resp = client.get("/favicon.ico")
    assert ico_resp.status_code == 200
    assert ico_resp.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in ico_resp.text





