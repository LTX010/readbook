"""Connect numbered objects across scenes without guessing that two objects are identical."""

import re

from ...language import UNCERTAIN, normalize_item
from .discourse import reliable
from .handoff import EARLIER, WHEN
from .roles import named

_REFERENCE = re.compile(
    r"(?:几|哪一?)号(?P<kind>[\w·]{1,8}?)(?:[，,？?；;]|的)"
    r"(?P<later>.*(?:后来|接着|再|随后|之后|最终).+)"
)
_DIGIT = r"[0-9零〇一二三四五六七八九十百千]"
_NUMBER = rf"(?<!{_DIGIT}){_DIGIT}{{1,10}}号"
_PLACEMENT = re.compile(
    r"(?:请问[，,]?|当时)?(?P<actor>[\w·]{2,8}?)[把将](?P<item>[\w·]{1,14}?)"
    r"(?P<verb>锁|放|存|装|塞|藏|投|封|收|搬)(?:进|入|在|到)了?"
)
_DESTINATION = re.compile(
    r"(?P<verb>运送?|运输|转运|搬运?|移|寄|送|转移|押送|带)(?:到|至|往|进)了?"
    r"(?:哪里|哪儿|何处|什么地方|哪个地方)了?[呢吗]?[？?]?"
)
_UNRESOLVED = re.compile(
    r"哪|何处|什么|某|未知|不明|不详|那里|这里|原地|别处|一处地方|[了的]|"
    r"消息|传闻|谣言|半路|一半|途中|时候|还是|或者|一[件个次][\w·]|"
    rf"^(?:目的地|地方|远方|{_DIGIT}+(?:天|点|小时|分钟|公里|米))$"
)
_DENIAL = re.compile(r"否认|并未|从未|(?:从来|根本|并)?没有|未曾|不曾|没|未|不")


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


def _movement(match):
    # A shared noun is a retrieval clue. The question must also name the
    # affected object, the predicate and a property we know how to check.
    kind = re.escape(match["kind"])
    subject = rf"(?:(?:这|那)(?:一?[个只辆件座台艘])?|该)?{kind}|它"
    clause = re.fullmatch(
        rf"(?:后来|接着|再|随后|之后|最终)[，,]?(?:{subject})(?:又|再)?(?:被)?(.+)",
        match["later"],
    )
    if not clause or not (action := _DESTINATION.fullmatch(clause[1])):
        return None
    return "(?:运送|运输|运)" if action["verb"] in {"运送", "运输", "运"} else action["verb"]


def _unique(pattern, quotes):
    matches = []
    denied = set()
    for span, quote in quotes.items():
        line = WHEN.sub("", quote.strip().rstrip("。！!")).lstrip("，,")
        if reliable(quote) and not UNCERTAIN.search(quote) and (fact := pattern.fullmatch(line)):
            matches.append((span, fact[1]))
        for clause in re.split("[，,。；;]", line):
            if _DENIAL.search(clause) and (fact := pattern.fullmatch(_DENIAL.sub("", clause))):
                denied.add(fact[1])
    if len(matches) == 1 and matches[0][1] not in denied:
        return matches[0]
    return None


def _recording(head, match, term, quotes):
    """Bind a creator, a production medium and its later credited use."""
    made = re.fullmatch(
        r"(?P<actor>[\w·]{2,6}?)(?P<place>在[\w·]{1,12})?"
        r"(?P<act>录下|录制|拍下|拍摄|记录|画下|捕捉)了?(?:什么|哪种)(?P<content>[\w·]{1,8})"
        r"[，,](?:使用|用)的?是?",
        head,
    )
    used = re.fullmatch(
        r"(?:后来|随后|之后|最终)[，,]?(?:这|那|该)[段张幅组份个]?"
        r"(?P<work>[\w·]{2,6}?)(?P<for>给|为)(?:哪个|哪一?[个张幅部场])"
        r"(?P<target>[\w·]{2,6}?)(?P<use>配了?音|配了?乐|配了?图|做了?插图)[？?]?",
        match["later"],
    )
    if not made or not used or made["actor"] != term or not named(term):
        return []
    first = re.compile(
        re.escape(term + (made["place"] or ""))
        + rf"(?:使用|用)({_NUMBER}{match['kind']})"
        + rf"{made['act']}了?[\w·]{{2,40}}{made['content']}"
    )
    origin = _unique(first, quotes)
    if not origin:
        return []
    start, identifier = origin
    second = re.compile(
        rf"(?:[\w·]{{1,8}}[，,])?{identifier}(?:上|中|里)?的?{used['work']}"
        rf"(?:用来|用于|被用来)?{used['for']}([\w·]{{2,32}}){used['target']}{used['use'].replace('了', '')}"
    )
    result = _unique(second, quotes)
    if not result or result[0][0] < start[1] or UNCERTAIN.search(result[1]):
        return []
    return [start, result[0]]


def assess(question, term, quotes):
    """Require a unique source and an independent, later use of the same identifier."""
    match = reference(question)
    if not match:
        return None
    placement = _PLACEMENT.fullmatch(question[: match.start()])
    move = _movement(match)
    if not placement:
        return _recording(question[: match.start()], match, term, quotes)
    if not move or not term:
        return []
    actor, item, verb = placement.groups()
    item = normalize_item(item)
    if not named(actor) or not item or term not in (actor, item, placement["item"]):
        return []
    kind = re.escape(match["kind"])
    if any(re.search(rf"(?:另一[个位名]|两[位个名]|同名的?){actor}", q) for q in quotes.values()):
        return []
    source = re.compile(
        rf"(?:{actor}[把将]{item}|{item}(?:被|由){actor}){verb}(?:进|入|在|到)了?"
        rf"({_NUMBER}{kind})[里内中]?"
    )
    if not (origin := _unique(source, quotes)):
        return []
    root, identifier = origin
    obj = re.escape(identifier)
    conflict = re.compile(
        rf"(?:另一[个只辆件座台艘]|两[个只辆件座台艘]|同号的?){obj}|"
        rf"(?<!{_DIGIT}){obj}(?:并未|从未|没有|未曾)被?{move}(?:过|走|出)?[。！]?$"
    )
    if any(conflict.search(q) for q in quotes.values()):
        return []
    transport = re.compile(
        rf"(?:{obj}(?:被人?)?|[^\W把将被]{{2,8}}[把将]{obj})"
        rf"{move}(?:到|至|往|进)了?([\w·]{{2,32}})"
    )
    if not (target := _unique(transport, quotes)):
        return []
    end, place = target
    if end[0] < root[1] or EARLIER.search(quotes[end]) or _UNRESOLVED.search(place):
        return []
    return [root, end]
