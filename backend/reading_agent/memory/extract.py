"""Validate literal relations from either an indexed block or a lookup."""

import re

from ..evidence.checks.labels import DENY, GUESS, REPORTED, VERBS


def valid_relation(text, sub, pred, obj):
    if (
        sub == obj
        or any(
            not re.fullmatch(r"[\w·]{1,16}", x) or x in {"我", "你", "他", "她", "它", "对方"}
            for x in (sub, obj)
        )
        or GUESS.search(text)
        or REPORTED.search(text)
        or DENY.search(text)
    ):
        return False
    pattern = (
        re.escape(sub) + r"[\w·]{0,12}(?:" + VERBS[pred] + r")(?:了|是|一名)?" + re.escape(obj)
    )
    if pred == "WITH":
        pattern += r"(?:一起|一同|同行|并肩|结伴)"
    return bool(re.search(pattern, text))


def literal_links(body, spans, term=None):
    """A small deterministic fallback for unambiguous, short subject-verb-object clauses."""
    for a, b in spans:
        text = body[a:b]
        for pred, verb in VERBS.items():
            max_length = 6 if pred == "GIVE" else 4
            pattern = (
                r"(?:^|[，。；])([\u4e00-\u9fff]{2,4}?)(?:[把将][\w·]{1,12}?)?(?:"
                + verb
                + rf")(?:了|是)?([\u4e00-\u9fff]{{2,{max_length}}}?)(?=同行|一起|一同|[，。；！]|$)"
            )
            for m in re.finditer(pattern, text):
                sub, obj = m.groups()
                if (term is None or term in (sub, obj)) and valid_relation(text, sub, pred, obj):
                    yield sub, pred, obj, a, b
