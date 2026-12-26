"""Conservative text rules shared by direct lookups and background jobs."""

import re

GUESS = re.compile("我猜|猜测|可能|大概|或许|怀疑|也许|似乎")
REPORTED = re.compile("听说|谣传|据说|听闻|传言")
SELF_REPORT = re.compile("自称|[“「]我|是我|由我")
DENY = re.compile(
    "没有|并非|未曾|如果|要是|并未|不要|不曾|并不|拒绝|不肯|[?？]|没|不|别再|打算|准备"
)
FUTURE = re.compile(
    "结局|最后会|后来会|最终(?!的?目的)|预告|在后面的|将会|凶手是谁|是不是凶手|剧透|后续剧情|预测|以后会"
)
ASK_SPEECH = re.compile("说过什么|说了什么|提过什么|自称什么")
SPEECH_MARKERS = ("说", "低声说", "轻声说", "曾说", "曾经说", "提到", "自称")
VERBS = {
    "GIVE": "交给|递给|送给|还给|赠给|转交给|托付给|寄给|借给",
    "HELP": "帮助|救下|救了|扶起|救出",
    "WITH": "与|跟|和",
    "SELF_ID": "自称",
}


def label(text):
    if GUESS.search(text):
        return "GUESS"
    if REPORTED.search(text):
        return "REPORTED"
    if SELF_REPORT.search(text):
        return "SELF_REPORT"
    return "QUOTE"


def valid_relation(text, sub, pred, obj):
    if (
        sub == obj
        or any(
            not re.fullmatch(r"[\w·]{1,16}", x) or x in {"我", "你", "他", "她", "它", "对方"}
            for x in (sub, obj)
        )
        or GUESS.search(text)
        or REPORTED.search(text)
        or DENY.search(text)
    ):
        return False
    pattern = (
        re.escape(sub) + r"[\w·]{0,12}(?:" + VERBS[pred] + r")(?:了|是|一名)?" + re.escape(obj)
    )
    if pred == "WITH":
        pattern += r"(?:一起|一同|同行|并肩|结伴)"
    return bool(re.search(pattern, text))


def literal_links(body, spans, term=None):
    """A small deterministic fallback for unambiguous, short subject-verb-object clauses."""
    for a, b in spans:
        text = body[a:b]
        for pred, verb in VERBS.items():
            max_length = 6 if pred == "GIVE" else 4
            pattern = (
                r"(?:^|[，。；])([\u4e00-\u9fff]{2,4}?)(?:[把将][\w·]{1,12}?)?(?:"
                + verb
                + rf")(?:了|是)?([\u4e00-\u9fff]{{2,{max_length}}}?)(?=同行|一起|一同|[，。；！]|$)"
            )
            for m in re.finditer(pattern, text):
                sub, obj = m.groups()
                if (term is None or term in (sub, obj)) and valid_relation(text, sub, pred, obj):
                    yield sub, pred, obj, a, b
