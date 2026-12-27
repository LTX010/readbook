"""Legacy names for label rules and literal relation extraction."""

from .reading_agent.language import (
    ASK_SPEECH,
    DENY,
    FUTURE,
    GUESS,
    REPORTED,
    SELF_REPORT,
    SPEECH_MARKERS,
    VERBS,
    label,
)
from .reading_agent.memory.extract import literal_links, valid_relation

__all__ = [
    "ASK_SPEECH",
    "DENY",
    "FUTURE",
    "GUESS",
    "REPORTED",
    "SELF_REPORT",
    "SPEECH_MARKERS",
    "VERBS",
    "label",
    "literal_links",
    "valid_relation",
]
