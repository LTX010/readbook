"""Normalize explicit roles and verify observations for selection-free lookups (#36)."""

import re

from ...contracts import ReviewResult
from ...language import DENY, VERBS
from . import grounding, records, roles
from .comparison import TIME
from .joins import TRANSFER, normalize_item
from .references import NAME, PRONOUN, ROLE, certain, unique
from .roles import ASK_ROLE, INCOMING, ITEM, LABEL, ROLE_HEAD, ROLE_WORD, named, transfer_verb

POLITE = re.compile(
    r"^(?:请问一下|请问|还记得|我想知道|帮我回忆一下|(?:可以|能不能|能)告诉我|前面|前文中?|之前|当时)[，, ]*"
)
GIVE = VERBS["GIVE"]
PERSON = rf"{NAME}(?:的{ROLE_WORD}){{0,2}}"
HELP = rf"{VERBS['HELP']}|帮[了过]|救过|救"
# Even when the exact grammar is unsupported, the owner may not stand in
# for the actor of a transfer or rescue mentioned after a possessive.
ROLE_ACTION = re.compile(
    rf"^({NAME})的{ROLE_WORD}?[\w·]{{0,6}}?(?:[把将被]|帮[助了过]|救[了过下出的]|从谁|{GIVE})"
)
MOTION = r"交出|送出|寄出|递出|借出|转交|交还|取出|拿出|收到|接到|接过|拿到"
HANDOVER = re.compile(rf"^({NAME})({MOTION})(?:去|来)?的({ITEM})(?:经|先后|到)")
TIMESPAN = re.compile(r"从([\w·]{2,16}?)到([\w·]{2,16}?)(?:一共)?(?:相隔|间隔|隔了|过了|花了|用了)")
RELATIVE_EVENT = re.compile(
    rf"(?:推算|推断|算出)[，, ]*({NAME})(抵达|回到|离开|到达|赶到|返回|进入|出发|走进)([\w·]{{0,8}}?)"
    r"(?:时|的时候)?是?(?:几点|什么时间|什么时刻)$"
)
EXCHANGE = re.compile(rf"({NAME}|谁)[把将]({ITEM})({GIVE})了?({NAME}|谁)")
ASK_ITEM = re.compile(rf"({NAME})[把将](?:哪(?:样|件|个)|什么)(?:东西|物品)?({GIVE})了?({NAME})")
POSITION_WORD = r"(?:上次|上一次|前一次|上回|上一回|首次|第一次|最早)"
MENTION = r"(?:在哪(?:里|儿)?)?(?:提到|提及|出现)"
POSITION_START = re.compile(rf"^{POSITION_WORD}{MENTION}")
PREVIOUS_MENTION = re.compile(rf"(?:上次|上一次|上一回|前一次|上回){MENTION}")
PRONOUN_CHOICE = re.compile(r"[“「]?([他她])[”」]?(?:叫|是)\w{2,6}还是\w{2,6}")
CONTAINER = re.compile(r"^([\w·]{1,8})上(画|写|刻)了?什么.*(?:装|放|里面|里边|内部)")
UNRESOLVED_ITEM = re.compile(
    r"(?:[他她它]们?|前者|后者|什么|某物|[这那一某该]?[件个些种样份]?(?:东西|物品|物件)|"
    r"[这那某](?:个|些|件|样|种|份|一个|一样)?)"
)


def active_voice(q):
    """Map one explicit unknown back to its grammatical role, including its owner."""
    passive = re.fullmatch(rf"({ITEM})是?被({PERSON}|谁)({GIVE})了?({PERSON}|谁)的?", q)
    if passive:
        obj, actor, verb, receiver = passive.groups()
        if (actor == "谁") != (receiver == "谁"):
            return f"{actor}把{obj}{verb}{receiver}"
    assisted = re.fullmatch(rf"({PERSON}|谁)是?被({PERSON}|谁)({HELP})过?了?的?", q)
    if assisted:
        receiver, actor, verb = assisted.groups()
        if (actor == "谁") != (receiver == "谁"):
            return actor + ("救了" if verb == "救" else verb) + receiver
    received = re.fullmatch(
        rf"({PERSON})(?:收到|接到|拿到)的({ITEM})(?:是|由)?谁(寄|送|递|交|还|赠|借)的", q
    )
    if received:
        person, obj, verb = received.groups()
        return f"谁把{obj}{verb}给{person}"
    return q


def clean(question):
    """Remove conversational framing, retaining attribution, negation and all details."""
    q = POLITE.sub("", question.strip()).rstrip("？?").strip()
    if re.search("谁|什么|哪|多久|多少|几点|几次", q):
        q = q.removesuffix("呢").removesuffix("吗")
    q = re.sub("给谁了$", "给了谁", q)
    q = re.sub(rf"({GIVE}|{HELP})过?的(?:人)?是谁$", r"\1谁", q)
    if actor := re.fullmatch(rf"((?:{VERBS['HELP']})过?了?{PERSON})的人是谁", q):
        return "谁" + actor[1]
    if actor := re.fullmatch(
        rf"是?(?:哪位|谁)((?:[把将]{ITEM}(?:{GIVE})|{HELP})过?了?{PERSON})的?", q
    ):
        return "谁" + actor[1]
    if m := re.fullmatch(rf"({PERSON})({GIVE})了?谁({ITEM})", q):
        return f"{m[1]}把{m[3]}{m[2]}谁"
    return active_voice(q)


def topic(q, text=None):
    """Prefer explicit role owners, names and referenced nouns over accidental prefixes."""
    if m := re.match(rf"^[“「]?([\w·]{{1,24}}?)[”」]?{POSITION_WORD}{MENTION}", q):
        return m[1]
    if start := POSITION_START.match(q):
        tail = q[start.end() :]
        m = re.match(
            r"(?:了|的)?[“「]?([\w·]{1,24}?)[”」]?(?:时|的时候|是在哪|是哪|在何处|[，,]|$)",
            tail,
        )
        return (
            m[1] if m and m[1] not in {"他", "她", "它", "谁", "什么", "在哪", "在哪里"} else None
        )
    if m := re.match(
        r"^([\w·]{2,12}?)(?=(?:赠送?|送|递|交付?|转交|寄)[\w·]{1,10}的(?:人|对象))", q
    ):
        return m[1]
    if m := re.search(rf"的({NAME})原来叫什么(?:名字)?$", q):
        return m[1]
    if match := INCOMING.fullmatch(q):
        return match["owner"]
    if match := ASK_ROLE.fullmatch(q) or ROLE_HEAD.match(q):
        return match[1]
    if match := re.match(rf"^({NAME})(?:用|以)(?:自己的|其)?(?:{LABEL})[把将]", q):
        return match[1]
    if m := EXCHANGE.fullmatch(q):
        return m[4] if m[1] == "谁" else m[1]
    if match := HANDOVER.match(q) or ASK_ITEM.fullmatch(q):
        return match[1]
    pronoun = PRONOUN.search(q) or PRONOUN_CHOICE.search(q)
    if (
        pronoun
        and re.search(r"的[“「]?[他她它]|[“「][他她它]", q)
        and (text is None or pronoun[1] in text)
    ):
        return pronoun[1]
    if match := RELATIVE_EVENT.search(q):
        return match[1]
    if re.search("改期|改时间|调整前后|变更前后", q) and (
        match := re.search(r"(?:几点|何时)([\w·]{2,8})$", q)
    ):
        return match[1]
    # A relative clause often precedes the head noun ("送货的老王", "叫作海燕的作者").
    for pattern in (
        rf"^(?:{LABEL})[“「]?({NAME})(?=[”」和与跟是的，,])",
        rf"(?:称为|叫作|叫做|叫)[“「]?({NAME})[”」]?的(?:那位|那个)",
        rf"的({NAME})(?=是(?:谁的(?:{LABEL})|哪位|谁[，,]))",
        rf"^({NAME})(?:以前|过去|曾经|曾)?(?=教(?:过|了|谁|哪)|曾经教)",
        rf"^({NAME})(?=(?:拿出|取出|拿到|找到|发现|取到|摸到|捡到|打开)的)",
        rf"^({NAME})(?:门下|手下)(?:的)?(?=\w+(?:分工|负责))",
        rf"^({ROLE})(?=\w{{1,3}}过什么[，,])",
        r"实际(?:放|藏|存|锁)([\w·]{1,8})的(?:地点|位置)",
        r"(?:^|[，,])([\w·]{2,12}?)(?:将|要|会)?(?:分给|发给|归)了?哪",
        r"^([\w·]{2,12}?)(?:现在|目前)?(?:放|藏|存|摆|搁|放置)在(?:哪里|哪儿|何处)$",
    ):
        match = re.search(pattern, q)
        if match and (text is None or match[1] in text):
            return match[1]
    # A nickname before an action may be delimited only by a mention in the
    # visible book. Require the nickname to be explicitly defined there.
    if text and (span := TIMESPAN.search(q)) and re.match("本人|他|她", span[2]):
        phrase = span[1]
        for n in range(min(len(phrase) - 2, 6), 1, -1):
            word = phrase[:n]
            if any(cue + word in text for cue in ("叫", "称为", "称作", "唤作")):
                return word
    return None


def clock_span(q, quotes):
    """Bind two timestamped actions to the same explicit subject."""
    match = TIMESPAN.search(q)
    if not match or not re.search("分钟|小时|多久|钟头", q) or re.match("本人|他|她", match[2]):
        return None

    owner = q[: match.start()]
    if owner and not re.fullmatch(r"[\w·]{2,12}", owner):
        return []
    if not re.fullmatch(
        r"(?:了)?(?:多长时间|多久|多少|几)(?:个)?(?:分钟|小时|钟头)?", q[match.end() :]
    ):
        return []

    def subjects(event):
        # A bare verb can omit the activity only when the subject names it.
        cue = event[:2] if re.match("开始|结束|恢复|暂停", event) else event
        for span, line in quotes.items():
            if not certain(line) or DENY.search(line) or len(TIME.findall(line)) != 1:
                continue
            for phrase in re.split("[，。；]", line):
                if not TIME.search(phrase) or cue not in phrase:
                    continue
                before, tail = phrase.split(cue, 1)
                head = re.split(r"显示|记录|记载|写着|注明|标明|[：:](?!\d)", before)[-1]
                head = TIME.sub("", head)
                head = re.sub(r"(?:在|于)?(?:上午|下午|晚上|早上|凌晨)?$", "", head)
                if cue != event and not tail.startswith(event[len(cue) :]):
                    activity = event[len(cue) :]
                    if not head.endswith(activity) and not (
                        activity == "比赛" and head.endswith(("对局", "赛事", "球赛", "棋局"))
                    ):
                        continue
                    if not re.fullmatch(r"(?:的?时间|时刻)?(?:是|为|在|于)?", TIME.sub("", tail)):
                        continue
                if re.fullmatch(r"[\w·]{2,12}", head) and (not owner or owner == head):
                    yield span, head

    return unique(
        (a, b)
        for a, left in subjects(match[1])
        for b, right in subjects(match[2])
        if a < b and left == right
    )


def matches_exchange(exchange, line):
    actor, item, verb, recipient = exchange.groups()
    if not certain(line) or DENY.search(line):
        return False
    return any(
        (actor == "谁" or actor == edge["actor"])
        and (recipient == "谁" or recipient == edge["recipient"])
        and named(edge["recipient"])
        and named(edge["actor"])
        and normalize_item(item)
        and (
            normalize_item(edge["item"]) == normalize_item(item)
            or normalize_item(edge["item"]).endswith("的" + normalize_item(item))
        )
        and transfer_verb(line, edge) == verb
        for edge in TRANSFER.finditer(line)
    )


def delivered(m, quotes):
    actor, verb, person = m.groups()
    return unique(
        (span,)
        for span, line in quotes.items()
        if certain(line) and not DENY.search(line)
        for edge in TRANSFER.finditer(line)
        if edge["actor"] == actor
        and edge["recipient"] == person
        and transfer_verb(line, edge) == verb
        and (item := normalize_item(edge["item"]))
        and not UNRESOLVED_ITEM.fullmatch(item)
    )


def role_query(q):
    owner = topic(q)
    if not owner:
        return None, None
    return owner, roles.parse(owner, q)


def review_direct(session, quotes):
    """Verify literal participants on both sides, never just the selected anchor."""
    q = clean(session.question)
    if session.v2 and not session.followup and PREVIOUS_MENTION.search(q):
        # A position lookup must refer to the actual anchor, never a later
        # occurrence returned by a general search or the event index.
        anchor = session.tools.sel
        term = session.tools.term
        if not anchor or not term:
            return []
        return unique(
            (session.spans[eid],)
            for step in session.observations
            if step["tool"] == "previous" and not step["source"] and step["term"] == term
            for eid in step["ids"]
            if session.spans[eid][0] < anchor.start and term in quotes[session.spans[eid]]
        )
    owner, request = role_query(q)
    if request:
        if roles.chain(request, owner, quotes) is None:
            return ReviewResult("conflict")
        return roles.walk(request, owner, quotes)
    if m := re.fullmatch(rf"({NAME})({VERBS['HELP']}|帮了)(?:了|过)?(?:谁|哪位)", q):
        who, verb = m.groups()
        action = {"救了": "救了|救下|救出", "帮了": "帮助|帮了"}.get(verb, verb)
        return unique(
            (span,)
            for span, line in quotes.items()
            if certain(line) and not DENY.search(line)
            for other in re.findall(
                rf"(?:^|[。；，]){who}(?:{action})(?:了|过)?({NAME})(?=[。！，；]|$)", line
            )
            if named(other) and who != other
        )
    if item := ASK_ITEM.fullmatch(q):
        return delivered(item, quotes)
    if (exchange := EXCHANGE.fullmatch(q)) and "谁" in (exchange[1], exchange[4]):
        return unique((span,) for span, line in quotes.items() if matches_exchange(exchange, line))
    if records.INTERRUPT.fullmatch(q):
        return None
    pair = clock_span(q, quotes)
    if pair is not None:
        return pair
    if event := RELATIVE_EVENT.search(q):
        paired = grounding.relative_clock(event[1], q, quotes, session.tools.prefix.text)
        return (
            paired if paired and any("".join(event.groups()) in quotes[s] for s in paired) else []
        )
    if not session.tools.term and (hint := CONTAINER.match(q)):
        found = {
            (span, m[1])
            for span, line in quotes.items()
            if certain(line)
            and not DENY.search(line)
            and (m := re.match(rf"^([\w·]{{2,10}})上{hint[2]}(?:着|有|了)", line))
            and m[1].endswith(hint[1].removesuffix("子") or hint[1])
        }
        if len(found) != 1:
            return []
        intro, noun = found.pop()
        linked = grounding.bundle(noun, q, quotes, session.tools.prefix.text)
        return linked if linked and intro in linked else []
    if ROLE_ACTION.match(q):
        return grounding.bundle(session.tools.term, q, quotes, session.tools.prefix.text) or []
    if q != session.question.rstrip("？?"):
        return grounding.bundle(session.tools.term, q, quotes, session.tools.prefix.text)
    return None
