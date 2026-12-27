"""Compatibility imports for the original joins module."""

from .reading_agent.evidence.checks.joins import (
    DATE,
    NUM,
    TRANSFER,
    interval,
    item_path,
    joined_evidence,
    normalize_item,
    secondary_clue,
    supports_action,
    transfer_item,
)
from .reading_agent.memory.resolve import ALIAS, alias_evidence, owns_alias

__all__ = [
    "ALIAS",
    "DATE",
    "NUM",
    "TRANSFER",
    "alias_evidence",
    "interval",
    "item_path",
    "joined_evidence",
    "normalize_item",
    "owns_alias",
    "secondary_clue",
    "supports_action",
    "transfer_item",
]
