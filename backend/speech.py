"""Attribute an observed statement to one speaker, optionally via the previous turn."""

import re
from dataclasses import dataclass
from itertools import pairwise

from .discourse import Proof, Span
from .evidence import statements
from .references import touching

SAY = r"(?:说道|答道|问道|讲道|说(?!服|动|不定)|道|表示|称|提到|回答|解释|转述|回忆)"
SPEAK = rf"(?:{SAY}|听说|听闻|告诉\w{{2,5}})"
ADVERB = r"(?:低声|轻声|沉声|曾经|曾|后来|随后|回答|解释|承认|补充|笑着|小声|缓缓|接着|继续|笑|轻笑|喃喃|淡淡|叹息|答)?"
TURN = re.compile(r"[“「]([^“”「」]{1,480})[”」]")
PROMPT = r"(?:能否|可否|能不能|请|能|可以|能不能请)(?:你|您)?(?:说说|讲讲|说一下|解释|介绍|告诉|回答|说|讲)"
SWITCH = re.compile(
    r"另[一有]|改口|换人|代[他她]回答|打断|抢答|插话|转向|望向|问道|不曾|否认|拒绝|没有|并未|未曾|并非"
)
RETRACTION = re.compile(
    r"(?:这句|那句|这话|这(?:种|个)说法|这个消息|上述说法|这并不)"
    r"[^。！；]{0,8}(?:错|假|误|不实|谣言|不属实|不是真|不可信|不准确)|这并不真实"
)
CONDITIONAL = re.compile(
    r"计划|打算|想要|预计|假如|如果|假设|倘若|(?:^|[，,])要是|听闻|传闻|传言|谣言|据说|听说|据传|"
    r"据称|不相信|不认为|否认|不同意|并不确定|无法证实|没有证据|说服|说动"
)
SPECULATION = re.compile(r"可能|大概|或许|也许|推测|怀疑|猜|估计|猜想|说不定")


def unreliable_frame(prefix, speaker=None, *, allow_guess=False):
    """Check the immediate introduction, including a clause before the comma."""
    sentence = re.split("[。；！？]", prefix)[-1]
    frame = "，".join(re.split("[，,]", sentence)[-2:]).strip("，,：: ")
    if speaker:
        frame = re.sub(rf"^{speaker}{ADVERB}{SAY}[，,：:]?", "", frame)
    # A named quotation may itself report another person's account.
    return bool(
        CONDITIONAL.search(frame)
        or (not allow_guess and SPECULATION.search(frame))
        or re.search(r"(?:说|说道|告诉我|转告我|转述|表示|声称|称|解释|答道|问道)$", frame)
    )


# A form of address doesn't identify a person by itself. A narrator may
# describe the same participant by appearance while characters use a title.
COURTESY = r"先生|女士|师傅|老师|老板|前辈|阁下|老爷|小姐|大哥|大姐"
ADDRESS_FORMS = (
    (
        r"老人|老者|老翁|老叟|老汉|长者",
        COURTESY
        + r"|老(?:先生|伯伯?|人家?|者|翁|汉|丈|大爷|爷爷|爷子|头儿?|前辈|哥|兄|叔)|大爷|长者",
    ),
    (r"青年|年轻人|中年人|男子|女子|青年人", COURTESY),
    (r"医生|大夫|医师", r"医生|大夫|医师"),
    (r"教师|老师|教员", r"老师|教师|教员"),
    (r"店员|售货员|营业员", r"店员|售货员|营业员"),
)


@dataclass(frozen=True)
class Account:
    span: Span
    words: str
    context: tuple[Span, ...] = ()
    prompt: str = ""

    def proof(self, *extra):
        if self.prompt:
            # An elliptical answer would be unintelligible on its own.
            return Proof((*self.context, self.span), extra)
        return Proof((self.span,), (*self.context, *extra))


def source_clauses(line, speaker, verbs=SPEAK):
    """A direct speaker must be attached to their own words."""
    speech = rf"{re.escape(speaker)}{ADVERB}{verbs}"
    for turn in TURN.finditer(line):
        before, after = line[: turn.start()], line[turn.end() :]
        if re.search(rf"(?:^|[，。；！]){speech}[：，,:]?$", before) or re.match(
            rf"^[，,]?{speech}(?=[，。！；]|$)", after
        ):
            yield turn[1]
    for sentence in statements(line):
        if not re.search("[“「”」]", sentence) and re.match(rf"^{speech}", sentence):
            yield sentence


def delayed_speaker(prefix, speaker):
    """A speaker can pause or move before the attribution verb."""
    prelude = re.split(r"[。；！？”」]", prefix)[-1]
    if SWITCH.search(prelude):
        return False
    subject_clause = prelude.rsplit(speaker, 1)[-1]
    # Do not jump a change of agent between a named action and "said".
    if re.search(
        "走[来过]|上前|看向|走到|来到|跑[来过]|接话|推门|插嘴|转身离开|[和与、]|招呼|听见",
        subject_clause,
    ):
        return False
    return bool(
        re.search(
            rf"(?:^|[，,]){speaker}(?:才|方才|随后|接着|缓缓|停|想|沉吟|沉默|顿|点|摇|叹|笑|低头|抬头)"
            r"[^，,。！？：；“”]{0,24}"
            # One more action may have the same implicit subject. Do not
            # absorb an arbitrary clause such as another person nodding.
            r"(?:[，,](?:[^\W他她]{1,4}[的地]|[再还又仍]|随后|缓缓|继续|接着)?"
            r"(?:注视|凝视|盯着|望着|看着|打量|环顾|看了)[^，,。！？：；“”]{0,12})?"
            rf"[，,]{ADVERB}{SAY}[：，,:]?$",
            prelude,
        )
    )


def elaboration(previous, turns, speaker, topic):
    """The second turn can ask the first speaker to expand on their question."""
    if len(turns) != 2:
        return False
    first, second = turns
    return (
        topic in first[1]
        and first[1].endswith(("？", "?"))
        and not previous[first.end() : second.start()].strip()
        and re.search(rf"(?:^|[，,]){speaker}[，,]?{PROMPT}", second[1])
    )


def asked(previous, speaker, topic):
    """Accept an explicit addressee, never a name merely mentioned in a question."""
    turns = list(TURN.finditer(previous))
    if not turns or topic not in previous:
        return False
    last = turns[-1]
    words = last[1]
    if not words.endswith(("？", "?")) or re.search("谁来|请谁|你们|诸位|大家|各位|还是|、", words):
        return False
    before = previous[: last.start()]
    after = previous[last.end() :]
    # The topic cannot come from an incidental narrative aside. The only
    # exception is a request for elaboration on the immediately preceding turn.
    continuation = elaboration(previous, turns, speaker, topic)
    if topic not in words and not continuation:
        return False
    # A vocative cannot override a different addressee in the narrator's tag.
    target = r"(?:向|对)([\w·]{2,6}?)(?:提问|发问|问道|问)"
    directed = re.search(target + r"[：,:，]?$", before) or re.search(target, after)
    if (
        directed
        and directed[1] != speaker
        and not re.search(rf"(?:向|对){speaker}(?:提问|发问|问)", directed[0])
    ):
        return False
    if (
        after
        and not re.fullmatch(
            rf"[，,]?[\w·]{{0,5}}?(?:(?:向|对){speaker})?{ADVERB}(?:问道|问|询问)[。！]?", after
        )
        and (not continuation or SWITCH.search(after) or "问" in after)
    ):
        return False
    addressed = re.search(rf"(?:^|[，,。！]){speaker}(?:[，,]|{PROMPT})", words)
    if addressed and not continuation:
        # A list of two vocatives followed by a bare reply has no unique speaker.
        left, right = words[: addressed.start()], words[addressed.end() :]
        if (
            (re.fullmatch(r"[\w·]{2,5}", left) and not left.startswith(("请", "你好", "您好")))
            or re.match(r"[\w·]{2,5}[，,]", right)
            and not right.startswith((topic, "请", "你", "您"))
        ):
            return False
    named = re.search(rf"(?:(?:向|对){speaker}(?:提问|问道|问)|问{speaker})[：,:，]?$", before)
    return bool(addressed or named or re.match(rf"[^。；]{{0,8}}向{speaker}问", after))


def reply(previous, line, speaker, topic):
    """Carry the speaker through a turn only with a unique, local discourse link."""
    turns = list(TURN.finditer(line))
    if len(turns) != 1 or SWITCH.search(line):
        return None
    turn = turns[0]
    lead, tail = line[: turn.start()], line[turn.end() :].rstrip("。！")
    if lead and tail or "？" in turn[1] or "?" in turn[1]:
        return None
    attribution = (lead or tail).strip("，:：,")
    if asked(previous, speaker, topic):
        if not attribution or re.fullmatch(rf"[他她](?:接着|继续)?{ADVERB}{SAY}", attribution):
            return turn[1]
        # An honorific alone cannot resolve a person. Require the very same
        # descriptor in the preceding speaker tag and the reply.
        prior_turns = list(TURN.finditer(previous))
        if not elaboration(previous, prior_turns, speaker, topic):
            return None
        for roles, addresses in ADDRESS_FORMS:
            title = re.match(roles, attribution)
            if not title or not re.fullmatch(addresses, speaker):
                continue
            owner = title[0]
            prior = previous[: prior_turns[0].start()]
            if (
                re.search(rf"{owner}[^。；！？]{{0,22}}{SAY}[，：,:]?$", prior)
                and re.fullmatch(rf"{owner}[^。；！？]{{0,24}}{SAY}", attribution)
                and not re.search("两位|两名|另一个|另一位|一旁的", prior + attribution)
            ):
                return turn[1]
    elif (
        topic in turn[1]
        and re.fullmatch(rf"[他她](?:接着|继续|又|随后){ADVERB}{SAY}", attribution)
        and len(list(TURN.finditer(previous))) == 1
        and re.fullmatch(
            rf"(?:[，,]?{speaker}{ADVERB}{SAY})?[。！]?", previous[TURN.search(previous).end() :]
        )
        and any(topic in content for content in source_clauses(previous, speaker, SAY))
    ):
        return turn[1]
    return None


def short_reply_prompt(previous, line, speaker, topic, verbs):
    """An explicit speaker tag still needs a question to interpret a bare reply."""
    direct = rf"{speaker}{ADVERB}{verbs}"
    if not re.fullmatch(
        rf"(?:{direct}[：，,:]?{TURN.pattern}|{TURN.pattern}[，,]?{direct}[。！]?)", line
    ):
        return ""
    if asked(previous, speaker, topic):
        return list(TURN.finditer(previous))[-1][1]
    # Without a vocative, require a standalone question about this exact
    # subject. Only the explicit speaker of the next line may answer it.
    if (
        (turn := TURN.fullmatch(previous))
        and turn[1].startswith(topic)
        and turn[1].endswith(("？", "?"))
    ):
        return turn[1]
    return ""


def accounts(quotes, text, speaker, topic, verbs=SAY, *, elliptical=False):
    """No text outside the observed records can establish an attribution."""
    adjacent = {b: a for a, b in pairwise(sorted(quotes)) if touching(text, a, b)}
    for span, line in quotes.items():
        if (topic not in line and not elliptical) or RETRACTION.search(line):
            continue
        # Respect the searcher's exception for a dropped closing quote. A
        # cursor ending in an ellipsis is not proof that the paragraph ended.
        if (
            re.search(r"[。！.!]…+$", line)
            and text[span[1] : span[1] + 1] == "\n"
            and line.count("“") == 1
            and "”" not in line
        ):
            line += "”"
        explicit = list(source_clauses(line, speaker, verbs))
        if explicit:
            for words in explicit:
                if topic in words:
                    yield Account(span, words)
                elif elliptical and span in adjacent:
                    before = adjacent[span]
                    prompt = short_reply_prompt(quotes[before], line, speaker, topic, verbs)
                    if topic in prompt:
                        yield Account(span, words, (before,), prompt)
            continue
        turn = TURN.search(line)
        if turn and topic in turn[1] and delayed_speaker(line[: turn.start()], speaker):
            yield Account(span, turn[1])
        elif span in adjacent:
            before = adjacent[span]
            if words := reply(quotes[before], line, speaker, topic):
                if topic in words:
                    yield Account(span, words, (before,))
                elif elliptical:
                    prompt = list(TURN.finditer(quotes[before]))[-1][1]
                    if topic in prompt:
                        yield Account(span, words, (before,), prompt)
