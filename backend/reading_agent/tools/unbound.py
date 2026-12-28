"""Candidate search for questions without an anchored literal term."""

import re

from ..evidence.checks.support import question_parts, statements, support
from ..language import ACTION

# Keep short objects such as “信” when they are separated from an action.
QUESTION_GAPS = re.compile(
    r"\W+|我忘了|想不起|不记得|还记得|请问|回忆一下|前面|前文|之前|当时|那时候|后来|"
    r"发生了什么|怎么回事|在哪里|在哪儿|在哪|什么|为何|为什么|多少|多久|怎么|怎样|"
    r"[上下里](?=[画写刻印放挂藏摆贴])|谁|哪位|哪里|哪儿|那[封把个件场次张本天]|这[封把个件场次张本天]|[的是了把吗呢啊]"
)


def plot_candidates(prefix, question, limit, budget):
    """Find complete quotes in the visible prefix without assuming a selected name."""
    if limit <= 0 or budget <= 0:
        return []
    hits = _matching(prefix, question, limit, budget)
    if not hits:
        # A later action may belong to a person only identified by the first
        # answer. Return leads for that lookup, never splice the clauses.
        parts = question_parts(question)
        if len(parts) > 1:
            return _matching(prefix, parts[0], limit, budget)
    return hits


def _matching(prefix, question, limit, budget):
    parts = ACTION.sub(r" \1 ", question)
    actions = set(ACTION.findall(question))
    required = set(actions)
    clues = []
    for part in QUESTION_GAPS.split(parts):
        if not part or part in {"他", "她", "它", "我", "在", "有", "又", "被", "给"}:
            continue
        # Matching just the verb and recipient can return a different object.
        if actions and len(part) <= 2:
            required.add(part)
        clues.extend(part[i : i + 2] for i in range(max(1, len(part) - 1)))
    if not clues:
        return []

    # Bound distinct index lookups, not the depth of the posting lists.
    words = list(dict.fromkeys(clues))
    if len(words) > 12:
        words = [words[i * (len(words) - 1) // 11] for i in range(12)]
    text = prefix.text
    checks, _ = support("", question)
    result = []
    best = 0
    remaining = budget
    for a, b in prefix.matching_passages(words, required):
        if b - a > budget:
            continue
        quote = text[a:b]
        hits = {word for word in words if word in quote}
        if not hits - actions or len(hits) * 2 < len(words) or len(hits) < best:
            continue
        if not any(
            all(word in line for word in required)
            and any(word in line for word in hits - actions)
            and all(check(line) for check in checks)
            for line in statements(quote)
        ):
            continue
        # The index streams newest first. A better overlap supersedes all
        # previous ties, including their character cost.
        if len(hits) > best:
            best, remaining = len(hits), budget
            result.clear()
        # Equal text at distinct offsets can authorize different previous lookups.
        if b - a <= remaining and len(result) < limit:
            result.append((a, b))
            remaining -= b - a
        if best == len(words) and (len(result) == limit or not remaining):
            break
    return result
