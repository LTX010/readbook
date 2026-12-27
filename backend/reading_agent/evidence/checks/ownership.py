"""Check possession, the requested kind of object, and any attributed inference."""

import re
from dataclasses import dataclass, replace

from ...language import GUESS, REPORTED
from .discourse import PUNCT, Proof, named
from .joins import NUM
from .references import NAME
from .speech import (
    CONDITIONAL,
    RETRACTION,
    SAY,
    SPECULATION,
    Account,
    accounts,
    source_clauses,
    unreliable_frame,
)

INFERENCE = r"(?:推测|猜测|怀疑|估计|猜想)"
PAST = r"(?:曾经|过去|以前|从前|当年|原来|曾|一度)"
PREDICATE = r"拥有|持有|收藏|保管"
REPORT = r"(?:说|认为|提到|解释|表示|称)"
WHICH = r"(?:哪(?:一)?[种类件款台把本幅]|什么)"
REQUEST = re.compile(
    rf"(?:(?P<speaker>{NAME})(?P<verb>{INFERENCE}|{REPORT})[，,]?|"
    rf"(?:按照|根据|按|据)(?P<source>{NAME})的(?:说法|描述|介绍)[，,]?)?"
    rf"(?P<subject>[\w·]{{2,10}}?)(?P<past>{PAST})?(?P<action>{PREDICATE})(?P<aspect>过)?"
    rf"{WHICH}(?P<kind>[\w·]{{1,8}})$"
)
OWNER = r"(?:主人|持有者|拥有者|所有者|持有人|所有人)"
MODAL = rf"(?:{INFERENCE}|可能|也许|或许|应该|大概|恐怕|想必|很可能)"
QUANTITY = r"(?:一[种件款台把本幅块支个辆枚座艘])"
OBJECT = r"[\w·]{2,16}?"
END = r"(?=[，,。；！!…]|$)"
DOUBT = re.compile(
    "未必|没|不|非|否认|未曾|从未|假如|如果|据说|据传|据称|打算|预计|尚未|准备|计划|[？?]"
)


@dataclass(frozen=True)
class Request:
    speaker: str | None
    inference: bool
    subject: str
    verb: str
    past: bool
    kind: str


def parse(q):
    m = REQUEST.fullmatch(q)
    if not m:
        return None
    subject, kind = m["subject"], m["kind"]
    if not named(subject) or kind in {
        "职业",
        "工作",
        "身份",
        "职位",
        "能力",
        "技能",
        "职务",
        "经历",
    }:
        return None
    return Request(
        m["speaker"] or m["source"],
        bool(re.fullmatch(INFERENCE, m["verb"] or "")),
        subject,
        m["action"],
        bool(m["past"] or m["aspect"]),
        kind,
    )


def object_names(request, words, *, inferred=False):
    """Extract the object from the same clause as the requested holder and predicate."""
    who = request.subject
    verb = request.verb
    # An appositive followed by a singular pronoun is only a continuation
    # if it identifies the same subject and introduces no second participant.
    intro = (
        rf"(?:[，,]?{MODAL}(?:就|正|便)?是[^\W和与给替帮对把让将]{{2,18}}"
        r"[，,](?:而|而且)?[他她][，,]?(?:又|也|则|还|却|就|乃|可){0,2})?"
    )
    relation = rf"(?:是|为)({OBJECT})的{OWNER}" if verb in {"拥有", "持有"} else None
    said = rf"|^{request.speaker}(?:{INFERENCE}|{REPORT})|^我{INFERENCE}" if request.speaker else ""
    lead = rf"(?:^|[，,：:。；！]|这位|那位|这个|那个{said}){who}{intro}(?:{MODAL}|{PAST}){{0,3}}"
    direct = rf"{verb}过?了?({OBJECT})"
    patterns = [lead + direct + END]
    if relation:
        patterns.extend(
            (
                lead + relation + END,
                rf"(?:^|[，,：:。；！])({OBJECT})的{OWNER}(?:{PAST}|{MODAL}){{0,3}}是{who}{END}",
            )
        )
    words = words.translate(PUNCT)
    for pattern in patterns:
        for match in re.finditer(pattern, words):
            clause = match[0]
            if DOUBT.search(clause) or REPORTED.search(clause):
                continue
            # The delimiter may be part of the match. Keep a sentence break
            # in the prefix so an earlier statement cannot modify this one.
            start = match.start() + int(clause[0] in "。；！")
            prefix = words[:start]
            if unreliable_frame(prefix, request.speaker, allow_guess=request.inference):
                continue
            if request.inference and not (
                inferred
                or re.search(MODAL, clause)
                or re.search(rf"(?:^|[。；！])(?:据?我)(?:{INFERENCE}|猜)$", prefix)
            ):
                continue
            if not request.inference and (GUESS.search(clause) or re.search(MODAL, clause)):
                continue
            if request.past and not re.search(rf"{PAST}|{verb}过", clause):
                continue
            item = re.sub(rf"^{QUANTITY}", "", match[1])
            if named(item) and not re.search(
                "和|与|或者|还是|以及|同时|另外|分别|及其|其中|但|所谓|否则", item
            ):
                yield item


def membership(item, kind, line):
    """Match the two endpoints of one positive classification, not just two nouns."""
    if RETRACTION.search(line):
        return 0
    subject = rf"(?:^|[，,：:]|展品|藏品|其中){item}"
    category = rf"(?:{QUANTITY}(?:[\w·]{{1,8}}的)?)?{kind}(?:之一|的一种)?"
    desc = rf"{subject}(?:也|同样|就|正|本身)?(?:是|属于|归为|算作|被归为){category}"
    title = rf"(?:这|那|一)?(?:件|种|台|把|本|幅|款)?{kind}(?:的名字是|名叫|叫做|名为|称为){item}"
    named_item = rf"(?:叫做|名叫|叫|名为){item}的{kind}"
    apposition = rf"{subject}[，,]?(?:对于)?这[件种款台把本幅]{kind}(?=是|常|也|曾|并|从|一直|通常|已经|还|有|能|会|可|很|相当|非常|最|向来|只|在|出自|极|[，,。！…]|$)"
    rank = rf"{kind}榜(?:单)?(?:之?[上中])?(?:排名|排行|位居|列|排在)?第{NUM}"
    # Rank must apply directly to the item. A ranking of its maker,
    # owner or another object in the same paragraph is insufficient.
    listed = rf"(?:{rank}的{item}|{item}在{rank}|{rank}[，,](?:仅|只)?次于{item})"
    positive = False
    rejected = (
        rf"{subject}(?:从来|向来|一直|根本|绝对|本来)?(?:并|绝|都|也|更)?"
        rf"(?:不是|不属于|不算作?|并非|不归为){category}"
    )
    for sentence in re.split("[。；！]", line):
        if item not in sentence or kind not in sentence:
            continue
        bare = sentence.translate(PUNCT)
        if re.search(rejected + END, bare):
            return -1
        if re.search("[？?]", bare):
            continue
        if CONDITIONAL.search(bare) or SPECULATION.search(bare) or "有人说" in bare:
            continue
        # Qualify the clause containing the relation, keeping a relative
        # comparison together. A denial about a later event is not a denial
        # of this classification.
        for clause in re.split(rf"[，,](?!(?:(?:仅|只)?次于|这[件种款台把本幅]{kind}))", sentence):
            clean = clause.translate(PUNCT)
            # In "X 这种 Y 从未停产", the later predicate is negated,
            # while the apposition still explicitly classifies X.
            if re.match(apposition, clean) and not re.search(
                "不存在|并不存在|误称|假设|假想|虚构|说法|错误|有误", clean
            ):
                positive = True
            if DOUBT.search(clean) or GUESS.search(clean) or REPORTED.search(clean):
                continue
            if re.search(rf"(?:{desc}|{title}|{named_item}|{listed}){END}", clean):
                positive = True
            # A quoted name can be followed by an action. A possessive
            # additionally needs an explicit appositive of the same kind.
            if (
                re.search(rf"{rank}的{item}", clean)
                and re.search(rf"[“「‘]{item}[”」’]", clause)
                and (
                    not re.search(rf"[“「‘]{item}[”」’]的", clause)
                    or re.search(rf"[,，][那这]种{kind}[，,]", bare)
                )
            ):
                positive = True
    return int(positive)


def sources(request, quotes, text):
    if not request.speaker:
        for span, line in quotes.items():
            if not (
                GUESS.search(line)
                or REPORTED.search(line)
                or DOUBT.search(line)
                or RETRACTION.search(line)
            ):
                yield Account(span, line), False
        return
    for account in accounts(
        quotes,
        text,
        request.speaker,
        request.subject,
        rf"(?:{SAY}|{INFERENCE}道?|{REPORT})",
        elliptical=True,
    ):
        if not re.search("[？?]", account.words) and not REPORTED.search(account.words):
            guessed = account.words in source_clauses(
                quotes[account.span], request.speaker, rf"{INFERENCE}道?"
            )
            if not guessed or request.inference:
                yield account, guessed


def referred_items(request, account, guessed):
    """Bind only the missing parts of an answer to the actual preceding question."""
    if not account.prompt:
        yield from object_names(request, account.words, inferred=guessed)
        return
    m = re.search(
        rf"(?:^|[，,]|认为|觉得|推测|猜测){request.subject}({PAST})?{request.verb}(过)?"
        rf"{WHICH}{request.kind}[？?]$",
        account.prompt,
    )
    if not m or re.search("和|与|、|还是|或者|他们|她们", account.prompt):
        return
    if pronoun := re.match(r"[他她]", account.words):
        bound = replace(request, subject=pronoun[0])
        yield from object_names(bound, account.words, inferred=guessed)
        return
    if request.past and not (m[1] or m[2]):
        return
    # For a bare item the question must supply the whole predicate and
    # tense. Speculation must still be audible in the answer or its tag.
    answer = account.words.translate(PUNCT)
    if DOUBT.search(answer):
        return
    item = re.fullmatch(rf"({MODAL})?是?({OBJECT})[。！]?", answer)
    if item and bool(guessed or item[1]) == request.inference and named(item[2]):
        yield item[2]


def candidates(request, quotes, text):
    for account, guessed in sources(request, quotes, text):
        for item in referred_items(request, account, guessed):
            explicit = re.fullmatch(rf"(?:叫做|名叫|叫|名为)({OBJECT})的{request.kind}", item)
            if explicit:
                item = explicit[1]
            if item == request.kind or item in {
                "那件",
                "这件",
                "东西",
                "一件",
                "这个",
                "那个",
                "物品",
            }:
                continue
            yield account, item, bool(explicit)


def disputed(request, item, quotes):
    # The question "what did X speculate?" is about the attribution, even
    # if a later narrator disagrees. Actual ownership requires no such denial.
    if request.speaker:
        return False
    denied = re.compile(
        rf"(?:^|[，,。；！：:]){request.subject}{PAST}?(?:从来|一直|根本|并)?"
        rf"(?:没(?:有)?|从未|未曾|并未|不曾|未|不){request.verb}过?{item}{END}"
    )
    return any(denied.search(line.translate(PUNCT)) for line in quotes.values())


def assess(q, quotes, text):
    request = parse(q)
    if not request:
        return None
    paths = {}
    for account, item, explicit in candidates(request, quotes, text):
        evidence = {span: membership(item, request.kind, line) for span, line in quotes.items()}
        if -1 in evidence.values() or disputed(request, item, quotes):
            return Proof(())
        if explicit or evidence[account.span] > 0:
            paths.setdefault(item, account.proof())
        elif any(evidence.values()):
            # Repeated definitions of the same type corroborate a single
            # fact. Keep the first one seen in tool order.
            support = next(span for span, value in evidence.items() if value > 0)
            paths.setdefault(item, account.proof(support))
    # Two different items can share one paragraph and even one class record.
    return next(iter(paths.values())) if len(paths) == 1 else Proof(())
