"""Question routing and literal anchor resolution for the offline policy."""

import re

from ..contracts import Span
from ..evidence.checks import direct, handoff
from ..evidence.checks.relations import RELATION_VERB
from ..evidence.checks.support import needs_explanation
from ..language import ASK_SPEECH, FUTURE, VERBS

FIRST = re.compile("首次|第一次|初次|初登|最早")
PREVIOUS = re.compile("上次|上一次|最近|上一回|前一次|上回")
RELATION = re.compile("关系|关联|来往|认识|" + RELATION_VERB.pattern)
FOLLOW = re.compile("对方|此人|这个人|那个人|的人|收信人|收到信的人|然后|接着|又|还")
COMPLEX = re.compile("为什么|为何|怎么|哪些|当时|发生|后来|之后|之前|然后|[，,；;]|[？?].+")


def asks_for_future(question):
    return bool(FUTURE.search(question) or re.search("会不会|后文|揭晓|接下来|未来|结尾", question))


def route(question):
    if asks_for_future(question):
        return "abstain"
    if handoff.request(question) or followup(question):
        return "chain"
    # A second action needs its own support. Role questions, however, can be
    # answered by one explicit statement of both roles.
    second = re.search(
        r"(?:谁|哪位).*?[，,；;？?].*?(?:什么|谁|哪|几|多久|何时|为何|何处|如何|怎么|多少|是否|有没有)",
        question,
    )
    if second and RELATION_VERB.search(question):
        return "abstain"
    # A time word may modify the thing asked about, not a mention lookup.
    if re.search("哪年|哪一年|哪天|几月|相隔|相差|早几|晚几|实际.*日期|[报开喊出]价多少", question):
        return "search"
    if PREVIOUS.search(question):
        return "previous"
    if FIRST.search(question):
        return "first"
    # A relation alone cannot explain why or how many times it occurred.
    if needs_explanation(question) or re.search(
        "亲属关系|师生关系|什么关系|有(?:什么|何)帮助|最终的?目的|谁借给|谁寄.*给|收到的.*谁赠",
        question,
    ):
        return "search"
    if RELATION.search(question):
        return "abstain" if second else "relations"
    return "search"


def needs_planning(intent, question):
    if intent == "abstain":
        return False
    if intent in {"first", "previous"}:
        return bool(COMPLEX.search(question) or RELATION.search(question))
    return True


def needs_third_lookup(question):
    return bool(
        re.search("以什么名字|以什么化名|用什么名字", question)
        or (re.search("几点|何时", question) and re.search("要求|通知|指示|命令|提醒", question))
    )


def followup(question):
    """Recognize explicit follow-ups without guessing arbitrary entities."""
    for join in FOLLOW.finditer(question):
        left, right = question[: join.start()], question[join.end() :]
        if not RELATION.search(left):
            continue
        if needs_third_lookup(right):
            return left, "search", right
        if FIRST.search(right):
            return left, "first", right
        if PREVIOUS.search(right):
            return left, "previous", right
        if RELATION.search(right):
            return left, "relations", right
        if ASK_SPEECH.search(right):
            return left, "search", right
    return None


def _legacy_subject(question):
    """Use an explicit reference in the question, never a name guessed by the model."""
    question = re.sub(r"^(?:请问|还记得|前面|前文|之前|当时)[，, ]*", "", question.strip())
    # A reported opinion may be about someone else. Keep its full set of
    # clues instead of using the speaker as the subject of an embedded event.
    if re.match(
        r"(?:按|据|根据)[\w·]{2,12}的说法|[\w·]{2,12}?(?:说的|推测|猜测|怀疑)\w",
        question,
    ):
        return None
    # A source, a recipient or a named object can also anchor the first lookup.
    for pattern in (
        r"^(?:据|按|根据)([\w·]{2,12}?)(?:所知|自述|的(?:介绍|解释)|说[，,])",
        rf"^谁(?:{VERBS['HELP']}|和|与|跟)了?([\w·]{{2,12}}?)(?:同行|一起|呢)?[？?]?$",
        r"^(?:施展|使用|施放|发动|启动)([\w·]{2,12}?)(?:的人|时|要|会)",
        r"^(?:竞拍|拍卖)([\w·]{2,16}?)时[，,]",
        r"^(?:这|那)(?:些|几个|几种)\w{0,6}?(?:为什么|为何)?被(?:合称|统称)(?:为|作)([\w·]{2,16})[？?]?$",
        r"^([\w·]{2,12}?)(?:里|中|内)(?=\w{2,16}的\w{2,12}(?:有什么用|有何用途|有什么作用))",
    ):
        if match := re.search(pattern, question):
            return match[1]
    if question.startswith(("谁", "哪位", "什么", "那封", "这封", "这几", "那几")):
        return None
    match = re.match(
        rf"([\w·]{{1,24}}?)(?=把|将|被|{VERBS['HELP']}|和|与|跟|的|是|在|对|从|关于|"
        r"首次|第一次|最早|上次|上一次|最近|测出|测得|测试|测验|自称|说|表示|"
        r"认为|宣布|怎么|怎样|有什么|有哪些|位于|奉行|遵循|信奉|这位|这名|修炼到|练到)",
        question,
    )
    if not match or match[1] in {"他", "她", "它", "我", "对方", "这个人", "那个人", "关于"}:
        return None
    return match[1]


def question_subject(question, *, text=None):
    """Resolve a literal root for V2, retaining the public one-argument interface."""
    q = direct.clean(question)
    candidate = direct.topic(q, text)
    if candidate and candidate in question:
        return candidate
    return None if direct.POSITION_START.match(q) else _legacy_subject(question)


def direct_tools(tools, question, intent, *, v2=False):
    """Bind a literal question subject inside the same authorized snapshot."""
    task = handoff.request(question) if intent == "chain" else None
    if task:
        subject = task.subject(tools.prefix.text)
    elif v2:
        subject = question_subject(question, text=tools.prefix.text)
    else:
        subject = _legacy_subject(question)
    if subject:
        start = tools.prefix.text.rfind(subject)
        if start >= 0:
            return tools.focus(Span(start, start + len(subject))), intent
    if not tools.prefix.text or intent in {"first", "previous", "chain"}:
        return tools, "abstain"
    # Without a named endpoint only a search can start the plan.
    return tools, "search"
