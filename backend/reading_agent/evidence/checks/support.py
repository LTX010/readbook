"""Check what the visible quotes support before ranking or displaying them."""

import re
from itertools import pairwise

from ....text import HEADING
from ...language import TRANSFER, VERBS, label, normalize_item
from .comparison import comparison
from .discourse import Proof
from .joins import joined_evidence
from .joint import linked_answer
from .references import touching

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
REASON = re.compile("为什么|为何|何故|原因(?!的(?:物证|证据))|动机|目的是什么")
CAUSE = re.compile(
    "因为|由于|为了|以便|是来|想要|目的是|导致|所致|缘故|原因是|只为|是为|因此|所以|不然|否则|的目的"
)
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


ATTRIBUTES = [
    (re.compile(request), re.compile(required))
    for request, required in (
        ("哪年|哪一年", rf"{NUMBER}年"),
        ("哪个方向|什么方位|哪个方位", r"[东西南北](?:[东西南北])?(?:偏|方|部|面|侧|边|角|端|境)"),
        ("住进|搬进|迁入", "住进|搬进|迁入|定居|入住|住在"),
        ("特殊能力|什么能力", "能力|能够|可以|本领|本事|擅长"),
        ("什么时候.*产[生出]|何时.*诞生", "诞生|产生|诞下|出现于|形成于"),
        ("有什么帮助|有何帮助", "帮助|有助|助于|效果|能够|提升|改善|作用"),
        ("至少要有什么|至少需要什么", "至少|最低|必须|不低于|起码"),
        ("分为几|分成几", "分成|分为|分作"),
        ("才算通过|才算合格", "算通过|算合格|视为通过|即可通过|才能通过"),
        ("牌子|品牌", "牌子|品牌|厂牌|商标|出品|牌[的，。]"),
        (
            "真名|本名|全名|叫什么名字",
            r"(?:名叫|叫做|[本真全原]名(?:叫|是|为)?|名字[是叫]|叫)[\w·]{1,12}",
        ),
        ("怎么分配|对半分|平分吗", "均分|平分|对半|各得|各占|一半|一人一半|成分配"),
        ("物证|足以证明", "物证|证据|证明|证实|查获"),
        ("哪一派|哪个门派", "门派|宗门|派|阁|一脉|传人|弟子"),
        ("支付|付费|交费", "收费|支付|付费|费用|缴纳|交费|收取|价钱"),
        ("从哪里|从何处|从哪儿", "从|来自|源自|取自|发现于|得自"),
        (
            "用什么支付|拿什么付",
            (
                r"(?<![费不未没])(?:用|以|拿)[“「]?(?!什么|何种)[\w·]{1,12}[”」]?"
                r"(?:支付|付费|付账|交费|缴纳|交纳|结算)"
                r"|[\w·]{1,12}[”」]?(?:充当|作为)(?:支付手段|货币|费用|报酬|代价|价款)"
            ),
        ),
        ("分泌", "分泌|渗出|流出"),
        ("要怎样才|怎样才算|如何才算|什么条件", "只要|只有|必须|便算|才算|条件|即可|方可"),
        ("危险|危害", "危险|危害|凶|威胁|恶劣|伤害|有毒|致命|毒气|风险|险"),
        ("主材料|原料", "材料|原料|成分|主料|提取|炼制所需"),
        ("具体是哪个字|写的是哪个字", r"(?:字[是为]|刻着|写着|[“「])[\w]{1}[”」。，]"),
        ("哪种.*编的|什么材料.*编", "编织|编成|编制|编的|编了"),
        ("师生关系|拜谁为师", "老师|学生|弟子|师[父傅徒生]"),
        ("最终的?目的", "目的|意图|企图|打算"),
        ("谁借给", "借给|借出"),
        ("谁寄.*给", "寄给|寄出|邮寄|寄了"),
        ("收到的.*谁赠", "赠给|送给|赠送"),
        ("是什么关系", "老师|学生|弟子|师[父傅徒生]|邻居|朋友|同学|亲戚|家人|同事|亲属"),
    )
]


def needs_explanation(question):
    """A count or a reason requires more than the position of an event."""
    return bool(COUNT.search(question) or REASON.search(question))


def statements(quote, *, dialogue=False):
    """Match individual statements without changing the original citation offsets."""
    if HEADING.fullmatch(quote.strip("【】")):
        return
    # Preserve a reported clause together with the speaker immediately after
    # its closing quote, e.g. “我是木匠。”林河说。 A question is not a fact.
    for sentence in re.split(r"(?<=[。！!；;])(?![”」])|(?<=[？?])|(?<=[”」])(?=[“「])", quote):
        if not dialogue:
            sentence = re.split(r"[：:][“「](?=[^”」]*[？?]$)", sentence)[0]
            if UNCERTAIN.search(sentence):
                # An introductory aside before a comma cannot negate a later
                # self-contained statement, but do not reuse the uncertain part.
                aside = re.match(
                    r"[^。？！]{0,32}不知道[^，。？！]{1,30}，(?=当年|后来|此前|如今)", sentence
                )
                if aside:
                    sentence = sentence[aside.end() :]
        quoted_speech = dialogue and re.search("[“「]", sentence)
        if quoted_speech or (
            sentence and not sentence.endswith(("？", "?")) and not UNCERTAIN.search(sentence)
        ):
            yield sentence


def creator_pattern(question, term):
    if re.search("收到的.*谁赠", question):
        return None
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
    # Check the requested attribute. A matching location, name or action by
    # itself cannot establish a direction, date, identity or verified result.
    for request, required in ATTRIBUTES:
        if request.search(question):
            checks.append(required.search)
    if re.search("别用猜测|不靠猜测|实际.*还是|足以证明|物证|已证实", question):
        checks.append(lambda text: label(text) == "QUOTE")
    if count and "至少" in question:
        checks.append(re.compile("至少|最低|才|不到|不低于|必须").search)
    if re.search(r"要完成什么|需要完成什么", question):
        checks.append(re.compile("必须|完成|才|取得|拿到|得到|找齐|收集").search)
    condition = re.search(r"([\w]{2})之下(?:做|发生)", question)
    if condition:
        checks.append(lambda s: condition[1] in s)
    if re.search("自述|亲口", question) and re.search("亲属|血缘", question):
        checks.append(re.compile("我是|是我|我和|我的").search)
    if REASON.search(question):
        assertion = re.search(r"(?:不会|一定|必然)(\w{2})", question)
        if assertion:
            checks.append(lambda s: assertion[1] in s)
    delivery = re.search(r"收到的([\w·]{1,12}?)(?:是|由)?谁赠", question)
    if delivery:
        checks.append(lambda s: delivery[1] in s)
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
        # A collective name is an anchor, not the event being explained.
        # Later actions by the same group can have unrelated causes.
        naming = re.search(r"(?:合称|统称)(?:为|作)([\w·]{2,16})[？?]?$", question)
        if naming:
            name = r"(?:合称|统称|称)(?:之)?(?:为|作)[“「]?" + re.escape(naming[1])
            checks.append(
                re.compile(
                    rf"(?:因此|所以|因而|故而|于是)[^，。！？]{{0,10}}{name}"
                    rf"|{name}[”」]?[，,]?(?:是因为|是由于|源于)"
                ).search
            )
        for action in (VERBS["HELP"], VERBS["GIVE"], "写|撰写", "离开|离去|离城"):
            if re.search(action, question):
                checks.append(re.compile(action).search)
    if creator:
        checks.append(creator.search)
        checks.append(lambda text: not re.search("不是|并非|未曾|没有|谁|何人|哪位", text))
    relation = KINSHIP.search(question)
    if relation:
        if relation[0] in {"亲属", "亲戚"}:
            checks.append(
                re.compile(
                    r"亲生|[兄弟姐妹父母叔舅姨姑][兄弟姐妹父母叔舅姨姑]|大哥|亲属关系|是亲戚|的亲属"
                ).search
            )
        else:
            checks.append(re.compile(rf"(?:是|为|成了)(?:亲|一对|一母同胞的)?{relation[0]}").search)
        partner = re.search(
            rf"{re.escape(term)}[和与跟](\w{{1,12}}?)(?:是不是|是否|是|为)", question
        )
        if partner:
            checks.append(lambda text: partner[1].removesuffix("之间") in text)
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
    if re.search("亲口|自述|说自己", question) and not re.search("亲属|血缘", question):
        checks.append(lambda text: label(text) == "SELF_REPORT")
    if re.search("证实|确证|已经确认", question):
        checks.append(lambda text: label(text) == "QUOTE")
    if not checks and IDENTITY.search(question):
        checks.append(
            re.compile(r"自称|名叫|名为|担任|身份|职业|(?:原来|曾经)?是(?!谁|何人|什么)\w").search
        )
    return checks, creator


def creator_reply(term, question, quotes, text):
    """An elliptical reply requires a selected question or explicit object context."""
    if not term or not creator_pattern(question, term):
        return None
    checks, _ = support(term, question)
    display, context = set(), set()
    for (first, prompt), (second, reply) in pairwise(sorted(quotes.items())):
        if term in reply or term not in prompt or not touching(text, first, second):
            continue
        if not re.search(
            r"[“「](?:我猜|也许|可能|大概)?(?:这|它|那)?是[\w·]{1,14}的[。！]?[”」]", reply
        ) or not all(test(reply) for test in checks):
            continue
        if prompt.strip("“”「」？?") == question.strip("？?"):
            display.add(first)
        elif (sent := TRANSFER.fullmatch(prompt.rstrip("。！"))) and normalize_item(
            sent["item"]
        ) == term:
            context.add(first)
        else:
            continue
        display.add(second)
    if not display:
        return None
    # Preserve any explicit accounts of the same work with their own tone.
    for span, quote in quotes.items():
        if any(term in line and all(test(line) for test in checks) for line in statements(quote)):
            display.add(span)
    return Proof(tuple(sorted(display)), tuple(sorted(context - display)))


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


INTERROGATIVE = re.compile(
    "谁|哪|什么|几|何时|何处|如何|怎么|多少|多久|是否|为何|为什么|有没有|吗$"
)
OCCUPATION = re.compile("职业|职位|职务|岗位")
ROLE_DESCRIPTION = re.compile(r"担任|任职|从事|出任|职业是|\w[师员匠工医长手]")


def question_parts(question):
    """Keep conditions with their clause but split separately requested facts."""
    parts = []
    for sentence in re.split("[？?]+", question):
        current = ""
        for clause in re.split("[，,；;]+|以及|并且", sentence):
            if INTERROGATIVE.search(current) and INTERROGATIVE.search(clause):
                parts.append(current)
                current = ""
            current = (current + " " + clause).strip()
        if current:
            parts.append(current)
    return parts


def covers_questions(session, quotes):
    """Veto partial answers even after a bad plan, wrong position intent or model failure."""
    if session.handoff or session.followup:
        # These paths have their own checks for the actual source and direction.
        return True
    parts = question_parts(session.question)
    if len(parts) < 2:
        return True

    term = session.tools.term
    lines = [line for quote in quotes for line in statements(quote)]
    if term and not any(term in line for line in lines):
        return False
    clues = []
    for part in parts:
        focus = FILLERS.sub(" ", part.replace(term, " ") if term else part)
        focus = re.sub("第一次|首次|上一次|上次|最近|最早|做[了过]?(?=\\s|$)", " ", focus)
        clues.append(set(re.findall(r"(?=(\w\w))", focus)))
    for index, part in enumerate(parts):
        # A common subject or a repeated object is not evidence of a second fact.
        words = clues[index].difference(*clues[:index], *clues[index + 1 :])
        checks, _ = support(term, part)
        # The requested attribute may be expressed as a role or title instead
        # of repeating the question's category word.
        if OCCUPATION.search(part):
            checks.append(ROLE_DESCRIPTION.search)
        role = OCCUPATION.search(part) or "师生关系" in part
        if not words and not checks:
            return False
        if not any(
            all(test(line) for test in checks)
            and (
                (role and checks and term and term in line)
                or 3 * sum(word in line for word in words) >= len(words)
            )
            for line in lines
        ):
            return False
    return True


def select_evidence(session, spans, *, model=False, direct=False):
    """Only remove unsupported spans. Never expand a model selection."""
    term, question = session.tools.term, session.question
    text = session.tools.prefix.text
    quotes = {span: text[span[0] : span[1]] for span in spans}
    if comparison(question):
        # Only a group checked against every source can certify a time comparison.
        return []
    joined = joined_evidence(term, question, quotes)
    if joined is not None:
        return joined
    linked_answer_spans = linked_answer(term, question, quotes, text)
    if linked_answer_spans is not None:
        return linked_answer_spans
    checks, creator = support(term, question)
    if direct and term:
        # A name or alias alone cannot settle whether two people are the same.
        other = re.search(
            re.escape(term) + r"[和与跟]([\w·]{1,12}?)(?:是否|是不是|是|为)同一", question
        )
        if other:
            checks.append(lambda line: other[1] in line)
    focus = FILLERS.sub(" ", question.replace(term, " ") if term else question)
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
            if term not in sentence and span not in linked:
                continue
            if not all(test(sentence) for test in checks):
                continue
            score = sum(word in sentence for word in words)
            # An automatically inferred name is a weaker signal than a reader's
            # selection. A long question needs corroboration beyond that name
            # and one common phrase, even if an attribute (e.g. a number) fits.
            if direct and term and len(words) >= 10 and score * 3 < len(words):
                continue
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
