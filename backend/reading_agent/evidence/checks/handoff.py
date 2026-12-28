"""Follow a literal transfer to a later action by its recipient."""

import re
from dataclasses import dataclass

from ...contracts import ReviewResult
from ...language import DENY, UNCERTAIN, VERBS, label
from .comparison import STAMP, minutes
from .joins import TRANSFER, normalize_item
from .references import ambiguous_name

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


def _conflict(session, task, person, item, transfer_end, action_start):
    # Only inspect observed passages. No extra book text or hidden suffix is
    # available to disambiguate a namesake or establish uninterrupted custody.
    name = re.escape(person)
    giver = task.giver or task.joined.removesuffix(item)
    actor, obj = re.escape(giver), re.escape(item)
    denial = r"(?:并未|没有|从未|未曾|不曾|否认|没)"
    denied = re.compile(
        rf"(?:{actor}{denial}[把将]{obj}|{obj}{denial}(?:被|由){actor})"
        rf"(?:{task.verb or GIVE})了?{name}(?=[，。；！]|$)"
    )
    when = r"(?:随后|后来|接着|然后|之后)?"
    next_giver = re.compile(rf"{when}{name}{when}[又再]?")
    for eid, span in session.spans.items():
        quote = session.quote(eid)
        if ambiguous_name(person, quote) or ambiguous_name(giver, quote) or denied.search(quote):
            return True
        # The handoff or the action can share its paragraph with another transfer.
        for other in TRANSFER.finditer(quote):
            if not transfer_end <= span[0] + other.start() < action_start:
                continue
            if next_giver.fullmatch(other["actor"]) and normalize_item(other["item"]) == item:
                return True
    return False


PASSIVE = re.compile(
    rf"(?P<item>{ITEM})(?:被|由)(?P<actor>{NAME})(?:{GIVE})了?"
    rf"(?P<recipient>{NAME})(?=[，。；！]|$)"
)
EARLIER = re.compile("此前|在此之前|早在|原先|先前|更早|昨天|昨日|前一天|回想|回忆|尚未接手")
WHEN = re.compile(r"^(?:随后|后来|之后|接着|然后|当晚|当天|次日|翌日|又|再|才|便)+")


def transfers(quote):
    for pattern in (TRANSFER, PASSIVE):
        for match in pattern.finditer(quote):
            actor = WHEN.sub("", match["actor"])
            item = normalize_item(match["item"])
            boundary = "actor" if pattern is PASSIVE else "item"
            verb = quote[match.end(boundary) : match.start("recipient")].removesuffix("了")
            yield match, actor, item, verb, TITLE.sub("", match["recipient"])


def passive_request(question):
    match = re.fullmatch(
        rf"({ITEM})(?:是)?(?:被|由)({NAME})({GIVE})了?(?:谁|哪位)[，,？?](.+)", question
    )
    if match:
        item, actor, verb, rest = match.groups()
        return request(f"{actor}把{item}{verb}谁，{rest}")
    return None


def unresolved_destination(question):
    # A second clause changing the object must not reduce to a one-hop answer.
    clauses = re.split("[，,？?]", question.rstrip("？?"), maxsplit=1)
    return (
        len(clauses) == 2
        and re.search(rf"(?:{GIVE})了?(?:谁|哪位)$", clauses[0])
        and PLACE.fullmatch(clauses[1])
    )


def _chronological(first, second):
    if EARLIER.search(second):
        return False
    if re.search("次日|翌日|第二天", second):
        return True
    before, after = STAMP.findall(first), STAMP.findall(second)
    if not before or not after:
        return True
    if len(before) != 1 or len(after) != 1:
        return False
    a, b = minutes(before[0]), minutes(after[0])
    return a is not None and b is not None and a < b


def _transfers_for_request(session, task):
    for eid in session.spans:
        quote = session.quote(eid)
        if label(quote) != "QUOTE" or DENY.search(quote) or UNCERTAIN.search(quote):
            continue
        for match, actor, item, verb, person in transfers(quote):
            if task.joined:
                if task.joined != actor + item:
                    continue
            elif actor != task.giver or (task.item and task.item != item):
                continue
            if not item or (task.verb and task.verb != verb):
                continue
            if person in {actor, "某人", "对方", "别人", "他人", "自己"}:
                continue
            anchors = (actor, item, person, match["recipient"])
            yield (eid, person, item, session.spans[eid][0] + match.end()), anchors


def origins(session, task):
    for origin, anchors in _transfers_for_request(session, task):
        if not session.tools.term or session.tools.term in anchors:
            yield origin


def assess(session, task):
    """Return a path, a blocking conflict, or a reliable lead for one search."""
    # A selected recipient can anchor retrieval, but cannot remove a
    # competing recipient from the observed evidence.
    matches = list(_transfers_for_request(session, task))
    if len(matches) != 1:
        return ReviewResult("conflict" if matches else "unverified")
    (source, person, item, boundary), anchors = matches[0]
    if session.tools.term and session.tools.term not in anchors:
        return ReviewResult("unverified")
    name, obj = re.escape(person), re.escape(item)
    passive = re.compile(rf"{obj}(?:被|由){name}(?={task.action})")
    destinations = []
    for eid, (start, _) in session.spans.items():
        quote = session.quote(eid)
        normalized = passive.sub(person + "把" + item, quote)
        normalized = WHEN.sub("", normalized)
        if match := _action_match(task, person, item, normalized):
            if task.action != "repay" and re.search("或|还是|也许|不详|另一个", match[1]):
                return ReviewResult("conflict")
            if start < boundary or not _chronological(session.quote(source), quote):
                return ReviewResult("conflict")
            # A destination found by a follow-up must depend on the transfer,
            # not an unrelated sentence that happens to mention the recipient.
            if not any(
                not origin.dependencies or source in origin.dependencies
                for origin in session.visible_origins(eid, session.scope.cursor)
            ):
                return ReviewResult("unverified")
            destinations.append((eid, start + match.start()))
        elif (
            person in quote
            and item in quote
            and task.action in quote
            and (
                EARLIER.search(quote)
                or re.search("之前|早已|已经转交|从未|否认|未曾|并未|没有[把将]", quote)
                or quote.count(task.action) > 1
            )
        ):
            return ReviewResult("conflict")
    until = destinations[0][1] if destinations else session.tools.prefix.scope.cursor
    if len(destinations) > 1 or _conflict(session, task, person, item, boundary, until):
        return ReviewResult("conflict")
    for eid, (start, _) in session.spans.items():
        for match, actor, goods, _, _ in transfers(session.quote(eid)):
            if boundary <= start + match.start() < until and actor == person and goods == item:
                return ReviewResult("conflict")
    if not destinations:
        return ReviewResult(
            "missing_fact",
            missing_facts=("recipient_action",),
            source_ids=(source,),
            allowed_actions=("search",),
        )
    return [session.spans[source], session.spans[destinations[0][0]]]
