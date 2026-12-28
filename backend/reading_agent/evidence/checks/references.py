"""Resolve only explicit, unambiguous people, aliases and local pronouns in visible quotes."""

import re

from ...language import DENY, label
from .comparison import TIME
from .joins import TRANSFER

NAME = r"[\w·]{2,5}?"
FAMILY = (
    "哥哥",
    "姐姐",
    "弟弟",
    "妹妹",
    "母亲",
    "父亲",
    "舅舅",
    "阿姨",
    "姨母",
    "外婆",
    "祖母",
    "兄长",
    "儿子",
    "女儿",
)
TITLES = ("制片人", "医生", "老师", "教授", "记者", "作家", "队长")
ROLE = "师父|师傅|老师|学生|徒弟|弟子|同事|队长|助手|助理|" + "|".join(FAMILY)
KIN = re.compile(
    rf"(?:^|[，。；])({NAME})是({NAME})的({ROLE})(?=[，。；！]|$)"
    rf"|(?:^|[，。；])({NAME})的({ROLE})是({NAME})(?=[，。；！]|$)"
)
SIBLINGS = re.compile(rf"({ROLE})(?:名?叫|是)({NAME})(?=[，。；！]|$)")
UNSURE = re.compile(
    r"[?？]|似乎|也许|据传|据称|传说|传闻|听说|可能|有人说|误传|无法确定|不详|"
    r"并非|不是|未曾|假如|如果|计划|打算|未能|未定|尚未|未知|无法确认|据说|从未"
)
PRONOUN = re.compile(r"[“「]?([他她它]们?)[”」]?(?:是指|指的是|指|是)(?:谁|什么)")


def certain(line):
    return label(line) == "QUOTE" and not UNSURE.search(line)


def ambiguous_name(name, line):
    """Repeated mentions are fine. Explicit namesakes require disambiguation."""
    person = re.escape(name)
    return re.search(
        rf"(?:同名的?|另一个|另一位|另一名|两位|两个|两名|两人都叫){person}"
        rf"|{person}(?:有同名|是同名|同名同姓)",
        line,
    )


def unique(paths):
    # A missing link and two incompatible paths are both insufficient.
    options = {tuple(sorted(set(path))) for path in paths}
    return list(options.pop()) if len(options) == 1 else []


def touching(text, a, b):
    return 0 <= b[0] - a[1] <= 32 and not text[a[1] : b[0]].strip()


def role_terms(line):
    for match in KIN.finditer(line):
        if match[1]:
            yield match[2], match[3], match[1]
        else:
            yield match[4], match[5], match[6]


def roles(quotes):
    for span, line in quotes.items():
        if certain(line):
            for owner, role, name in role_terms(line):
                yield span, owner, role, name


def object_reference(q, pronoun, quotes, text):
    """The receiver of a literal transfer must use the pronoun in the next record."""
    owner = re.search(rf"({NAME})(使用|用|拿|收下|打开)的[“「]?{pronoun}", q)
    naming = re.search(r"(?:起名|取名|命名)(?:叫|为)?([\w·]{2,8}?)的[“「]?它", q)
    if not (owner or naming):
        return []
    paths = []
    for first, line in quotes.items():
        if not certain(line) or re.search("没有|没把|拒绝", line):
            continue
        transfers = list(TRANSFER.finditer(line))
        if len(transfers) != 1 or line[transfers[0].end() :].strip("。！；"):
            continue
        transfer = transfers[0]
        person = transfer["recipient"]
        if owner and person != owner[1]:
            continue
        for second, action in quotes.items():
            if not touching(text, first, second) or not certain(action):
                continue
            verb = re.escape(owner[2]) if owner else "(?:给|为)"
            if not re.match(re.escape(person) + verb + pronoun, action):
                continue
            if naming and not re.search(
                pronoun + r"(?:起名|取名|命名)(?:叫|为)?" + re.escape(naming[1]), action
            ):
                continue
            paths.append((first, second))
    return unique(paths)


def related_event(q, quotes):
    """Resolve the possessor and role separately from the action of that person."""
    request = re.match(rf"({NAME})的({ROLE})(.+)", q)
    if not request:
        return None
    owner, role, tail = request.groups()
    claim = re.match("怀疑|猜测|推测|认为|听说|自称", tail)
    debt = re.search(r"欠.*谁.*(?:还|偿)", tail)
    if not claim and not debt:
        return None
    definitions = [
        (s, who)
        for s, p, r, who in roles(quotes)
        if (p == owner or p in {title + owner for title in TITLES}) and r == role
    ]
    if len(definitions) != 1:
        return []
    first, person = definitions[0]
    paths = []
    for second, line in quotes.items():
        if re.search(r"[?？]|并非|从未|不曾|并不|没有(?:替|帮|还)", line):
            continue
        if claim:
            # Require a topic as well as the right speaker and epistemic status.
            topic = re.split(r"什么|哪[一件个位种]*东西|何物|谁", tail[claim.end() :])[-1]
            if len(topic) < 2 or topic[-2:] not in line:
                continue
            if re.search(rf"(?:^|[，。；]){re.escape(person)}{claim[0]}[\w·]{{2,}}", line):
                paths.append((first, second))
        elif certain(line) and re.search(
            rf"(?:^|[，。；]){NAME}(?:没有[^，。；]+，倒是)?(?:替|帮|代){re.escape(person)}"
            r"(?:还清|偿还|还)了?[^，。；]{0,12}(?:款|债|钱)",
            line,
        ):
            paths.append((first, second))
    return unique(paths)


def named_roles(term, q, quotes):
    """An introduction may name two roles whose actions appear much later."""
    division = re.search("如何分工|怎么分工|分别负责什么|各自负责什么", q)
    choice = re.search(rf"[“「]?([他她])[”」]?(?:叫|是)({NAME})还是({NAME})$", q)
    if not (division or choice):
        return None
    paths = []
    for intro, line in quotes.items():
        names = SIBLINGS.findall(line)
        if not certain(line) or len(names) != 2 or len(set(dict(names).values())) != 2:
            continue
        (left, a), (right, b) = names
        if division and (not term or term not in line or term not in q):
            continue
        if choice and {a, b} != {choice[2], choice[3]}:
            continue
        for action, fact in quotes.items():
            if action < intro or not certain(fact):
                continue
            if division:
                if all(
                    re.search(rf"(?:^|[，。；]){n}(?:负责|负责的是|专管|分管)\w+", fact)
                    for n in (a, b)
                ) and not re.search("不负责|没有|没能", fact):
                    paths.append((intro, action))
            else:
                # Bind the pronoun to an explicitly contrasted, gendered pair.
                referent = {"她": ("妹妹", "姐姐"), "他": ("弟弟", "哥哥")}[choice[1]]
                required = q[: choice.start()].removesuffix("的").replace("没有", "没")
                if (
                    sum(r in referent for r in (left, right)) == 1
                    and left in fact
                    and right in fact
                    and choice[1] in fact
                    and len(required) >= 3
                    and required[-3:] in fact.replace("没有", "没")
                ):
                    paths.append((intro, action))
    return unique(paths)


def reference(q, quotes, text):
    match = PRONOUN.search(q)
    if not match:
        return None
    pronoun = match[1]
    if pronoun.startswith("它"):
        return object_reference(q, pronoun, quotes, text)
    # Relative clauses such as “拿出包裹的她是谁”. Require the described
    # action, including its polarity, and a unique local subject.
    if not re.search(r"的[“「]?" + pronoun + r"[”」]?是", q):
        return None
    event = re.split(r"的[“「]?" + pronoun, q)[0].removeprefix("那个")
    if len(event) < 2:
        return []
    paths = []
    for span, line in quotes.items():
        if not certain(line) or pronoun not in line:
            continue
        simplified = re.sub("没有", "没", line)
        cue = event.replace("没有", "没")
        if ("没" in cue) != ("没" in simplified):
            continue
        if cue not in simplified and not (
            len(cue) >= 4
            and re.search(re.escape(cue[:2]) + r"[^。；]{0,24}" + re.escape(cue[-2:]), simplified)
        ):
            continue
        call = re.search(rf"({NAME})(?:喊|叫|唤)了?一?声?({ROLE})[，。]{pronoun}", line)
        if call:
            for source, owner, role, _ in roles(quotes):
                if owner == call[1] and role == call[2]:
                    paths.append((source, span))
        elif re.match(
            rf"{NAME}(?:没|把|将|正|先|又|从|在)[^，。；]{{1,36}}[，。]{pronoun}", simplified
        ) and not re.search(r"[和与跟].{1,5}(?:一起|同时)|另一[位个人]", simplified):
            paths.append((span,))
    return unique(paths)


def nickname(term, q, quotes):
    """Use a named role or nickname as a bridge, not a free association."""
    named = re.fullmatch(
        rf"({NAME})(?:称为|叫作|叫)([\w·]{{2,6}})的(?:那位|那个)?({NAME})全名(?:叫什么|是什么)", q
    )
    if named:
        who, alias, job = named.groups()
        bind = re.compile(
            rf"(?:管|称|叫)[\w·]{{0,6}}{job}(?:也)?(?:叫|作|为){alias}(?=[，。；！]|$)"
        )
        full = re.compile(rf"{job}(?:的)?全名(?:叫|是|为)?{NAME}(?=[，。；！]|$)")
        definitions = [
            s for s, line in quotes.items() if certain(line) and who in line and bind.search(line)
        ]
        names = [s for s, line in quotes.items() if certain(line) and full.search(line)]
        return unique((a, b) for a in definitions for b in names if a <= b)

    career = re.fullmatch(
        rf"(\w{{2,8}})的{re.escape(term)}是(?:哪位\w*?|谁)[，,](?:负责|做)什么(?:工作)?", q
    )
    duration = re.fullmatch(
        rf"从{re.escape(term)}(\w{{2,6}})到(?:本人|他|她)(\w{{2,6}})(?:相隔|间隔|隔了)多久", q
    )
    if not term or not (career or duration):
        return None
    identity = re.compile(
        rf"(?:^|[，。；])({NAME})是[\w·]{{2,8}}，[^，。；]{{0,10}}(?:管|称|叫)[他她](?:叫|作|为)?{re.escape(term)}(?=[，。；！]|$)"
    )
    people = [
        (s, m[1]) for s, line in quotes.items() if certain(line) and (m := identity.search(line))
    ]
    if len(people) != 1:
        return []
    origin, actor = people[0]
    actions = []
    # A modifier can separate an action from its object, e.g. 发出一份电报.
    for cue, subject in [(career[1] if career else duration[1], term)] + (
        [(duration[2], actor)] if duration else []
    ):
        pattern = re.compile(
            rf"(?:^|[，。；]){re.escape(subject)}[^，。；]{{0,12}}{cue[0]}[\w·]{{0,5}}{cue[1:]}"
        )
        hits = [
            s
            for s, line in quotes.items()
            if certain(line)
            and not re.search("没|不曾|拒绝", line)
            and pattern.search(line)
            and (career or TIME.search(line))
        ]
        if len(hits) != 1:
            return []
        actions.extend(hits)
    if duration and actions[0] >= actions[1]:
        return []
    return sorted({origin, *actions})


def borrowed_name(term, q, quotes):
    if not term or not re.search("网名|笔名|别名|化名", q) or not re.search("署名|落款", q):
        return None
    if not re.search("分别|各自|到底|究竟", q):
        return None
    alias = re.escape(term)
    declaration = re.compile(rf"(?:用|叫|是)[‘“「]?{alias}[’”」]?(?:这个名字|的名字|[，。；！])")
    signature = re.compile(rf"(?:署名|落款)(?:也|却)?(?:是|为){alias}(?=[，。；！]|$)")
    paths = []
    for owner, line in quotes.items():
        if label(line) != "SELF_REPORT" or not declaration.search(line):
            continue
        for signed, fact in quotes.items():
            if not signature.search(fact) or not certain(fact):
                continue
            for author, detail in quotes.items():
                if not certain(detail) or not re.search(
                    r"(?:署名|落款).{0,8}(?:借用|冒用)", detail
                ):
                    continue
                match = re.search(
                    r"(?:投递|投寄|递交|送交|提交|寄出)(\w{2,8}?)的人是[\w·]{2,8}", detail
                )
                if match and match[1] in fact and signed <= author:
                    paths.append((owner, signed, author))
    return unique(paths)


def role_identity(term, q, quotes):
    """Resolve e.g. a relative of someone known only by occupation in the question."""
    relation = re.fullmatch(rf"({NAME})是({NAME})的(?:哪位|什么|哪一个)(?:亲属|亲戚)", q)
    if not relation:
        return None
    person, job = relation.groups()
    if term not in (person, job):
        return []
    paths = []
    for kin, owner, role, name in roles(quotes):
        if name != person or role not in FAMILY:
            continue
        if owner == job:
            paths.append((kin,))
        else:
            for span, line in quotes.items():
                if certain(line) and not DENY.search(line) and job + owner in line:
                    paths.append((span, kin))
    return unique(paths)
