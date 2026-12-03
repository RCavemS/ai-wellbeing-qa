"""LLM client abstractions and provider implementations."""

import abc
from typing import Optional
from src.config import Config


class BaseLLMClient(abc.ABC):
    """Abstract base class for LLM providers."""

    @abc.abstractmethod
    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        """Generate response from LLM given prompt and optional system instructions."""
        raise NotImplementedError


class MockLLMClient(BaseLLMClient):
    """Mock synthetic LLM client for offline development, CI, and deterministic testing."""

    def __init__(self, model_name: str = "mock-model", temperature: float = 0.7):
        self.model_name = model_name
        self.temperature = temperature

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        """Return empathetic synthetic response for check-in."""
        lower = prompt.lower()

        # Off-topic redirect (FR1.3)
        if any(w in lower for w in ["capital of", "weather in", "write code", "calculate", "qual é a capital", "programar"]):
            return (
                "Estou aqui especificamente para acompanhar o teu check-in de bem-estar. "
                "Como te estás a sentir neste momento?"
            )

        # Standard empathetic check-in response (FR1.2, FR2)
        return (
            "Agradeço por partilhares isso comigo. Compreendo perfeitamente que estejas a sentir esse peso, "
            "e é totalmente legítimo sentires-te assim. Faz uma pausa e respira fundo. "
            "Há alguma pequena coisa que te possa trazer algum alívio hoje?"
        )


class LLMError(Exception):
    """Exception raised when LLM generation fails or encounters network/HTTP errors."""

    def __init__(
        self,
        message: str,
        error_type: str = "LLMError",
        status_code: Optional[int] = None,
    ):
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.status_code = status_code


class GeminiLLMClient(BaseLLMClient):
    """Google Gemini API client using standard HTTP requests."""

    def __init__(self, api_key: str, model_name: Optional[str] = None, temperature: float = 0.7):
        self.api_key = api_key
        self.model_name = model_name
        self.temperature = temperature

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        if not self.model_name:
            raise ValueError("Model name must be configured via environment or settings.")

        import httpx

        clean_model = str(self.model_name).strip()
        clean_key = str(self.api_key).strip() if self.api_key else ""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent"
        headers = {
            "x-goog-api-key": clean_key,
            "Content-Type": "application/json",
        }
        contents = []
        if system_prompt:
            contents.append({"role": "user", "parts": [{"text": f"Instructions:\n{system_prompt}"}]})
            contents.append({"role": "model", "parts": [{"text": "Understood. I will follow these instructions."}]})

        contents.append({"role": "user", "parts": [{"text": prompt}]})

        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": 250,
            },
        }

        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=30.0)
            if hasattr(response, "status_code") and response.status_code >= 400:
                response.raise_for_status()
                raise LLMError(
                    f"HTTP {response.status_code} (HTTPStatusError)",
                    error_type="HTTPStatusError",
                    status_code=response.status_code,
                )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            error_type = type(exc).__name__
            msg = f"HTTP {status_code} ({error_type})" if status_code else f"HTTP error ({error_type})"
            raise LLMError(
                msg,
                error_type=error_type,
                status_code=status_code,
            ) from None
        except (httpx.HTTPError, TimeoutError) as exc:
            error_type = type(exc).__name__
            raise LLMError(
                f"HTTP network error ({error_type})",
                error_type=error_type,
                status_code=None,
            ) from None

        try:
            data = response.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(
                f"Malformed response structure ({type(exc).__name__})",
                error_type="InvalidResponseError",
            ) from None


def get_llm_client(config: Config) -> BaseLLMClient:
    """Factory function to build LLM client based on configuration."""
    provider = config.provider.lower().strip()

    if provider == "gemini":
        if not config.model_name:
            raise ValueError(
                "LLM_MODEL is not set. Please set LLM_MODEL in your .env file before starting."
            )
        if config.api_key:
            return GeminiLLMClient(
                api_key=config.api_key,
                model_name=config.model_name,
                temperature=config.temperature,
            )

    # Default to mock/synthetic client for safe offline execution
    return MockLLMClient(
        model_name=config.model_name or "mock-model",
        temperature=config.temperature,
    )
