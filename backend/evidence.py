"""Check what the visible quotes support before ranking or displaying them."""

import re

from .comparison import compare_times, comparison
from .joint import linked_answer
from .rules import VERBS, label
from .text import HEADING

DIGIT = r"[0-9零〇一二两三四五六七八九十百千万壹贰叁]"
NUMBER = DIGIT + "+"
COUNT = re.compile(
    r"(?<![这那每好])(?:几|多少)(页|次|遍|声|下|回|本|年|人|张|个|封|件|天|岁|米|元|分钟|钱|场|小时|公里|公斤|位|名|只|辆|艘|份|层|枚|块|种|把|阶|级|档|笔|部分|段|品|星)"
)
SPEECH = re.compile("说|自称|自述|表示|声称|讲述|提到|承认|回答|解释|回忆")
UNCERTAIN = re.compile(
    "不知道|不清楚|尚未|还没|不详|未知|无从|无人知|没人知道|未提及|未找到"
    "|(?:未能?|没能?|没有|无法)(?:查明|查清|确认|确定|证实)"
)
REASON = re.compile("为什么|为何|何故|原因|动机|目的是什么")
CAUSE = re.compile("因为|由于|为了|以便|是来|想要|目的是|导致|所致|缘故|原因是|只为|是为|因此|所以")
KINSHIP = re.compile("兄弟|姐妹|父子|母子|父女|母女|夫妻|亲属|亲戚|师徒|同学|同事|朋友")
LOCATION = re.compile("在哪|在哪里|在哪儿|在何处|放哪|藏哪|位于何|存放地|下落")
PLACE = re.compile(
    r"(?:(?<![现正存])在|放入|置于|位于|藏进|藏入|存入|搁到|放进|放到|送到)[^，。！？\s]"
)
IDENTITY = re.compile(r"(?:是(?:谁|何人|什么人|什么身份)|何许人也|身份是什么)[呢啊？?]*$")
FILLERS = re.compile("一共|总共|是不是|是否|什么|哪个|哪里|多少|怎么|到底|究竟|曾经|为什么")
TROUBLE = re.compile("故障|损坏|断裂|失灵|坏了|卡住|磨损|短路")
CREATORS = (
    ("写|作者|撰|创作", "写|撰写|创作|执笔"),
    ("印刷|印制|印的|印了|印过", "印|印刷|印制"),
    ("缝|裁制", "缝|缝制|缝纫|裁制"),
    ("画|绘制|绘的|谁绘", "画|画出|绘制|绘"),
    ("制造|制作|制成|做的|做了(?!什么)|打造", "制作|制造|制成|做|打造"),
)


def needs_explanation(question):
    """A count or a reason requires more than the position of an event."""
    return bool(COUNT.search(question) or REASON.search(question))


def statements(quote, *, dialogue=False):
    """Match individual statements without changing the original citation offsets."""
    if HEADING.fullmatch(quote):
        return
    for sentence in re.split(r"(?<=[。！？!?；;])", quote):
        quoted_speech = dialogue and re.search("[“「]", sentence)
        if quoted_speech or (
            sentence and not sentence.endswith(("？", "?")) and not UNCERTAIN.search(sentence)
        ):
            yield sentence


def creator_pattern(question, term):
    if not re.search("谁|哪位|何人|作者|写信人|制作者", question):
        return None
    # Allow an explicit attribution verb outside the dictionary ("谁雕刻的").
    explicit = re.search(r"谁(?:亲手)?([\u4e00-\u9fff]{1,4})的[？?]?$", question)
    verbs = CREATORS
    if explicit:
        literal = re.escape(explicit[1])
        verbs = (*verbs, (literal, literal))
    for cue, actions in verbs:
        if re.search(cue, question):
            # An active verb with 了 must act on the requested object. For example,
            # printing a pattern on a book does not identify the book's printer.
            return re.compile(
                rf"[\w·]{{1,16}}(?:{actions})(?:的|完成|而成|了\w{{0,5}}{re.escape(term)})"
                rf"|由[\w·]{{1,12}}(?:{actions})|(?:作者|制作者|写信人)(?:是|为)\w+"
            )
    return None


def count_pattern(question):
    match = COUNT.search(question)
    if not match:
        return None
    unit = match[1]
    if unit == "钱":
        unit = "(?:元|块|文|两银子)"
    action = ""
    if unit in {"次", "回", "声", "下", "遍"}:
        verb = re.search(r"([响敲刻按鸣跑写读去来])(?:了|过)?$", question[: match.start()])
        if verb:
            action = verb[1] + "(?:了|过|足足|共|整整|一共|连续)*"
    return re.compile(rf"{action}(?<!第)(?<!{DIGIT}){NUMBER}(?:余|多)?{unit}")


def support(term, question):
    """Build bounded tests for the information requested, independent of retrieval score."""
    checks = []
    count = count_pattern(question)
    creator = creator_pattern(question, term)
    # The selected place or person can be broader than the object whose
    # function is requested. A related mention alone cannot establish that use.
    usage = re.search(r"的([^的，。？！\s]{2,12})(?:有什么|有何|起什么)(?:用|作用|功效)", question)
    if usage:
        checks.append(lambda text: usage[1] in text)
    if "颜色" in question:
        color = re.compile(r"[红橙黄绿青蓝紫白黑灰粉棕褐金银](?:色|的|[，。！])")
        checks.append(lambda text: color.search(text.replace(term, "")))
    if count:
        checks.append(count.search)
    if count or REASON.search(question):
        # For simple verb phrases require the requested event, not merely a
        # number or a cause belonging to a different action by the same person.
        event = re.fullmatch(
            re.escape(term) + r"(?:为什么|为何)(\w{2,6})[？?]?", question
        ) or re.fullmatch(
            re.escape(term) + r"(\w{2,6}?)(?:了|过)?(?:几|多少)(?:次|遍|回)[？?]?", question
        )
        if event and not re.search("说|一共|总共|连续|自己|帮助|离开|去过", event[1]):
            checks.append(lambda text: event[1] in text)
    if REASON.search(question):
        checks.append(CAUSE.search)
        for action in (VERBS["HELP"], VERBS["GIVE"], "写|撰写", "离开|离去|离城"):
            if re.search(action, question):
                checks.append(re.compile(action).search)
    if creator:
        checks.append(creator.search)
        checks.append(lambda text: not re.search("不是|并非|未曾|没有|谁|何人|哪位", text))
    relation = KINSHIP.search(question)
    if relation:
        checks.append(re.compile(rf"(?:是|为|成了)(?:亲|一对|一母同胞的)?{relation[0]}").search)
        partner = re.search(
            rf"{re.escape(term)}[和与跟](\w{{1,12}}?)(?:是不是|是否|是|为)", question
        )
        if partner:
            checks.append(lambda text: partner[1] in text)
    if "故障" in question:
        checks.append(TROUBLE.search)
        if re.search("查明|查清|确定|确认", question):
            checks.append(re.compile("查明|查清|确定|确认|查出|发现|原因是|是因为|所致").search)
    if LOCATION.search(question) and not re.search("说法|消息|来源|提及|出现", question):
        checks.append(PLACE.search)
        subobject = re.search(r"的([\w·]{1,12}?)(?:放|藏|存|位于|在|搁|摆)", question)
        if subobject:
            checks.append(lambda text: subobject[1] in text)
    if re.search("自称|介绍自己的|自我介绍", question):
        checks.append(
            re.compile(rf"{re.escape(term)}.{{0,8}}(?:自称|自我介绍|说.{{0,4}}我是)").search
        )
    elif re.search("说自己|说了什么|说过什么", question):
        checks.append(
            re.compile(rf"{re.escape(term)}[^，。！？]{{0,8}}(?:{SPEECH.pattern})").search
        )
        topic = re.search(r"关于(.{1,12}?)(?:的来源|的来历|，|,)", question)
        if topic:
            checks.append(lambda text: topic[1] in text)
    elif re.search("说法|亲眼|亲历|猜测|转述|听闻|推测|消息.*性质|是否确信", question):
        checks.append(lambda text: bool(SPEECH.search(text)) or label(text) != "QUOTE")
    if re.search("亲口|自述|说自己", question):
        checks.append(lambda text: label(text) == "SELF_REPORT")
    if re.search("证实|确证|已经确认", question):
        checks.append(lambda text: label(text) == "QUOTE")
    if not checks and IDENTITY.search(question):
        checks.append(
            re.compile(r"自称|名叫|名为|担任|身份|职业|(?:原来|曾经)?是(?!谁|何人|什么)\w").search
        )
    return checks, creator


def attributed_reply(text, start, term, sentence):
    """An explicit reply may omit the object mentioned in the previous paragraph."""
    previous = text[max(0, start - 480) : start].rstrip().split("\n")[-1]
    return term in previous and bool(
        re.search(r"[“「](?:我猜|也许|可能|大概)?(?:这|它|那)?是[^，。？！]{1,14}的", sentence)
    )


def linked_positions(session, quotes):
    """A position lookup about a different person needs both ends of the link."""
    linked = set()
    for step in session.observations:
        if not step["source"] or step["tool"] not in {"first", "previous"}:
            continue
        source = session.spans[step["source"]]
        if source not in quotes or session.tools.term not in quotes[source]:
            continue
        for eid in step["ids"]:
            target = session.spans[eid]
            if target != source and target in quotes and step["term"] in quotes[target]:
                linked.update((source, target))
    return linked


def select_evidence(session, spans, *, model=False):
    """Only remove unsupported spans. Never expand a model selection."""
    term, question = session.tools.term, session.question
    text = session.tools.prefix.text
    quotes = {span: text[span[0] : span[1]] for span in spans}
    if comparison(question):
        sentences = [
            (span, line) for span, quote in sorted(quotes.items()) for line in statements(quote)
        ]
        return compare_times(term, question, sentences)
    linked_answer_spans = linked_answer(term, question, quotes, text)
    if linked_answer_spans is not None:
        return linked_answer_spans
    checks, creator = support(term, question)
    focus = FILLERS.sub(" ", question.replace(term, " "))
    words = set(re.findall(r"(?=(\w\w))", focus))
    linked = set()
    if model and not checks and re.search("出现|提到|提及|登场", question):
        linked = linked_positions(session, quotes)
    dialogue = bool(re.search("说[了过]什么", question)) and not needs_explanation(question)
    eligible = []
    seen = set()
    for span, quote in quotes.items():
        if quote in seen and span not in linked:
            continue
        seen.add(quote)
        # Test one statement at a time so a different event in the same paragraph
        # cannot provide the missing attribute. Preserve the original citation.
        scores = []
        for sentence in statements(quote, dialogue=dialogue):
            if (
                term not in sentence
                and span not in linked
                and not (creator and attributed_reply(text, span[0], term, sentence))
            ):
                continue
            if not all(test(sentence) for test in checks):
                continue
            score = sum(word in sentence for word in words)
            if score or checks or span in linked or "发生了什么" in question:
                scores.append(score)
        if scores:
            eligible.append((max(scores), span))
    if not eligible:
        return []
    # A local search arrives in BM25 order. For single facts, break ties on
    # statement-level coverage by relevance instead of returning every tie.
    multi = re.search("哪些|分别|各自|所有|说[过了]什么|谁.*谁", question)
    if not model and not creator and not multi:
        return [max(eligible, key=lambda item: item[0])[1]]
    eligible.sort(reverse=True)
    return [span for score, span in eligible if model or creator or score == eligible[0][0]][:3]
