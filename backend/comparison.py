"""Compatibility imports for the original comparison module."""

from .reading_agent.evidence.checks.comparison import (
    CLOCK,
    COMPARE,
    READING,
    SOURCE_END,
    TIME,
    compare_times,
    comparison,
    time_sources,
)
from .reading_agent.runtime.local import lookup_comparison

__all__ = [
    "CLOCK",
    "COMPARE",
    "READING",
    "SOURCE_END",
    "TIME",
    "compare_times",
    "comparison",
    "lookup_comparison",
    "time_sources",
]
