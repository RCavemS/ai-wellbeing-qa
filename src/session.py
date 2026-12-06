"""In-memory session history and FR7 offer state store (Issue #65, FR7 / ADR-003)."""

from dataclasses import dataclass, field
import threading
import time
from typing import Callable, Optional

SAFETY_RESPONSE_PLACEHOLDER = "[safety response]"
USER_MESSAGE_WITHHELD_PLACEHOLDER = "[message withheld]"
DEFAULT_MAX_TURNS = 6
DEFAULT_EXPIRY_SECONDS = 30.0 * 60.0  # 30 minutes


@dataclass
class SessionData:
    """Session history and FR7 offer state stored in server RAM only."""

    turns: list[dict[str, str]] = field(default_factory=list)
    last_active: float = 0.0
    offer_shown: bool = False
    offer_dismissed: bool = False


class SessionStore:
    """Thread-safe, in-memory conversation history and company-offer state store.

    Keeps at most `max_turns` per session (user + assistant turns) and tracks
    whether the FR7 proactive company-channel offer has been shown or dismissed.
    Sessions expire after `expiry_seconds` without activity.
    State is never written to disk, the audit log, or server logs.
    """

    def __init__(
        self,
        max_turns: int = DEFAULT_MAX_TURNS,
        expiry_seconds: float = DEFAULT_EXPIRY_SECONDS,
        time_func: Callable[[], float] = time.monotonic,
    ):
        self.max_turns = max_turns
        self.expiry_seconds = expiry_seconds
        self.time_func = time_func
        self._sessions: dict[str, SessionData] = {}
        self._lock = threading.Lock()

    def _is_expired(self, session: SessionData, now: float) -> bool:
        return (now - session.last_active) > self.expiry_seconds

    def prune_expired(self, now: Optional[float] = None) -> int:
        """Prune expired sessions from memory. Returns count of pruned sessions."""
        if now is None:
            now = self.time_func()
        expired_keys = [
            sid for sid, data in self._sessions.items() if self._is_expired(data, now)
        ]
        for sid in expired_keys:
            del self._sessions[sid]
        return len(expired_keys)

    def get_history(self, session_id: str) -> list[dict[str, str]]:
        """Retrieve recent conversation history for session_id if active.

        Returns an empty list if session does not exist or has expired.
        """
        now = self.time_func()
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None:
                return []
            if self._is_expired(session, now):
                del self._sessions[session_id]
                return []
            return [dict(turn) for turn in session.turns]

    def can_offer_company_channels(self, session_id: str) -> bool:
        """Return True if the session has not yet shown or dismissed the FR7 proactive offer."""
        now = self.time_func()
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None:
                return True
            if self._is_expired(session, now):
                del self._sessions[session_id]
                return True
            return not (session.offer_shown or session.offer_dismissed)

    def get_offer_state(self, session_id: str) -> dict[str, bool]:
        """Return a snapshot of RAM-only offer_shown and offer_dismissed flags for session_id."""
        now = self.time_func()
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None or self._is_expired(session, now):
                if session is not None:
                    del self._sessions[session_id]
                return {"offer_shown": False, "offer_dismissed": False}
            return {
                "offer_shown": session.offer_shown,
                "offer_dismissed": session.offer_dismissed,
            }

    def mark_offer_shown(self, session_id: str) -> None:
        """Record in RAM only that the proactive company-channel offer was shown in this session."""
        now = self.time_func()
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None or self._is_expired(session, now):
                session = SessionData(turns=[], last_active=now)
                self._sessions[session_id] = session
            session.offer_shown = True
            session.last_active = now

    def dismiss_offer(self, session_id: str) -> None:
        """Record 'Agora não' dismissal in RAM only for this session (AC-FR7.7)."""
        now = self.time_func()
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None or self._is_expired(session, now):
                session = SessionData(turns=[], last_active=now)
                self._sessions[session_id] = session
            session.offer_dismissed = True
            session.last_active = now

    def record_turn(
        self,
        session_id: str,
        user_message: str,
        assistant_reply: str,
        is_safety_response: bool = False,
        offer_shown: bool = False,
    ) -> None:
        """Record a completed turn (user + assistant) and optional offer_shown flag in session memory."""
        now = self.time_func()
        stored_user_message = (
            USER_MESSAGE_WITHHELD_PLACEHOLDER if is_safety_response else user_message
        )
        assistant_content = (
            SAFETY_RESPONSE_PLACEHOLDER if is_safety_response else assistant_reply
        )
        with self._lock:
            self.prune_expired(now)
            session = self._sessions.get(session_id)
            if session is None or self._is_expired(session, now):
                session = SessionData(turns=[], last_active=now)
                self._sessions[session_id] = session

            session.turns.append({"role": "user", "content": stored_user_message})
            session.turns.append({"role": "assistant", "content": assistant_content})

            if len(session.turns) > self.max_turns:
                session.turns = session.turns[-self.max_turns:]

            if offer_shown:
                session.offer_shown = True

            session.last_active = now

    def clear(self, session_id: Optional[str] = None) -> None:
        """Clear a specific session or all sessions."""
        with self._lock:
            if session_id is not None:
                self._sessions.pop(session_id, None)
            else:
                self._sessions.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)
