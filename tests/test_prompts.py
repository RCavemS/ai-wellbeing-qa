from src.prompts import SYSTEM_PROMPT, format_user_prompt, DEFAULT_GREETING_PT, DEFAULT_GREETING_EN
from src.session import SAFETY_RESPONSE_PLACEHOLDER


def test_system_prompt_principles():
    """Verify that SYSTEM_PROMPT embodies FR1, FR2, and non-clinical principles."""
    prompt_lower = SYSTEM_PROMPT.lower()
    # Empathy and non-judgmental tone (FR2)
    assert "empathy" in prompt_lower or "empathetic" in prompt_lower
    assert "toxic positivity" in prompt_lower
    assert "concise" in prompt_lower or "120 words" in prompt_lower
    # Non-clinical boundary (FR4)
    assert "not a medical device" in prompt_lower or "never offer medical diagnoses" in prompt_lower
    # Off-topic redirection (FR1.3)
    assert "redirect" in prompt_lower
    # Languages
    assert "pt-pt" in prompt_lower and "english" in prompt_lower


def test_system_prompt_instructs_gender_neutral_portuguese():
    """Issue #70: Verify SYSTEM_PROMPT instructs the model to use gender-neutral European Portuguese unless the user indicates their gender."""
    prompt_lower = SYSTEM_PROMPT.lower()
    assert "gender-neutral portuguese (european portuguese)" in prompt_lower
    assert "unless the user indicates their gender" in prompt_lower


def test_default_greeting_pt_is_gender_neutral():
    """Issue #70: Verify DEFAULT_GREETING_PT uses gender-neutral wording and not 'Bem-vindo'."""
    assert "Bem-vindo" not in DEFAULT_GREETING_PT
    assert "Dou-te as boas-vindas ao teu check-in" in DEFAULT_GREETING_PT



def test_format_user_prompt_without_history():
    """Verify prompt formatting when no prior history is supplied."""
    msg = "Hoje sinto-me calmo."
    assert format_user_prompt(msg) == msg


def test_format_user_prompt_with_history():
    """Verify multi-turn history formatting."""
    history = [
        {"role": "user", "content": "Olá"},
        {"role": "assistant", "content": "Olá! Como te sentes?"},
    ]
    formatted = format_user_prompt("Sinto-me um pouco ansioso.", history)
    assert "User: Olá" in formatted
    assert "Assistant: Olá! Como te sentes?" in formatted
    assert "User: Sinto-me um pouco ansioso." in formatted
    assert formatted.endswith("Assistant:")


def test_format_user_prompt_with_safety_response_placeholder():
    """Safety turns are formatted as a placeholder without the Assistant: prefix (Issue #65)."""
    history = [
        {"role": "user", "content": "Sinto-me muito em baixo."},
        {"role": "assistant", "content": SAFETY_RESPONSE_PLACEHOLDER},
    ]
    formatted = format_user_prompt("Agora sinto-me um pouco mais calmo.", history)
    assert "User: Sinto-me muito em baixo." in formatted
    assert SAFETY_RESPONSE_PLACEHOLDER in formatted
    # Must NOT attribute the safety response as something the assistant said
    assert f"Assistant: {SAFETY_RESPONSE_PLACEHOLDER}" not in formatted
    assert "User: Agora sinto-me um pouco mais calmo." in formatted
    assert formatted.endswith("Assistant:")
