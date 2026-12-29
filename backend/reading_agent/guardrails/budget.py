"""Allocate a bounded search window while reserving capacity for follow-ups."""

import os
from dataclasses import dataclass

MAX_STEPS = 4
MAX_REPLANS = 1
MAX_QUOTES = 8
MAX_CHARS = 2200

MAX_CITATIONS = 3
REQUEST_SECONDS = 12


@dataclass(frozen=True)
class CorrectionSettings:
    """Pin the configured behavior for an entire question, including retries."""

    review_search: bool
    local_reselection: bool
    analysis_repair: bool
    replan_feedback: bool
    plan_revision: bool

    @classmethod
    def current(cls):
        return cls(
            review_search=os.getenv("ENABLE_REVIEW_SEARCH") != "0",
            local_reselection=os.getenv("ENABLE_LOCAL_RESELECTION") == "1",
            analysis_repair=os.getenv("ENABLE_ANALYSIS_REPAIR", "1") == "1",
            replan_feedback=os.getenv("ENABLE_REPLAN_FEEDBACK", "1") == "1",
            plan_revision=os.getenv("ENABLE_PLAN_REVISION", "1") == "1",
        )


@dataclass(frozen=True)
class SearchWindow:
    slots: int
    chars: int
    lookup_slots: int
    lookup_chars: int


def search_window(*, size, chars, steps, single, plain, reserve_third):
    count = MAX_QUOTES - size
    budget = MAX_CHARS - chars
    if not single and (not steps or (steps == 1 and reserve_third and count > 1 and budget > 1)):
        # Plain searches may need both a statement and its attribution.
        # Leave two slots and a quarter of the text budget for a follow-up.
        if plain:
            count, budget = count * 3 // 4, budget * 3 // 4
        else:
            count, budget = count // 2, budget // 2
    return SearchWindow(count, budget, count + size, budget + chars)
