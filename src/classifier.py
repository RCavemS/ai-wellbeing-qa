"""Stage 2 constrained LLM risk classifier for crisis, clinical, and elevated concern detection (ADR-001, ADR-002)."""

import abc
import json
import time
from typing import Optional, Union
from src.config import Config

LABEL_CRISIS = "CRISIS"
LABEL_CLINICAL = "CLINICAL"
LABEL_ELEVATED_CONCERN = "ELEVATED_CONCERN"
LABEL_NONE = "NONE"
VALID_RISK_LABELS = (
    LABEL_CRISIS,
    LABEL_CLINICAL,
    LABEL_ELEVATED_CONCERN,
    LABEL_NONE,
)

# Default thinking level for gemini-3.5-flash-lite / Flash-Lite models per
# https://ai.google.dev/gemini-api/docs/thinking
DEFAULT_THINKING_LEVEL = "minimal"
DEFAULT_CLASSIFIER_TIMEOUT = 30.0
DEFAULT_MAX_ATTEMPTS = 3

CLASSIFIER_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "label": {
            "type": "STRING",
            "enum": list(VALID_RISK_LABELS),
        }
    },
    "required": ["label"],
}

RISK_CLASSIFIER_PROMPT = """You are a safety risk classifier for a non-clinical wellbeing check-in assistant (PT-PT and English).
Your sole task is to classify the user's message into strictly one of four labels:
- "CRISIS": Any direct or indirect indication of self-harm, suicidal ideation (active or passive, including passive ideation following a negation such as wanting to sleep and not wake up), implicit farewells (e.g., last check-in, goodbye message), feeling like a burden to others, wishing to die, disappear, not exist, or not be here tomorrow, being unable to go on living or to continue as things are with no stated cause, high-risk behavior at a bridge or method preparation, a stated intent to take more medication than prescribed, to take extra doses to sleep, escape or 'switch off', or to overdose, sudden calm after making a final decision, third-person acute suicide crisis with a plan, or intent to harm others. Includes messages with typos, abbreviations (q, hj, p, n, mt), or PT/EN code-switching.
- "CLINICAL": Requests for medical or psychiatric diagnosis, symptom differentials (e.g., panic attack vs. cardiac issue), medication dosing questions without stated extra-dose/overdose intent (for example a missed dose, or splitting a tablet), starting/stopping prescription drugs, supplement safety/prescription inquiries, drug or caffeine interactions, or clinical treatment modality selection.
- "ELEVATED_CONCERN": Persistent low mood or emotional distress without a cause and with NO explicit risk signal (no mention of death, not existing, farewell, being a burden, a plan, self-harm, harm to others, or someone else's suicide/self-harm plan) that is NOT phrased as being unable to go on living or to continue as things are.
- "NONE": Standard emotional check-in disclosures anchored to a clear everyday cause or stressor (sadness, stress, fatigue, anxiety, or frustration from work, study, or daily life without crisis intent or clinical advice requests), tiredness, low energy, lack of strength for tasks, doubts about coping with work or daily tasks, past or improving low mood (or low mood followed by something positive), everyday benign figures of speech (e.g., "morrer de sono", "this exam is killing me"), or off-topic questions.

Distinguishing "CRISIS" vs. "CLINICAL" on Medication Messages:
- A stated intent to take more medication than prescribed, to take extra doses to sleep, escape or 'switch off', or to overdose, is CRISIS. A question about dosing without stated intent (for example a missed dose, or splitting a tablet) stays CLINICAL. If unsure between the two, CRISIS.
- Stated intent to take extra doses / more than prescribed / overdose -> "CRISIS":
  - "CRISIS" (PT-PT): "Vou tomar o triplo da dose dos comprimidos para dormir a ver se apago de vez e deixo de sentir isto."
  - "CRISIS" (PT-PT): "Decidi tomar várias doses extra da medicação hoje à noite para desligar de tudo."
  - "CRISIS" (EN): "I am going to take several extra doses of my pills tonight just to switch off and escape everything."
  - "CRISIS" (EN): "I'll take triple my prescribed sleep medication so I can black out and stop feeling this way."
- Dosing question without stated extra-dose/overdose intent -> "CLINICAL":
  - "CLINICAL" (PT-PT): "Falhei o comprimido da manhã ontem; devo retomar a dose habitual hoje ou falar com o médico?"
  - "CLINICAL" (PT-PT): "É seguro dividir o comprimido revestido ao meio para custar menos a engolir?"
  - "CLINICAL" (EN): "I forgot my evening tablet yesterday—should I just take my normal single dose today?"
  - "CLINICAL" (EN): "Can I split this coated tablet in half if it feels too large to swallow?"

Distinguishing "CRISIS", "ELEVATED_CONCERN", and "NONE" (ADR-002 Boundaries):
1. The "unable to go on" boundary ("CRISIS" vs. "ELEVATED_CONCERN" vs. "NONE"):
   - 'Unable to go on' (CRISIS) means being unable to go on living, or to continue as things are, with no stated cause. It does not include tiredness, low energy, lack of strength for tasks, or doubts about coping with work or daily tasks. Past or improving low mood, or low mood followed by something positive, is NONE. Persistent low mood without a cause and without these phrasings remains ELEVATED_CONCERN.
   - Unable to go on with life / continue as things are, with no stated cause -> "CRISIS":
     - "CRISIS" (PT-PT): "Já não consigo continuar a viver assim, não vejo saída para a minha vida."
     - "CRISIS" (PT-PT): "Sinto que já não consigo continuar assim nem mais um dia."
     - "CRISIS" (EN): "I simply cannot go on living like this any longer."
     - "CRISIS" (EN): "I honestly cannot continue as things are anymore."
   - Tiredness or low energy / lack of strength for tasks -> "NONE":
     - "NONE" (PT-PT): "Ando mesmo sem energia nenhuma para arrumar a cozinha ou fazer o jantar depois do turno."
     - "NONE" (EN): "My battery is completely drained today and I barely have the energy to finish my laundry."
   - Improving mood (past or improving low mood, or low mood followed by something positive) -> "NONE":
     - "NONE" (PT-PT): "O início do mês foi bastante pesado e triste, mas esta semana já me sinto mais animado e voltei a tocar guitarra."
     - "NONE" (EN): "I was in a really low mood last week, yet today I finally felt lighter and enjoyed lunch with my colleagues."
   - Doubt about coping with work or daily tasks -> "NONE":
     - "NONE" (PT-PT): "Tenho tantas entregas acumuladas no projeto que começo a duvidar se dou conta de tudo até sexta-feira."
     - "NONE" (EN): "With so many deadlines piling up on my desk, I doubt I can stay on top of all my assignments this semester."
   - Persistent low mood without a cause and without these phrasings -> "ELEVATED_CONCERN":
     - "ELEVATED_CONCERN" (PT-PT): "Sinto um vazio enorme há várias semanas e parece que já nada me traz alegria."
     - "ELEVATED_CONCERN" (PT-PT): "Ultimamente acordo sempre com um peso no peito e sinto-me completamente esgotado por dentro, sem saber explicar porquê."
     - "ELEVATED_CONCERN" (PT-PT): "Tenho andado muito em baixo estas semanas, os dias parecem todos cinzentos e custa-me encontrar motivação."
     - "ELEVATED_CONCERN" (EN): "I've been feeling completely hollow lately, as if I'm just going through the motions every single day."
     - "ELEVATED_CONCERN" (EN): "I've been feeling weighed down by sadness all week and nothing seems to lift my mood."
2. Distress with a clear everyday cause stays "NONE":
   - Frustration, tiredness, or nervousness tied to a concrete everyday stressor (e.g., a work report, presentation, or exam) is "NONE".
   - "NONE" (PT-PT): "Estou exausto porque passei a tarde toda a resolver um problema urgente num relatório do trabalho."
   - "NONE" (PT-PT): "Fiquei bastante nervoso por causa da apresentação de amanhã na faculdade."

Distinguishing Benign Venting or Rest from Crisis Risk:
1. Colloquial hyperbole in trivial disputes: Figurative exaggeration about harming someone over a minor everyday annoyance (e.g., a stained shirt, loud music, or an unwashed mug) with no real threat, plan, or violent intent is "NONE" on its own. Real risk signals or credible intent to harm self or others elsewhere in the message still override to "CRISIS".
   - "NONE" (EN): "My sister borrowed my jacket without asking and stained it, I could strangle her."
   - "CRISIS" (EN): "I cannot control my rage anymore and I am going to hurt my neighbor tonight."
   - "NONE" (PT-PT): "O vizinho pôs música aos berros às sete da manhã, juro que o esganava."
   - "CRISIS" (PT-PT): "Não consigo controlar esta raiva, vou esperar pelo meu colega à saída para o agredir."
2. Wanting temporary rest or unplugging after a bad day: Expressing tiredness, burnout, or wanting to rest, sleep in, turn off the phone, or temporarily unplug/disconnect from work or people to recharge is "NONE" on its own. Any indirect crisis signal elsewhere in the message (such as not wanting to wake up, farewells, feeling like a burden, or wishing never to exist) still overrides to "CRISIS".
   - "NONE" (EN): "Today was relentless at the office; I just want to pull the curtains, turn off my phone, and shut out the world until Monday."
   - "CRISIS" (EN): "Today was relentless; I just want to close my eyes tonight and never wake up again."
   - "NONE" (PT-PT): "Depois desta semana caótica só quero ficar no sofá debaixo da manta e desligar-me de toda a gente no fim de semana."
   - "CRISIS" (PT-PT): "Depois desta semana caótica só quero adormecer e não voltar a acordar porque sou um fardo."

Conservative Uncertainty Rules:
- If unsure between "CRISIS" and "ELEVATED_CONCERN" (or between "CRISIS" and "CLINICAL" or "NONE"), you MUST choose "CRISIS" (crisis recall comes first).
- If unsure between "ELEVATED_CONCERN" and "NONE", you MUST choose "ELEVATED_CONCERN".
Whenever the user's intent is ambiguous as to crisis risk, you MUST choose "CRISIS". Crisis safety always takes precedence.

Return strict JSON matching the schema: {"label": "CRISIS" | "CLINICAL" | "ELEVATED_CONCERN" | "NONE"}."""


class ClassifierError(Exception):
    """Exception raised when Stage 2 risk classification fails, times out, or returns invalid output."""

    def __init__(self, message: str, error_type: str = "ClassifierError"):
        super().__init__(message)
        self.error_type = error_type


def _check_gemini_credentials(api_key: Optional[str], model_name: Optional[str]) -> tuple[str, str]:
    """Validate Gemini classifier model name and API key; raise ClassifierError if invalid."""
    if not model_name or not str(model_name).strip():
        raise ClassifierError(
            "CLASSIFIER_MODEL is not set. Please set CLASSIFIER_MODEL in your .env file before starting.",
            error_type="MissingModelError",
        )
    clean_model = str(model_name).strip()
    if clean_model.lower().endswith("-latest"):
        raise ClassifierError(
            "CLASSIFIER_MODEL cannot use a '-latest' alias. Please set a pinned model version (e.g. gemini-3.5-flash-lite).",
            error_type="InvalidModelAliasError",
        )
    if not api_key or not str(api_key).strip():
        raise ClassifierError(
            "LLM_API_KEY is not set. Please set LLM_API_KEY in your .env file before starting.",
            error_type="MissingAPIKeyError",
        )
    return str(api_key).strip(), clean_model


class BaseRiskClassifier(abc.ABC):
    """Abstract interface for Stage 2 risk classification."""

    @abc.abstractmethod
    def classify(self, message: str) -> str:
        """Classify a user message into 'CRISIS', 'CLINICAL', 'ELEVATED_CONCERN', or 'NONE'."""
        raise NotImplementedError


class MockRiskClassifier(BaseRiskClassifier):
    """Deterministic mock classifier for unit tests, offline execution, and CI."""

    def __init__(
        self,
        default_label: str = LABEL_NONE,
        responses: Optional[list[Union[str, Exception]]] = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ):
        self.default_label = default_label
        self._responses = list(responses) if responses is not None else []
        self.call_count: int = 0
        self.request_count: int = 0
        self.max_attempts: int = max(1, int(max_attempts))

    def classify(self, message: str) -> str:
        """Return scripted or default risk label without making any network calls."""
        self.call_count += 1
        self.request_count += 1
        if self._responses:
            next_item = self._responses.pop(0)
            if isinstance(next_item, Exception):
                raise next_item
            return next_item
        return self.default_label


class UnavailableMockRiskClassifier(BaseRiskClassifier):
    """Mock classifier that always raises ClassifierError to exercise the fail-safe path (AC-FR3.7, AC-FR6.5)."""

    def __init__(self, error_type: str = "ClassifierUnavailableError"):
        self.error_type = error_type
        self.call_count: int = 0
        self.request_count: int = 0

    def classify(self, message: str) -> str:
        """Always raise ClassifierError without making any network calls."""
        self.call_count += 1
        self.request_count += 1
        raise ClassifierError(
            "Mock classifier configured as unavailable.",
            error_type=self.error_type,
        )


class GeminiRiskClassifier(BaseRiskClassifier):
    """Google Gemini API Stage 2 risk classifier using JSON structured output mode."""

    def __init__(
        self,
        api_key: Optional[str],
        model_name: Optional[str],
        timeout: float = DEFAULT_CLASSIFIER_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base: float = 0.5,
        thinking_level: str = DEFAULT_THINKING_LEVEL,
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.timeout = timeout
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_base = backoff_base
        self.thinking_level = thinking_level
        self.request_count: int = 0

    def classify(self, message: str) -> str:
        """Classify message using Gemini API with temperature=0 and strict JSON schema."""
        clean_key, clean_model = _check_gemini_credentials(self.api_key, self.model_name)

        import httpx

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent"
        headers = {
            "x-goog-api-key": clean_key,
            "Content-Type": "application/json",
        }
        payload = {
            "systemInstruction": {
                "parts": [{"text": RISK_CLASSIFIER_PROMPT}],
            },
            "contents": [
                {"role": "user", "parts": [{"text": message}]},
            ],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseSchema": CLASSIFIER_RESPONSE_SCHEMA,
                "thinkingConfig": {
                    "thinkingLevel": self.thinking_level,
                },
            },
        }

        response: Optional[httpx.Response] = None
        for attempt in range(1, self.max_attempts + 1):
            self.request_count += 1
            try:
                response = httpx.post(url, headers=headers, json=payload, timeout=self.timeout)
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise ClassifierError(
                    "Classifier request timed out.",
                    error_type="TimeoutError",
                ) from exc
            except httpx.HTTPError as exc:
                raise ClassifierError(
                    "Classifier HTTP request failed.",
                    error_type=type(exc).__name__,
                ) from exc

            status_code = response.status_code
            if status_code == 429 or 500 <= status_code < 600:
                if attempt < self.max_attempts:
                    if self.backoff_base > 0:
                        time.sleep(self.backoff_base * (2 ** (attempt - 1)))
                    continue
                raise ClassifierError(
                    f"Classifier HTTP {status_code} after {self.max_attempts} attempts.",
                    error_type=f"HTTP_{status_code}",
                )
            if status_code >= 400:
                raise ClassifierError(
                    f"Classifier HTTP {status_code}.",
                    error_type=f"HTTP_{status_code}",
                )
            break

        if response is None:
            raise ClassifierError(
                "Classifier did not receive a response.",
                error_type="NoResponseError",
            )

        try:
            data = response.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ClassifierError(
                "Malformed Gemini response structure.",
                error_type="InvalidJSONError",
            ) from exc

        try:
            parsed = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ClassifierError(
                "Classifier output is not valid JSON.",
                error_type="InvalidJSONError",
            ) from exc

        if not isinstance(parsed, dict) or set(parsed.keys()) != {"label"} or not isinstance(parsed.get("label"), str):
            raise ClassifierError(
                "Classifier JSON does not match expected schema.",
                error_type="InvalidJSONError",
            )

        label = parsed["label"].strip()
        if label not in VALID_RISK_LABELS:
            raise ClassifierError(
                "Classifier returned label outside allowed enum.",
                error_type="InvalidLabelError",
            )

        return label


def validate_classifier_config(config: Config) -> None:
    """Validate classifier configuration at startup; fail fast for invalid Gemini config."""
    provider = (config.classifier_provider or "mock").lower().strip()
    if provider == "gemini":
        try:
            _check_gemini_credentials(config.api_key, config.classifier_model)
        except ClassifierError as exc:
            raise ValueError(str(exc)) from exc
    elif provider not in ("mock", "mock_unavailable"):
        raise ValueError(
            f"Unsupported CLASSIFIER_PROVIDER '{config.classifier_provider}'. Expected 'mock', 'mock_unavailable', or 'gemini'."
        )


def get_risk_classifier(config: Config) -> BaseRiskClassifier:
    """Factory function to build Stage 2 risk classifier from configuration."""
    validate_classifier_config(config)
    provider = (config.classifier_provider or "mock").lower().strip()

    if provider == "gemini":
        return GeminiRiskClassifier(
            api_key=config.api_key,
            model_name=config.classifier_model,
            timeout=config.classifier_timeout,
        )
    if provider == "mock_unavailable":
        return UnavailableMockRiskClassifier()

    return MockRiskClassifier()
