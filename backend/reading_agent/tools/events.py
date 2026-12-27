"""Read explicit handoff events from already visible passages.

This is an internal lookup used by the relationship tool. It does not grant
the planner an additional action or access to the jobs queue.
"""

from ..memory.extract import literal_links


def transfer_events(prefix, actor, item, incoming):
    clues = (actor, item)
    for edge in literal_links(prefix.text, prefix.matching_passages(clues, clues), actor):
        _, verb, recipient, _, _ = edge
        if verb == "GIVE" and (incoming is None or (recipient == actor) == incoming):
            yield edge
