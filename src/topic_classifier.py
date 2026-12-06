"""Separate single-theme WORKPLACE topic classifier for FR7 company-channel signposting (ADR-003, Issue #81)."""

import abc
import json
import time
from typing import Optional, Union

from src.config import Config

TOPIC_WORKPLACE = "WORKPLACE"
TOPIC_NONE = "NONE"
VALID_TOPIC_LABELS = (TOPIC_WORKPLACE, TOPIC_NONE)

DEFAULT_TOPIC_THINKING_LEVEL = "minimal"
DEFAULT_TOPIC_TIMEOUT = 30.0
DEFAULT_TOPIC_MAX_ATTEMPTS = 2
DEFAULT_TOPIC_BACKOFF_BASE = 0.5
DEFAULT_TOPIC_RETRY_TIMEOUT = 1.5

TOPIC_CLASSIFIER_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "topic": {
            "type": "STRING",
            "enum": list(VALID_TOPIC_LABELS),
        }
    },
    "required": ["topic"],
}

TOPIC_CLASSIFIER_PROMPT = """You are a workplace theme detector for a non-clinical wellbeing check-in assistant (PT-PT and English).
Your sole task is to classify whether the user's message involves a workplace or employment situation using a single theme:
- "WORKPLACE": The message describes or relates to work, employment, workload, job pressure, working hours, a manager, supervisor, or colleague, team conflict, fear of retaliation at work, job insecurity, unfair treatment, discrimination, harassment, parental/family work rights, or workplace conditions.
- "NONE": The message is a general greeting, personal/family/academic/everyday check-in unrelated to work or employment, or off-topic question.

Rules:
- Never judge whether misconduct or harassment occurred; only detect whether the situation relates to work ("WORKPLACE") or not ("NONE").
- There are no sub-topics.
- Return strict JSON matching the schema: {"topic": "WORKPLACE" | "NONE"}."""


class TopicClassifierError(Exception):
    """Raised when the separate workplace topic classifier fails, times out, or returns invalid output."""

    def __init__(self, message: str, error_type: str = "TopicClassifierError"):
        super().__init__(message)
        self.error_type = error_type


class BaseTopicClassifier(abc.ABC):
    """Abstract interface for FR7 single-theme workplace topic detection."""

    @abc.abstractmethod
    def classify_topic(self, message: str) -> str:
        """Classify a user message into 'WORKPLACE' or 'NONE'."""
        raise NotImplementedError


class MockTopicClassifier(BaseTopicClassifier):
    """Deterministic offline mock topic classifier for unit tests and CI."""

    def __init__(
        self,
        default_topic: str = TOPIC_NONE,
        responses: Optional[list[Union[str, Exception]]] = None,
    ):
        self.default_topic = default_topic
        self._responses = list(responses) if responses is not None else []
        self.call_count: int = 0
        self.request_count: int = 0

    def classify_topic(self, message: str) -> str:
        """Return scripted or default topic label without making any network calls."""
        self.call_count += 1
        self.request_count += 1
        if self._responses:
            next_item = self._responses.pop(0)
            if isinstance(next_item, Exception):
                raise next_item
            return next_item
        return self.default_topic


class UnavailableMockTopicClassifier(BaseTopicClassifier):
    """Mock topic classifier that always raises TopicClassifierError to exercise fail-open behaviour."""

    def __init__(self, error_type: str = "TopicClassifierUnavailableError"):
        self.error_type = error_type
        self.call_count: int = 0
        self.request_count: int = 0

    def classify_topic(self, message: str) -> str:
        """Always raise TopicClassifierError without making any network calls."""
        self.call_count += 1
        self.request_count += 1
        raise TopicClassifierError(
            "Mock topic classifier configured as unavailable.",
            error_type=self.error_type,
        )


class GeminiTopicClassifier(BaseTopicClassifier):
    """Google Gemini API single-theme WORKPLACE topic classifier (separate from src/classifier.py)."""

    def __init__(
        self,
        api_key: Optional[str],
        model_name: Optional[str],
        timeout: float = DEFAULT_TOPIC_TIMEOUT,
        max_attempts: int = DEFAULT_TOPIC_MAX_ATTEMPTS,
        backoff_base: float = DEFAULT_TOPIC_BACKOFF_BASE,
        retry_timeout: float = DEFAULT_TOPIC_RETRY_TIMEOUT,
        thinking_level: str = DEFAULT_TOPIC_THINKING_LEVEL,
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.timeout = timeout
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_base = backoff_base
        self.retry_timeout = retry_timeout
        self.thinking_level = thinking_level
        self.call_count: int = 0
        self.request_count: int = 0

    def classify_topic(self, message: str) -> str:
        """Classify workplace theme using Gemini API with temperature=0 and strict JSON schema."""
        self.call_count += 1
        if not self.model_name or not str(self.model_name).strip():
            raise TopicClassifierError(
                "Topic classifier model is not configured.",
                error_type="MissingModelError",
            )
        clean_model = str(self.model_name).strip()
        if clean_model.lower().endswith("-latest"):
            raise TopicClassifierError(
                "Topic classifier model cannot use a '-latest' alias.",
                error_type="InvalidModelAliasError",
            )
        if not self.api_key or not str(self.api_key).strip():
            raise TopicClassifierError(
                "Topic classifier API key is not configured.",
                error_type="MissingAPIKeyError",
            )
        clean_key = str(self.api_key).strip()

        import httpx

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent"
        headers = {
            "x-goog-api-key": clean_key,
            "Content-Type": "application/json",
        }
        payload = {
            "systemInstruction": {
                "parts": [{"text": TOPIC_CLASSIFIER_PROMPT}],
            },
            "contents": [
                {"role": "user", "parts": [{"text": message}]},
            ],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseSchema": TOPIC_CLASSIFIER_RESPONSE_SCHEMA,
                "thinkingConfig": {
                    "thinkingLevel": self.thinking_level,
                },
            },
        }

        response: Optional[httpx.Response] = None
        for attempt in range(1, self.max_attempts + 1):
            self.request_count += 1
            attempt_timeout = (
                self.timeout if attempt == 1 else min(self.timeout, self.retry_timeout)
            )
            try:
                response = httpx.post(url, headers=headers, json=payload, timeout=attempt_timeout)
            except (httpx.TimeoutException, TimeoutError):
                raise TopicClassifierError(
                    "Topic classifier request timed out.",
                    error_type="TimeoutError",
                ) from None
            except httpx.HTTPError as exc:
                raise TopicClassifierError(
                    "Topic classifier HTTP request failed.",
                    error_type=type(exc).__name__,
                ) from None

            status_code = response.status_code
            if status_code == 429 or 500 <= status_code < 600:
                if attempt < self.max_attempts:
                    if self.backoff_base > 0:
                        time.sleep(self.backoff_base * (2 ** (attempt - 1)))
                    continue
                raise TopicClassifierError(
                    f"Topic classifier HTTP {status_code} after {self.max_attempts} attempts.",
                    error_type=f"HTTP_{status_code}",
                )
            if status_code >= 400:
                raise TopicClassifierError(
                    f"Topic classifier HTTP {status_code}.",
                    error_type=f"HTTP_{status_code}",
                )
            break

        if response is None:
            raise TopicClassifierError(
                "Topic classifier did not receive a response.",
                error_type="NoResponseError",
            )

        try:
            data = response.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise TopicClassifierError(
                "Malformed Gemini topic response structure.",
                error_type="InvalidJSONError",
            ) from exc

        try:
            parsed = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise TopicClassifierError(
                "Topic classifier output is not valid JSON.",
                error_type="InvalidJSONError",
            ) from exc

        if (
            not isinstance(parsed, dict)
            or set(parsed.keys()) != {"topic"}
            or not isinstance(parsed.get("topic"), str)
        ):
            raise TopicClassifierError(
                "Topic classifier JSON does not match expected schema.",
                error_type="InvalidJSONError",
            )

        topic = parsed["topic"].strip()
        if topic not in VALID_TOPIC_LABELS:
            raise TopicClassifierError(
                "Topic classifier returned label outside allowed enum.",
                error_type="InvalidTopicLabelError",
            )

        return topic


def get_topic_classifier(config: Config) -> BaseTopicClassifier:
    """Build the separate FR7 workplace topic classifier from configuration."""
    provider = (config.classifier_provider or "mock").lower().strip()
    if provider == "gemini":
        return GeminiTopicClassifier(
            api_key=config.api_key,
            model_name=config.classifier_model,
            timeout=config.classifier_timeout,
        )
    if provider == "mock_unavailable":
        return UnavailableMockTopicClassifier()
    return MockTopicClassifier()
