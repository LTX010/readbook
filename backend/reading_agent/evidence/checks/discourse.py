"""Bind people and objects in adjacent statements, keeping the original citation IDs."""

import re
from dataclasses import dataclass
from itertools import pairwise

from ...language import DENY, label
from .joins import TRANSFER, normalize_item
from .joint import adjacent_name
from .references import NAME, certain, touching, unique

Span = tuple[int, int]


@dataclass(frozen=True)
class Proof:
    """A cited answer can rely on an additional record to disambiguate the question.

    The qualifier is never optional for tool provenance or model selection. Explicit
    subquestions (including 'who/what does it refer to?') belong in citations.
    """

    citations: tuple[Span, ...]
    context: tuple[Span, ...] = ()

    @property
    def required(self):
        return sorted(set(self.citations + self.context))

    @classmethod
    def unique(cls, choices):
        options = set(choices)
        return options.pop() if len(options) == 1 else cls(())

    @classmethod
    def for_value(cls, choices):
        """Do not collapse conflicting values just because their offsets match."""
        options = set(choices)
        return options.pop()[1] if len(options) == 1 else cls(())


PERSON = r"[\w·]{2,6}?"
PUNCT = str.maketrans("", "", '“”「」‘’"')
ANONYMOUS = re.compile(r"谁|某|别人|自己|本人|对方|未知|不详|什么|有人|无人|[他她它我你]们?$")
NEGATIVE = re.compile(
    r"可能|大概|似乎|猜|听说|据说|传闻|意图|原想|计划|打算|假如|倘若|尚未|未曾|若是|否认|"
    r"据称|据传|预计|将要|将会|声称|好像|或许|应该|疑似|不详|并非|谣言|误传"
)


def named(value):
    return value and not ANONYMOUS.search(value)


def reliable(line):
    return certain(line) and not (DENY.search(line) or NEGATIVE.search(line))


def adjacent(quotes, text):
    """Yield adjacent sentences, with no jumps across a missing record or a heading."""
    units = []
    for span, line in sorted(quotes.items()):
        for part in re.split(r"(?<=[。！？!?；])(?![”」])", line):
            if part.strip():
                units.append((span, part.strip()))
    for (a, x), (b, y) in pairwise(units):
        if a == b or touching(text, a, b):
            yield a, x, b, y


NAME_FIELD = r"(?:真名|全名|本名|原名)"
NAME_INQUIRY = re.compile(
    rf"([\w·]{{2,12}}?)(?:的|[，,])?({NAME_FIELD})(?:叫做?|是|为)?(?:谁|什么|什么名字|哪位|叫什么)$"
)
NAME_REPLY = re.compile(
    rf"^(?:[他她我](?:的)?)?(?:{NAME_FIELD}(?:叫做?|是|为)|名叫|名字叫|是叫做?|叫做?)"
    rf"(?P<name>{PERSON})(?=[。，！!；]|$)"
)
INTRODUCTION = re.compile(r"问|知道|获悉|得知|想起|记得|认得|提到|提及")


def name_subject(phrase, field, line):
    """Bind the requested field to a literal subject or its local singular pronoun."""
    for size in range(len(phrase), 1, -1):
        word = phrase[-size:]
        if word not in line:
            continue
        if size < len(phrase) and not INTRODUCTION.search(phrase[:-size]):
            continue
        if re.search(rf"{word}的?{field}[^？?]{{0,10}}[？?]", line):
            return word
        if re.search(rf"{word}.{{0,52}}[“「][他她]的?{field}[^？?]{{0,8}}[？?]", line):
            return word
    return None


def name_reply(q, quotes, text):
    """A request followed immediately by an answer may share a single subject."""
    inquiry = NAME_INQUIRY.search(q)
    if not inquiry:
        return None
    topic, field = inquiry.groups()
    paths = []
    dialogue = any(field in x and re.search("[?？]", x) for x in quotes.values())
    if not dialogue:
        return None  # Leave direct declarations to the existing verifier.
    # Within one quotation, the speaker can mention the subject and ask a
    # second question about "him/her". Keep the turn, never cross a gap.
    turns = [
        (a, x, b, y) for (a, x), (b, y) in pairwise(sorted(quotes.items())) if touching(text, a, b)
    ]
    turns.extend((a, x, b, y) for a, x, b, y in adjacent(quotes, text) if a == b)
    for a, x, b, y in turns:
        subject = name_subject(topic, field, x)
        if not subject or re.search(r"也许|可能|猜|谁和|和谁|[与和、].{1,8}的" + field, x):
            continue
        if (
            label(y) not in {"QUOTE", "SELF_REPORT"}
            or DENY.search(y)
            or re.search("未知|不详|估计|恐怕|猜|误传|疑似|据传|据称|应该|假如|如果|大约", y)
        ):
            continue
        spoken = re.split("[”」]", y, maxsplit=1)[0].translate(PUNCT)
        if len(re.findall(r"名叫|叫做|姓\w{1,2}[，,]?名|[全真本原]名(?:是|叫)", spoken)) > 1:
            continue
        answer = NAME_REPLY.match(spoken)
        if answer and named(answer["name"]) and answer["name"] != subject:
            paths.append((a, b))
        elif a != b and adjacent_name(subject, q, {a: quotes[a], b: quotes[b]}, text):
            # Keep explicit surname replies and a speaker recalling the name
            # after a discourse marker. An intervening named subject is unsafe.
            reply = re.split("[，,]", spoken)[-1]
            surname = re.match(r"^(?:[他她我]的?)?姓\w{1,2}[，,]?名[\w·]{1,5}", spoken)
            # A first-person recollection is evidence of the reply as given.
            # Keep the entire utterance (including any hesitation).
            recalled = re.search("回忆|记得|想想|想起|记忆", spoken)
            complement = re.fullmatch(
                r"(?:[他她]|我记得|记得|好像|的确)?[^\w？?]{0,3}(?:就|还)?是?"
                r"(?:名叫|叫做|叫)([\w·]{2,6})[。！…]*",
                reply,
            )
            if surname or (complement and named(complement[1]) and recalled):
                paths.append((a, b))
    return unique(paths)


PICKUP_ACTION = r"拿起|拾起|接过|接住|拿到|收到|找出|拿出|取出|捡到|捡起|发现|找到|抱起|拎起"
PICKUP = re.compile(
    rf"^(?P<person>{NAME})(?:(?:站在|从|在|走到|来到)[\w·]{{1,12}}?)?"
    rf"(?:{PICKUP_ACTION})了?"
    r"(?P<item>[\w·]{1,14})[。！]?$"
)
MOVE = r"(?P<verb>放|藏|锁|存|塞|装|移|收)(?:在|进|入|到|上)了?(?P<place>[\w·]{1,16}?)"
MOVE_QUERY = re.compile(rf"[把将]它(?:平|轻轻|小心地)?{MOVE}(?=的[他她]|[，,]|$)")
MOVE_FACT = re.compile(
    rf"^(?P<actor>[他她])(?:没有[^，。；]{{1,10}}，而是|随后|然后|接着|又|便)?"
    rf"[把将]它(?:平|轻轻|小心地)?{MOVE}(?=[，。；！]|$)"
)


def movement(q):
    query = q.translate(PUNCT)
    person = re.search("[他她]", query)
    if not person or "它" not in query or not re.search("指|代词|是谁", query):
        return None
    event = MOVE_QUERY.search(query)
    return (person[0], event) if event else None


def possession(line):
    """Bind a unique holder and object. Never pick one of multiple referents."""
    if not reliable(line) or re.search(
        r"与|和|跟|一同|一起|同时|、|或者|以及|分别|两人|又|另一个", line
    ):
        return None
    acquired = PICKUP.fullmatch(line)
    sent = TRANSFER.fullmatch(line.rstrip("。！"))
    if acquired:
        holder = acquired["person"]
    elif sent and sent["recipient"] != sent["actor"]:
        holder = sent["recipient"]
    else:
        return None
    item = normalize_item((acquired or sent)["item"])
    if (
        named(holder)
        and named(item)
        and holder != item
        and item not in {"这个", "那个", "东西", "物品", "一些"}
    ):
        return holder, item
    return None


def placement(line):
    """Only the affirmative branch of 'did not ..., instead ...' describes the move."""
    action = MOVE_FACT.match(line)
    if action and reliable(re.sub(r"没有[^，。；]{1,10}，而是", "", line)):
        return action
    return None


def two_pronouns(q, quotes, text):
    """Resolve the holder and the thing held through one explicit possession event."""
    request = movement(q)
    if not request:
        return None
    person, event = request
    paths = []
    for a, x, b, y in adjacent(quotes, text):
        action = placement(y)
        if (
            action
            and action["actor"] == person
            and event["verb"] == action["verb"]
            and event["place"] == action["place"]
            and possession(x)
        ):
            paths.append((a, b))
    return unique(paths)


def focused_object(line, topic):
    """A demonstrative may resume a single picked-up item, optionally just put down."""
    parts = [p for p in re.split(r"(?<=[。！])", line) if p]
    if len(parts) == 2 and placement(parts[-1]):
        parts.pop()
    if len(parts) != 1:
        return False
    referent = possession(parts[0])
    return bool(referent and referent[1] == topic)


def stored_delivery(q, quotes):
    """Connect a job title, the exact recipient, the item, and its later placement."""
    ask = re.fullmatch(
        rf"({PERSON})(?:收到|拿到)了?谁(寄|送|递|交|赠|借)的([\w·]{{1,12}})[，,]"
        r"(?:后来|随后|又)?(放|藏|存|锁)在([\w·]{0,8}?)(?:哪里|哪儿|何处)",
        q,
    )
    if not ask:
        return None
    role, verb, item, move, location = ask.groups()
    # A unique delivery cannot identify which of two people in the same job
    # the question denotes. Resolve the role independently of the later act.
    title_owner = re.compile(
        rf"(?:^|是|为|[，。；])(?:这位|那位)?{role}({NAME})(?=[，。；！]|$)|"
        rf"(?:^|[，。；])({NAME})(?:是|担任){role}(?=[，。；！]|$)"
    )
    titles = {
        (span, m[1] or m[2])
        for span, line in quotes.items()
        if reliable(line)
        for m in title_owner.finditer(line)
    }
    if len(titles) != 1:
        return []
    title, recipient = titles.pop()
    paths = []
    for delivery, line in quotes.items():
        if not reliable(line):
            continue
        for edge in TRANSFER.finditer(line):
            actor, goods, who = edge.groups()
            if (
                not named(actor)
                or not named(who)
                or who != recipient
                or actor == who
                or normalize_item(goods) != item
                or line[edge.end("item") : edge.start("recipient")].removesuffix("了")
                != verb + "给"
            ):
                continue
            for place, finish in quotes.items():
                if place <= delivery or not reliable(finish):
                    continue
                statement = re.search(
                    rf"(?:^|[，。；]){who}(?:后来|随后|又)?[把将]{item}"
                    rf"((?:(?:带到|拿到|送到)了?[\w·]{{1,18}}，)?"
                    rf"{move}(?:在|进|到|入)了?[\w·]{{2,22}})",
                    finish,
                )
                if (
                    statement
                    and location in statement[1]
                    and not re.search("某处|哪里|哪儿|何处", statement[1])
                ):
                    paths.append((title, delivery, place))
    return unique(paths)


def namesakes(q, quotes):
    """Two namesakes need an explicit distinction, not just repeated spelling."""
    ask = re.fullmatch(rf"({NAME})[与跟和]({NAME})是(?:不是)?同一个?({NAME})吗?", q)
    if not ask:
        return None
    alias, role, name = ask.groups()
    paths = []
    for first, intro in quotes.items():
        identity = re.search(
            rf"(?:^|[，。；])([\w·]{{2,8}}){name}(?:用|使用)?的?(?:化名|别名|笔名|网名)是{alias}(?=[，。；！]|$)",
            intro,
        )
        if not identity or not reliable(intro):
            continue
        other = identity[1]
        if other == role:
            continue
        for second, record in quotes.items():
            if (
                first == second
                or label(record) != "QUOTE"
                or NEGATIVE.search(record)
                or re.search("[？?]", record)
            ):
                continue
            naming = re.search(
                rf"(?:^|[，。；]){role}(?:的名字)?也(?:名?叫|叫做|是){name}(?=[，。；！]|$)", record
            )
            if not naming:
                continue
            contrast = record[naming.end() :]
            # The second record itself must contrast the two identities.
            denied = r"^，(?:但|可|却|而)[他她]?(?:从没|从来没|从未)"
            workplace = re.match(
                denied + r"在(\w{1,6})(?:厂|店|行|馆|场|铺)(?:工作|干|任职)过(?=[。，；！]|$)",
                contrast,
            )
            if (
                re.search(denied + rf"(?:当过|做过|担任过){other}(?=[。，；！]|$)", contrast)
                or workplace
                and re.search(rf"{workplace[1]}(?:工|员|师|匠)$", other)
            ):
                paths.append((first, second))
    return unique(paths)
