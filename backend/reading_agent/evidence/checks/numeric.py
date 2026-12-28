"""Bind readings, thresholds and prices to the actual subject and unit."""

import re

from ...language import DENY, UNCERTAIN, label
from .joins import NUM, nearby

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


def minimum_check(question):
    """A test may be the setting for a requirement, without any actual reading."""
    minimum = MINIMUM.search(question)
    if not minimum or not (
        MEASUREMENT.search(question) or re.search("留队|过关|及格|通过|达标", question)
    ):
        return None
    requirement = requirement_pattern(minimum[1])
    speaker = None
    named = re.match(r"^([\w·]{2,6}?)(?:在(?:测验|测试)(?:时|中)?)?(?:曾经|曾)?说", question)
    if named:
        speaker = re.compile(
            rf"(?:^|[，,：:“”「」]){re.escape(named[1])}"
            rf"((?:曾经|曾|郑重地?|低声|轻声|明确|反复|当场|公开){{0,2}})(?:{SPEECH.pattern})"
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


def bid_parties(term, question):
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

    return person, lot


def bid_patterns(term, question):
    person, lot = bid_parties(term, question)
    verb = rf"(?:{BID.pattern})"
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
    direct = (
        rf"(?:^|[，,。；：:]){subject}(?:首次|第一次)?{verb}(?:是|为|了|到)?\s*{AMOUNT.pattern}"
    )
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


def bid_answer(term, question, quotes, text, *, review=False):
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
        if review and (
            UNCERTAIN.search(statement) or "预计" in statement or len(direct.findall(statement)) > 1
        ):
            return []
        # An aside about the bidder's remaining money can contain a negation.
        claim = statement[: binding.end()]
        if DENY.search(claim) or re.search(rf"未(?:{BID.pattern})|起拍价|假如|假设", claim):
            continue
        if amount:
            candidates.append((anchor,))
        elif price := preceding_price(quotes, text, anchor):
            candidates.append((price, anchor))
    if len(candidates) != 1:
        return []
    path = candidates[0]
    person, lot = bid_parties(term, question)
    for span, line in quotes.items():
        if span <= path[-1]:
            continue
        if (
            review
            and lot
            and re.search(
                rf"(?:^|[，,。；]){person}(?:并未|从未|未曾|没(?:有)?|不曾)"
                rf"(?:为|给|对){re.escape(lot)}(?:{BID.pattern})",
                line,
            )
        ):
            return []
        if not DISPUTED.search(line):
            continue
        same = re.search(person, line) and (not lot or lot in line)
        adjacent = not text[path[-1][1] : span[0]].strip()
        if (same and BID.search(line)) or (
            adjacent and re.search(r"(?:此|这次|这笔|这项|刚才的)(?:事|报价|出价|喊价|说法)", line)
        ):
            return []
    return list(path)


def measurement_answer(term, question, quotes, text, *, review=False):
    """A reply may omit the referent. Never add a span omitted by the model."""
    measurement = MEASUREMENT.search(question) and not MINIMUM.search(question)
    units = r"分钟|小时|公里|公斤|\w" if review else r"分钟|\w"
    unit = re.search(rf"(?:几|多少)({units})", question) if measurement else None
    if not unit:
        return None
    owner = re.match(r"^([\w·]{2,6}?)(?:的|在)?(?:测得|测出|测试|测验|测量)", question)
    if owner:
        term = owner[1]
    reading = re.compile(
        rf"(?:^|[，。；]){re.escape(term)}(?:的|在测试中|测试|测验|测试时|这次|此次|最后|最终)*"
        rf"(?:测[得出]|测试|测验|成绩|得分|读数|得)[了是为：:\s]*{reading_pattern(unit[1])}"
    )
    candidates = []
    for anchor, statement in quotes.items():
        if term not in statement:
            continue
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
        if review and (
            UNCERTAIN.search(statement) or DISPUTED.search(statement) or "预计" in statement
        ):
            continue
        if reading.search(observed):
            if review and len(reading.findall(observed)) > 1:
                return []
            candidates.append((anchor,))
            continue
        for span, reply in quotes.items():
            if not nearby(text, anchor, span) or term in reply:
                continue
            if not re.search(
                "“|「|换人|接着是|轮到|换成|上前|下一位", text[anchor[1] : span[0]]
            ) and measurement_result(question, unit[1], reply):
                candidates.append((anchor, span))
    return list(candidates[0]) if len(candidates) == 1 else []
