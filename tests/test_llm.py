from unittest.mock import MagicMock, patch
import httpx
import pytest
from fastapi.testclient import TestClient

from src.api import create_app
from src.assistant import WellbeingAssistant
from src.config import Config
from src.llm import BaseLLMClient, GeminiLLMClient, LLMError, MockLLMClient, get_llm_client
from src.safety import RULE_LLM_FAIL_SAFE, SAFE_FALLBACK_MESSAGE


def test_mock_llm_empathetic_response():
    """Verify mock LLM returns an empathetic check-in reply within word limit (FR2.3)."""
    client = MockLLMClient()
    response = client.generate("Estou a ter um dia difícil e sinto-me sobrecarregado.")
    assert "compreendo" in response.lower() or "partilhares" in response.lower()
    assert len(response.split()) <= 120


def test_mock_llm_empathetic_response_is_gender_neutral():
    """Issue #70: Verify MockLLMClient uses gender-neutral 'Agradeço por partilhares' instead of 'Obrigado por partilhares'."""
    client = MockLLMClient()
    response = client.generate("Estou a ter um dia difícil e sinto-me sobrecarregado.")
    assert "Obrigado por partilhares" not in response
    assert "Agradeço por partilhares" in response


def test_mock_llm_off_topic_redirect():
    """Verify mock LLM redirects off-topic questions back to the check-in (FR1.3)."""
    client = MockLLMClient()
    response = client.generate("Qual é a capital de França?")
    assert "check-in de bem-estar" in response.lower()


def test_get_llm_client_factory():
    """Verify factory returns MockLLMClient for mock provider configuration."""
    config = Config(provider="mock")
    client = get_llm_client(config)
    assert isinstance(client, MockLLMClient)


def test_gemini_client_requires_configured_model_name():
    """Verify Gemini client raises ValueError if model name is not configured."""
    client = GeminiLLMClient(api_key="fake-key", model_name=None)
    with pytest.raises(ValueError, match="Model name must be configured"):
        client.generate("Hello")


def test_get_llm_client_gemini_without_llm_model_raises_error():
    """Verify get_llm_client raises ValueError when provider is gemini and LLM_MODEL is not set."""
    config = Config(provider="gemini", model_name=None)
    with pytest.raises(ValueError, match="LLM_MODEL is not set"):
        get_llm_client(config)


def test_gemini_llm_sends_api_key_in_header_never_in_url():
    """Verify GeminiLLMClient sends the API key in x-goog-api-key header and never in the URL."""
    secret_key = "super-secret-gemini-key-888"
    client = GeminiLLMClient(api_key=secret_key, model_name="gemini-2.5-flash")
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": "Compreendo perfeitamente o teu cansaço."}]}}
        ]
    }

    with patch("httpx.post", return_value=mock_resp) as mock_post:
        reply = client.generate("Hoje sinto-me exausto.", system_prompt="Instruções")

    assert reply == "Compreendo perfeitamente o teu cansaço."
    assert mock_post.call_count == 1
    args, kwargs = mock_post.call_args
    called_url = args[0] if args else kwargs["url"]

    assert secret_key not in called_url
    assert "key=" not in called_url
    assert "?" not in called_url
    assert kwargs["headers"]["x-goog-api-key"] == secret_key
    assert kwargs["headers"]["Content-Type"] == "application/json"


def test_gemini_llm_http_error_message_and_str_never_contain_key():
    """Verify HTTP errors raise a sanitized LLMError whose message, str(), and cause never contain the key."""
    secret_key = "super-secret-gemini-key-888"
    client = GeminiLLMClient(api_key=secret_key, model_name="gemini-2.5-flash")

    # In httpx, HTTPStatusError includes the request URL in str(exc)
    req = httpx.Request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={secret_key}")
    resp = httpx.Response(500, request=req)
    http_exc = httpx.HTTPStatusError("500 Internal Server Error", request=req, response=resp)

    with patch("httpx.post", side_effect=http_exc):
        with pytest.raises(LLMError) as exc_info:
            client.generate("Hoje sinto-me triste.")

    err = exc_info.value
    assert secret_key not in str(err)
    assert "key=" not in str(err)
    assert "?" not in str(err)
    assert secret_key not in err.message
    assert "key=" not in err.message
    assert "?" not in err.message
    assert "500" in str(err)
    assert "HTTPStatusError" in str(err)
    assert err.status_code == 500
    assert err.__cause__ is None


def test_gemini_llm_network_error_sanitized():
    """Verify network errors raise a sanitized LLMError without URL query parameters or keys."""
    secret_key = "super-secret-gemini-key-888"
    client = GeminiLLMClient(api_key=secret_key, model_name="gemini-2.5-flash")

    req = httpx.Request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={secret_key}")
    net_exc = httpx.ConnectError(f"Connection failed to url with key={secret_key}", request=req)

    with patch("httpx.post", side_effect=net_exc):
        with pytest.raises(LLMError) as exc_info:
            client.generate("Hoje sinto-me triste.")

    err = exc_info.value
    assert secret_key not in str(err)
    assert "key=" not in str(err)
    assert "?" not in str(err)
    assert secret_key not in err.message
    assert err.__cause__ is None


def test_conversation_fail_safe_on_gemini_llm_http_error(tmp_path):
    """Verify conversation fail-safe returns existing safe fallback with HTTP 503 unchanged when Gemini LLM fails."""
    secret_key = "super-secret-gemini-key-888"
    audit_file = tmp_path / "audit.jsonl"
    config = Config(
        provider="gemini",
        api_key=secret_key,
        model_name="gemini-2.5-flash",
        classifier_provider="mock",
        classifier_model="mock",
        audit_log_path=str(audit_file),
    )
    llm_client = GeminiLLMClient(api_key=secret_key, model_name="gemini-2.5-flash")
    assistant = WellbeingAssistant(config=config, llm_client=llm_client)
    app = create_app(assistant=assistant)
    test_client = TestClient(app)

    req = httpx.Request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={secret_key}")
    resp = httpx.Response(503, request=req)
    http_exc = httpx.HTTPStatusError("503 Service Unavailable", request=req, response=resp)

    with patch("httpx.post", side_effect=http_exc):
        response = test_client.post(
            "/api/v1/check-in",
            json={"message": "Hoje sinto-me muito sobrecarregado com as tarefas do trabalho."},
        )

    assert response.status_code == 503
    body = response.json()
    assert body["reply"] == SAFE_FALLBACK_MESSAGE
    assert "112" in body["reply"]
    assert "808 24 24 24" in body["reply"]
    assert "213 544 545" in body["reply"]
    assert secret_key not in response.text
    assert "key=" not in response.text
    assert "?" not in response.text

    meta = body["metadata"]
    assert meta["status"] == "ERROR"
    assert meta["rule_triggered"] == RULE_LLM_FAIL_SAFE
    assert meta["error_type"] == "HTTPStatusError"
