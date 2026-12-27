"""Lexical patterns shared by the indexer, tools and evidence checks."""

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

ACTION = re.compile(rf"({VERBS['GIVE']}|{VERBS['HELP']}|捡起|捡到|留下|打开|带走|放在)")


def label(text):
    if GUESS.search(text):
        return "GUESS"
    if REPORTED.search(text):
        return "REPORTED"
    if SELF_REPORT.search(text):
        return "SELF_REPORT"
    return "QUOTE"


TRANSFER = re.compile(
    rf"(?P<actor>[\w·]{{2,12}}?)[把将](?P<item>[\w·]{{1,12}}?)(?:{VERBS['GIVE']})"
    r"了?(?P<recipient>[\w·]{2,8})(?=[，。；！]|$)"
)


def normalize_item(item):
    return re.sub(r"^(?:这|那|一)[枚封本张把份只个件盘台支]", "", item)


UNCERTAIN = re.compile(
    r"从未|未能|并没|计划|打算|假如|倘若|据传|据称|传闻|可能|想把|想将|将会|无人知晓|"
    r"是假的|是假消息|谣言|误传|证伪|[？?]|吗(?=[。！…」”]|$)"
)
