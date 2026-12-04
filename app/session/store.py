"""In-memory sessions, keyed by id. Swap for Redis later without touching
service.py; everything there goes through this module.
"""

import threading
from concurrent.futures import Future
from typing import Dict, Optional

from ..models import SessionState

_lock = threading.Lock()
_sessions: Dict[str, SessionState] = {}
_solve_futures: Dict[str, Future] = {}


def create(state: SessionState) -> None:
    with _lock:
        _sessions[state.id] = state


def get(session_id: str) -> Optional[SessionState]:
    with _lock:
        return _sessions.get(session_id)


def save(state: SessionState) -> None:
    with _lock:
        _sessions[state.id] = state


def set_solve_future(session_id: str, future: Future) -> None:
    with _lock:
        _solve_futures[session_id] = future


def pop_solve_future(session_id: str) -> Optional[Future]:
    with _lock:
        return _solve_futures.pop(session_id, None)
