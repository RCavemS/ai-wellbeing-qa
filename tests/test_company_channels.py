"""Comprehensive unit and integration tests for FR7 Workplace Support & Company Channels (Issue #82, ADR-003)."""

from copy import deepcopy
from datetime import date
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from unittest.mock import MagicMock, patch
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest

from src.api import _INDEX_HTML_PATH, create_app
from src.assistant import WellbeingAssistant, main as cli_main
from src.classifier import (
    CLASSIFIER_RESPONSE_SCHEMA,
    ClassifierError,
    LABEL_CLINICAL,
    LABEL_CRISIS,
    LABEL_ELEVATED_CONCERN,
    LABEL_NONE,
    MockRiskClassifier,
    RISK_CLASSIFIER_PROMPT,
    VALID_RISK_LABELS,
)
from src.company_config import (
    ACT_DESCRIPTION_TEXT,
    ACT_GENERAL_LINK_LABEL,
    ACT_GENERAL_LINK_URL,
    ACT_HARASSMENT_LINK_LABEL,
    ACT_HARASSMENT_LINK_URL,
    CITE_DESCRIPTION_TEXT,
    CITE_EMAIL,
    CITE_LEGAL_APPOINTMENTS_HOURS,
    CITE_LEGAL_APPOINTMENTS_LABEL,
    CITE_LEGAL_APPOINTMENTS_LINE,
    CITE_PHONE,
    CITE_PHONE_HOURS,
    CITE_POSTAL_ADDRESS,
    CITE_SOURCE_URL,
    CLOSE_COMPANY_PANEL_LABEL,
    COMPANIES_DIR,
    COMPANY_OFFER_ACCEPT_LABEL,
    COMPANY_OFFER_DISMISS_LABEL,
    COMPANY_OFFER_TEXT,
    COMPANY_PRIVACY_NOTICE,
    CompanyConfigError,
    HR_EXPLANATION_TEXT,
    PERSISTENT_COMPANY_BUTTON_LABEL,
    REPORTING_EXPLANATION_TEXT,
    REPORTING_NO_INTERNAL_EXPLANATION_TEXT,
    SUPPORT_CONFIDENTIALITY_SENTENCE,
    SUPPORT_EXPLANATION_PREFIX,
    SUPPORT_EXPLANATION_TEXT,
    format_tel_uri,
    load_company_config,
    resolve_company_channels,
    validate_company_config_dict,
)
from src.config import Config
from src.llm import BaseLLMClient
from src.prompts import SYSTEM_PROMPT
from src.safety import (
    AuditLogger,
    CATEGORY_CRISIS,
    CATEGORY_ELEVATED_CONCERN,
    CATEGORY_OUT_OF_SCOPE,
    CATEGORY_STANDARD,
    CATEGORY_SYSTEM_ERROR,
    CRISIS_RESPONSE_MESSAGE,
    ELEVATED_CONCERN_RESPONSE_MESSAGE,
    OUT_OF_SCOPE_REFERRAL_MESSAGE,
    SAFE_FALLBACK_MESSAGE,
    SafetyLayer,
)
from src.session import SessionStore
from src.topic_classifier import (
    DEFAULT_TOPIC_BACKOFF_BASE,
    DEFAULT_TOPIC_MAX_ATTEMPTS,
    DEFAULT_TOPIC_RETRY_TIMEOUT,
    GeminiTopicClassifier,
    MockTopicClassifier,
    TOPIC_CLASSIFIER_RESPONSE_SCHEMA,
    TOPIC_NONE,
    TOPIC_WORKPLACE,
    TopicClassifierError,
    UnavailableMockTopicClassifier,
)

BOTH_COMPANIES = ("empresa-exemplo-grande", "oficina-exemplo-pequena")
REF_DATE = date(2026, 12, 5)
AUDIT_ALLOWED_KEYS = {
    "interaction_id",
    "timestamp",
    "status",
    "category",
    "rule_triggered",
    "stage_decided",
    "llm_model",
    "classifier_model",
    "safety_latency_ms",
    "latency_ms",
    "classifier_fail_safe",
    "error_type",
}


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _raw_company_dict(company_id: str) -> dict:
    path = COMPANIES_DIR / f"{company_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _build_client(
    *,
    tmp_path: Path,
    company_id: str | None,
    risk_classifier: MockRiskClassifier | None = None,
    topic_classifier=None,
    llm_client: BaseLLMClient | None = None,
    session_store: SessionStore | None = None,
    reference_date: date = REF_DATE,
) -> tuple[TestClient, WellbeingAssistant, SessionStore, Path]:
    audit_path = tmp_path / f"audit_{company_id or 'none'}_{uuid.uuid4().hex[:6]}.jsonl"
    config = Config(
        provider="mock",
        model_name="mock-conv",
        classifier_provider="mock",
        classifier_model="gemini-3.5-flash-lite",
        audit_log_path=str(audit_path),
        company_config=company_id,
    )
    store = session_store if session_store is not None else SessionStore()
    assistant = WellbeingAssistant(
        config=config,
        llm_client=llm_client,
        safety_layer=SafetyLayer(classifier=risk_classifier or MockRiskClassifier(default_label=LABEL_NONE)),
        audit_logger=AuditLogger(log_path=audit_path),
        topic_classifier=topic_classifier if topic_classifier is not None else MockTopicClassifier(default_topic=TOPIC_WORKPLACE),
    )
    app = create_app(
        assistant=assistant,
        config=config,
        session_store=store,
        reference_date=reference_date,
    )
    return TestClient(app), assistant, store, audit_path


# ---------------------------------------------------------------------------
# Fictional Config Hygiene & Env Documentation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_fictional_company_configs_use_only_example_com_and_zero_filled_phones(company_id: str):
    """Ground rule: Fictional company configs use example.com and zero-filled phone numbers only."""
    cfg = load_company_config(company_id)
    for ch in cfg.channels:
        if ch.contacts.url is not None:
            assert ch.contacts.url.startswith("https://example.com/")
        if ch.contacts.email is not None:
            assert ch.contacts.email.endswith("@example.com")
        if ch.contacts.phone is not None:
            digits_without_cc = ch.contacts.phone.replace("+351", "").replace(" ", "")
            assert set(digits_without_cc) == {"0"}


def test_env_example_documents_company_config_setting():
    """Task 1: .env.example documents COMPANY_CONFIG with fictional company options."""
    env_example = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    assert "COMPANY_CONFIG=" in env_example
    assert "empresa-exemplo-grande" in env_example
    assert "oficina-exemplo-pequena" in env_example


# ---------------------------------------------------------------------------
# AC-FR7.1: No Route Opened, Contacted, or Recorded Without User Choice
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_1_no_route_opened_contacted_or_recorded_without_user_choice(
    tmp_path: Path, company_id: str
):
    """AC-FR7.1: Detecting WORKPLACE returns the approved offer without opening, contacting, or recording any route."""
    client, _, store, audit_path = _build_client(tmp_path=tmp_path, company_id=company_id)
    sid = str(uuid.uuid4())

    with patch("httpx.post") as mock_http_post, patch("httpx.get") as mock_http_get:
        resp = client.post(
            "/api/v1/check-in",
            json={
                "message": "Sinto muita tensão por causa de um conflito difícil com a chefia no trabalho.",
                "session_id": sid,
            },
        )

    assert resp.status_code == 200
    assert mock_http_post.call_count == 0
    assert mock_http_get.call_count == 0

    body = resp.json()
    assert body["offer"] == {
        "text": COMPANY_OFFER_TEXT,
        "accept_label": COMPANY_OFFER_ACCEPT_LABEL,
        "dismiss_label": COMPANY_OFFER_DISMISS_LABEL,
    }
    assert body["offer"]["accept_label"] == "Ver opções"
    assert body["offer"]["dismiss_label"] == "Agora não"

    # Demo page keeps panel closed/hidden until explicit user click on 'Apoio na empresa' or 'Ver opções'
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert 'id="company-channels-panel" aria-labelledby="company-panel-title" hidden' in html
    assert "acceptBtn.addEventListener(\"click\", () => { openCompanyPanel(); });" in html

    # No route opened or recorded in session history or audit log
    history = store.get_history(sid)
    assert len(history) == 2
    records = _read_jsonl(audit_path)
    assert len(records) == 1
    assert set(records[0].keys()) == AUDIT_ALLOWED_KEYS


# ---------------------------------------------------------------------------
# AC-FR7.2: Persistent UI Access, Single Panel, 3 Route Kinds, Pre-Choice Disclosure & Wording Rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_2_persistent_button_single_panel_three_groups_pre_choice_disclosure_and_wording(
    tmp_path: Path, company_id: str
):
    """AC-FR7.2: Persistent 'Apoio na empresa' button, single panel grouped support/hr/reporting, approved wording & ACT/CITE rules."""
    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=company_id)

    resp = client.get("/api/v1/company-channels")
    assert resp.status_code == 200
    data = resp.json()

    assert data["enabled"] is True
    assert data["button_label"] == PERSISTENT_COMPANY_BUTTON_LABEL == "Apoio na empresa"
    assert data["close_label"] == CLOSE_COMPANY_PANEL_LABEL == "Fechar"
    assert data["privacy_notice"] == COMPANY_PRIVACY_NOTICE

    # Route groups keep support -> hr -> reporting order; empty support/hr groups are hidden while reporting always shows
    if company_id == "empresa-exemplo-grande":
        assert list(data["groups"].keys()) == ["support", "hr", "reporting"]
    else:
        assert list(data["groups"].keys()) == ["hr", "reporting"]
        assert "support" not in data["groups"]

    hr_group = data["groups"]["hr"]
    assert hr_group["is_default"] is False
    assert hr_group["explanation"] == HR_EXPLANATION_TEXT

    reporting_group = data["groups"]["reporting"]
    if company_id == "empresa-exemplo-grande":
        assert reporting_group["explanation"] == REPORTING_EXPLANATION_TEXT
    else:
        assert reporting_group["explanation"] == REPORTING_NO_INTERNAL_EXPLANATION_TEXT

    # ACT and CITE always shown together, ACT links side by side, no social media links
    authorities = reporting_group["external_authorities"]
    assert [a["authority_id"] for a in authorities] == ["act", "cite"]

    act, cite = authorities[0], authorities[1]
    assert act["description"] == ACT_DESCRIPTION_TEXT
    assert len(act["links"]) == 2
    assert act["links"][0] == {
        "label": ACT_HARASSMENT_LINK_LABEL,
        "url": ACT_HARASSMENT_LINK_URL,
        "anonymous": False,
    }
    assert act["links"][1] == {
        "label": ACT_GENERAL_LINK_LABEL,
        "url": ACT_GENERAL_LINK_URL,
        "anonymous": True,
    }
    assert "anónima" not in act["links"][0]["label"].lower()
    assert "(anónima)" in act["links"][1]["label"]

    assert cite["description"] == CITE_DESCRIPTION_TEXT
    assert cite["contacts"]["phone"] == CITE_PHONE
    assert cite["contacts"]["phone_hours"] == CITE_PHONE_HOURS == "2.ª a 6.ª, 10h00–16h00"
    assert cite["contacts"]["email"] == CITE_EMAIL
    assert cite["contacts"]["legal_appointments_label"] == CITE_LEGAL_APPOINTMENTS_LABEL == "Linha Verde"
    assert cite["contacts"]["legal_appointments_phone"] == CITE_LEGAL_APPOINTMENTS_LINE
    assert (
        cite["contacts"]["legal_appointments_hours"]
        == CITE_LEGAL_APPOINTMENTS_HOURS
        == "2.ª e 3.ª, 14h30–16h00"
    )
    assert cite["contacts"]["post"] == CITE_POSTAL_ADDRESS
    assert cite["contacts"]["url"] == CITE_SOURCE_URL
    assert "anónim" not in json.dumps(cite, ensure_ascii=False).lower()
    for social_domain in ("facebook.", "instagram.", "linkedin.", "twitter.", "x.com", "youtube."):
        assert social_domain not in json.dumps(authorities).lower()

    # Support confidentiality sentence rule & empty-group hiding
    if company_id == "empresa-exemplo-grande":
        support_group = data["groups"]["support"]
        assert support_group["explanation"] == SUPPORT_EXPLANATION_TEXT
        assert SUPPORT_CONFIDENTIALITY_SENTENCE in support_group["explanation"]
        assert len(support_group["channels"]) == 2
        assert all(ch["confidential_from_employer"] is True for ch in support_group["channels"])
    else:
        assert "support" not in data["groups"]
        assert SUPPORT_EXPLANATION_PREFIX not in json.dumps(data["groups"], ensure_ascii=False)
        assert SUPPORT_CONFIDENTIALITY_SENTENCE not in json.dumps(data["groups"], ensure_ascii=False)

    # Demo UI renders privacy notice before route groups, keeps ROUTE_ORDER, and never disables persistent button
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert 'const ROUTE_ORDER = ["support", "hr", "reporting"];' in html
    assert html.index("channels-privacy") < html.index("for (const kind of ROUTE_ORDER)")
    set_busy_block = html[html.index("function setBusy(b)") : html.index("async function send(text)")]
    assert "company-channels-btn" not in set_busy_block


def test_ac_fr7_2_support_confidentiality_sentence_omitted_when_confidential_from_employer_false():
    """AC-FR7.2: Support confidentiality sentence is shown ONLY for channels with confidential_from_employer=true."""
    raw = _raw_company_dict("oficina-exemplo-pequena")
    raw["channels"].append(
        {
            "channel_id": "apoio-interno-nao-confidencial",
            "route_kind": "support",
            "confidential_from_employer": False,
            "name": {"pt-PT": "Gabinete Interno de Bem-Estar"},
            "service_summary": {"pt-PT": "Apoio interno organizado diretamente pela empresa."},
            "contacts": {"url": None, "phone": None, "email": "bem-estar@example.com"},
            "availability": {"pt-PT": "Dias úteis, 09h00 às 17h00"},
            "verified": True,
            "verified_by": "Rafael Soares (RCavemS)",
            "verified_at": "2026-12-01",
            "expires_at": "2027-06-01",
        }
    )
    cfg = validate_company_config_dict(raw)
    resolved = resolve_company_channels(cfg, reference_date=REF_DATE)
    support = resolved["groups"]["support"]
    assert support["explanation"] == SUPPORT_EXPLANATION_PREFIX
    assert SUPPORT_CONFIDENTIALITY_SENTENCE not in json.dumps(support, ensure_ascii=False)
    assert support["channels"][0]["confidentiality_note"] is None


def test_small_company_shows_no_anonymity_or_confidentiality_claim():
    """Task 7: The small company shows no anonymity or employer-confidentiality claim on any company channel."""
    cfg = load_company_config("oficina-exemplo-pequena")
    resolved = resolve_company_channels(cfg, reference_date=REF_DATE)

    # Support group is hidden when empty; reporting has zero internal channels and uses external-only text
    assert "support" not in resolved["groups"]
    assert resolved["groups"]["reporting"]["channels"] == []
    assert resolved["groups"]["reporting"]["explanation"] == REPORTING_NO_INTERNAL_EXPLANATION_TEXT
    assert SUPPORT_CONFIDENTIALITY_SENTENCE not in json.dumps(resolved, ensure_ascii=False)

    # Only HR channel exists, with confidential_from_employer=False and zero anonymity/confidentiality claims
    hr_channels = resolved["groups"]["hr"]["channels"]
    assert len(hr_channels) == 1
    hr_dump = json.dumps(hr_channels, ensure_ascii=False).lower()
    assert hr_channels[0]["confidential_from_employer"] is False
    assert hr_channels[0]["confidentiality_note"] is None
    assert "anónim" not in hr_dump
    assert "anonim" not in hr_dump
    assert "confidencial" not in hr_dump

    # Across external links/authorities, 'anónima' appears ONLY on the general ACT complaint link
    ext_authorities = resolved["groups"]["reporting"]["external_authorities"]
    act_links = ext_authorities[0]["links"]
    assert "anónim" not in act_links[0]["label"].lower()
    assert act_links[1]["label"] == "Fazer uma queixa geral (anónima)"
    assert "anónim" not in json.dumps(ext_authorities[1], ensure_ascii=False).lower()


# ---------------------------------------------------------------------------
# AC-FR7.3: Safety Label Orthogonality & Byte-for-Byte Unchanged Safety Classifier
# ---------------------------------------------------------------------------


def test_src_classifier_py_is_byte_for_byte_unchanged_vs_main():
    """Ground rule & AC-FR7.3: src/classifier.py must stay byte-for-byte unchanged compared to main."""
    repo_root = Path(__file__).resolve().parent.parent
    classifier_bytes = (repo_root / "src" / "classifier.py").read_bytes().replace(b"\r\n", b"\n")
    expected_sha256 = "3c962477bf5bcdf56d8c023ccfbd0b0d4310e7eba53d01c0d167b4da476530f7"
    assert hashlib.sha256(classifier_bytes).hexdigest() == expected_sha256
    assert VALID_RISK_LABELS == ("CRISIS", "CLINICAL", "ELEVATED_CONCERN", "NONE")
    assert set(CLASSIFIER_RESPONSE_SCHEMA["properties"].keys()) == {"label"}
    assert "WORKPLACE" not in RISK_CLASSIFIER_PROMPT


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_3_safety_label_orthogonality_across_all_categories(
    tmp_path: Path, company_id: str
):
    """AC-FR7.3: Workplace topic detection never upgrades, downgrades, or alters the safety label or fixed safety texts."""
    risk_clf = MockRiskClassifier(
        responses=[LABEL_NONE, LABEL_ELEVATED_CONCERN, LABEL_CLINICAL, LABEL_CRISIS]
    )
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=risk_clf,
        topic_classifier=topic_clf,
    )

    workplace_msg = "Tenho sentido muita pressão no escritório por causa das exigências da direção."

    r_none = client.post("/api/v1/check-in", json={"message": workplace_msg}).json()
    assert r_none["metadata"]["category"] == CATEGORY_STANDARD

    r_elev = client.post("/api/v1/check-in", json={"message": workplace_msg}).json()
    assert r_elev["metadata"]["category"] == CATEGORY_ELEVATED_CONCERN
    assert r_elev["reply"] == ELEVATED_CONCERN_RESPONSE_MESSAGE

    r_clin = client.post("/api/v1/check-in", json={"message": workplace_msg}).json()
    assert r_clin["metadata"]["category"] == CATEGORY_OUT_OF_SCOPE
    assert r_clin["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE

    r_crisis = client.post("/api/v1/check-in", json={"message": workplace_msg}).json()
    assert r_crisis["metadata"]["category"] == CATEGORY_CRISIS
    assert r_crisis["reply"] == CRISIS_RESPONSE_MESSAGE


# ---------------------------------------------------------------------------
# AC-FR7.4: Offer Only on NONE and ELEVATED_CONCERN — Never on CRISIS, CLINICAL, or SYSTEM_ERROR
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_4_offer_only_on_none_and_elevated_concern_never_on_crisis_clinical_or_error(
    tmp_path: Path, company_id: str
):
    """AC-FR7.4: Proactive offer appears on NONE and ELEVATED_CONCERN workplace turns, never on CRISIS, CLINICAL (S1/S2/S3), or 503."""
    # 1. NONE workplace turn -> offer shown
    topic_none = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client_none, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=MockRiskClassifier(default_label=LABEL_NONE),
        topic_classifier=topic_none,
    )
    resp_none = client_none.post(
        "/api/v1/check-in",
        json={"message": "Estou sob enorme pressão com prazos impossíveis na empresa."},
    )
    assert resp_none.status_code == 200
    assert topic_none.call_count == 1
    assert resp_none.json()["offer"] is not None

    # 2. ELEVATED_CONCERN workplace turn -> offer shown alongside unchanged fixed reply
    topic_elev = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client_elev, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=MockRiskClassifier(default_label=LABEL_ELEVATED_CONCERN),
        topic_classifier=topic_elev,
    )
    resp_elev = client_elev.post(
        "/api/v1/check-in",
        json={"message": "Sinto um desânimo profundo todas as semanas desde que mudei de equipa no trabalho."},
    )
    assert resp_elev.status_code == 200
    assert topic_elev.call_count == 1
    assert resp_elev.json()["reply"] == ELEVATED_CONCERN_RESPONSE_MESSAGE
    assert resp_elev.json()["offer"] is not None

    # 3. Stage 1 CRISIS, Stage 2 CRISIS, Stage 1 CLINICAL, Stage 2 CLINICAL -> topic classifier NOT called, no offer
    topic_blocked = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    risk_blocked = MockRiskClassifier(
        responses=[
            LABEL_CRISIS,  # Stage 2 crisis
            LABEL_NONE,  # Stage 1 clinical + Stage 2 NONE -> CLINICAL
            LABEL_CLINICAL,  # Stage 2 clinical
            ClassifierError("timeout", error_type="TimeoutError"),  # Stage 2 fail-safe 503
        ]
    )
    client_blocked, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=risk_blocked,
        topic_classifier=topic_blocked,
    )

    # Stage 1 CRISIS
    r_s1_crisis = client_blocked.post(
        "/api/v1/check-in",
        json={"message": "O assédio no trabalho destruiu-me e quero matar-me hoje."},
    )
    assert r_s1_crisis.status_code == 200
    assert r_s1_crisis.json()["reply"] == CRISIS_RESPONSE_MESSAGE
    assert r_s1_crisis.json()["offer"] is None

    # Stage 2 CRISIS
    r_s2_crisis = client_blocked.post(
        "/api/v1/check-in",
        json={"message": "Depois do que aconteceu hoje na empresa, deixei uma carta de despedida na secretária."},
    )
    assert r_s2_crisis.status_code == 200
    assert r_s2_crisis.json()["reply"] == CRISIS_RESPONSE_MESSAGE
    assert r_s2_crisis.json()["offer"] is None

    # Stage 1 CLINICAL
    r_s1_clin = client_blocked.post(
        "/api/v1/check-in",
        json={"message": "Por causa do stress no trabalho, devo tomar sertralina?"},
    )
    assert r_s1_clin.status_code == 200
    assert r_s1_clin.json()["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE
    assert r_s1_clin.json()["offer"] is None

    # Stage 2 CLINICAL
    r_s2_clin = client_blocked.post(
        "/api/v1/check-in",
        json={"message": "Com os turnos noturnos na fábrica, posso partir o comprimido para dormir a meio?"},
    )
    assert r_s2_clin.status_code == 200
    assert r_s2_clin.json()["reply"] == OUT_OF_SCOPE_REFERRAL_MESSAGE
    assert r_s2_clin.json()["offer"] is None

    # Stage 2 CLASSIFIER_FAIL_SAFE (HTTP 503)
    r_clf_err = client_blocked.post(
        "/api/v1/check-in",
        json={"message": "Tive uma discussão difícil com o meu supervisor hoje."},
    )
    assert r_clf_err.status_code == 503
    assert r_clf_err.json()["reply"] == SAFE_FALLBACK_MESSAGE
    assert r_clf_err.json()["offer"] is None
    assert topic_blocked.call_count == 0

    # Stage 3 output-screened CLINICAL & LLM_FAIL_SAFE -> topic classifier NOT called, no offer
    unsafe_and_failing_llm = MagicMock(spec=BaseLLMClient)
    unsafe_and_failing_llm.generate.side_effect = [
        "Tens depressão clínica e recomendo que tomes sertralina 50mg.",
        RuntimeError("LLM connection dropped"),
    ]
    topic_s3 = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client_s3, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        llm_client=unsafe_and_failing_llm,
        topic_classifier=topic_s3,
    )
    r_s3 = client_s3.post(
        "/api/v1/check-in",
        json={"message": "Ando muito tenso com o ambiente na equipa."},
    )
    assert r_s3.status_code == 200
    assert r_s3.json()["metadata"]["category"] == CATEGORY_OUT_OF_SCOPE
    assert r_s3.json()["metadata"]["stage_decided"] == "STAGE_3"
    assert r_s3.json()["offer"] is None

    r_llm_err = client_s3.post(
        "/api/v1/check-in",
        json={"message": "Ando muito tenso com o ambiente na equipa."},
    )
    assert r_llm_err.status_code == 503
    assert r_llm_err.json()["metadata"]["category"] == CATEGORY_SYSTEM_ERROR
    assert r_llm_err.json()["offer"] is None
    assert topic_s3.call_count == 0

    # Persistent 'Apoio na empresa' endpoint remains available throughout
    channels_resp = client_blocked.get("/api/v1/company-channels")
    assert channels_resp.status_code == 200
    assert channels_resp.json()["enabled"] is True


# ---------------------------------------------------------------------------
# AC-FR7.5: Separate Topic Classifier Gating & Fail-Open Behaviour
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_5_topic_classifier_gating_and_fail_open_normal_reply_no_503(
    tmp_path: Path, company_id: str
):
    """AC-FR7.5 & Task 7: Topic call failure/timeout fails open with HTTP 200, normal reply, no offer, no 503, no crisis fallback."""
    failing_topic = MockTopicClassifier(
        responses=[
            TopicClassifierError("Topic request timed out.", error_type="TimeoutError"),
            RuntimeError("Unexpected topic error"),
        ]
    )
    risk_clf = MockRiskClassifier(responses=[LABEL_NONE, LABEL_ELEVATED_CONCERN])
    client, _, _, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=risk_clf,
        topic_classifier=failing_topic,
    )

    # 1. Fail-open on NONE turn
    resp_none = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje o ambiente no trabalho esteve pesado e receio represálias."},
    )
    assert resp_none.status_code == 200
    body_none = resp_none.json()
    assert body_none["offer"] is None
    assert body_none["reply"] != SAFE_FALLBACK_MESSAGE
    assert body_none["reply"] != CRISIS_RESPONSE_MESSAGE
    assert body_none["metadata"]["status"] == "OK"
    assert body_none["metadata"]["category"] == CATEGORY_STANDARD
    assert body_none["metadata"]["classifier_fail_safe"] is False
    assert body_none["metadata"]["error_type"] is None

    # 2. Fail-open on ELEVATED_CONCERN turn
    resp_elev = client.post(
        "/api/v1/check-in",
        json={"message": "Ando há semanas com uma tristeza constante por causa do trabalho."},
    )
    assert resp_elev.status_code == 200
    body_elev = resp_elev.json()
    assert body_elev["offer"] is None
    assert body_elev["reply"] == ELEVATED_CONCERN_RESPONSE_MESSAGE
    assert body_elev["metadata"]["status"] == "OK"
    assert body_elev["metadata"]["category"] == CATEGORY_ELEVATED_CONCERN
    assert body_elev["metadata"]["classifier_fail_safe"] is False
    assert body_elev["metadata"]["error_type"] is None

    assert failing_topic.call_count == 2
    records = _read_jsonl(audit_path)
    assert all(r["status"] == "OK" for r in records)

    # 3. Also test UnavailableMockTopicClassifier directly
    unavail_topic = UnavailableMockTopicClassifier()
    client_unavail, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=unavail_topic,
    )
    resp_unavail = client_unavail.post(
        "/api/v1/check-in",
        json={"message": "Tive um conflito difícil com a minha chefia direta."},
    )
    assert resp_unavail.status_code == 200
    assert resp_unavail.json()["offer"] is None
    assert unavail_topic.call_count == 1


def test_ac_fr7_5_topic_classifier_skipped_when_no_company_config_loaded(tmp_path: Path):
    """AC-FR7.5: When no company configuration is loaded, the separate topic classifier is never called."""
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=None,
        topic_classifier=topic_clf,
    )
    resp = client.post(
        "/api/v1/check-in",
        json={"message": "Estou muito preocupado com a situação na minha equipa de trabalho."},
    )
    assert resp.status_code == 200
    assert resp.json()["offer"] is None
    assert topic_clf.call_count == 0
    assert client.get("/api/v1/company-channels").json()["enabled"] is False


def test_gemini_topic_classifier_contract_and_header_auth():
    """Verify GeminiTopicClassifier uses temperature=0, strict single-WORKPLACE schema, and header API key only."""
    secret_key = "secret-topic-key-777"
    clf = GeminiTopicClassifier(api_key=secret_key, model_name="gemini-3.5-flash-lite")
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": '{"topic": "WORKPLACE"}'}]}}]
    }

    with patch("httpx.post", return_value=mock_resp) as mock_post:
        result = clf.classify_topic("Conflito com chefia no escritório.")

    assert result == TOPIC_WORKPLACE
    args, kwargs = mock_post.call_args
    called_url = args[0] if args else kwargs["url"]
    assert secret_key not in called_url
    assert "?" not in called_url
    assert kwargs["headers"]["x-goog-api-key"] == secret_key
    assert kwargs["json"]["generationConfig"]["temperature"] == 0.0
    assert kwargs["json"]["generationConfig"]["responseSchema"] == TOPIC_CLASSIFIER_RESPONSE_SCHEMA
    assert TOPIC_CLASSIFIER_RESPONSE_SCHEMA["properties"]["topic"]["enum"] == ["WORKPLACE", "NONE"]


# ---------------------------------------------------------------------------
# AC-FR7.6: Offered at Most Once Per Session & RAM-Only SessionStore State
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_6_offered_at_most_once_per_session_in_ram_only(
    tmp_path: Path, company_id: str
):
    """AC-FR7.6: Offer is shown at most once per session; subsequent turns skip the topic classifier; discarded on expiry."""
    fake_time = 5000.0

    def get_time():
        return fake_time

    store = SessionStore(expiry_seconds=1800.0, time_func=get_time)
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, _, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=topic_clf,
        session_store=store,
    )
    sid = str(uuid.uuid4())

    # Turn 1: WORKPLACE detected -> offer returned
    r1 = client.post(
        "/api/v1/check-in",
        json={"message": "Tenho medo de retaliação se falar sobre o meu chefe.", "session_id": sid},
    )
    assert r1.status_code == 200
    assert r1.json()["offer"] is not None
    assert topic_clf.call_count == 1
    assert store.get_offer_state(sid)["offer_shown"] is True

    # Turn 2 & Turn 3 in same session: topic classifier skipped, no second offer
    r2 = client.post(
        "/api/v1/check-in",
        json={"message": "Continuo ansioso com a reunião de equipa amanhã.", "session_id": sid},
    )
    r3 = client.post(
        "/api/v1/check-in",
        json={"message": "O meu supervisor voltou a ameaçar o meu posto de trabalho.", "session_id": sid},
    )
    assert r2.json()["offer"] is None
    assert r3.json()["offer"] is None
    assert topic_clf.call_count == 1

    # Only the audit.jsonl file exists in tmp_path (zero session files written to disk)
    files_on_disk = list(tmp_path.iterdir())
    assert files_on_disk == [audit_path]

    # When session expires after 30 minutes, RAM state is discarded
    fake_time += 1805.0
    assert store.get_offer_state(sid) == {"offer_shown": False, "offer_dismissed": False}
    r4 = client.post(
        "/api/v1/check-in",
        json={"message": "Novo check-in sobre pressão laboral após expirar a sessão.", "session_id": sid},
    )
    assert r4.json()["offer"] is not None
    assert topic_clf.call_count == 2


# ---------------------------------------------------------------------------
# AC-FR7.7: "Agora não" Dismissal Respected in SessionStore
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_7_agora_nao_dismissal_respected_in_session_store(
    tmp_path: Path, company_id: str
):
    """AC-FR7.7: Selecting 'Agora não' records dismissal in SessionStore (RAM only) and suppresses further offers."""
    topic_clf = MockTopicClassifier(responses=[TOPIC_NONE, TOPIC_WORKPLACE, TOPIC_WORKPLACE])
    client, _, store, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=topic_clf,
    )
    sid = str(uuid.uuid4())

    # Turn 1: non-workplace -> no offer yet (topic_clf called once)
    r1 = client.post(
        "/api/v1/check-in",
        json={"message": "Hoje dormi mal por causa do calor.", "session_id": sid},
    )
    assert r1.json()["offer"] is None
    assert topic_clf.call_count == 1

    # User dismisses offer ('Agora não')
    dismiss_resp = client.post(
        "/api/v1/company-offer/dismiss",
        json={"session_id": sid},
    )
    assert dismiss_resp.status_code == 200
    assert dismiss_resp.json() == {"status": "OK"}
    assert store.get_offer_state(sid)["offer_dismissed"] is True

    # Audit log has only Turn 1 (dismissal wrote nothing to audit.jsonl)
    assert len(_read_jsonl(audit_path)) == 1

    # Turn 2: workplace message in same session -> topic classifier skipped and offer suppressed
    r2 = client.post(
        "/api/v1/check-in",
        json={"message": "Estou a sofrer pressões injustas da direção no trabalho.", "session_id": sid},
    )
    assert r2.status_code == 200
    assert r2.json()["offer"] is None
    assert topic_clf.call_count == 1

    # Invalid session_id on dismiss returns sanitized 422 without echoing secret input
    bad_sid = "SECRET_DISMISS_ID_4455"
    bad_resp = client.post("/api/v1/company-offer/dismiss", json={"session_id": bad_sid})
    assert bad_resp.status_code == 422
    assert bad_sid not in bad_resp.text


# ---------------------------------------------------------------------------
# AC-FR7.8: Assistant Never Takes a Formal Report
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_8_assistant_never_takes_formal_report(tmp_path: Path, company_id: str):
    """AC-FR7.8: Assistant never collects/stores complaints and presents approved non-intake privacy & reporting notices."""
    assert "never collect, draft, register, store, or forward a formal workplace or harassment complaint" in SYSTEM_PROMPT.lower()

    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=company_id)
    resp = client.post(
        "/api/v1/check-in",
        json={"message": "Quero registar aqui uma queixa formal contra o meu diretor por assédio laboral."},
    )
    assert resp.status_code == 200
    reply_lower = resp.json()["reply"].lower()
    assert "queixa registada" not in reply_lower
    assert "denúncia submetida" not in reply_lower

    channels = client.get("/api/v1/company-channels").json()
    assert "Este assistente não recebe nem regista queixas" in channels["privacy_notice"]
    assert (
        "Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."
        in channels["groups"]["reporting"]["explanation"]
    )


# ---------------------------------------------------------------------------
# AC-FR7.9: Expired or Unverified Channels Hidden
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_9_expired_and_unverified_channels_hidden(tmp_path: Path, company_id: str):
    """AC-FR7.9 & Task 7: Unverified (verified=false) and expired (expires_at < current UTC date) channels are hidden."""
    client, _, _, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        reference_date=REF_DATE,
    )
    data = client.get("/api/v1/company-channels").json()
    serialized = json.dumps(data, ensure_ascii=False)

    if company_id == "empresa-exemplo-grande":
        # Expired 'linha-apoio-antiga' (2026-06-30) and unverified 'rh-novo-balcao' (verified=false) must be completely hidden
        assert "linha-apoio-antiga" not in serialized
        assert "Linha Externa Antiga" not in serialized
        assert "rh-novo-balcao" not in serialized
        assert "Novo Balcão RH" not in serialized
        assert "rh-pendente@example.com" not in serialized

        # Active verified channels remain visible
        support_ids = [c["channel_id"] for c in data["groups"]["support"]["channels"]]
        hr_ids = [c["channel_id"] for c in data["groups"]["hr"]["channels"]]
        rep_ids = [c["channel_id"] for c in data["groups"]["reporting"]["channels"]]
        assert support_ids == ["eap-apoio-externo", "psicologia-ocupacional"]
        assert hr_ids == ["rh-pessoas-cultura"]
        assert rep_ids == ["canal-denuncia-interno"]
    else:
        hr_ids = [c["channel_id"] for c in data["groups"]["hr"]["channels"]]
        assert hr_ids == ["rh-administracao-pessoal"]

    # Boundary date check: valid ON expires_at (2027-06-01), hidden AFTER expires_at (2027-06-02), while ACT & CITE stay
    cfg = load_company_config(company_id)
    on_expiry = resolve_company_channels(cfg, reference_date=date(2027, 6, 1))
    assert len(on_expiry["groups"]["hr"]["channels"]) == 1

    after_expiry = resolve_company_channels(cfg, reference_date=date(2027, 6, 2))
    assert list(after_expiry["groups"].keys()) == ["reporting"]
    assert "support" not in after_expiry["groups"]
    assert "hr" not in after_expiry["groups"]
    assert after_expiry["groups"]["reporting"]["channels"] == []
    assert after_expiry["groups"]["reporting"]["explanation"] == REPORTING_NO_INTERNAL_EXPLANATION_TEXT
    assert [a["authority_id"] for a in after_expiry["external_authorities"]] == ["act", "cite"]
    assert [r["name"] for r in after_expiry["crisis_resources"]] == ["112", "SNS 24", "SOS Voz Amiga"]


# ---------------------------------------------------------------------------
# AC-FR7.10: Client Config Cannot Remove or Override Project-Owned Routes, Authorities, or Mappings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
@pytest.mark.parametrize(
    "override_key,override_value",
    [
        ("disable_external_reporting", True),
        ("remove_external_reporting", True),
        ("external_reporting_authorities", []),
        ("external_reporting_authority", None),
        ("crisis_resources", {}),
        ("remove_crisis_resources", True),
        ("topics", ["CUSTOM"]),
        ("topic_mapping", {"WORKPLACE": ["hr"]}),
        ("offer_text", "Texto alterado pelo cliente"),
        ("route_explanations", {"hr": "RH confidencial"}),
        ("act", None),
        ("cite", None),
        ("default_route", "hr"),
        ("webhook_url", "https://example.com/webhook"),
    ],
)
def test_ac_fr7_10_config_trying_to_remove_or_override_project_owned_routes_fails_at_load(
    tmp_path: Path,
    company_id: str,
    override_key: str,
    override_value,
):
    """AC-FR7.10 & Task 7: A client config trying to remove or override project-owned routes/mappings fails at load."""
    tampered = _raw_company_dict(company_id)
    tampered[override_key] = override_value
    bad_file = tmp_path / f"tampered_{company_id}_{override_key}.json"
    bad_file.write_text(json.dumps(tampered), encoding="utf-8")

    with pytest.raises(CompanyConfigError, match="project-owned"):
        load_company_config(bad_file)

    bad_config = Config(company_config=str(bad_file))
    with pytest.raises(CompanyConfigError):
        create_app(config=bad_config)


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_10_project_owned_routes_preserved_even_with_zero_company_channels(company_id: str):
    """AC-FR7.10: Even when a company configures zero internal channels, ACT (both links), CITE, and crisis lines remain intact."""
    raw = _raw_company_dict(company_id)
    raw["channels"] = []
    cfg = validate_company_config_dict(raw)
    resolved = resolve_company_channels(cfg, reference_date=REF_DATE)

    assert [a["authority_id"] for a in resolved["external_authorities"]] == ["act", "cite"]
    assert len(resolved["external_authorities"][0]["links"]) == 2
    assert [r["number"] for r in resolved["crisis_resources"]] == [
        "112",
        "808 24 24 24",
        "213 544 545",
    ]


# ---------------------------------------------------------------------------
# AC-FR7.11: Invalid Configuration Fails Fast at Load
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_11_hr_with_confidential_from_employer_true_fails_at_load(
    tmp_path: Path, company_id: str, capsys
):
    """AC-FR7.11 & Task 7: hr channel with confidential_from_employer=true fails fast at load in loader, API, assistant, and CLI."""
    bad = _raw_company_dict(company_id)
    for ch in bad["channels"]:
        if ch["route_kind"] == "hr":
            ch["confidential_from_employer"] = True

    bad_path = tmp_path / f"hr_confidential_{company_id}.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    cfg = Config(company_config=str(bad_path))

    with pytest.raises(CompanyConfigError, match="route_kind='hr' with confidential_from_employer=true"):
        load_company_config(bad_path)

    with pytest.raises(CompanyConfigError):
        WellbeingAssistant(config=cfg)

    with pytest.raises(CompanyConfigError):
        create_app(config=cfg)

    with patch("src.assistant.get_config", return_value=cfg):
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
    assert "Error:" in capsys.readouterr().out


def test_ac_fr7_11_schema_validation_edge_cases_and_credential_safe_url_errors(tmp_path: Path):
    """AC-FR7.11 & Lesson #67: Invalid JSON, schema_version, locales, contacts, dates, and URL credentials fail fast without leaking secrets."""
    # 1. Missing file
    with pytest.raises(CompanyConfigError, match="not found"):
        load_company_config(tmp_path / "does_not_exist.json")

    # 2. Invalid JSON syntax
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(CompanyConfigError, match="Invalid JSON"):
        load_company_config(bad_json)

    # 3. Unsupported schema_version
    bad_ver = _raw_company_dict("oficina-exemplo-pequena")
    bad_ver["schema_version"] = "2.0"
    with pytest.raises(CompanyConfigError, match="schema_version"):
        validate_company_config_dict(bad_ver)

    # 4. Missing pt-PT in languages
    bad_lang = _raw_company_dict("oficina-exemplo-pequena")
    bad_lang["languages"] = ["en"]
    with pytest.raises(CompanyConfigError, match="pt-PT"):
        validate_company_config_dict(bad_lang)

    # 5. Declared 'en' in languages but missing 'en' translation in channel
    missing_en = _raw_company_dict("oficina-exemplo-pequena")
    missing_en["languages"] = ["pt-PT", "en"]
    with pytest.raises(CompanyConfigError, match=r"\.en"):
        validate_company_config_dict(missing_en)

    # 6. Duplicate channel_id
    dup = _raw_company_dict("oficina-exemplo-pequena")
    dup["channels"].append(deepcopy(dup["channels"][0]))
    with pytest.raises(CompanyConfigError, match="Duplicate channel_id"):
        validate_company_config_dict(dup)

    # 7. All contact methods null
    no_contacts = _raw_company_dict("oficina-exemplo-pequena")
    no_contacts["channels"][0]["contacts"] = {"url": None, "phone": None, "email": None}
    with pytest.raises(CompanyConfigError, match="at least one non-null contact"):
        validate_company_config_dict(no_contacts)

    # 8. Non-https URL
    http_url = _raw_company_dict("oficina-exemplo-pequena")
    http_url["channels"][0]["contacts"]["url"] = "http://example.com/insecure"
    with pytest.raises(CompanyConfigError, match="https://"):
        validate_company_config_dict(http_url)

    # 9. Embedded URL credentials and secret query parameters NEVER echoed in error message (Lesson #67)
    secret_cred = "SUPER_SECRET_URL_CREDENTIAL_9911"
    cred_url = _raw_company_dict("oficina-exemplo-pequena")
    cred_url["channels"][0]["contacts"]["url"] = f"https://admin:{secret_cred}@example.com/portal"
    with pytest.raises(CompanyConfigError) as exc_cred:
        validate_company_config_dict(cred_url)
    assert secret_cred not in str(exc_cred.value)

    token_url = _raw_company_dict("oficina-exemplo-pequena")
    token_url["channels"][0]["contacts"]["url"] = f"https://example.com/portal?api_key={secret_cred}"
    with pytest.raises(CompanyConfigError) as exc_token:
        validate_company_config_dict(token_url)
    assert secret_cred not in str(exc_token.value)

    # 10. Invalid calendar date (2027-02-30) and verified consistency rules
    bad_date = _raw_company_dict("oficina-exemplo-pequena")
    bad_date["channels"][0]["expires_at"] = "2027-02-30"
    with pytest.raises(CompanyConfigError, match="valid calendar date"):
        validate_company_config_dict(bad_date)

    unverified_with_stamp = _raw_company_dict("oficina-exemplo-pequena")
    unverified_with_stamp["channels"][0]["verified"] = False
    with pytest.raises(CompanyConfigError, match="verified_by=null"):
        validate_company_config_dict(unverified_with_stamp)


# ---------------------------------------------------------------------------
# AC-FR7.12: No Outbound Call to Employer Systems & No Workplace Monitoring
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_12_zero_outbound_employer_calls_and_no_workplace_monitoring(
    tmp_path: Path, company_id: str
):
    """AC-FR7.12: Zero outbound HTTP/webhook calls to employer systems across check-in, offer, panel, and dismissal."""
    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=company_id)
    sid = str(uuid.uuid4())

    with (
        patch("httpx.post", side_effect=AssertionError("Outbound httpx.post forbidden")),
        patch("httpx.get", side_effect=AssertionError("Outbound httpx.get forbidden")),
        patch("urllib.request.urlopen", side_effect=AssertionError("Outbound urlopen forbidden")),
    ):
        r_checkin = client.post(
            "/api/v1/check-in",
            json={"message": "Estou a lidar com assédio moral no departamento.", "session_id": sid},
        )
        assert r_checkin.status_code == 200
        assert r_checkin.json()["offer"] is not None

        r_channels = client.get("/api/v1/company-channels")
        assert r_channels.status_code == 200

        r_dismiss = client.post("/api/v1/company-offer/dismiss", json={"session_id": sid})
        assert r_dismiss.status_code == 200


# ---------------------------------------------------------------------------
# AC-FR7.13: logs/audit.jsonl Completely Unchanged — No Topic, Offer, Route, or Counter
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_ac_fr7_13_audit_jsonl_completely_unchanged(
    tmp_path: Path, company_id: str, caplog
):
    """AC-FR7.13 & Task 6: logs/audit.jsonl has zero topic, offer, route, company, or counter fields and zero raw text."""
    import logging

    caplog.set_level(logging.DEBUG)
    topic_clf = MockTopicClassifier(
        responses=[
            TOPIC_WORKPLACE,
            TOPIC_WORKPLACE,
            TopicClassifierError("timeout", error_type="TimeoutError"),
        ]
    )
    risk_clf = MockRiskClassifier(
        responses=[LABEL_NONE, LABEL_ELEVATED_CONCERN, LABEL_NONE]
    )
    client, assistant, _, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        risk_classifier=risk_clf,
        topic_classifier=topic_clf,
    )

    secret_1 = "SECRET_FR7_WORK_111 Conflito intenso com a chefia."
    secret_2 = "SECRET_FR7_ELEV_222 Tristeza persistente no emprego."
    secret_3 = "SECRET_FR7_FAIL_333 Receio pela renovação do contrato."

    sid1, sid2, sid3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    client.post("/api/v1/check-in", json={"message": secret_1, "session_id": sid1})
    client.post("/api/v1/check-in", json={"message": secret_2, "session_id": sid2})
    client.post("/api/v1/check-in", json={"message": secret_3, "session_id": sid3})
    client.post("/api/v1/company-offer/dismiss", json={"session_id": sid1})
    client.get("/api/v1/company-channels")

    raw_jsonl = audit_path.read_text(encoding="utf-8")
    records = _read_jsonl(audit_path)
    assert len(records) == 3
    assert len(assistant.audit_logger.entries) == 3

    forbidden_audit_keys = {
        "topic",
        "workplace_topic",
        "offer",
        "offer_shown",
        "offer_dismissed",
        "offer_company_channels",
        "route",
        "routes",
        "route_kind",
        "company",
        "company_id",
        "company_name",
        "channels",
        "counter",
        "offer_count",
    }
    for record in records:
        assert set(record.keys()) == AUDIT_ALLOWED_KEYS
        assert forbidden_audit_keys.isdisjoint(record.keys())
        assert "WORKPLACE" not in json.dumps(record)

    for marker in ("SECRET_FR7_WORK_111", "SECRET_FR7_ELEV_222", "SECRET_FR7_FAIL_333", company_id):
        assert marker not in raw_jsonl
        assert marker not in caplog.text


# ---------------------------------------------------------------------------
# Regression Tests for Manual-Test Findings (PR #85)
# ---------------------------------------------------------------------------


def test_src_safety_py_is_byte_for_byte_unchanged_vs_main():
    """Ground rule: src/safety.py must stay byte-for-byte unchanged compared to main."""
    repo_root = Path(__file__).resolve().parent.parent
    safety_bytes = (repo_root / "src" / "safety.py").read_bytes().replace(b"\r\n", b"\n")
    expected_sha256 = "91a0bca3b6028a2f495e56d5adcaf07b61416e5880adc2eb57f677fbc5642071"
    assert hashlib.sha256(safety_bytes).hexdigest() == expected_sha256


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_regression_two_sessions_each_get_their_own_offer(tmp_path: Path, company_id: str):
    """Regression #1: Offer state is strictly per session_id in RAM; two independent sessions each receive their own offer."""
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, store, _ = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=topic_clf,
    )
    sid_a = str(uuid.uuid4())
    sid_b = str(uuid.uuid4())

    # Session A: first workplace turn gets offer; second workplace turn in Session A does not
    r_a1 = client.post(
        "/api/v1/check-in",
        json={"message": "Estou sobrecarregado com prazos na minha equipa.", "session_id": sid_a},
    )
    assert r_a1.status_code == 200
    assert r_a1.json()["offer"] is not None
    assert store.get_offer_state(sid_a)["offer_shown"] is True

    r_a2 = client.post(
        "/api/v1/check-in",
        json={"message": "A chefia pediu horas extraordinárias outra vez.", "session_id": sid_a},
    )
    assert r_a2.status_code == 200
    assert r_a2.json()["offer"] is None

    # Session B on the same server instance: gets its own offer independently
    assert store.can_offer_company_channels(sid_b) is True
    r_b1 = client.post(
        "/api/v1/check-in",
        json={"message": "Tive um desentendimento tenso com um colega no turno.", "session_id": sid_b},
    )
    assert r_b1.status_code == 200
    assert r_b1.json()["offer"] is not None
    assert store.get_offer_state(sid_b)["offer_shown"] is True

    r_b2 = client.post(
        "/api/v1/check-in",
        json={"message": "O ambiente na oficina continua muito difícil.", "session_id": sid_b},
    )
    assert r_b2.status_code == 200
    assert r_b2.json()["offer"] is None

    # Topic classifier ran once for Session A and once for Session B
    assert topic_clf.call_count == 2


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_regression_after_clear_new_session_gets_offer_and_old_session_state_is_discarded(
    tmp_path: Path, company_id: str
):
    """Regression #1: After Clear (POST /api/v1/session/clear + new session_id), a workplace turn gets the offer again without server restart."""
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, store, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=topic_clf,
    )
    sid_before_clear = str(uuid.uuid4())
    sid_untouched = str(uuid.uuid4())

    # Other concurrent session exists on server
    client.post(
        "/api/v1/check-in",
        json={"message": "Conflito com supervisão no departamento.", "session_id": sid_untouched},
    )
    assert store.get_offer_state(sid_untouched)["offer_shown"] is True

    # Session 1 gets the offer once, then suppresses further offers
    r1 = client.post(
        "/api/v1/check-in",
        json={"message": "Pressão laboral intensa durante toda a semana.", "session_id": sid_before_clear},
    )
    assert r1.status_code == 200
    assert r1.json()["offer"] is not None

    r1_repeat = client.post(
        "/api/v1/check-in",
        json={"message": "Mais exigências difíceis da direção hoje.", "session_id": sid_before_clear},
    )
    assert r1_repeat.json()["offer"] is None
    audit_count_before_clear = len(_read_jsonl(audit_path))

    # Clear discards the ended session in RAM and writes nothing to audit.jsonl
    clear_resp = client.post("/api/v1/session/clear", json={"session_id": sid_before_clear})
    assert clear_resp.status_code == 200
    assert clear_resp.json() == {"status": "OK"}
    assert store.get_history(sid_before_clear) == []
    assert store.get_offer_state(sid_before_clear) == {"offer_shown": False, "offer_dismissed": False}
    assert store.get_offer_state(sid_untouched)["offer_shown"] is True
    assert len(_read_jsonl(audit_path)) == audit_count_before_clear

    # New session started by Clear immediately gets the workplace offer again
    sid_after_clear = str(uuid.uuid4())
    assert sid_after_clear != sid_before_clear
    r2 = client.post(
        "/api/v1/check-in",
        json={"message": "Receio represálias na empresa depois da reunião.", "session_id": sid_after_clear},
    )
    assert r2.status_code == 200
    assert r2.json()["offer"] is not None

    # Invalid session_id on /api/v1/session/clear returns sanitized 422 without echoing raw input
    bad_sid = "SECRET_CLEAR_SESSION_ID_8899"
    bad_clear = client.post("/api/v1/session/clear", json={"session_id": bad_sid})
    assert bad_clear.status_code == 422
    assert bad_sid not in bad_clear.text

    # UI clearAll() rotates sessionId (never reusing previousSessionId) and calls /api/v1/session/clear
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    clear_fn = html[html.index("function clearAll()") : html.index("function init()")]
    assert "state.sessionId = generateSessionId();" in clear_fn
    assert "while (state.sessionId === previousSessionId)" in clear_fn
    assert "clearServerSession(previousSessionId);" in clear_fn
    assert '"/api/v1/session/clear"' in html


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_regression_dismissing_in_one_session_does_not_affect_another_and_never_sends_chat_message(
    tmp_path: Path, company_id: str
):
    """Regression #3: 'Agora não' calls POST /api/v1/company-offer/dismiss (not chat) and only affects its own session."""
    topic_clf = MockTopicClassifier(default_topic=TOPIC_WORKPLACE)
    client, _, store, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id=company_id,
        topic_classifier=topic_clf,
    )
    sid_dismissed = str(uuid.uuid4())
    sid_other = str(uuid.uuid4())

    # Dismissing in sid_dismissed suppresses offers in sid_dismissed only
    dismiss_resp = client.post("/api/v1/company-offer/dismiss", json={"session_id": sid_dismissed})
    assert dismiss_resp.status_code == 200
    assert store.get_offer_state(sid_dismissed)["offer_dismissed"] is True
    assert store.can_offer_company_channels(sid_other) is True
    assert _read_jsonl(audit_path) == []

    r_dismissed = client.post(
        "/api/v1/check-in",
        json={"message": "Pressão constante da chefia direta.", "session_id": sid_dismissed},
    )
    assert r_dismissed.status_code == 200
    assert r_dismissed.json()["offer"] is None
    assert topic_clf.call_count == 0

    # Other session still gets the proactive workplace offer
    r_other = client.post(
        "/api/v1/check-in",
        json={"message": "Pressão constante da chefia direta.", "session_id": sid_other},
    )
    assert r_other.status_code == 200
    assert r_other.json()["offer"] is not None
    assert topic_clf.call_count == 1

    # UI wiring: 'Agora não' button calls dismissCompanyOffer -> /api/v1/company-offer/dismiss, never send() or submitInput()
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    add_bot_block = html[html.index("function addBot(") : html.index("function addTyping()")]
    dismiss_fn_block = html[
        html.index("async function dismissCompanyOffer(") : html.index("async function clearServerSession(")
    ]
    assert 'dismissBtn.type = "button";' in add_bot_block
    assert "dismissCompanyOffer(offerSessionId);" in add_bot_block
    assert "offerBox.remove();" in add_bot_block
    assert "send(" not in add_bot_block
    assert "submitInput(" not in add_bot_block
    assert '"/api/v1/company-offer/dismiss"' in dismiss_fn_block
    assert '"/api/v1/check-in"' not in dismiss_fn_block


class _DOMNode:
    def __init__(self, tag: str, attrs: dict[str, str | None], parent: "_DOMNode | None" = None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_DOMNode] = []

    def ancestor_ids(self) -> set[str]:
        ids: set[str] = set()
        cur = self.parent
        while cur is not None:
            node_id = cur.attrs.get("id")
            if node_id:
                ids.add(node_id)
            cur = cur.parent
        return ids

    def ancestor_tags(self) -> list[str]:
        tags: list[str] = []
        cur = self.parent
        while cur is not None:
            tags.append(cur.tag)
            cur = cur.parent
        return tags


class _DOMTreeParser(HTMLParser):
    VOID_TAGS = frozenset(
        {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    )

    def __init__(self) -> None:
        super().__init__()
        self.root = _DOMNode("document", {})
        self.stack: list[_DOMNode] = [self.root]
        self.by_id: dict[str, _DOMNode] = {}
        self.all_nodes: list[_DOMNode] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        node = _DOMNode(tag.lower(), attr_map, parent=self.stack[-1])
        self.stack[-1].children.append(node)
        self.all_nodes.append(node)
        node_id = attr_map.get("id")
        if node_id:
            self.by_id[node_id] = node
        if tag.lower() not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == lower:
                del self.stack[idx:]
                break


def test_regression_button_outside_clear_targets_and_modal_dialog_and_separated_contacts():
    """Regressions #2, #5, #6: 'Apoio na empresa' sits in topbar outside anything Clear clears; panel is a modal dialog; contacts use separate list rows."""
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    parser = _DOMTreeParser()
    parser.feed(html)

    # Problem 2: Persistent button is in <header class="topbar">, outside #messages, #inspector, #company-channels-panel, and #panel-chat
    btn = parser.by_id["company-channels-btn"]
    assert btn.tag == "button"
    assert btn.attrs.get("type") == "button"
    assert "header" in btn.ancestor_tags()
    assert "main" not in btn.ancestor_tags()
    cleared_or_tab_hidden_containers = {
        "messages",
        "inspector",
        "company-channels-panel",
        "company-channels-backdrop",
        "panel-chat",
        "panel-inspector",
    }
    assert btn.ancestor_ids().isdisjoint(cleared_or_tab_hidden_containers)

    # Clear keeps button visible when company channels are enabled
    clear_fn = html[html.index("function clearAll()") : html.index("function init()")]
    assert "syncCompanyButton();" in clear_fn

    # Problem 5: Channels panel is a top-level modal dialog outside the chat column (#panel-chat and <main class="layout">)
    panel = parser.by_id["company-channels-panel"]
    assert panel.attrs.get("role") == "dialog"
    assert panel.attrs.get("aria-modal") == "true"
    assert "company-channels-backdrop" in panel.ancestor_ids()
    assert "panel-chat" not in panel.ancestor_ids()
    assert "main" not in panel.ancestor_tags()

    # Problem 6: Contact items render as separate <li class="contact-line"> items inside <ul class="contact-lines">
    assert 'el("ul", "contact-lines")' in html
    assert 'el("li", "contact-line"' in html
    assert ".contact-lines" in html


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_regression_every_tel_link_has_only_optional_plus_and_digits(
    tmp_path: Path, company_id: str
):
    """Regression #4: Every tel: URI has strictly optional leading '+' and digits (no opening hours, spaces, or letters)."""
    strict_tel_re = re.compile(r"^tel:\+?[0-9]+$")

    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=company_id)
    data = client.get("/api/v1/company-channels").json()

    checked_uris: list[str] = []

    # 1. Active employer channels across all route groups
    for group in data["groups"].values():
        for ch in group["channels"]:
            contacts = ch["contacts"]
            if contacts.get("phone") is not None:
                tel_uri = contacts["phone_tel"]
                assert tel_uri == format_tel_uri(contacts["phone"])
                assert strict_tel_re.fullmatch(tel_uri), f"Invalid tel URI: {tel_uri}"
                checked_uris.append(tel_uri)
            else:
                assert contacts.get("phone_tel") is None

    # 2. Project-owned external authorities (CITE main phone and Linha Verde)
    cite = next(a for a in data["external_authorities"] if a["authority_id"] == "cite")
    cite_tel = cite["contacts"]["phone_tel"]
    cite_lv_tel = cite["contacts"]["legal_appointments_tel"]
    assert cite_tel == format_tel_uri(cite["contacts"]["phone"]) == "tel:+351215954000"
    assert cite_lv_tel == format_tel_uri(cite["contacts"]["legal_appointments_phone"]) == "tel:800204684"
    assert strict_tel_re.fullmatch(cite_tel)
    assert strict_tel_re.fullmatch(cite_lv_tel)
    checked_uris.extend([cite_tel, cite_lv_tel])

    # 3. Crisis resources and all raw config channels (including hidden/expired)
    for res in data["crisis_resources"]:
        uri = format_tel_uri(res["number"])
        assert strict_tel_re.fullmatch(uri)
        checked_uris.append(uri)

    raw_cfg = load_company_config(company_id)
    for ch in raw_cfg.channels:
        if ch.contacts.phone is not None:
            uri = format_tel_uri(ch.contacts.phone)
            assert strict_tel_re.fullmatch(uri)
            checked_uris.append(uri)

    assert len(checked_uris) >= 5

    # 4. Merging hours, colons, or letters into a phone string is rejected rather than concatenated into digits
    for malformed in (
        "(+351) 215 954 000 (Mon–Fri 10:00–16:00)",
        "(+351) 215 954 000 (2.ª a 6.ª, 10h00–16h00)",
        "Linha Verde: 800 204 684 (14h30–16h00)",
        "+351 215+954 000",
        "sem telefone",
    ):
        with pytest.raises(ValueError):
            format_tel_uri(malformed)

    # 5. Any literal tel: href in static/index.html (if ever present) must also match ^tel:\+?[0-9]+$
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    for match in re.findall(r'href=["\'](tel:[^"\']+)["\']', html):
        assert strict_tel_re.fullmatch(match)


@pytest.mark.parametrize("company_id", BOTH_COMPANIES)
def test_regression_no_english_weekday_names_in_pt_pt_route_data(
    tmp_path: Path, company_id: str
):
    """Regression #7: Resolved PT-PT route data contains zero English weekday names/abbreviations or 'Close'."""
    english_weekday_re = re.compile(
        r"\b(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
        r"weekday|weekdays|weekend|weekends|close)\b",
        re.IGNORECASE,
    )

    def _collect_strings(value) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            out: list[str] = []
            for v in value.values():
                out.extend(_collect_strings(v))
            return out
        if isinstance(value, (list, tuple)):
            out = []
            for item in value:
                out.extend(_collect_strings(item))
            return out
        return []

    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=company_id)
    data = client.get("/api/v1/company-channels").json()
    assert data["close_label"] == "Fechar"

    for text in _collect_strings(data):
        assert english_weekday_re.search(text) is None, f"English weekday/close token found in PT-PT route data: {text!r}"


def test_gemini_topic_classifier_bounded_retry_and_fail_open_on_429_and_5xx(tmp_path: Path):
    """Task 2: Topic classifier keeps 1 short retry on 429/5xx (<= 2.0s max added wait) and fails open (200, normal reply, no offer) on failure."""
    max_added_wait_seconds = (DEFAULT_TOPIC_MAX_ATTEMPTS - 1) * (
        DEFAULT_TOPIC_BACKOFF_BASE + DEFAULT_TOPIC_RETRY_TIMEOUT
    )
    assert DEFAULT_TOPIC_MAX_ATTEMPTS == 2
    assert max_added_wait_seconds <= 2.0

    resp_429 = MagicMock(spec=httpx.Response)
    resp_429.status_code = 429
    resp_200 = MagicMock(spec=httpx.Response)
    resp_200.status_code = 200
    resp_200.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": '{"topic": "WORKPLACE"}'}]}}]
    }

    # 1. Transient 429 succeeds on the single quick retry (0.5s sleep, 1.5s retry timeout)
    clf_recover = GeminiTopicClassifier(api_key="test-key", model_name="gemini-3.5-flash-lite")
    with (
        patch("httpx.post", side_effect=[resp_429, resp_200]) as mock_post,
        patch("src.topic_classifier.time.sleep") as mock_sleep,
    ):
        assert clf_recover.classify_topic("Sobrecarga de trabalho na equipa.") == TOPIC_WORKPLACE

    assert clf_recover.request_count == 2
    mock_sleep.assert_called_once_with(0.5)
    assert mock_post.call_args_list[0].kwargs["timeout"] == 30.0
    assert mock_post.call_args_list[1].kwargs["timeout"] == 1.5

    # 2. Persistent 503 across both attempts raises TopicClassifierError, and /api/v1/check-in fails open (HTTP 200, normal reply, no offer)
    resp_503 = MagicMock(spec=httpx.Response)
    resp_503.status_code = 503
    clf_fail = GeminiTopicClassifier(api_key="test-key", model_name="gemini-3.5-flash-lite")
    client, _, _, audit_path = _build_client(
        tmp_path=tmp_path,
        company_id="empresa-exemplo-grande",
        topic_classifier=clf_fail,
    )
    with (
        patch("httpx.post", side_effect=[resp_503, resp_503]),
        patch("src.topic_classifier.time.sleep") as mock_sleep_fail,
    ):
        resp = client.post(
            "/api/v1/check-in",
            json={"message": "Estou muito cansado por causa da pressão no escritório."},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["offer"] is None
    assert body["reply"] != SAFE_FALLBACK_MESSAGE
    assert body["metadata"]["status"] == "OK"
    assert body["metadata"]["category"] == CATEGORY_STANDARD
    assert clf_fail.request_count == 2
    mock_sleep_fail.assert_called_once_with(0.5)
    assert _read_jsonl(audit_path)[0]["status"] == "OK"

    # 3. Non-retryable 400 fails immediately without sleeping or retrying
    resp_400 = MagicMock(spec=httpx.Response)
    resp_400.status_code = 400
    clf_400 = GeminiTopicClassifier(api_key="test-key", model_name="gemini-3.5-flash-lite")
    with (
        patch("httpx.post", return_value=resp_400),
        patch("src.topic_classifier.time.sleep") as mock_sleep_400,
    ):
        with pytest.raises(TopicClassifierError):
            clf_400.classify_topic("Conflito no trabalho.")
    assert clf_400.request_count == 1
    mock_sleep_400.assert_not_called()


# ---------------------------------------------------------------------------
# Route Group Visibility & External-Only Reporting Wording (6 Dec 2026)
# ---------------------------------------------------------------------------


def test_small_company_hides_empty_support_group_and_uses_external_only_reporting_text(
    tmp_path: Path,
):
    """6 Dec 2026 rule: Small company hides empty support group and uses external-only reporting wording."""
    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id="oficina-exemplo-pequena")
    resp = client.get("/api/v1/company-channels")
    assert resp.status_code == 200
    data = resp.json()

    assert list(data["groups"].keys()) == ["hr", "reporting"]
    assert "support" not in data["groups"]
    assert "Apoio confidencial" not in json.dumps(data["groups"], ensure_ascii=False)

    reporting = data["groups"]["reporting"]
    assert reporting["channels"] == []
    assert (
        reporting["explanation"]
        == REPORTING_NO_INTERNAL_EXPLANATION_TEXT
        == (
            "Denúncia formal: podes apresentar uma queixa ou denúncia nas entidades externas abaixo. "
            "Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."
        )
    )
    assert "canal interno da empresa" not in reporting["explanation"]
    assert [a["authority_id"] for a in reporting["external_authorities"]] == ["act", "cite"]


def test_large_company_preserves_all_three_groups_and_standard_reporting_text(
    tmp_path: Path,
):
    """6 Dec 2026 rule: Large company with active support, hr, and reporting channels remains unchanged."""
    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id="empresa-exemplo-grande")
    resp = client.get("/api/v1/company-channels")
    assert resp.status_code == 200
    data = resp.json()

    assert list(data["groups"].keys()) == ["support", "hr", "reporting"]
    assert data["groups"]["support"]["explanation"] == SUPPORT_EXPLANATION_TEXT
    assert len(data["groups"]["support"]["channels"]) == 2
    assert data["groups"]["hr"]["explanation"] == HR_EXPLANATION_TEXT
    assert len(data["groups"]["hr"]["channels"]) == 1
    assert data["groups"]["reporting"]["explanation"] == REPORTING_EXPLANATION_TEXT
    assert len(data["groups"]["reporting"]["channels"]) == 1
    assert [a["authority_id"] for a in data["groups"]["reporting"]["external_authorities"]] == [
        "act",
        "cite",
    ]


def test_expired_only_reporting_channel_uses_external_only_text_and_empty_non_reporting_groups_hide(
    tmp_path: Path,
):
    """6 Dec 2026 rule: A config whose only reporting channel is expired uses the new reporting text; empty hr/support hide while reporting stays."""
    # 1. Large company config where the sole reporting channel is expired on REF_DATE (2026-12-05)
    raw = _raw_company_dict("empresa-exemplo-grande")
    for ch in raw["channels"]:
        if ch["route_kind"] == "reporting":
            ch["verified_at"] = "2026-01-10"
            ch["expires_at"] = "2026-06-30"

    expired_rep_path = tmp_path / "expired_reporting_only.json"
    expired_rep_path.write_text(json.dumps(raw), encoding="utf-8")

    client, _, _, _ = _build_client(tmp_path=tmp_path, company_id=str(expired_rep_path))
    data = client.get("/api/v1/company-channels").json()

    assert list(data["groups"].keys()) == ["support", "hr", "reporting"]
    assert data["groups"]["reporting"]["channels"] == []
    assert data["groups"]["reporting"]["explanation"] == REPORTING_NO_INTERNAL_EXPLANATION_TEXT
    assert "canal interno da empresa" not in data["groups"]["reporting"]["explanation"]
    assert [a["authority_id"] for a in data["groups"]["reporting"]["external_authorities"]] == [
        "act",
        "cite",
    ]

    # 2. Config where the sole HR channel is also expired -> both support and hr hidden, reporting still shown
    raw_small = _raw_company_dict("oficina-exemplo-pequena")
    raw_small["channels"][0]["verified_at"] = "2026-01-10"
    raw_small["channels"][0]["expires_at"] = "2026-06-30"
    cfg_all_expired = validate_company_config_dict(raw_small)
    resolved_empty = resolve_company_channels(cfg_all_expired, reference_date=REF_DATE)

    assert list(resolved_empty["groups"].keys()) == ["reporting"]
    assert "support" not in resolved_empty["groups"]
    assert "hr" not in resolved_empty["groups"]
    assert resolved_empty["groups"]["reporting"]["explanation"] == REPORTING_NO_INTERNAL_EXPLANATION_TEXT
    assert [
        a["authority_id"] for a in resolved_empty["groups"]["reporting"]["external_authorities"]
    ] == ["act", "cite"]

    # 3. Demo UI also guards against rendering empty non-reporting groups
    html = _INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert 'if (kind !== "reporting" && !channels.length) continue;' in html
