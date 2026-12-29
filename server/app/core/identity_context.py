"""Request context shared by authentication and audit, independent of storage."""
from contextvars import ContextVar
from typing import Any, Dict, Optional

# Request-scoped current user: {"id", "role", "email"}. Unset (None) outside a
# request (e.g. background tasks) — callers treat that as admin context.
current_session: ContextVar[str] = ContextVar("current_session", default="")
current_user: ContextVar[Optional[Dict[str, Any]]] = ContextVar("current_user", default=None)
