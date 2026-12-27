"""Resolve aliases only from definitions visible in this request."""

import re

from ..evidence.checks.labels import DENY, label

ALIAS = re.compile(r"(?:笔名|化名|别名|网名|署名|名字)(?:叫做|叫|是|为)([\w·]{2,8})")


def owns_alias(person, lead):
    """The name belongs to the subject of the definition, not a bystander."""
    owner = (
        re.escape(person) + r"(?:的|使用的?|(?:说|自称|表示)[：:“「]*我[^，。？！的]{0,14}的?)?$"
    )
    return bool(re.search(owner, lead))


def alias_evidence(term, question, quotes):
    """Pair a pen name or self-reported alias with the action disambiguating it."""
    if not re.search("笔名|化名|原来叫什么|名字.*本人", question):
        return None
    definitions = []
    usage = []
    for span, q in quotes.items():
        if term not in q or label(q) in {"GUESS", "REPORTED"} or DENY.search(q):
            continue
        alias = ALIAS.search(q)
        if (alias and (alias[1] == term or owns_alias(term, q[: alias.start()]))) or (
            label(q) == "SELF_REPORT" and term + "这个名字" in q
        ):
            definitions.append(span)
        elif any(word in q for word in re.findall(r"(?=(\w\w))", question.replace(term, " "))):
            usage.append(span)
    if len(definitions) != 1:
        return []
    qualified = question.split(term, 1)[0]
    if len(qualified) < 2 or term not in question:
        return definitions
    return definitions + usage if len(usage) == 1 else []
