"""Distinguish provider failures from terminal decisions and storage errors."""

import logging

import httpx

from ..contracts import Rejected
from .state import Session

LOG = logging.getLogger("backend.agent")
MODEL_FAILURES = (TimeoutError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError)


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
