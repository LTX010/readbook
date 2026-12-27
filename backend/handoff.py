"""Compatibility imports for the original handoff module."""

from .reading_agent.evidence.checks.handoff import (
    GIVE,
    ITEM,
    NAME,
    PLACE,
    TITLE,
    UNCERTAIN,
    Handoff,
    evidence,
    request,
)
from .reading_agent.runtime.local import trace_handoff as trace

__all__ = [
    "GIVE",
    "ITEM",
    "NAME",
    "PLACE",
    "TITLE",
    "UNCERTAIN",
    "Handoff",
    "evidence",
    "request",
    "trace",
]
