"""Offline search policy. Only select IDs from the current, bounded evidence table."""

import re

from .rules import ASK_SPEECH, SPEECH_MARKERS, label

NUMBER = r"[零〇一二两三四五六七八九十百千万亿0-9]+"
UNIT = r"小时|分钟|公里|公斤|[次页本个张只辆艘场人位名件份岁天年月日时分秒米斤层封遍回声枚块种把]"
QUANTITY = re.compile(rf"(?:几|多少)({UNIT})")
CAUSE = re.compile("为什么|为何|因何|原因|缘由|动机")
EXPLANATION = re.compile("因为|由于|为了|为的是|缘于|原因是|所以|导致|只因|是想|以便")
IDENTITY = re.compile("自称|身份|职业|介绍自己|是谁[？?]?$")
SOURCE = re.compile("猜|推测|听闻|听说|亲眼|亲历|传言|说法|确信|消息|转述|说自己")
COMPARISON = re.compile("相符|一致|矛盾|吻合|区别|差别|对比")
COLOR = re.compile(r"[红橙黄绿青蓝紫白黑灰粉棕褐金银](?:色|的|[，。！])")
LOCATION = re.compile("位于|放进|在|坐落|来到|住进|去了|前往")
FILLER = re.compile(
    rf"(?:{NUMBER}|这|那|几|多少)(?:{UNIT})|"
    r"为什么|为何|说自己|关于|谁|什么|是否|多少|哪里|哪儿|怎样|如何|怎么|已经|一共|"
    r"[的了吗呢是有在过和与他她它共\W]"
)


def topic_words(question, term=None):
    """Ignore the anchor and quantifiers as relevance signals, e.g. 两个 + 人名."""
    parts = FILLER.split(question.replace(term, " ") if term else question)
    return {part[i : i + 2] for part in parts for i in range(len(part) - 1)}


def creator_action(question):
    """Recognize questions like '是谁雕刻的？' without assuming a particular object."""
    if re.search("谁写|作者|写信人|谁.*写的", question):
        return "写"
    match = re.search(r"谁(?:亲手)?([\u4e00-\u9fff]{1,4})的[？?]?$", question)
    return match[1] if match else None


def supports_attribution(term, question, action, text, kind):
    # An elliptical guess (“我猜是他写的”) can omit the object.
    if term not in text and not re.search(r"(?:我猜|也许|大概|可能|或许)是", text):
        return False
    if re.search("自述|亲口|自认|本人说", question) and kind != "SELF_REPORT":
        return False
    if re.search("证实|确认|确定", question) and kind != "QUOTE":
        return False
    return bool(
        re.search(rf"{action}的|由.{{1,12}}{action}|{action}了", text)
        or (action == "写" and "作者是" in text)
    )


def select_evidence(term: str, question: str, quotes: dict[str, str]) -> list[str]:
    """Check support first, then rank. Returning no IDs signals insufficient evidence."""
    words = topic_words(question, term)
    quantity = QUANTITY.search(question)
    cause = CAUSE.search(question)
    action = creator_action(question) if not cause and not quantity else None
    speaker = tuple(term + marker for marker in SPEECH_MARKERS)

    def supports(text, kind, overlap):
        if text.endswith(("?", "？")):
            return False
        if action:
            return supports_attribution(term, question, action, text, kind)
        if term not in text:
            return False
        if quantity or cause:
            # A candidate can be a whole paragraph. A different sentence's
            # number or cause should not qualify an incidental name match.
            for sentence in re.split("[。！？!?；]", text):
                if term not in sentence or (words and not any(w in sentence for w in words)):
                    continue
                if quantity and not re.search(NUMBER + quantity[1], sentence):
                    continue
                if not cause or EXPLANATION.search(sentence):
                    return True
            return False
        if "颜色" in question:
            return COLOR.search(text.replace(term, ""))
        if IDENTITY.search(question):
            return any(cue in text for cue in ("自称", "我是", "名叫", "担任", term + "是"))
        if ASK_SPEECH.search(question):
            return any(cue in text for cue in speaker)
        if SOURCE.search(question):
            return kind != "QUOTE" or any(cue in text for cue in speaker)
        if re.search("哪里|哪儿|何处", question):
            return (not words or overlap > 0) and LOCATION.search(text)
        # A bare name match is only useful for an explicit request for mentions.
        return overlap > 0 or re.search("提到|提及|出现|相关原文|做了什么|发生了什么", question)

    ranked = []
    for eid, text in quotes.items():
        kind = label(text)
        overlap = sum(word in text for word in words)
        if supports(text, kind, overlap):
            ranked.append((overlap, eid, kind))
    ranked.sort(key=lambda item: item[0], reverse=True)
    compare = COMPARISON.search(question)
    if compare or re.search("哪些|分别|都说|各自", question):
        ids = {}
        for _, eid, _ in ranked:
            ids.setdefault(quotes[eid], eid)
        # A single relevant statement cannot establish agreement between sources.
        if compare and len(ids) < 2:
            return []
        return list(ids.values())[:3]
    if action:
        # Keep distinct attributions (e.g. a guess alongside a later self-report).
        by_kind = {}
        for _, eid, kind in ranked:
            by_kind.setdefault(kind, eid)
        return list(by_kind.values())[:3]
    return [ranked[0][1]] if ranked else []
