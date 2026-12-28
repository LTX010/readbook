"""Check composable obligations on the observed pool before single-sentence scoring."""

import re

from ...language import DENY, VERBS, label
from . import claims, ownership, records, speech
from .discourse import Proof, name_reply, named, namesakes, reliable, stored_delivery, two_pronouns
from .joins import ALIAS, TRANSFER, alias_evidence, item_path, normalize_item
from .references import NAME, ambiguous_name, unique
from .support import statements


def sender(q, quotes):
    """Require the same object, recipient and specific transfer verb."""
    if incoming := re.fullmatch(rf"谁({VERBS['GIVE']})了?([\w·]{{3,20}})", q):
        # An unsegmented tail isn't necessarily a concatenation of two names.
        # Take over from the normal verifier only with a literal, attested split.
        paths = []
        recognized = False
        for span, line in quotes.items():
            for edge in TRANSFER.finditer(line):
                who = edge["recipient"]
                if not incoming[2].startswith(who):
                    continue
                recognized = True
                if (
                    reliable(line)
                    and named(edge["actor"])
                    and named(who)
                    and edge["actor"] != who
                    and normalize_item(edge["item"]) == normalize_item(incoming[2][len(who) :])
                    and line[edge.end("item") : edge.start("recipient")].removesuffix("了")
                    == incoming[1]
                ):
                    paths.append((span,))
        return unique(paths) if recognized else None
    m = re.fullmatch(rf"([\w·]{{1,12}}?)是?谁({VERBS['GIVE']})了?({NAME})的?", q)
    if not m:
        return None
    item, verb, who = m.groups()
    return unique(
        (span,)
        for span, line in quotes.items()
        if reliable(line)
        for edge in TRANSFER.finditer(line)
        if named(edge["actor"])
        and edge["actor"] != who
        and edge["recipient"] == who
        and normalize_item(edge["item"]) == normalize_item(item)
        and line[edge.end("item") : edge.start("recipient")].removesuffix("了") == verb
    )


def transfer_chain(q, quotes):
    """An unselected item may be the bridge when no actor was bound."""
    if re.match(
        rf"^{NAME}(?:交出|送出|寄出|递出|借出|转交|交还|取出|拿出|收到|接到|接过|拿到)(?:去|来)?的",
        q,
    ):
        return None  # A named sender is an extra constraint checked by the existing planner.
    q = re.sub(r"经过(?=[\w·]{2,6}的手)", "经", q)
    via = re.search(rf"经({NAME})的手", q)
    if via and re.search(
        r"从谁(?:那里|手上|手里|手中)(?:又|再|最后)?(?:转交|寄|递|送|传|流转|转|交)?到(?:了)?谁(?:那里|手上|手里|手中)",
        q,
    ):
        path = item_path(via[1], q, quotes)
        return path if path and all(reliable(quotes[s]) for s in path) else []
    m = re.fullmatch(r"([\w·]{1,12}?)经谁转交到(?:了)?([\w·]{2,8})手里", q)
    if not m:
        return None
    item, who = m.groups()
    linked = item_path(item, q, quotes)
    if not linked or not all(reliable(quotes[s]) for s in linked):
        return []
    return (
        linked
        if any(
            edge["recipient"] == who and normalize_item(edge["item"]) == item
            for edge in TRANSFER.finditer(quotes[linked[-1]])
        )
        else []
    )


def instructor(q, quotes):
    """Verify both participants and the requested activity, including any role."""
    m = re.fullmatch(rf"({NAME})(?:过去|以前|曾经|曾)?教过?(?:哪位|哪个|谁)([\w·]{{2,12}})", q)
    if not m:
        return None
    teacher, description = m.groups()
    lesson = re.compile(
        rf"(?:^|[，。；]){teacher}(?:过去|以前|曾经|曾)?教过?了?([\w·]{{2,16}})(?=[，。；！]|$)"
    )
    paths = []
    qualified = []
    for span, line in quotes.items():
        for fact in lesson.finditer(line):
            clause = re.split("[，。；]", line[fact.start() :].lstrip("，。；"), maxsplit=1)[0]
            if not reliable(clause) or re.search("谣言|误传|说法|假的|猜测|[?？]", line):
                continue
            for i in (0, *range(2, len(description) - 1)):
                role, activity = description[:i], description[i:]
                if not fact[1].endswith(activity):
                    continue
                student = fact[1][: -len(activity)]
                if role and named(student) and re.fullmatch(NAME, student) and role not in student:
                    qualified.append((span, student, role))
                if not student.startswith(role) or not re.fullmatch(NAME, student[len(role) :]):
                    continue
                if named(student) and student != teacher:
                    paths.append(Proof((span,)))
    # A competition identifies the pupil by the pair on the roster. Only
    # the teaching statement states the requested fact. Check the qualifier
    # against the visible roster to exclude other students of this teacher.
    for span, student, role in qualified:
        contest = role.removesuffix("对手")
        if role == contest or len(contest) < 2:
            continue
        for roster, line in quotes.items():
            pair = re.search(
                rf"{contest}(?:的)?两(?:位|名)[\w·]{{1,6}}(?:是|为)({NAME})[和与跟]({NAME})(?=[，。；！]|$)",
                line,
            )
            if pair and {pair[1], pair[2]} == {teacher, student} and reliable(line):
                paths.append(Proof((span,), (roster,)))
    return Proof.unique(paths)


def alias_usage(alias, prefix, line):
    """Bind the qualifier to this alias, as an agent or an explicit signature."""
    prefix = prefix.removesuffix("的")
    if len(prefix) < 2:
        return False
    signer = rf"{alias}(?:署名|签名|签字|落款)的{prefix}"
    if re.search(signer, line):
        return True
    if (
        prefix[0] in "给为在去到"
        and len(prefix) > 3
        and re.search(
            rf"(?:^|[，。；]){alias}(?:经常|曾经|曾|每[天周月年])?[给为在去到]{prefix[1:]}(?=[，。；！]|$)",
            line,
        )
    ):
        return True
    for n in (1, 2):
        verb, obj = prefix[:n], prefix[n:]
        if not obj:
            continue
        # A restrictive modifier may precede a longer, intact noun phrase.
        # In particular the predicate cannot be dropped just because both
        # sentences mention the same thing.
        modifier = (
            r"[^\W把将被让给替帮请问谁或对没不非说要]{0,3}"
            if len(obj) >= 3
            else r"(?:一[封件张个幅本份枚座面支条首段篇])?"
        )
        if re.search(
            rf"(?:^|[，。；]){alias}(?:曾经|曾|也)?{verb}了?{modifier}{obj}(?=[，。；！]|$)",
            line,
        ):
            return True
    return False


def implied_alias(q, quotes):
    """An alias is a usable key only if explicitly assigned and used in the question."""
    if not re.search("网名|署名|别名|笔名|化名|名字|原来叫什么", q) or re.search(
        "借用|冒用|分别|各自|同一|送给|交给|把|将", q
    ):
        return None
    paths = []
    recognized = False
    for first, line in quotes.items():
        if label(line) in {"REPORTED", "GUESS"} or DENY.search(line):
            continue
        aliases = [m[1] for m in ALIAS.finditer(line)]
        if label(line) == "SELF_REPORT":
            aliases.extend(re.findall(r"(?:叫|用|是)[‘“「]?([\w·]{2,8}?)[’”」]?这个名字", line))
            # Self-introductions sometimes put the name before the predicate.
            # Recover the longest literal label shared by the two clauses.
            for m in re.finditer(r"([\w·]{2,10})这个名字", q):
                shared = [
                    m[1][-n:] for n in range(2, len(m[1]) + 1) if m[1][-n:] + "这个名字" in line
                ]
                if shared:
                    aliases.append(shared[-1])
        for alias in aliases:
            if alias not in q or not named(alias):
                continue
            prefix = q.split(alias, 1)[0]
            if len(prefix) < 2:
                continue
            recognized = True
            path = alias_evidence(alias, q, quotes)
            if not path or first not in path or len(path) != 2:
                continue
            second = next(s for s in path if s != first)
            other = quotes[second]
            if not reliable(other) or alias not in other:
                continue
            if alias_usage(alias, prefix, other) and not re.search("借用|冒用|错认|无关", other):
                paths.append(path)
    return unique(paths) if recognized else None


HANDOVER = rf"(?:{VERBS['GIVE']}|卖给|捐给|租给|分给|留给|退给|转给)"
PLAN = r"(?:想要|打算|计划|准备|想|要|决定|拟|将要|将)"
TRANSFER_REPORT = re.compile(
    rf"(?:按照|根据|按|据)({NAME})(?:的?(?:说法|转述|描述|叙述|讲述|回忆|所说)|"
    rf"(?:转述|捎来|带来|提供|转达|带回|传来)的(?:消息|说法))[，,]?"
    rf"({NAME})({PLAN})?[把将]([\w·]{{1,12}}?)({HANDOVER}|给)了?谁"
)


def reported_transfer(q, quotes, text):
    ask = TRANSFER_REPORT.fullmatch(q)
    if not ask:
        return None
    speaker, actor, intention, item, verb = ask.groups()
    # A reported plan is evidence of intent only. An actual handoff
    # cannot supply a missing intention, or the converse.
    modal = PLAN if intention else ""
    qualifier = r"(?:[这那一][张枚个把封本件支辆幅套台]|[^\W和与或给把将另谁]{1,6}的)?"
    words = HANDOVER if verb == "给" else verb
    reports = re.compile(
        rf"(?:^|[。；，]|{speaker}{speech.ADVERB}{speech.SPEAK}[，：:]?)"
        rf"(?:听说|据说|传言|有人说)?{actor}{modal}[把将]{qualifier}{item}{words}了?({NAME})(?=[，。；！]|$)"
    )
    return Proof.for_value(
        (m[1], account.proof())
        for account in speech.accounts(quotes, text, speaker, actor, speech.SPEAK)
        if not DENY.search(re.sub(PLAN, "", account.words) if intention else account.words)
        and label(account.words) != "GUESS"
        for m in reports.finditer(account.words)
        if not speech.unreliable_frame(account.words[: m.start()], speaker)
        if named(m[1]) and m[1] != actor
    )


def beneficiary_followup(q, quotes):
    """Bind a beneficiary and a yes/no follow-up to the same actor and event."""
    request = re.fullmatch(
        rf"({NAME})(给|为|替|帮|向)谁(\w{{1,4}}?)[过了](\w{{1,12}})[，,]"
        r"(\w{1,4}?)[了过](\w{1,12})吗",
        q,
    )
    if not request:
        return None
    actor, prep, action, item, follow, obj = request.groups()
    if not named(actor):
        return Proof(())
    first = re.compile(rf"{actor}{prep}({NAME}){action}[了过]?{item}")
    second = re.compile(
        rf"(?:却|但|还|也|随后|又)?(?:{actor})?(没(?:有)?|并未|未|不曾|从未)?{follow}[了过]?{obj}"
    )
    recipients, answers = set(), []
    for span, quote in quotes.items():
        for sentence in statements(quote):
            clauses = re.split("[，,]", sentence.rstrip("。！"), maxsplit=1)
            who = first.fullmatch(clauses[0])
            if not who or not reliable(clauses[0]):
                continue
            recipient = who[1]
            if (
                not named(recipient)
                or recipient == actor
                or re.search(".{2}[和与或].{2}|[将未要欲想拟]$", recipient)
            ):
                return Proof(())
            recipients.add(recipient)
            # Negation answers the second question. It cannot establish the
            # first act, or license substituting another speaker or object.
            if len(clauses) == 2 and (answer := second.fullmatch(clauses[1])):
                answers.append((bool(answer[1]), Proof((span,))))
    if len(recipients) != 1:
        return Proof(())
    recipient = recipients.pop()
    if any(ambiguous_name(name, line) for name in (actor, recipient) for line in quotes.values()):
        return Proof(())
    return Proof.for_value(answers)


def assess(question, quotes, text) -> Proof | None:
    """Delegate unknown requests. An empty proof vetoes weaker keyword matches."""
    q = question.strip().rstrip("？?")
    for rule in (
        lambda: namesakes(q, quotes),
        lambda: records.source_times(q, quotes),
        lambda: records.scheduled_interval(q, quotes, text),
        lambda: claims.titled_quantity(q, quotes, text),
        lambda: claims.duration(q, quotes, text),
        lambda: ownership.assess(q, quotes, text),
        lambda: claims.attributed_count(q, quotes, text),
        lambda: claims.attributed_history(q, quotes),
        lambda: claims.belief_and_contents(q, quotes, text),
        lambda: claims.provenance(q, quotes),
        lambda: claims.reported_age(q, quotes),
        lambda: claims.corroboration(q, quotes, text),
        lambda: claims.paired_counts(q, quotes, text),
        lambda: name_reply(q, quotes, text),
        lambda: two_pronouns(q, quotes, text),
        lambda: stored_delivery(q, quotes),
        lambda: implied_alias(q, quotes),
        lambda: reported_transfer(q, quotes, text),
        lambda: beneficiary_followup(q, quotes),
        lambda: sender(q, quotes),
        lambda: transfer_chain(q, quotes),
        lambda: instructor(q, quotes),
    ):
        proof = rule()
        if proof is not None:
            return proof if isinstance(proof, Proof) else Proof(tuple(proof))
    return None
