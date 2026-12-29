"""Read only facts supported by the current prefix and processing pipeline."""

from ...text import Prefix
from ..contracts import FactLookup, Rejected
from ..guardrails.budget import MAX_QUOTES
from ..language import VERBS
from ..memory.events import InvalidEvent, actor_events
from ..memory.extract import literal_links
from ..memory.proof import Proof, enabled, resolve


class MemoryEdges(list):
    """Observations carry status even when no passage could be offered."""

    def __init__(self, proof, items=()):
        super().__init__(items)
        self.proof = proof
        self.outcome = proof.outcome


def event_edges(target, question, *, indexed, for_model=False):
    proof = resolve(target, question, indexed=indexed, for_model=for_model)
    if (
        indexed
        and enabled()
        and proof.outcome == "not_applicable"
        and target.events
        and target.indexed(target.prefix.scope)
        and target.term
    ):
        # Multiple transfers may share a participant. Preserve individually
        # sourced facts even if a background language model missed a clause.
        candidates = set() if for_model else None
        try:
            related = actor_events(target.events, target.prefix, target.term, candidates=candidates)
        except InvalidEvent:
            related = []
            proof = Proof("error")
        if related is None:
            proof = Proof("conflict", tuple(sorted(candidates or ())))
        elif related:
            target.calls.append("memory")
            facts = remembered_events(target.prefix, target.term, target.get_links)
            known = {(e["start"], e["end"]) for e in facts}
            for event in reversed(related):
                if (event.start, event.end) in known or len(facts) >= MAX_QUOTES:
                    continue
                predicate = next(
                    (k for k, p in VERBS.items() if event.verb in p.split("|")), "WITH"
                )
                facts.append(
                    {
                        "start": event.start,
                        "end": event.end,
                        "max_input_end": event.max_input_end,
                        "subject": event.subject,
                        "object": event.object,
                        "predicate": predicate,
                    }
                )
            return facts
    if proof.outcome == "not_applicable" and (not indexed or enabled()):
        return None
    if indexed or not for_model:
        target.calls.append("memory" if indexed else "search")
    bound = max((e.max_input_end for e in proof.events), default=0)
    return MemoryEdges(
        proof,
        (
            {
                "subject": e.subject,
                "predicate": e.verb,
                "object": e.object,
                "start": e.start,
                "end": e.end,
                "max_input_end": bound,
                "processing_version": target.processing_version,
                "book_id": target.prefix.scope.book_id,
                "revision": target.prefix.scope.revision,
            }
            for e in proof.events
        ),
    )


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
