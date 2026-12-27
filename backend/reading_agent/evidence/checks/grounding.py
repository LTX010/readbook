"""Verify short, explicit links before applying single-sentence filters."""

import re
from itertools import pairwise

from ...language import DENY, VERBS, label
from .comparison import TIME
from .joins import TRANSFER, normalize_item
from .references import (
    NAME,
    ROLE,
    SIBLINGS,
    borrowed_name,
    certain,
    named_roles,
    nickname,
    reference,
    related_event,
    role_identity,
    role_terms,
    roles,
    touching,
    unique,
)

OFFSET = re.compile(
    r"(?:半|[一二三四五六七八九十两\d]+)(?:个)?(?:钟头|小时|分钟|刻钟)(?:之)?[前后]"
)
WEEKDAY = re.compile(r"(?:星期|周|礼拜)[一二三四五六日天]")


def explicit_relation(question):
    """Match both endpoints and the verb when word order obscures a literal relation."""
    q = question.strip().rstrip("？?")
    teacher = re.fullmatch(rf"({NAME})拜谁为师", q)
    received = re.fullmatch(
        rf"(?:哪位|哪个)({NAME})从({NAME})(?:手上|手中|那里)(?:接过|拿到|收到)了?([\w·]{{1,12}})", q
    )
    sent = re.fullmatch(rf"谁(寄|送|递|交)(?:东西|物品)给({NAME})[，,]\1的是什么", q)
    if not (teacher or received or sent):
        return None

    def matches(line):
        if not certain(line) or DENY.search(line):
            return False
        if teacher:
            return any(
                owner == teacher[1] and role in {"老师", "师父", "师傅"}
                for owner, role, _ in role_terms(line)
            ) or bool(re.search(rf"(?:^|[，。；]){teacher[1]}拜{NAME}为师(?=[，。；！]|$)", line))
        for edge in TRANSFER.finditer(line):
            actor, item, recipient = edge.groups()
            if received:
                job, sender, goods = received.groups()
                if (
                    actor == sender
                    and normalize_item(item) == goods
                    and recipient.startswith(job)
                    and len(recipient) > len(job)
                ):
                    return True
            else:
                verb = edge.string[edge.end("item") : edge.start("recipient")].removesuffix("了")
                if (
                    verb == sent[1] + "给"
                    and recipient.endswith(sent[2])
                    and not re.search("什么|东西|物品", item)
                ):
                    return True
        return False

    # Pass just the literal endpoints to the index. The predicate still
    # checks their roles and direction within a single affirmative sentence.
    if teacher:
        return [teacher[1]], matches
    if received:
        return list(received.groups()), matches
    return [sent[1] + "给", sent[2]], matches


def relative_clock(term, q, quotes, text):
    if not re.search("几点|什么时间|什么时刻", q) or not re.search("推算|推断|算出", q):
        return None
    if not term:
        return []
    paths = []
    for first, base in quotes.items():
        if not certain(base) or len(TIME.findall(base)) != 1:
            continue
        for second, event in quotes.items():
            if not touching(text, first, second) or not certain(event) or term not in event:
                continue
            if OFFSET.match(event) and any(
                word in event for word in re.findall(r"(?=(\w\w))", q.replace(term, " "))
            ):
                paths.append((first, second))
    return unique(paths)


def changed_schedule(term, q, quotes):
    if not re.search("改期|改时间|调整前后|变更前后", q) or "前后" not in q:
        return None
    paths = []
    for first, old in quotes.items():
        day = WEEKDAY.search(old)
        if not term or term not in old or not day or not TIME.search(old) or not certain(old):
            continue
        for second, new in quotes.items():
            if first >= second or term not in new or not certain(new):
                continue
            change = re.search(
                r"从" + day[0] + r"(?:改|挪|调|推迟)(?:到|至)了?" + WEEKDAY.pattern, new
            )
            if change and (TIME.search(new) or re.search("钟点照旧|时刻不变|时间不变", new)):
                paths.append((first, second))
    return unique(paths)


COLOR = re.compile(
    r"(?:是|呈|为|涂成|漆成|颜色是|颜色为|呈现出)(?:深|浅|淡|暗|亮)?[红橙黄绿青蓝紫白黑灰粉棕褐金银]色"
)
# 在 can introduce a time or an event. A number alone is not temporal (e.g. 三楼).
WHEN = (
    rf"(?:{TIME.pattern}|{WEEKDAY.pattern}|"
    r"第?[零〇一二两三四五六七八九十百千\d]+(?:个)?(?:年|月|周|天|日|小时|分钟|秒)|"
    r"[昨今明前后当那这][天日夜晚年]|[上中下]午|午[前后]|早上|傍晚|晚上|凌晨|"
    r"清晨|黄昏|当时|最近|不久|[上本下](?:周|个月)|"
    r"[\w·]{1,12}(?:的时候|时(?!间|钟)|之[前后]|以[前后]|期间))"
)
WHERE = re.compile(
    r"(?:现在|目前|被|就|还)?(?:位于|置于|(?:放|藏|锁|存|摆|摆放|存放|搁|装)(?:在|进|入|到)|在)"
    rf"(?!了?(?:某处|未知|哪|何处|{WHEN}))了?[\w·]{{2,24}}"
)
INSIDE = re.compile(r"(?:里面?|内|中)(?:放着|装着|藏着|只有|有)[\w·]{1,24}")


def item_properties(term, q, quotes, text):
    """Verify separate attributes of one object. 'It' must be adjacent to its referent."""
    if not term or not q.startswith(term):
        return None
    requested = re.split("[，,；;]", q[len(term) :])
    fields = []
    for clause in requested:
        if re.fullmatch(r"(?:的)?(?:颜色是什么|是什么颜色|什么颜色)", clause):
            fields.append(COLOR)
        elif re.fullmatch(r"(?:又|现在)?(?:放|藏|存|摆|搁)?(?:在)?(?:哪[里儿]|何处)", clause):
            fields.append(WHERE)
        elif re.fullmatch(r"(?:里面?|内|中)(?:装|放|藏)?(?:着|了|有)?(?:什么|哪些东西)", clause):
            fields.append(INSIDE)
        else:
            return None
    if not 1 <= len(fields) <= 2:
        return None
    results = []
    noun = re.escape(term)
    referent = re.compile(
        rf"(?:^(?:这|那|这是一|那是一)?[只个把件张本台]?{noun}|"
        rf"(?:拿出|取出|发现|找到|捡到)了?(?:一[只个把件张本台])?{noun})"
    )
    for field in fields:
        paths = []
        for span, line in quotes.items():
            if not certain(line) or DENY.search(line):
                continue
            if re.search(
                rf"(?:^|[，。；]|[把将])(?:这|那)?[只个把件张本台]?{noun}(?:的)?{field.pattern}",
                line,
            ):
                paths.append((span,))
            if not re.match(rf"^它(?:的)?{field.pattern}", line):
                continue
            for other, intro in quotes.items():
                if not touching(text, other, span) or not certain(intro) or DENY.search(intro):
                    continue
                match = referent.search(intro)
                if match and (
                    not intro[match.end() :].strip("。！")
                    or COLOR.fullmatch(intro[match.end() :].rstrip("的。！"))
                ):
                    paths.append((other, span))
        chosen = unique(paths)
        if not chosen:
            return []
        results.extend(chosen)
    return sorted(set(results)) if len(set(results)) <= 3 else []


def container_details(term, q, quotes):
    if not re.search(r"(?:画|写|刻)了?什么.*(?:装|放|里面|里边|内部)", q):
        return None
    verb = re.search(r"(画|写|刻)了?什么", q)[1]
    paths = []
    for first, line in quotes.items():
        if not term or term not in line or not certain(line):
            continue
        if not re.search(verb + r"(?:着|有|了)\w+", line):
            continue
        for second, inside in quotes.items():
            if certain(inside) and re.search(
                re.escape(term) + r"(?:里面?|内|中)(?:没有[^，。]+，只有|装着|放着|有|藏着)\w+",
                inside,
            ):
                paths.append((first, second))
    return unique(paths)


def indirect_time(term, q, quotes):
    """Join the speaker's own date reference to the record measuring that interval."""
    named = re.search(r"(?:承认|自述|亲口说)的([\w·]{2,6}?)是?在([\w·]{2,10}?)(前|后)多久", q)
    if not named or not term:
        return None
    subject, other, when = named.groups()
    topic = subject.removesuffix("声")
    direction = "早" if when == "前" else "晚"
    pattern = re.compile(
        rf"{re.escape(term)}比{other}{direction}了?[零〇一二两三四五六七八九十百\d]+(?:个)?(?:天|日|小时|分钟|月|年)"
    )
    return unique(
        (s, t)
        for s, claim in quotes.items()
        if label(claim) == "SELF_REPORT"
        and topic in claim
        and term in claim
        and re.search(r"(?:那[天晚日]|当天|的时候)", claim)
        and not re.search(r"没|并非|不是|[?？]", claim)
        for t, record in quotes.items()
        if certain(record) and pattern.search(record)
    )


def referred_object(q, quotes):
    """Check the role, the discovery and the corresponding second attribute."""
    request = re.fullmatch(
        rf"({NAME})的({ROLE})从([\w·]{{2,8}})(?:里|中|内)(?:发现|找到|拿出)了?什么[，,]"
        r"([\w·]{2,8}?)(背面|正面|里面|上面|下方)还?有什么",
        q,
    )
    if not request:
        return None
    owner, role, container, item, face = request.groups()
    definitions = [(s, who) for s, p, r, who in roles(quotes) if p == owner and r == role]
    if len(definitions) != 1:
        return []
    first, actor = definitions[0]
    box = container.removesuffix("子")
    discovery = re.compile(
        rf"{actor}[^。；]{{0,16}}{box}[^。；]{{0,16}}(?:发现|找到|拿出|挑出|抽出|取出)[^。；]{{0,24}}{item}"
    )
    mark = re.compile(rf"{item}{face}还?(?:印着|写着|贴着|画着|刻着|藏着|有)\w+")
    return unique(
        (first, second, third)
        for second, fact in quotes.items()
        if certain(fact)
        and first <= second
        and not re.search("没|不曾", fact)
        and discovery.search(fact)
        for third, other in quotes.items()
        if certain(other) and second <= third and mark.search(other)
    )


def different_accounts(term, q, quotes):
    """Preserve both sources only when each makes the requested type of statement."""
    different = re.fullmatch(
        rf"({NAME})(?:的)?(?:猜测|推测|猜想)[和与跟]({NAME})实际(放|藏|存|锁)([\w·]{{1,8}})的(?:地点|位置)分别是(?:哪儿|哪里|何处)",
        q,
    )
    if different:
        author, actor, action, item = different.groups()
        guess = re.compile(
            rf"{author}(?:猜测|认为|推测|猜想)[^。；]{{0,16}}{item}[^。；]{{0,6}}在\w+"
        )
        fact = re.compile(rf"{actor}[把将]{item}{action}(?:进|入|在|到)了?\w+")
        return unique(
            (a, b)
            for a, x in quotes.items()
            if guess.search(x) and not re.search("没|不知|[？?]", x)
            for b, y in quotes.items()
            if certain(y) and fact.search(y)
        )
    if re.search(r"(?:猜测|传闻|说法|推测).*(?:和|与|跟).*(?:印证|相符|一致|分别)", q):
        # A lone rumour or an unrelated co-mention cannot settle a comparison.
        return []
    return None


def beneficiaries(term, q, quotes):
    """A count and a group label do not identify the people in a distribution."""
    if not re.search(r"(?:分给|发给|归|分到)(?:了|哪)?(?:哪两位|哪两人|哪两个人|哪几位|哪些人)", q):
        return None
    paths = []
    for award, line in quotes.items():
        if not term or term not in line or not certain(line):
            continue
        group = re.search(
            rf"{re.escape(term)}(?:会|将|要)?(?:分给|发给|归)了?两(?:位|个|名)({NAME})(?=[，。；！]|$)",
            line,
        )
        if not group:
            continue
        for intro, fact in quotes.items():
            members = re.search(
                rf"两(?:个|名|位){group[1]}(?:分别)?(?:是|为)([\w·]{{2,10}})[和与、]([\w·]{{2,10}})(?=[，。；！]|$)",
                fact,
            )
            if members and certain(fact) and members[1] != members[2]:
                paths.append((intro, award))
    return unique(paths)


def versions(term, q, quotes):
    """Distinguish an attributed claim about a copy from the original's location."""
    if not re.search("哪一?版|哪一?份", q) or not re.search("传闻|听说|据说", q):
        return None
    item = re.escape(term)
    destination = re.search(r"(?:送到|交到|寄到|送往)(\w{2,8}?)的", q)
    location = re.match(rf"({NAME})[把将](\w{{1,10}}?)(压|藏|放|锁|存)(?:在|到|进)?哪", q)
    if not (term and destination and location and term.endswith(location[2])):
        return []
    person, short, action = location.groups()
    return unique(
        (a, b)
        for a, original in quotes.items()
        if certain(original)
        and original.startswith(person)
        and term in original
        and re.search(rf"[把将](?:{item}|{short}){action}(?:到|在|进|入)了?\w+", original)
        for b, copy in quotes.items()
        if label(copy) == "REPORTED"
        and re.search(
            rf"{item}的?(?:复印件|副本|原件|抄本|原稿|复制品)(?:送去|送到|寄到|送往|交到)了?{destination[1]}",
            copy,
        )
    )


def role_handoff(q, quotes):
    """Bind a labeled person's earlier action to a later delivery by the same person."""
    match = re.search(
        rf"({ROLE})(\w{{1,3}}?)过什么[，,](?:之后|接着|后来|随后)(\w{{2,10}}?)到了?哪位({NAME})手中",
        q,
    )
    if not match:
        return None
    role, verb, item, title = match.groups()
    definitions = [
        (s, person)
        for s, line in quotes.items()
        if certain(line)
        for name, person in SIBLINGS.findall(line)
        if name == role
    ]
    if len(definitions) != 1:
        return []
    first, actor = definitions[0]
    paths = []
    for second, line in quotes.items():
        if not certain(line) or re.search("没|未|不曾", line) or first > second:
            continue
        if not re.search(rf"{actor}[^。；，]{{0,8}}{item}[^。；，]{{0,10}}{verb}\w+", line):
            continue
        for third, fact in quotes.items():
            if third <= second or not certain(fact):
                continue
            for edge in TRANSFER.finditer(fact):
                if (
                    edge["actor"] == actor
                    and edge["item"] == item
                    and edge["recipient"].startswith(title)
                ):
                    paths.append((first, second, third))
    return unique(paths)


def indirect_transfer(q, quotes):
    """Connect a giver identified by a relationship or a recipient identified by an item."""
    giver = re.fullmatch(
        rf"({NAME})(?:过去|以前)?的({ROLE})[把将]([\w·]{{1,12}}?)({VERBS['GIVE']}|给)了?谁", q
    )
    recipient = re.fullmatch(
        rf"([\w·]{{1,12}})的(?:收件人|接收人|接手人)(?:又|后来)?(?:给|向)({NAME})(\w{{1,3}}?)了?什么",
        q,
    )
    if not giver and not recipient:
        return None
    item = giver[3] if giver else recipient[1]
    edges = [
        (span, transfer)
        for span, line in quotes.items()
        if certain(line) and not DENY.search(line)
        for transfer in TRANSFER.finditer(line)
        if normalize_item(transfer["item"]) == item
    ]
    if giver:
        owner, role, _, verb = giver.groups()
        people = [(span, name) for span, p, r, name in roles(quotes) if p == owner and r == role]
        if role in ("老师", "师父", "师傅"):
            for span, line in quotes.items():
                teacher = re.search(rf"(?:^|[，。；])({NAME})(?:以前|曾经|曾)?教过?{owner}", line)
                if teacher and certain(line) and not DENY.search(teacher[0]):
                    people.append((span, teacher[1]))
        if len(people) != 1:
            return []
        source, name = people[0]
        return unique(
            (source, span)
            for span, m in edges
            if m["actor"] == name
            and (
                verb == "给"
                or m.string[m.end("item") : m.start("recipient")].removesuffix("了") == verb
            )
        )
    _, target, verb = recipient.groups()
    # A courier may forward the parcel. Only a single uninterrupted path
    # identifies the final recipient. Two unrelated deliveries are ambiguous.
    edges.sort(key=lambda pair: pair[0])
    if not edges or any(
        a == b or first["recipient"] != second["actor"]
        for (a, first), (b, second) in pairwise(edges)
    ):
        return []
    first, transfer = edges[-1]
    name = transfer["recipient"]
    return unique(
        (first, second)
        for second, line in quotes.items()
        if second > first
        and certain(line)
        and not DENY.search(line)
        and re.search(
            rf"(?:^|[，。；]){name}[^。；，]{{0,12}}(?:[给向]{target}{verb}了?\w+|"
            rf"{verb}了?\w+给{target}|[把将]\w{{1,12}}{verb}给了?{target})",
            line,
        )
    )


def bundle(term, question, quotes, text):
    """None means no applicable joint question. An empty path must not fall through."""
    q = question.strip().rstrip("？?")
    for result in (
        lambda: named_roles(term, q, quotes),
        lambda: reference(q, quotes, text),
        lambda: beneficiaries(term, q, quotes),
        lambda: borrowed_name(term, q, quotes),
        lambda: versions(term, q, quotes),
        lambda: role_handoff(q, quotes),
        lambda: indirect_transfer(q, quotes),
        lambda: role_identity(term, q, quotes),
        lambda: related_event(q, quotes),
        lambda: referred_object(q, quotes),
        lambda: indirect_time(term, q, quotes),
        lambda: nickname(term, q, quotes),
        lambda: different_accounts(term, q, quotes),
        lambda: relative_clock(term, q, quotes, text),
        lambda: changed_schedule(term, q, quotes),
        lambda: container_details(term, q, quotes),
        lambda: item_properties(term, q, quotes, text),
    ):
        path = result()
        if path is not None:
            return path
    return None
