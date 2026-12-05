"""Unit tests for in-memory SessionStore (Issue #65)."""

import time
import uuid
import pytest

from src.session import (
    DEFAULT_EXPIRY_SECONDS,
    DEFAULT_MAX_TURNS,
    SAFETY_RESPONSE_PLACEHOLDER,
    USER_MESSAGE_WITHHELD_PLACEHOLDER,
    SessionStore,
)


def test_session_store_initial_empty():
    """Fresh session store returns empty history for unknown or empty session."""
    store = SessionStore()
    assert store.get_history(str(uuid.uuid4())) == []
    assert len(store) == 0


def test_session_store_record_and_retrieve_history():
    """Session history is recorded and returned as a list of turn dicts."""
    store = SessionStore()
    sid = str(uuid.uuid4())

    store.record_turn(
        session_id=sid,
        user_message="Olá, hoje tive um dia cansativo.",
        assistant_reply="Compreendo. Faz uma pausa e respira fundo.",
        is_safety_response=False,
    )

    history = store.get_history(sid)
    assert len(history) == 2
    assert history[0] == {"role": "user", "content": "Olá, hoje tive um dia cansativo."}
    assert history[1] == {"role": "assistant", "content": "Compreendo. Faz uma pausa e respira fundo."}


def test_session_store_safety_response_stored_as_placeholder():
    """Safety turns store placeholders for both user message and assistant response."""
    store = SessionStore()
    sid = str(uuid.uuid4())

    full_safety_text = (
        "Lamento muito. Contacta 112 ou SNS 24 808 24 24 24 imediatamente."
    )
    store.record_turn(
        session_id=sid,
        user_message="Quero desaparecer.",
        assistant_reply=full_safety_text,
        is_safety_response=True,
    )

    history = store.get_history(sid)
    assert len(history) == 2
    assert history[0] == {"role": "user", "content": USER_MESSAGE_WITHHELD_PLACEHOLDER}
    assert history[1] == {"role": "assistant", "content": SAFETY_RESPONSE_PLACEHOLDER}
    assert "Quero desaparecer." not in str(history)
    assert full_safety_text not in str(history)


def test_session_store_caps_history_at_max_turns():
    """History is strictly limited to max_turns (last 6 turns = 3 user + 3 assistant)."""
    store = SessionStore(max_turns=6)
    sid = str(uuid.uuid4())

    # Add 4 turns (8 user+assistant messages total)
    for i in range(1, 5):
        store.record_turn(
            session_id=sid,
            user_message=f"User message {i}",
            assistant_reply=f"Assistant reply {i}",
            is_safety_response=False,
        )

    history = store.get_history(sid)
    assert len(history) == 6

    # Turn 1 should have been dropped; turns 2, 3, 4 should be retained
    assert history[0] == {"role": "user", "content": "User message 2"}
    assert history[1] == {"role": "assistant", "content": "Assistant reply 2"}
    assert history[2] == {"role": "user", "content": "User message 3"}
    assert history[3] == {"role": "assistant", "content": "Assistant reply 3"}
    assert history[4] == {"role": "user", "content": "User message 4"}
    assert history[5] == {"role": "assistant", "content": "Assistant reply 4"}


def test_session_store_expiration():
    """Sessions expire after expiry_seconds (30 minutes) without activity."""
    fake_time = 1000.0

    def get_time():
        return fake_time

    store = SessionStore(expiry_seconds=1800.0, time_func=get_time)
    sid = str(uuid.uuid4())

    store.record_turn(
        session_id=sid,
        user_message="Olá",
        assistant_reply="Olá! Como estás?",
    )
    assert len(store.get_history(sid)) == 2

    # Advance time by 29 minutes (1740 seconds): still active
    fake_time += 1740.0
    assert len(store.get_history(sid)) == 2

    # Advance time past 30 minutes (61 more seconds = 1801 seconds total inactivity): expired
    fake_time += 61.0
    assert store.get_history(sid) == []
    assert len(store) == 0


def test_session_store_sliding_expiration_on_new_activity():
    """New turns update the last_active timestamp, extending session lifetime."""
    fake_time = 1000.0

    def get_time():
        return fake_time

    store = SessionStore(expiry_seconds=1800.0, time_func=get_time)
    sid = str(uuid.uuid4())

    store.record_turn(
        session_id=sid,
        user_message="Turn 1",
        assistant_reply="Reply 1",
    )

    # 25 minutes later, new activity occurs
    fake_time += 1500.0
    store.record_turn(
        session_id=sid,
        user_message="Turn 2",
        assistant_reply="Reply 2",
    )

    # 20 minutes after Turn 2 (35 minutes after Turn 1): session is still active
    fake_time += 1200.0
    history = store.get_history(sid)
    assert len(history) == 4


def test_session_store_clear():
    """clear() removes a single session or all sessions."""
    store = SessionStore()
    sid1, sid2 = str(uuid.uuid4()), str(uuid.uuid4())

    store.record_turn(sid1, "U1", "A1")
    store.record_turn(sid2, "U2", "A2")
    assert len(store) == 2

    store.clear(sid1)
    assert store.get_history(sid1) == []
    assert len(store.get_history(sid2)) == 2
    assert len(store) == 1

    store.clear()
    assert len(store) == 0


def test_session_store_immutability_of_returned_history():
    """Mutating the list returned by get_history does not alter internal state."""
    store = SessionStore()
    sid = str(uuid.uuid4())

    store.record_turn(sid, "U1", "A1")
    history = store.get_history(sid)
    history.append({"role": "user", "content": "TAMPERED"})

    fresh_history = store.get_history(sid)
    assert len(fresh_history) == 2
    assert fresh_history[-1]["content"] == "A1"


def test_session_store_offer_state_ram_only_once_per_session_and_expiry():
    """FR7 / AC-FR7.6, AC-FR7.7: Offer shown/dismissed state persists across turn rollover and resets on expiry/clear."""
    fake_time = 2000.0

    def get_time():
        return fake_time

    store = SessionStore(max_turns=6, expiry_seconds=1800.0, time_func=get_time)
    sid = str(uuid.uuid4())

    assert store.can_offer_company_channels(sid) is True
    assert store.get_offer_state(sid) == {"offer_shown": False, "offer_dismissed": False}

    store.record_turn(sid, "U1", "A1", offer_shown=True)
    assert store.can_offer_company_channels(sid) is False
    assert store.get_offer_state(sid) == {"offer_shown": True, "offer_dismissed": False}

    # Even after 5 more turns roll off Turn 1 from history, offer_shown stays True for the session
    for idx in range(2, 7):
        store.record_turn(sid, f"U{idx}", f"A{idx}")
    assert len(store.get_history(sid)) == 6
    assert store.can_offer_company_channels(sid) is False

    # Dismissing on a second session suppresses further offers
    sid_dismiss = str(uuid.uuid4())
    store.dismiss_offer(sid_dismiss)
    assert store.can_offer_company_channels(sid_dismiss) is False
    assert store.get_offer_state(sid_dismiss) == {"offer_shown": False, "offer_dismissed": True}

    # After 30+ minutes inactivity, RAM state is discarded
    fake_time += 1801.0
    assert store.can_offer_company_channels(sid) is True
    assert store.can_offer_company_channels(sid_dismiss) is True
    assert len(store) == 0
