"""Identify linked records within a single authorized candidate set."""

import re

from .rules import DENY, label
from .text import HEADING

NUM = r"[零〇一二两三四五六七八九十百千万亿0-9]+"
AMOUNT = re.compile(rf"{NUM}(?:[.点]{NUM})?(?:元|块钱?|万|亿|两(?:银子)?|钱|[金银]币?|币)")
PRICE_LINE = re.compile(rf"[“「]{AMOUNT.pattern}[。！!…]*[”」]")
BID = re.compile("开价|报价|出价|喊价|叫价|竞价")
SPEECH = re.compile(r"说道|说|道|宣布|表示|强调|提醒")
# A correction or a question can follow the entire numerical assertion.
# Do not apply DENY to unrelated clauses about the bidder's remaining funds.
DISPUTED = re.compile(
    r"[？?]|不属实|并非事实|说法有误|误传|弄错了|否认|谣言|谣传|传闻|假消息|"
    r"(?:不是|并非|绝非)(?:事实|真的|实情|如此)|(?:是|为)(?:假|错的)|"
    r"不(?:真实|可靠|可信|确切|准确|成立|作数)|有待(?:确认|核实)|"
    r"(?:消息|说法|声明|这话|此事|报价|价格|金额)(?:并|根本|完全)?(?:不对|有误|错了|存疑)|"
    r"(?:纯属|只是|是|系)(?:捏造|虚构|杜撰|谣言)"
)
MEASUREMENT = re.compile("测出|测得|测量|测验|测试")
MINIMUM = re.compile(
    r"(?:至少|最低|起码)(?:还|也)?(?:需要|必须|要|得|应)?(?:达到|拿到|考到|考|为|是)?"
    r"(?:几|多少)(分钟|小时|公里|公斤|\w)"
)


def nearby(text, first, second):
    """Two ordered records separated by at most one short paragraph in this chapter."""
    if not 0 <= second[0] - first[1] <= 240:
        return False
    lines = [line.strip() for line in text[first[1] : second[0]].splitlines() if line.strip()]
    return len(lines) <= 1 and not any(HEADING.fullmatch(line.strip("【】")) for line in lines)


def reading_pattern(unit):
    # Time spent waiting in minutes is not a score in points.
    suffix = r"分(?!钟)" if unit == "分" else re.escape(unit)
    return rf"{NUM}{suffix}"


def requirement_pattern(unit):
    value = reading_pattern(unit)
    return re.compile(
        rf"(?:至少|起码|最低(?:要求|标准)?|不低于|不得低于|必须)"
        rf"(?:需要|要|得|是|为)?(?:达到|拿到|考到|考)?{value}"
        rf"|(?:达不到|低于|不足|不到){value}[，,]?(?:那么|就|便|则|将|会|不能|只能)"
        rf"|{value}(?:才(?:能|可|行)|方可)"
    )


def attributed_requirement(speaker, sentence, match):
    """Bind an affirmative reporting verb to this rule, including trailing dialogue tags."""
    before = sentence[: match.start()]
    tag = speaker.search(before)
    if tag:
        # A new speaker or a closed quotation ends the previous attribution.
        gap = before[tag.end() :]
        if SPEECH.search(gap) or re.search("[”」]", gap):
            return False
        if re.search(r"(?:是|由)[\w·]{2,8}(?:说|提出|宣布|制定)的", sentence[match.end() :]):
            return False
    else:
        # A name later in ordinary narration cannot own an earlier rule.
        if not re.search(r"[“「][^”」]*$", before):
            return False
        close = re.search(r"[”」]", sentence[match.end() :])
        if not close:
            return False
        after = sentence[match.end() + close.end() :]
        tag = speaker.search(after)
        if not tag or SPEECH.search(after[: tag.start()]):
            return False
    return not re.search("没|未|不|并非|拒绝|听|转述", tag[1])


def minimum_check(term, question):
    """A test may be the setting for a requirement, without any actual reading."""
    minimum = MINIMUM.search(question)
    if not minimum or not MEASUREMENT.search(question):
        return None
    requirement = requirement_pattern(minimum[1])
    speaker = None
    if term and re.search(re.escape(term) + r"[^，。？！]{0,20}说", question):
        speaker = re.compile(
            rf"(?:^|[，,：:“”「」]){re.escape(term)}([\w·]{{0,10}}?)(?:{SPEECH.pattern})"
        )

    def supported(sentence):
        if label(sentence) in {"GUESS", "REPORTED"} or DISPUTED.search(sentence):
            return False
        match = requirement.search(sentence)
        if not match or (speaker and not attributed_requirement(speaker, sentence, match)):
            return False
        lead = re.split("[，,：:]", sentence[: match.start()])[-1]
        return not re.search("并非|不是|不必|无需|不用|未要求|不要求|不需要", lead)

    return supported


def measurement_result(question, unit, reply):
    """Match a result label, excluding a new person's name or an unrelated unit."""
    found = re.match(rf"[“「]?([\w·]{{1,12}})[:：]\s*{reading_pattern(unit)}", reply)
    if not found or DENY.search(reply) or re.search("未测|据说|可能|预计", reply):
        return False
    if requirement_pattern(unit).search(reply):
        return False
    return found[1] in question or found[1] in {
        "结果",
        "测验结果",
        "检测结果",
        "测试结果",
        "读数",
        "总分",
        "得分",
        "分数",
        "成绩",
    }


def is_bid_question(question):
    return bool(BID.search(question) and re.search("多少|几[元万两]|什么价", question))


def bid_patterns(term, question):
    """Bind names to the verb. A spectator's name in the paragraph isn't attribution."""
    verb = rf"(?:{BID.pattern})"
    who = re.search(
        rf"(?:^|[，,])([\w·]{{2,6}}?)(?:头一回|第一次|首次)?"
        rf"(?:(?:为|给|对)([\w·]{{2,16}}?))?{verb}",
        question,
    )
    person = re.escape(who[1]) if who else r"[\w·]{2,6}"
    lot = who[2] if who else None
    if not lot:
        scene = re.search(r"(?:竞拍|拍卖)([\w·]{2,16}?)时", question)
        lot = scene[1] if scene else None
    if not lot and (not who or who[1] != term):
        lot = term

    subject = person
    attribution = (
        rf"{verb}(?:之人|的人|的|人)[，,]?(?:自然|原来|果然)?(?:正|便|就|乃)?是"
        rf"{person}(?=[，,。！；”」]|$)"
    )
    if lot:
        item = rf"[这那]?[把件幅张枚本块]?[“「]?{re.escape(lot)}[”」]?"
        subject = rf"(?:{person}(?:为|给|对){item}|(?:竞拍|拍卖){item}时[，,]{person})"
        attribution = (
            rf"(?:为|给|对){item}{attribution}"
            rf"|(?:^|[，,。；：:]){attribution}[，,]对于?{item}(?=[，,。！；]|$)"
        )
    direct = rf"{subject}(?:首次|第一次)?{verb}(?:是|为|了|到)?\s*{AMOUNT.pattern}"
    return re.compile(rf"{direct}(?=[，,。！；”」]|$)"), re.compile(attribution)


def preceding_price(quotes, text, anchor):
    """Two consecutive price lines make the attribution ambiguous."""
    prices = [
        span
        for span, reply in quotes.items()
        if PRICE_LINE.fullmatch(reply) and nearby(text, span, anchor)
    ]
    if len(prices) != 1:
        return None
    price = prices[0]
    gap = text[price[1] : anchor[0]]
    if BID.search(gap) or AMOUNT.search(gap) or re.search("“|「|换了|换成|下一件|轮到|起拍价", gap):
        return None
    return price


def bid_answer(term, question, quotes, text):
    """A price and its speaker may be separated by a short audience reaction."""
    if not is_bid_question(question):
        return None
    direct, speaker = bid_patterns(term, question)
    candidates = []
    for anchor, statement in quotes.items():
        if term not in statement or label(statement) in {"GUESS", "REPORTED"}:
            continue
        if DISPUTED.search(statement):
            continue
        amount = direct.search(statement)
        binding = amount or speaker.search(statement)
        if not binding:
            continue
        # An aside about the bidder's remaining money can contain a negation.
        claim = statement[: binding.end()]
        if DENY.search(claim) or re.search(rf"未(?:{BID.pattern})|起拍价|假如|假设", claim):
            continue
        if amount:
            candidates.append((anchor,))
        elif price := preceding_price(quotes, text, anchor):
            candidates.append((price, anchor))
    return list(candidates[0]) if len(candidates) == 1 else []


def adjacent_answer(term, question, quotes, text):
    """A reply may omit the referent. Never add a span omitted by the model."""
    name = re.search("真名|本名|全名", question)
    measurement = MEASUREMENT.search(question) and not MINIMUM.search(question)
    unit = re.search(r"(?:几|多少)(分钟|\w)", question) if measurement else None
    if not (name or unit):
        return None
    candidates = []
    for anchor, statement in quotes.items():
        if term not in statement:
            continue
        if unit:
            # A spectator or an absent participant cannot own the next reading.
            if (
                DENY.search(statement)
                or label(statement) in {"GUESS", "REPORTED"}
                or re.search("未参加|未能|未测|看着|望着|旁观|目睹|注视|观看", statement)
                or not re.search("测|检验|触|按下", statement)
            ):
                continue
            # Mask requirements for matching only. Keep the original quotation intact.
            observed = requirement_pattern(unit[1]).sub("，", statement)
            if re.search(
                rf"(?:测[得出]|测试|测验|成绩|得分|读数|得)[了是为：:\s]*{reading_pattern(unit[1])}",
                observed,
            ):
                candidates.append((anchor,))
                continue
        for span, reply in quotes.items():
            if not nearby(text, anchor, span) or term in reply:
                continue
            if (
                name
                and re.search("真名|本名|全名", statement)
                and "？" in statement
                and not text[anchor[1] : span[0]].strip()
                and re.search(r"[“「].{0,18}(?:名叫|叫做|是叫|姓\w{1,2}[，,]?名)[\w·]{1,8}", reply)
                and not DENY.search(reply)
                and label(reply) not in {"GUESS", "REPORTED"}
            ):
                candidates.append((anchor, span))
            if (
                unit
                and not re.search(
                    "“|「|换人|接着是|轮到|换成|上前|下一位", text[anchor[1] : span[0]]
                )
                and measurement_result(question, unit[1], reply)
            ):
                candidates.append((anchor, span))
    if candidates:
        return list(candidates[0]) if len(candidates) == 1 else []
    # A mention of the test alone cannot answer a request for a numeric reading.
    return [] if unit else None


def reported_event(term, question, quotes, text):
    """A reference to a legend or report alone does not prove the event it describes."""
    if not re.search("传说|据说|记载|传闻", question):
        return None
    event = re.search(r"([\w]{2})过(?:什么|哪种|哪些|哪位)", question)
    if not event:
        return None
    verb = event[1]
    target = re.sub(r"^(?:级别|等级|种类)的", "", question[event.end() :].strip("？?"))

    def describes_event(line):
        if DENY.search(line) or label(line) == "GUESS":
            return False
        return bool(re.search(re.escape(verb) + r"过?[^，。？！]{1,32}" + re.escape(target), line))

    for first, quote in quotes.items():
        if term not in quote:
            continue
        if describes_event(quote):
            return [first]
        # Require an explicit demonstrative, no intervening text, and a
        # declarative clause. Avoid combining mere co-occurrences in a chapter.
        for second, reply in quotes.items():
            if not nearby(text, first, second) or text[first[1] : second[0]].strip():
                continue
            if re.match(r"[“「]?(?:这东西|此物|此人|该物|它|他|她)[，,]?", reply) and (
                describes_event(reply) and label(reply) == "QUOTE"
            ):
                return [first, second]
    return []


def action_cost(term, question, quotes, text):
    """A description of harm to the target does not establish a cost to the actor."""
    action = re.search(r"(施展|发动|使用|施放|施行|启动)(?:了)?" + re.escape(term), question)
    if not action or not re.search("代价|损失|牺牲", question):
        return None
    verb = action[1]
    actor_cost = re.compile(
        rf"{verb}(?:者|之人|的人)[^，。；！？]{{0,16}}?"
        r"(?:失去|丧失|耗尽|牺牲|消耗|损失|散去|折损|付出|损耗|反噬|减寿)"
    )
    candidates = []
    for span, line in quotes.items():
        if not actor_cost.search(line) or label(line) in {"GUESS", "REPORTED"}:
            continue
        if re.search("无需|不必|不会|不需|没有|不是|未曾|敌人|对手|使人|目标|[？?]", line):
            continue
        if term in line:
            candidates.append((span,))
        elif re.search(verb + r"(?:此|这)(?:一)?(?:招|术|法|门|种|项)", line):
            for anchor, statement in quotes.items():
                if term not in statement or not nearby(text, anchor, span):
                    continue
                gap = text[anchor[1] : span[0]]
                if re.search(r"[？?]|另(?:一|外)|换成|而非", gap):
                    continue
                if re.search(
                    re.escape(term) + r"[？?]|(?:何为|什么是)" + re.escape(term), statement
                ):
                    candidates.append((anchor, span))
    return list(candidates[0]) if len(candidates) == 1 else []


def linked_answer(term, question, quotes, text):
    """None defers to ordinary evidence checks. [] means a required link is missing."""
    for resolver in (action_cost, reported_event, bid_answer, adjacent_answer):
        result = resolver(term, question, quotes, text)
        if result is not None:
            return result
    return None


def prioritize_group(term, question, text, spans):
    """Keep a linked pair together when reserving slots for later searches."""
    quotes = {span: text[slice(*span)] for span in spans}
    linked = linked_answer(term, question, quotes, text)
    if linked and len(linked) > 1:
        return sorted(spans, key=lambda span: span not in linked)
    return spans


def evidence_groups(session):
    """Suggest complete groups of existing IDs. Never create a new quote or ID."""
    by_span = {span: eid for eid, span in session.spans.items()}
    quotes = {span: session.quote(eid) for span, eid in by_span.items()}
    selected = linked_answer(
        session.tools.term, session.question, quotes, session.tools.prefix.text
    )
    if not selected or len(selected) < 2:
        return []
    return [[by_span[span] for span in sorted(selected)]]
