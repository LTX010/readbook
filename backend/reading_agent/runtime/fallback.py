"""Distinguish provider failures from terminal decisions and storage errors."""

import logging

import httpx
from pydantic import ValidationError

from ..contracts import Rejected
from .state import Session

LOG = logging.getLogger("backend.agent")
MODEL_FAILURES = (TimeoutError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError)


def safety_failure(exc):
    """A rejected permission, source or citation must not start another attempt."""
    if isinstance(exc, Rejected) and str(exc) != "invalid_response":
        return str(exc)
    if not isinstance(exc, ValidationError):
        return None

    # Keep generic parse errors retryable. Do not recover from a forbidden
    # action, or from a malformed extension of an explicit terminal decision.
    errors = exc.errors(include_input=False)
    if exc.title == "Reflection" and not any(
        not error["loc"] or error["loc"][0] == "status" for error in errors
    ):
        return "invalid_selection"
    for error in errors:
        path = error["loc"]
        if not path:
            continue
        if path[0] in {"source", "term", "tool", "anchor", "query_terms", "positions"}:
            return "invalid_action"
        if error["type"] == "extra_forbidden":
            if exc.title == "ToolAction":
                return "invalid_action"
            if path[0] in {"items", "cursor", "revision", "book_id", "start", "end"}:
                return "invalid_selection"
        if path[-1] == "id" or error["type"] == "too_long":
            return "invalid_selection"
    return None


def failure_code(exc):
    if isinstance(exc, Rejected):
        return str(exc)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return "unavailable"
    return "invalid_response"


def restart_local(tools, question, reason):
    LOG.warning("Agent switched to local tools (%s)", reason)
    tools.calls.append("fallback")
    # Keep only the public call history. Evidence IDs start again at E1.
    return Session(tools, question)
