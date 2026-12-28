"""Qualify a statement by speaker, provenance and the event actually asserted."""

import re

from ...language import DENY, GUESS, REPORTED, label
from .discourse import PUNCT, Proof, adjacent, focused_object, reliable
from .joins import NUM
from .references import NAME, touching, unique
from .speech import SPEAK, accounts, source_clauses, unreliable_frame
from .support import statements


def described(event, line):
    """A qualification about a source still needs its actual event."""
    event = event.removesuffix("的")
    if len(event) < 2:
        return False
    if event in {"同名者", "同名人", "同名"}:
        return bool(re.search(r"同名|两(?:个|名|位)[\w·]{0,6}都叫[\w·]{2,6}|名字相同", line))
    if m := re.fullmatch(rf"({NAME})(写|画|做)([\w·]{{1,8}})", event):
        author, _, obj = m.groups()
        if re.search(
            rf"{obj}(?:是由|出自)(?:一[名位个])?[^，。！？]{{0,10}}{author}(?=[。！”，；]|之手|$)",
            line,
        ):
            return True
    if event in line:
        return True
    if len(event) >= 4:
        subject, verb = event[:-2], event[-2:]
        return bool(
            re.search(
                rf"{subject}(?:已|已经|曾|才|正|刚)?{verb[0]}(?:[了过]\w?)?{verb[1]}(?=[。！，；”」]|了|过|$)",
                line,
            )
        )
    return False


def provenance(q, quotes):
    """Opinion and hearsay are admissible *as such*, never as confirmed events."""
    eye = re.fullmatch(rf"({NAME})是?亲眼(?:见到|看见|看到)了?(\w{{2,18}}?)的?吗?", q)
    account = re.fullmatch(
        rf"({NAME})关于(\w{{2,16}})的(?:说法|消息)是(?:亲历|亲眼所见)还是(?:听闻|听说|转述)", q
    )
    topic = re.fullmatch(r"关于(\w{2,16})的(?:消息|说法)(?:是什么性质|是传闻还是事实)", q)
    inference = re.fullmatch(
        r"([\w·]{2,10})是(?:已经|已)(?:查明|确认|证实)的(声源|来源|地点)[，,]?还是(?:一种)?(?:推测|猜测)",
        q,
    )
    if not any((eye, account, topic, inference)):
        return None
    paths = []
    for span, quote in quotes.items():
        if eye or account:
            who, event = (eye or account).groups()
            for account_text in source_clauses(quote, who):
                for s in statements(account_text):
                    if REPORTED.search(s) and not DENY.search(s) and described(event, s):
                        paths.append((span,))
            continue
        for sentence in statements(quote):
            if label(sentence) not in {"GUESS", "REPORTED"} or DENY.search(sentence):
                continue
            if inference:
                where, what = inference.groups()
                sense = "声|响" if what == "声源" else "来源|地点|位置"
                if re.search(
                    rf"(?:{sense})[^，。！？]{{0,8}}(?:来自|从|在){where}(?=传|发|响|[。，！]|$)",
                    sentence,
                ):
                    paths.append((span,))
                continue
            if topic:
                if described(topic[1], sentence):
                    paths.append((span,))
                continue
    return unique(paths)


def corroboration(q, quotes, text):
    """A rumour and a named response are two claims even within one paragraph."""
    request = re.fullmatch(
        rf"关于(\w{{2,12}})的(?:传闻|传言|说法)[和与跟]({NAME})的(?:表态|回应|回答)"
        r"(?:是否|能否|能)?(?:互相|相互)?(?:印证|证实)吗?",
        q,
    )
    if not request:
        return None
    event, source = request.groups()
    response = re.compile(
        rf"^{source}(?:却|并)?(?:没有人|没人|没有|无人|未曾|从未|并未)?(?:承认|证实|确认|否认)(?:过|了)?(?:此事|这件事)?[。！]?$"
    )
    paths = []
    for a, x, b, y in adjacent(quotes, text):
        if not REPORTED.search(x) or DENY.search(x) or not response.fullmatch(y):
            continue
        matches = event in x
        if event[0] in "开关":
            verb = "打开" if event[0] == "开" else "关[上闭]"
            matches = matches or re.search(rf"{event[1:]}(?:曾|已)?被{verb}", x)
        if matches:
            paths.append((a, b))
    return unique(paths)


def reported_age(q, quotes):
    request = re.fullmatch(
        rf"(?:有人说|据说|相传|听说|听闻|传言|传说中)({NAME})(?:在)?(?:几岁|多少岁)(?:时|的时候)?(?:就|才)?([\w·]{{2,10}})",
        q,
    )
    if not request:
        return None
    subject, event = request.groups()
    match = re.compile(
        rf"{subject}(?:在)?{NUM}岁(?:时|那年)?(?:就|才|已经|已)?{event[:2]}了?{event[2:]}"
    )
    return unique(
        (span,)
        for span, line in quotes.items()
        for s in statements(line)
        if REPORTED.search(s) and match.search(s) and not DENY.search(s)
    )


def paired_counts(q, quotes, text):
    """Connect the denominator in the second claim to the first counted group."""
    asked = re.fullmatch(
        r"([\w·]{2,14}?)(?:共)?分[为成作](?:几|多少)(\w)[，,]每\2(需要|有|包括|为期|共计)(?:几|多少)(\w{1,3})",
        q,
    )
    if not asked:
        return None
    topic, group, verb, unit = asked.groups()
    first = re.compile(rf"{topic}(?:总共|一共|共)?分[为成作]{NUM}{group}")
    second = re.compile(rf"每{group}{verb}{NUM}{unit}(?=[。！，；]|$)")
    pairs = []
    for a, x in quotes.items():
        start = first.search(x)
        if not start or not reliable(x):
            continue
        if second.match(x[start.end() :].lstrip("，；。 ")):
            pairs.append((a,))
        for b, y in quotes.items():
            if a >= b or not reliable(y):
                continue
            if (
                second.match(y) and touching(text, a, b) and not x[start.end() :].strip("，；。 ")
            ) or re.match(topic + second.pattern, y):
                pairs.append((a, b))
    return unique(pairs)


def titled_quantity(q, quotes, text):
    """A named person, a title and a measured field are distinct obligations."""
    parts = re.fullmatch(
        rf"({NAME})(这|那)位([\w·]{{2,8}})的([\w·]{{2,8}}?)(?:是|有|为)?(?:几|多少)(\w{{1,3}})", q
    )
    if not parts:
        return None
    who, article, position, field, unit = parts.groups()
    title = article + "位" + position
    measured = re.compile(rf"(?:的)?{field}(?:是|有|为|达|共|长达)?{NUM}{unit}(?=[，。；！]|$)")
    paths = []
    for s, line in quotes.items():
        if reliable(line) and re.search(
            rf"{who}(?:{title}|是{position}，?){measured.pattern}", line
        ):
            paths.append((s,))
    for a, intro, b, fact in adjacent(quotes, text):
        if not reliable(intro) or not reliable(fact) or re.search("、|[和与跟]|另[一个位]", intro):
            continue
        role = position.removeprefix("新")
        if len(role) < 2:
            role = position
        if role == "领队":
            role = r"(?:领队|带队的)"
        if not re.fullmatch(
            rf"[\w·]{{0,8}}{role}(?:是|叫做?|名为|名叫)?{who}[。！]?", intro.translate(PUNCT)
        ):
            continue
        if re.match(rf"^{title}{measured.pattern}", fact):
            paths.append((a, b))
    return unique(paths)


DURATION = re.compile(
    rf"(?:(?:按|按照|据|根据)({NAME})的(?:说法|描述|介绍)|({NAME})(?:说|提到|表示|解释|称))[，,]?"
    r"([\w·]{2,14}?)(每(?:一)?[次天日周月年场轮趟]|通常|一般)?(?:都|只)?(?:能|要|会|可以)?"
    r"(持续|维持|存在|停留|保存|保留|燃烧|开放|花费|花|运行|等待)(?:了|上)?"
    r"(?:(?:几|多少)(分钟|小时|天|周|个月|年|秒钟?|日)|多久|多长时间)"
)


def duration(q, quotes, text):
    """The requested length, recurrence and unit must qualify the same topic."""
    match = DURATION.fullmatch(q)
    if not match:
        return None
    by, said, topic, frequency, action, unit = match.groups()
    unit = unit or r"(?:分钟|小时|天|周|个月|年|秒钟?|日)"
    amount = rf"({NUM}{unit})(?:时间)?"
    measure = re.compile(rf"{action}(?:了|上)?{amount}(?=[。；，！、]|$)")
    # A recurring event may be described as a general rule. A specific
    # calendar period (every day, week, ...) must still match literally.
    frequency = (frequency or "").replace("每一", "每")
    if frequency in {"", "通常", "一般", "每次"}:
        rate = r"(?:每一次|每次|一般|通常|总是|往往|只会|都会)"
        if not frequency:
            rate += "?"
    else:
        rate = frequency.replace("每", "每一?")
    lead = re.compile(
        rf"{topic}(?:[，,](?:这|它|其)(?:[种个些项段场]?\w{{0,4}}?))?[，,]?"
        rf"{rate}(?:都|只)?(?:能|要|会|可以)?$"
    )
    choices = []
    for account in accounts(quotes, text, by or said, topic, elliptical=True):
        if account.prompt:
            # A bare number is a duration only when the question itself binds
            # the subject, recurrence, predicate and unit with no second request.
            if re.search("或者|还是|[与和、]|[，,].*还|另外", account.prompt):
                continue
            prompt = re.search(
                rf"{action}(?:了|上)?(?:(?:几|多少){unit}|多久|多长时间)[？?]$", account.prompt
            )
            if (
                prompt
                and lead.search(account.prompt[: prompt.start()])
                and (
                    short := re.fullmatch(
                        rf"(?:{rate})?(?:{action})?{amount}[。！]?", account.words
                    )
                )
            ):
                choices.append((short[1], account.proof()))
            continue
        for sentence in statements(account.words):
            for m in measure.finditer(sentence):
                prefix = sentence[: m.start()]
                if not lead.search(prefix):
                    continue
                if re.match(
                    rf"[，,、]?(?:也就是|即|或是?|还是|其实|应为){amount}", sentence[m.end() :]
                ):
                    return Proof(())
                start = prefix.rfind(topic)
                if unreliable_frame(prefix[:start], by or said):
                    continue
                claim = sentence[start : m.end()]
                if not DENY.search(claim) and not GUESS.search(claim):
                    choices.append((m[1], account.proof()))
    return Proof.for_value(choices)


COUNT = re.compile(
    rf"(?:({NAME})(?:说|提到|表示|解释|称)|据说|听说|传言|听闻)[，,]?([\w·]{{2,12}}?)每(\w{{1,5}}?)"
    r"(?:都)?(?:要|会|需要|有|可|能)([\w·]{0,8}?)(?:几|多少)([个件把名位张本支只辆封台枚艘份束条双箱组盒])(\w{1,8})"
)


def attributed_count(q, quotes, text):
    """Check the numerator, denominator and item in the same attributed clause."""
    m = COUNT.fullmatch(q)
    if not m:
        return None
    speaker, subject, group, action, classifier, unit = m.groups()
    fact = re.compile(
        rf"{subject}(?:的)?每(?:一)?{group}(?:都)?(?:需要|要|会|有|可|能)?{action}了?{NUM}{classifier}{unit}(?=[。！，；”」]|给|用于|供|$)"
    )
    if not speaker:
        return unique(
            (s,)
            for s, line in quotes.items()
            for sentence in statements(line)
            if REPORTED.search(sentence)
            and fact.search(sentence)
            and not DENY.search(sentence)
            and not GUESS.search(sentence)
        )
    return Proof.for_value(
        (match[0], record.proof())
        for record in accounts(quotes, text, speaker, subject)
        for s in statements(record.words)
        if not DENY.search(s) and not GUESS.search(s)
        for match in fact.finditer(s)
        if not unreliable_frame(s[: match.start()], speaker)
    )


def attributed_history(q, quotes):
    """Keep the speaker, past marker and subject of an inference in the same account."""
    m = re.fullmatch(
        rf"({NAME})(?:猜测|推测|估计|怀疑)([^\W对把将]{{2,10}}?)(?:以前|曾经|过去|曾)"
        r"(?:有过?|拥有|是|做过|从事过)(?:哪种|什么|哪类|哪一类)(职业|工作|身份|职务|职位|经历|技能|能力)",
        q,
    )
    if not m:
        return None
    speaker, person, kind = m.groups()
    profession = kind in {"职业", "工作", "身份", "职务", "职位"}
    paths = []
    for s, line in quotes.items():
        for speech in source_clauses(line, speaker, rf"(?:{SPEAK}|猜测|估计|怀疑|推测|认为)"):
            for x in statements(speech):
                if DENY.search(x) or not re.search("以前|曾|过|过去|当年", x):
                    continue
                if not re.search("推测|怀疑|猜|想必|应该|估计|可能|也许|大概|恐怕", x):
                    continue
                verb = rf"(?:{kind}(?:是|为)|(?:有|拥有|具备)过?[\w·]{{1,8}}的{kind})"
                if profession:
                    verb = rf"(?:{verb}|当过|担任过|从事过)"
                if re.search(
                    rf"{person}(?:曾经|过去|原来|当年|以前|曾|应该|也许|可能|大概|恐怕|是|的){{0,4}}{verb}[\w·]{{2,10}}(?=[，。；！]|$)",
                    x,
                ):
                    paths.append((s,))
    return unique(paths)


def belief_and_contents(q, quotes, text):
    """A literal belief and an inspected state are comparable even if they conflict."""
    inquiry = re.fullmatch(
        rf"({NAME})对([\w·]{{2,10}})的(?:猜测|猜想|推测|说法)[和与跟]"
        r"(?:检查结果|实际情况|打开后所见|里面的东西|实际内容)(?:是否|能否)?(?:相符|一致|吻合)吗?",
        q,
    )
    if not inquiry:
        return None
    source, topic = inquiry.groups()
    modal = r"(?:也许|可能|大概|应该|说不定|或许|我猜)"
    claim = re.compile(
        rf"^{source}(?P<verb>猜测|认为|猜想|推测|说)[：:“「]*(?P<guess>{modal})?"
        rf"(?P<topic>{topic}(?:里|里面|内|中)|这里面|这|它|里面|这里)(?P<maybe>{modal})?"
        r"(?:有|装着|藏着|放着|是)\w+(?=[。！”，；」]|$)"
    )
    fact = re.compile(
        rf"(?:^|[，。；])(?:打开后发现|检查发现|打开后|打开一看，)?{topic}(?:里|里面|内|中)"
        r"(?:没有\w+，只有|只有|有|装着|藏着|放着|是)\w+(?=[。！，；]|$)"
    )
    paths = []
    for a, x in quotes.items():
        m = claim.match(x)
        if not m or DENY.search(x) or REPORTED.search(x):
            continue
        if m["verb"] == "说" and "说法" not in q and not (m["guess"] or m["maybe"]):
            continue
        context = ()
        if not m["topic"].startswith(topic):
            # "This" needs a concrete antecedent in the immediate visible record.
            context = tuple(
                s
                for s, line in quotes.items()
                if touching(text, s, a) and focused_object(line, topic)
            )
            if len(context) != 1:
                continue
        for b, y in quotes.items():
            if (
                b > a
                and fact.search(y)
                and "的话" not in y
                and reliable(re.sub(r"没有\w+，只有", "只有", y))
            ):
                paths.append(Proof((a, b), context))
    return Proof.unique(paths)
