"""Small, explicit joins over evidence already chosen in one read snapshot."""

import re

from .comparison import TIME
from .rules import DENY, VERBS, label

NUM = r"[零〇一二两三四五六七八九十百千万亿0-9]+"
DATE = re.compile(rf"{NUM}月{NUM}[日号]|\d{{1,2}}[-/.]\d{{1,2}}")
ALIAS = re.compile(r"(?:笔名|化名|别名|网名|署名|名字)(?:叫做|叫|是|为)([\w·]{2,8})")
TRANSFER = re.compile(
    rf"(?P<actor>[\w·]{{2,12}}?)[把将](?P<item>[\w·]{{1,12}}?)(?:{VERBS['GIVE']})"
    r"了?(?P<recipient>[\w·]{2,8})(?=[，。；！]|$)"
)


def normalize_item(item):
    return re.sub(r"^(?:这|那|一)[枚封本张把份只个件盘台支]", "", item)


def transfer_item(text, subject, recipient):
    """A passage may describe several handoffs. Bind the item to both endpoints."""
    items = {
        normalize_item(m["item"])
        for m in TRANSFER.finditer(text)
        if m["actor"].endswith(subject) and m["recipient"] == recipient
    }
    return items.pop() if len(items) == 1 else None


def interval(term, question, quotes):
    """Return timestamped records, leaving the arithmetic to the reader."""
    duration = re.search(r"相隔|相差|间隔|隔了|[早晚]了?几", question)
    if not duration:
        return None
    if re.search("天|日历日", question):
        sides = re.split("比|与|和", question[: duration.start()], maxsplit=1)
        if len(sides) != 2:
            return []
        cues = [re.split("上的|的|上", side)[0] for side in sides]
        tokens = [set(re.findall(r"(?=(\w\w))", cue)) for cue in cues]
        clock = DATE
    else:
        events = re.search(r"从(\w+?)到(\w+?)(?:相隔|间隔|隔了)", question)
        if not events:
            return []
        tokens = [{event[:2]} for event in events.groups()]
        clock = TIME
    records = [
        (s, q)
        for s, q in sorted(quotes.items())
        if clock.search(q) and label(q) == "QUOTE" and not re.search("[？?]", q)
    ]
    pairs = []
    for first, a in records:
        for second, b in records:
            if first == second or (clock == TIME and first > second):
                continue
            if term not in a and term not in b:
                continue
            if clock == TIME and (term not in a or term not in b):
                continue
            if all(
                any(word in passage for word in words) for words, passage in zip(tokens, (a, b))
            ):
                pairs.append([first, second])
    return pairs[0] if len(pairs) == 1 else []


def item_path(term, question, quotes):
    """Connect a named item through a literal recipient and a subsequent handoff."""
    via = re.search(r"经([\w·]{2,6})的手", question)
    if not via and not re.search("经过谁|先后到|经谁转", question):
        return None
    facts = []
    for span, quote in sorted(quotes.items()):
        if label(quote) != "QUOTE" or DENY.search(quote):
            continue
        for match in TRANSFER.finditer(quote):
            actor, item, recipient = match.groups()
            facts.append((span, actor, normalize_item(item), recipient))
    paths = []
    for start, actor, item, partner in facts:
        if via and partner != via[1]:
            continue
        if term not in (actor, item, partner) or item not in question:
            continue
        for end, giver, obj, receiver in facts:
            if end <= start or giver != partner or receiver == actor or obj != item:
                continue
            dest = re.search(r"(?:寄到|送到|交到)了?(\w+?)手里", question)
            if dest and dest[1] not in receiver:
                continue
            paths.append([start, end])
    return paths[0] if len(paths) == 1 else []


def owns_alias(person, lead):
    """The name belongs to the subject of the definition, not a bystander."""
    owner = re.escape(person) + r"(?:的|使用的?|(?:说|自称|表示)[：:“「]*我[^，。？！的]{0,14}的?)?$"
    return bool(re.search(owner, lead))


def alias_evidence(term, question, quotes):
    """Pair a pen name or self-reported alias with the action disambiguating it."""
    if not re.search("笔名|化名|原来叫什么|名字.*本人", question):
        return None
    if not term:
        # Unbound semantic hits cannot establish who owns a name.
        return []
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


def secondary_clue(question, person, statement):
    """A third lookup must quote a bridge (an alias or received document) verbatim."""
    if (
        person not in statement
        or label(statement) in {"REPORTED", "GUESS"}
        or re.search(r"没有|从未|并非|不是|未曾|[?？]", statement)
    ):
        return None
    if re.search("名字|化名|别名", question):
        alias = ALIAS.search(statement)
        if alias and alias[1] != person and owns_alias(person, statement[: alias.start()]):
            return alias[1]
    if TIME.search(statement) and re.search("几点|何时", question):
        item = re.search(
            re.escape(person) + rf"(?:在|于)?(?:上午|早上|晚上|下午)?(?:{TIME.pattern})?"
            r"(?:收到|接到|拿到)了?([\w·]{2,8})",
            statement,
        )
        if item and item[1] in question:
            return item[1]
    return None


def supports_action(question, clue, statement):
    """Require a new action about the bridge, not a repetition of its definition."""
    if clue not in statement or label(statement) in {"REPORTED", "GUESS"}:
        return False
    if DENY.search(statement) or "从未" in statement:
        return False
    if re.search("名字|化名|别名", question):
        action = re.split(r"名字|化名|别名", question)[-1].strip("？?，,")
        if len(action) < 2:
            return False
        # Allow a short modifier between the action and its object.
        return bool(
            re.search(re.escape(clue + action[:2]) + r"\w{0,4}" + re.escape(action[2:]), statement)
        )
    return any(
        word in question.replace(clue, "")
        and re.search(re.escape(clue) + r"[^，。！？]{0,6}" + word, statement)
        for word in ("要求", "通知", "指示", "命令", "提醒")
    )


def joined_evidence(term, question, quotes):
    """None delegates to single-passage checks. [] means a required link is absent."""
    for resolver in (interval, item_path, alias_evidence):
        result = resolver(term, question, quotes)
        if result is not None:
            return result
    return None
