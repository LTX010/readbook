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

    errors = exc.errors(include_input=False)
    # Preserve fallback for a generic parse failure. A cross-field error has
    # an empty location too, but must not turn a refusal into another answer.
    if exc.title == "Reflection" and not any(
        (not e["loc"] and e["type"] != "value_error") or e["loc"][:1] == ("status",) for e in errors
    ):
        return "invalid_selection"
    for error in errors:
        path = error["loc"]
        if not path:
            continue
        if path[0] in {
            "source",
            "term",
            "tool",
            "anchor",
            "query_terms",
            "positions",
            "gap",
            "need",
        }:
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
