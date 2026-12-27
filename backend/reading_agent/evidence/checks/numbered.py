"""Connect numbered objects across scenes without guessing that two objects are identical."""

import re

from ...language import DENY, label

_REFERENCE = re.compile(
    r"(?:几|哪一?)号(?P<kind>[\w·]{1,8}?)(?:[，,？?；;]|的)"
    r"(?P<later>.*(?:后来|接着|再|随后|之后|最终).+)"
)
_NUMBER = r"(?<![0-9零〇一二三四五六七八九十百千])[0-9零〇一二三四五六七八九十百千]{1,10}号"
_STOP = re.compile(
    r"[\W_]|后来|接着|随后|之后|最终|那个|哪个|哪一|什么|多少|用的是|这[段件份个张]|[把的了是在给何谁]"
)


def reference(question):
    return _REFERENCE.search(question)


def identifiers(question, evidence):
    """Propose literal tool arguments, keyed by the evidence that authorized them."""
    match = reference(question)
    if not match:
        return {}
    pattern = re.compile(_NUMBER + re.escape(match["kind"]))
    return {
        eid: sorted(set(pattern.findall(quote)))
        for eid, quote in evidence.items()
        if pattern.search(quote)
    }


def _overlap(clause, line):
    return any(
        phrase[i : i + 2] in line for phrase in _STOP.split(clause) for i in range(len(phrase) - 1)
    )


def assess(question, term, quotes):
    """Require a unique source and an independent, later use of the same identifier."""
    match = reference(question)
    if not match:
        return None
    names = identifiers(question, quotes)
    roots = [
        (span, values[0])
        for span, values in names.items()
        if len(values) == 1
        and term
        and term in quotes[span]
        and _overlap(question[: match.start()].replace(term, ""), quotes[span])
    ]
    if len(roots) != 1:
        return []
    root, identifier = roots[0]
    targets = [
        span
        for span, values in names.items()
        if span[0] >= root[1] and identifier in values and _overlap(match["later"], quotes[span])
    ]
    if len(targets) != 1:
        return []
    if any(
        len(names[s]) != 1 or label(quotes[s]) != "QUOTE" or DENY.search(quotes[s])
        for s in (root, targets[0])
    ):
        return []
    return [root, targets[0]]
