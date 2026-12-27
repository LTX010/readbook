"""Read only facts supported by the current prefix and processing pipeline."""

from ...text import Prefix
from ..contracts import FactLookup, Rejected
from ..memory.extract import literal_links


def remembered_events(prefix: Prefix, term: str, lookup: FactLookup):
    """Query persisted facts without running search, extraction or writes."""
    result = []
    for sub, pred, obj, a, b, bound in lookup(prefix.scope, term):
        if not 0 <= a < b <= bound <= prefix.scope.cursor or term not in (sub, obj):
            raise Rejected("invalid_action")
        result.append(
            {
                "subject": sub,
                "predicate": pred,
                "object": obj,
                "start": a,
                "end": b,
                "max_input_end": bound,
            }
        )
    return result


def transfer_events(prefix, actor, item, incoming):
    clues = (actor, item)
    for edge in literal_links(prefix.text, prefix.matching_passages(clues, clues), actor):
        _, verb, recipient, _, _ = edge
        if verb == "GIVE" and (incoming is None or (recipient == actor) == incoming):
            yield edge
