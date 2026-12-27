"""Follow a literal transfer to a later action by its recipient."""

import re
from dataclasses import dataclass

from .inference import Action
from .joins import TRANSFER, normalize_item
from .rules import DENY, VERBS, label

GIVE = VERBS["GIVE"]
NAME = r"[\w·]{2,6}?"
ITEM = r"[\w·]{1,12}?"
PLACE = re.compile(
    r"(?:接手者|接收者|收件人|收下的人|对方|他|她)?(?:随后|后来|又|接着|之后)?"
    r"(?:[把将](?P<object>[\w·]{1,12}?)|被)?(?P<verb>藏|锁|放|存)(?:在|进|到|入)?了?"
    r"(?:哪[里儿]|何处|什么地方|哪个地方|哪)了?"
)
TITLE = re.compile(
    r"^(?:档案员|测绘员|校对员|管理员|记录员|记者|裁判|船长|医生|队长)(?=[\w·]{2,4}$)"
)
UNCERTAIN = re.compile(
    r"从未|未能|并没|计划|打算|假如|倘若|据传|据称|传闻|可能|想把|想将|将会|无人知晓|"
    r"是假的|是假消息|谣言|误传|证伪|[？?]|吗(?=[。！…」”]|$)"
)


@dataclass(frozen=True)
class Handoff:
    giver: str
    item: str
    action: str
    joined: str = ""
    keys: bool = False
    verb: str = ""

    def subject(self, text):
        if self.giver:
            return self.giver
        # “接过某人某物的人” has no boundary between name and object.
        # Require an explicit split in the visible text, never a guessed name.
        splits = [
            self.joined[:i]
            for i in range(2, min(len(self.joined), 7))
            if any(self.joined[:i] + cue + self.joined[i:] in text for cue in "把将")
        ]
        return splits[0] if len(splits) == 1 else None


def request(question):
    """Match only questions for which the second predicate can be checked."""
    q = question.strip().rstrip("？?")
    sent = re.fullmatch(rf"({NAME})[把将]({ITEM})({GIVE})了?(?:谁|哪位)[，,？?](.+)", q)
    received = re.fullmatch(rf"从({NAME})(?:手里|手中|那里)(?:接过|接到|拿到)({ITEM})的人(.+)", q)
    joined = re.fullmatch(r"接过([\w·]{3,18})的人(.+)", q)
    if sent or received:
        if sent:
            giver, item, verb, tail = sent.groups()
        else:
            giver, item, tail = received.groups()
            verb = ""
        # A bare classifier must never become a wildcard for another object.
        item = normalize_item(item) or item
        if received and re.fullmatch(r"(?:偿还|还清)了?谁的债", tail):
            return Handoff(giver, item, "repay")
        place = PLACE.fullmatch(tail)
        if place and place["object"] in {None, "它", item}:
            return Handoff(giver, item, place["verb"], verb=verb)
    if joined and (place := PLACE.fullmatch(joined[2])) and place["object"] in {None, "它"}:
        return Handoff("", "", place["verb"], joined=joined[1])
    posted = re.fullmatch(
        rf"({NAME})(寄出|送出|借出|交出)的({ITEM})被锁在哪[里儿]?[，,]"
        r"(?:谁(?:拿着|保管)柜门钥匙|柜门钥匙(?:由谁保管|在谁手里))",
        q,
    )
    if posted:
        item = normalize_item(posted[3]) or posted[3]
        if item in {"东西", "物品"}:
            item = ""
        return Handoff(posted[1], item, "锁", keys=True, verb=posted[2][0] + "给")
    return None


def _origin(session, task):
    """Disambiguate against the whole observed pool, even for model subsets."""
    roots = {
        eid
        for step in session.observations
        if not step["source"] and step["tool"] in {"relations", "search"}
        for eid in step["ids"]
    }
    matches = []
    for eid in roots:
        quote = session.quote(eid)
        if label(quote) != "QUOTE" or DENY.search(quote) or UNCERTAIN.search(quote):
            continue
        for match in TRANSFER.finditer(quote):
            actor, item, recipient = match.groups()
            item = normalize_item(item)
            if not item:
                continue
            if task.joined:
                if task.joined != actor + item:
                    continue
            elif actor != task.giver or (task.item and task.item != item):
                continue
            verb = quote[match.end("item") : match.start("recipient")].removesuffix("了")
            if task.verb and verb != task.verb:
                continue
            person = TITLE.sub("", recipient)
            if person == actor or person in {"对方", "某人", "他人", "别人", "自己"}:
                continue
            if session.tools.term not in (actor, item, person, recipient):
                continue
            matches.append((eid, person, item, session.spans[eid][0] + match.end()))
    return matches[0] if len(matches) == 1 else None


def _action_match(task, person, item, quote):
    if label(quote) != "QUOTE" or UNCERTAIN.search(quote):
        return None
    who, obj = re.escape(person), re.escape(item)
    if task.action == "repay":
        # A preceding negated action need not negate a separate affirmative one.
        if DENY.search(re.sub(rf"{who}没有[^，。；]+，倒是", person, quote)):
            return None
        return re.search(
            rf"(?:^|[。；，]){who}(?:没有[^，。；]+，倒是)?(?:替|帮|代){NAME}"
            r"(?:还清|偿还)了?[^，。；]{0,12}(?:钱|债|款)",
            quote,
        )
    if DENY.search(quote):
        # “没有拆封包，他把包放进…” keeps both the person and object explicit.
        if item[-1] not in "袋箱盒瓶包":
            return None
        previous = rf"^{who}没有(?:拆开?|打开){obj}，[他她][把将]{re.escape(item[-1])}子?"
        quote, count = re.subn(previous, person + "把" + item, quote)
        if not count or DENY.search(quote):
            return None
    if len(re.findall(rf"[把将]{obj}{task.action}", quote)) != 1:
        return None
    predicate = (
        rf"(?:^|[。；，]){who}(?:随后|后来|又|接着)?[把将]{obj}{task.action}"
        r"(?:进|入|在|到)(?!了?(?:哪|何|什么|某处|某个|未知|不明))了?([\w·]{2,32})"
    )
    if task.keys:
        predicate += rf"柜，(?:柜门)?钥匙(?:交给了?{NAME}保管|由{NAME}保管)"
    return re.search(predicate, quote)


def _conflict(session, person, item, transfer_end, action_start):
    # Only inspect observed passages. No extra book text or hidden suffix is
    # available to disambiguate a namesake or establish uninterrupted custody.
    name = re.escape(person)
    ambiguity = re.compile(rf"(?:同名的?|另一个|两位|两个){name}|{name}(?:有同名|是同名)")
    when = r"(?:随后|后来|接着|然后|之后)?"
    next_giver = re.compile(rf"{when}{name}{when}[又再]?")
    for eid, span in session.spans.items():
        quote = session.quote(eid)
        if ambiguity.search(quote):
            return True
        # The handoff or the action can share its paragraph with another transfer.
        for other in TRANSFER.finditer(quote):
            if not transfer_end <= span[0] + other.start() < action_start:
                continue
            if next_giver.fullmatch(other["actor"]) and normalize_item(other["item"]) == item:
                return True
    return False


def assess(session, task):
    """Check the whole pool. Only a missing action can authorize a follow-up."""
    origin = _origin(session, task)
    if not origin:
        return [], "unverified_transfer", None
    source, person, item, transfer_end = origin
    first = session.spans[source]
    targets = {
        eid
        for step in session.observations
        if step["tool"] == "search"
        and (
            (step["source"] == source and step["term"] == person)
            or (len(session.observations) == 1 and not step["source"] and source in step["ids"])
        )
        for eid in step["ids"]
    }
    # A conflicting destination remains relevant even if the model omitted it.
    ends = []
    for eid, (start, _) in session.spans.items():
        if start >= first[1] and (match := _action_match(task, person, item, session.quote(eid))):
            ends.append((eid, start + match.start()))
    if len(ends) > 1:
        return [], "conflicting_destinations", None
    until = ends[0][1] if ends else session.tools.prefix.scope.cursor
    if _conflict(session, person, item, transfer_end, until):
        return [], "ambiguous_custody", None
    if not ends:
        return [], "missing_recipient_action", Action(tool="search", source=source, term=person)
    eid, _ = ends[0]
    if eid not in targets:
        return [], "unverified_source", None
    return [first, session.spans[eid]], "complete", None


def evidence(session, task, spans):
    """A source authorizes a lookup, never an automatic extra citation."""
    path, _, _ = assess(session, task)
    return path if all(span in spans for span in path) else []


def begin(session, task):
    if task.verb and task.item and task.giver == session.tools.term:
        # Query the relation index with the first clause only. The recipient
        # must still be identifiable in the returned, literal passage.
        first_clause = re.split("[，,？?]", session.question, 1)[0]
        session.execute(Action(tool="relations"), relation_question=first_clause)
    else:
        session.execute(Action(tool="search"))


def trace(session, task):
    begin(session, task)
    return trace_recipient(session, task)


def trace_recipient(session, task):
    origin = _origin(session, task)
    if not origin or not session.remaining:
        return []
    source, person, _, _ = origin
    # A search anchored on the recipient has already used this tool and term.
    if person != session.tools.term:
        session.execute(Action(tool="search", source=source, term=person))
    return evidence(session, task, session.spans.values())
