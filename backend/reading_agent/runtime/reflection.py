"""Classify the existing terminal decisions without adding model retries."""

from ..contracts import EvidenceGroup, ReviewResult


def review_selection(selected: set[str], groups: dict[str, EvidenceGroup]) -> ReviewResult:
    if not selected:
        return ReviewResult("abstain")
    for group in groups.values():
        if selected.intersection(group) and not selected.issuperset(group):
            return ReviewResult(
                "incomplete_selection", tuple(i for i in group if i not in selected)
            )
    return ReviewResult("complete")


def repeats_root_search(action, anchor, observations):
    """A repeated root search is a stop signal before explicit selection."""
    return (
        action.tool == "search"
        and not action.source
        and action.term in ("", anchor)
        and any(s["tool"] == "search" and not s["source"] for s in observations)
    )
