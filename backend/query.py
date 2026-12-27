"""Deterministic, book-independent query analysis for a reader with no selection."""

import re

from . import ownership
from .discourse import NAME_INQUIRY, movement
from .references import NAME, PRONOUN, ROLE
from .rules import VERBS

POLITE = re.compile(
    r"^(?:请问一下|请问|还记得|我想知道|帮我回忆一下|(?:可以|能不能|能)告诉我|前面|前文中?|之前|当时)[，, ]*"
)
GIVE = VERBS["GIVE"]
ITEM = r"[\w·]{1,12}?"
ROLE_WORD = r"[^\W的把将谁是]{2,6}"
PERSON = rf"{NAME}(?:的{ROLE_WORD}){{0,2}}"
HELP = rf"{VERBS['HELP']}|帮[了过]|救过|救"
# An unfamiliar role ("领航员", "场务") is usable only if a full definition
# and a matching predicate can be checked later. Do not maintain a cast list.
LINK_END = rf"(?:[用以](?:自己的|其)?(?:化名|笔名|别名)|(?:曾经|曾|以前)?(?:[把将]|{HELP})|是谁$|叫什么(?:名字)?$)"
LINK_ROLE = rf"[^\W的把将谁是]{{2,6}}?(?=(?:的[^\W的把将谁是]{{2,6}})?{LINK_END})"
ROLE_HEAD = re.compile(rf"^({NAME})(?:过去|以前|曾经)?的({LINK_ROLE}|{ROLE})")
# Even when the exact grammar is unsupported, the owner may not stand in
# for the actor of a transfer or rescue mentioned after a possessive.
ROLE_ACTION = re.compile(
    rf"^({NAME})的{ROLE_WORD}?[\w·]{{0,6}}?(?:[把将被]|帮[助了过]|救[了过下出的]|从谁|{GIVE})"
)
ASK_ROLE = re.compile(rf"(?:谁|哪位)是({NAME})的({ROLE_WORD})")
LABEL = r"别名|网名|笔名|化名|绰号|外号|昵称"
MOTION = r"交出|送出|寄出|递出|借出|转交|交还|取出|拿出|收到|接到|接过|拿到"
HANDOVER = re.compile(rf"^({NAME})({MOTION})(?:去|来)?的({ITEM})(?:经|先后|到)")
TIMESPAN = re.compile(r"从([\w·]{2,16}?)到([\w·]{2,16}?)(?:一共)?(?:相隔|间隔|隔了|过了|花了|用了)")
RELATIVE_EVENT = re.compile(
    rf"(?:推算|推断|算出)[，, ]*({NAME})(抵达|回到|离开|到达|赶到|返回|进入|出发|走进)([\w·]{{0,8}}?)"
    r"(?:时|的时候)?是?(?:几点|什么时间|什么时刻)$"
)
EXCHANGE = re.compile(rf"({NAME}|谁)[把将]({ITEM})({GIVE})了?({NAME}|谁)")
ASK_ITEM = re.compile(rf"({NAME})[把将](?:哪(?:样|件|个)|什么)(?:东西|物品)?({GIVE})了?({NAME})")
INCOMING = re.compile(
    rf"谁(?:曾经|曾|以前)?(?:[把将](?P<item>{ITEM})(?P<give>{GIVE})|(?P<help>{HELP})过?)了?"
    rf"(?P<owner>{NAME})(?P<roles>(?:的{ROLE_WORD}){{1,2}})"
)
PRONOUN_CHOICE = re.compile(r"[“「]?([他她])[”」]?(?:叫|是)\w{2,6}还是\w{2,6}")
CUES = (
    # Expansion terms affect ranking only. They may never replace a subject,
    # a number or a predicate during verification.
    ("老师|师父|师傅|教过", "老师 师父 师傅 教过"),
    ("交出|转交|递出|送出|收件人|接手人|接收人|给了谁|给谁", "交给 递给 送给 赠给 寄给 转交"),
    ("别名|化名|网名|笔名|署名|落款", "别名 化名 笔名 署名 落款 名字"),
    ("起名|取名|命名", "起名 取名 命名"),
    ("分工|负责什么", "负责 分管"),
    ("打开|翻开|发现|找到|拿出", "打开 发现 找到 拿出 抽出 取出"),
    ("放在|收在|藏在|放到|放哪|藏哪", "放在 放进 放入 藏在 藏进"),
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


def topic(q, text, default):
    """Prefer explicit role owners, names and referenced nouns over accidental prefixes."""
    possession = ownership.parse(q)
    if possession and not possession.speaker:
        return possession.subject
    if match := INCOMING.fullmatch(q):
        return match["owner"]
    if match := ASK_ROLE.fullmatch(q) or ROLE_HEAD.match(q):
        return match[1]
    if match := HANDOVER.match(q) or ASK_ITEM.fullmatch(q):
        return match[1]
    if inquiry := NAME_INQUIRY.search(q):
        # Use the mentioned name, not the person asking about it.
        mention = re.search(r"(?:问起|提起|提到|追问|问到|谈到|听到)的?([\w·]{2,6})$", inquiry[1])
        if mention and mention[1] in text:
            return mention[1]
    # A named destination is more informative than either of two pronouns.
    # The ordinary context window can then include the adjacent antecedent.
    if action := movement(q):
        place = action[1]["place"]
        if len(place) >= 2 and place in text:
            return place
    if match := re.match(rf"^({NAME})(?:用|以)(?:自己的|其)?(?:{LABEL})[把将]", q):
        return match[1]
    pronoun = PRONOUN.search(q) or PRONOUN_CHOICE.search(q)
    if pronoun and re.search(r"的[“「]?[他她它]|[“「][他她它]", q) and pronoun[1] in text:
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
        if match and match[1] in text:
            return match[1]
    # A nickname before an action may be delimited only by a mention in the
    # visible book. Require the nickname to be explicitly defined there.
    if (span := TIMESPAN.search(q)) and re.match("本人|他|她", span[2]):
        phrase = span[1]
        for n in range(min(len(phrase) - 2, 6), 1, -1):
            word = phrase[:n]
            if any(cue + word in text for cue in ("叫", "称为", "称作", "唤作")):
                return word
    return default


def followup(question, root, term, source):
    """Project the remaining clause onto a term attested by the preceding tool."""
    if not source or not term or term not in source or term == root:
        return question
    if back := INCOMING.fullmatch(question):
        return question[: back.start("owner")] + term
    head = ROLE_HEAD.match(question)
    if head:
        tail = question[head.end() :]
        next_role = re.match(rf"(?:的|用|以)({LINK_ROLE}|{ROLE}|{LABEL})", tail)
        if next_role and next_role[1] in source and head[2] not in source:
            tail = tail[next_role.end() :]
        return term + tail
    if span := TIMESPAN.search(question):
        return term + re.sub("^(本人|他|她)", "", span[2])
    if head := HANDOVER.match(question):
        return term + head[3] + question[head.end() :]
    return question.replace(root, term, 1) if root else term + " " + question


def expand(question, term, root="", source=""):
    """Supply a short lexical search string. Verification always sees the full question."""
    if not term:
        return question
    question = followup(question, root, term, source)
    extra = [words for pattern, words in CUES if re.search(pattern, question)]
    if re.search("老师|师父|师傅", question):
        extra.extend(("教" + term, "教过" + term))
    return " ".join([question, *extra])[:288]


def requires_search(q):
    # Looking up a role owner's own relations would invert the requested edge.
    return (
        ASK_ROLE.fullmatch(q)
        or INCOMING.fullmatch(q)
        or ROLE_ACTION.match(q)
        or ROLE_HEAD.match(q)
        and re.search(rf"把|将|{HELP}|怀疑|欠|取出|发现|找到", q)
        or HANDOVER.match(q)
        or TIMESPAN.search(q)
        or ASK_ITEM.fullmatch(q)
        or re.search(rf"(?:用|以)(?:自己的|其)?(?:{LABEL})[把将]", q)
    )


def fragments(question):
    """Return independent literal clues, dropping interrogatives and function words."""
    parts = re.split(
        r"\W+|我想知道|请问|究竟|到底|哪[一两几位个种件里儿]*|多久|多少|什么|怎么|如何|为什么|"
        r"是否|分别|还有|相隔|间隔|还是|实际|当时|请把|直接|之前|以后|最后|第一次|首次|"
        r"[的了吗是在把将和与从到谁几]",
        question,
    )
    span = TIMESPAN.search(question)
    if span:
        parts = [*span.groups(), *parts]
    words = []
    for part in parts:
        if len(part) < 2:
            continue
        words.extend(part[i : i + 2] for i in range(len(part) - 1))
    words = list(dict.fromkeys(words))
    if len(words) > 12:
        return [words[i * (len(words) - 1) // 11] for i in range(12)]
    return words
