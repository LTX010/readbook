"""Build a character card from explicit statements inside a single read snapshot."""

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .inference import Action, ProfileSelection
from .planning import MAX_CHARS, MAX_QUOTES, Rejected, Session
from .rules import GUESS, REPORTED
from .text import HEADING, Problem, chapters

ROLE = (
    r"医师|医生|医者|大夫|药师|木匠|铁匠|裁缝|书生|教师|老师|学生|掌柜|船夫|渔夫|"
    r"捕快|护法|使臣|师父|村长|骑士|道士|将领|镖师|丞相|邮差|侦探|警察|记者|画师|剑客|将军|侍卫|护卫|城主|族长|长老|宗主|门主|掌门|"
    r"盟主|阁主|殿主|弟子|团长|佣兵|炼药师|拍卖师|导师|公主|皇子|皇帝|女王|陛下|使者|统领|队长|队员"
)
ORG = r"[\u4e00-\u9fff·]{1,10}?(?:佣兵团|学院|公会|家族|门派|商会|军团|宗|门|派|帮|阁|盟|族|家|殿|府|堂|寨)"
BEFORE = re.compile(rf"(?:(?P<org>{ORG})的?)?(?P<role>{ROLE})$")
AFTER = re.compile(
    rf"^(?:是[^，。！？]{{1,12}}的(?:父亲|母亲|师父|兄弟|朋友)，)?(?:，)?(?P<claim>自称|自言)?(?:原来|曾经|曾|现|又|也)?(?:是|为|担任|任|身为|乃)"
    rf"(?:一名|一位|个)?(?:(?P<org>{ORG})的?)?(?P<role>{ROLE})(?=$|[，。；！、])"
)
# Introductions can put the name last, after the office and other titles.
INTRODUCTION = re.compile(
    rf"(?:^|，)(?:他|她|此人|来人)(?:正|便|就)?是(?P<org>{ORG})?(?:的|现任)?(?P<role>{ROLE})"
    r"(?:，(?:同时也是[\w·]{2,6}的(?:父亲|母亲|师父)|[一二三四五六七八九][星级品阶]\w{1,5})){0,2}，$"
)
FAMILY_ORDER = re.compile(r"^(?:在家中|在家里|家中)?排行(老?[一二三四五六七八九十]+)(?=[，。！])")
ADDRESS = re.compile(
    r"^(少爷|小姐|公子|先生|师兄|师弟|师姐|师妹|前辈|阁下|盟主|大人)(?=[，。！？、：”」])"
)
AFFILIATION = re.compile(
    rf"^(?:加入了?|拜入了?|来自|隶属于?|效力于|出身于?)({ORG})(?=$|[，。；！])"
)
UNCERTAIN = re.compile(
    r"并非|不是|未穿|不穿|从未|谣言|假扮|乔装|打算|据说|不曾|未曾|据传|听闻|猜想|猜测|猜[他她]|据称|如果|[？?]"
)
SPEAK = re.compile(
    r"^(?:[，,])?(?:轻声|低声|大声|冷声|沉声|笑着|缓缓|郑重|忽然|开口)?"
    r"(?:说道?|道|问道?|回答|答道?|喊道?|笑道|提醒|吩咐|承诺|宣布|自称)[：:，,]?[“「\"]"
)
ACTION = re.compile(
    r"^(?:[，,])?(?:[\w]{1,3}[的地]|主动|决定|选择|终于|连忙|立即|随后|毅然|亲自|再次|独自|坚持|当众|悄悄)?"
    r"(?:决定|选择|答应|拒绝|救下|救了|救出|帮助|保护|阻止|拦住|放弃|打开|扶起|捡起|捡到|"
    r"交给|递给|送给|取出|拔出|拔剑|拔刀|冲向|带走|离开|前往|返回|走进|加入|拜入|"
    r"接受|施展|击败|击退|迎战|收下|出手|承诺|发誓|站在|参加|达到了?|转身|踌躇|行到|出声|跟上|追上|"
    r"(?:把|将)[^，。！？]{1,20}?(?:交给|送给|递给|送去|还给|交还|救出|藏在|带回)|"
    r"(?:与|和|跟)[\u4e00-\u9fff·]{1,8}?(?:同行|一起|一同|并肩|约定|结伴))"
)
PARTNER = re.compile(r"(?:^|[，；])[\u4e00-\u9fff·]{1,6}[与和跟]$")
ALIAS_PAIRS = (
    re.compile(r"(?P<name>[\w·]{2,5}?)(?:使用|曾用|用)(?P<nick>[\w·]{2,6})(?:这个化名|这个假名)"),
    re.compile(
        r"以(?P<nick>[\w·]{2,6})之名[^，。！？]{0,12}?的(?P<name>[\w·]{2,5})(?=[，。！？]|$)"
    ),
    re.compile(
        r"(?P<name>[\w·]{2,5}?)(?:的)?(?:化名|别名|又名)(?:为|叫|是)?(?P<nick>[\w·]{2,6})(?=[，。！？]|$)"
    ),
    re.compile(
        r"(?P<nick>[\w·]{2,5}?)的?(?:真名|本名)(?:为|叫|是)(?P<name>[\w·]{2,5})(?=[，。！？]|$)"
    ),
)

# Image inputs must come from a fixed vocabulary, never arbitrary narrative,
# dialogue, names or instructions supplied by a book.
COLOR = r"(?:乌黑|雪白|银白|墨绿|深蓝|淡紫|青绿|浅蓝|[青白黑红紫蓝绿灰褐金银黄粉棕]色?)"
CLOTHES = r"(?:长衫|衣衫|长袍|长裙|衣裙|衣袍|短衫|布衣|衣服|斗篷|披风|外套|衬衫|风衣|上衣|衫|衣|袍|裙|铠甲|盔甲)"
VISUAL = {
    "面部": re.compile(
        r"(?:左眉|右眉|眉间|眉心|左颊|右颊|脸上|额头|眼角)(?:上|旁|处)?(?:有|留着|带着|长着)?(?:一[道条颗片])?(?:浅疤|刀疤|伤疤|疤痕|红痣|黑痣|痣|雀斑)"
    ),
    "五官": re.compile(r"(?:一双)?(?:纤细|浓密|乌黑|清秀|弯弯|修长)的?(?:眉毛|双眉|眼睛|双眼)"),
    "头发": re.compile(
        rf"(?:留着|有着|长着|披着)?(?:一头|一袭)?{COLOR}(?:的)?(?:长发|短发|卷发|头发|发)"
    ),
    "身形": re.compile(r"(?:身材|身形|身姿)(?:高大|高挑|挺拔|瘦削|魁梧|矮小|瘦小|修长)"),
    "衣着": re.compile(
        rf"(?:身(?:穿|着|披)|穿着?|披着|一身|一袭)(?:了|着)?(?:一[件身袭套条])?{COLOR}的?{CLOTHES}"
    ),
    "佩饰": re.compile(
        rf"(?:头戴|戴着|佩戴|戴)(?:一[副顶枚只])?(?:{COLOR})?(?:眼镜|斗笠|发簪|面具|帽子|戒指|玉佩)"
    ),
    "随身物件": re.compile(
        rf"(?:手持|手握|背着|背负|腰佩|腰间挂着|手里拿着)(?:一[把柄支根本张只])?(?:{COLOR})?(?:长剑|短剑|剑|刀|扇子|折扇|木杖|长枪|药箱|竹篓|刨子|斧头|弓|伞|书|重尺)"
    ),
}


@dataclass(frozen=True)
class Passage:
    start: int
    text: str

    @property
    def end(self):
        return self.start + len(self.text)


# Skip punctuation inside quoted speech to keep the speaker with the words.
BOUNDARY = re.compile(r'“[^”\n]{0,480}”|「[^」\n]{0,480}」|"[^"\n]{0,480}"|[。！？\n]')
AFTER_QUOTE = re.compile(r"^(?:[，,])?(?:[\w]{1,4}[地的])?(?:说|答|道|问|一笑，.{0,10}道)")


def mentions(text, name):
    """Yield complete, bounded citations containing a literal occurrence."""
    offset = 0
    while (pos := text.find(name, offset)) >= 0:
        start = max(offset, text.rfind("\n", max(0, pos - 480), pos) + 1)
        if pos - start > 480:
            start = max(text.rfind(ch, pos - 480, pos) for ch in "。！？") + 1
            if not start:
                offset = pos + len(name)
                continue
        end = None
        for mark in BOUNDARY.finditer(text, start, pos + 480):
            # Keep leading speech together with its following attribution.
            if len(mark[0]) > 1 and (
                mark[0][-2] not in "。！？" or not text[start : mark.start()].strip()
            ):
                continue
            if mark.end() <= pos:
                start = mark.end()
            else:
                end = mark.end()
                break
        offset = end or pos + len(name)
        if end is None or end - start > 480:
            continue
        raw = text[start:end]
        line = raw.strip()
        if not line or HEADING.fullmatch(line):
            continue
        if any(line.count(a) != line.count(b) for a, b in (("“", "”"), ("「", "」"))):
            continue
        yield Passage(start + len(raw) - len(raw.lstrip()), line)


def attributed(line, name):
    """Bind a clause to the named subject, not a speaker's object or a bystander."""
    before, _, after = line.partition(name)
    if before.count("“") != before.count("”") or before.count("「") != before.count("」"):
        return None, None
    if after in ("。", "！", "") and (intro := INTRODUCTION.search(before)):
        return after, intro
    lead = re.split(r"[，,；]", before)[-1].strip()
    role = BEFORE.fullmatch(lead.removeprefix("另一个"))
    if role or lead in (
        "",
        "另一个",
        "这时",
        "随后",
        "此时",
        "只见",
        "而",
        "毕竟",
        "原来",
        "如今",
        "其实",
    ):
        return after, role
    if PARTNER.search(before) and re.match("同行|一起|一同|并肩|结伴|约定", after):
        return after, None
    if before.endswith(("”", "」")) and AFTER_QUOTE.match(after):
        return after, None
    return None, None


def visual_details(tail):
    # Only consecutive descriptive clauses with the same explicit subject.
    for clause in tail.lstrip("，").split("，"):
        for kind, pattern in VISUAL.items():
            if hit := pattern.match(clause):
                yield kind, hit[0]
                break
        else:
            return


def statements(text, name):
    for p in mentions(text, name):
        tail, leading = attributed(p.text, name)
        certain = not (GUESS.search(p.text) or REPORTED.search(p.text) or UNCERTAIN.search(p.text))
        role = None
        if certain and tail is not None:
            role = leading or AFTER.match(tail)
        yield p, tail, role, certain


def namesakes(text, name):
    """Only distinct qualified identities require a choice.

    A bare role is compatible with a single organization. If the same
    role appears under two organizations, unqualified mentions stay out.
    """
    roles = defaultdict(dict)
    first = None
    for p, _, role, _ in statements(text, name):
        first = first or p
        if role and not role.groupdict().get("claim"):
            roles[role["role"]].setdefault(role["org"], p)
        elif "另一个" + name in p.text and p != first:
            return {"前一处提及": first, "另一处提及": p}
    return {
        (org or "") + title: p
        for title, affiliations in roles.items()
        for org, p in affiliations.items()
        if org or len(affiliations) == 1
    }


def belongs_to(chosen, roles, p, role):
    if roles[chosen] == p:
        return True
    if not role or role.groupdict().get("claim"):
        return False
    title, org = role["role"], role["org"]
    if org:
        return org + title == chosen
    return [label for label in roles if label.endswith(title)] == [chosen]


@dataclass(frozen=True)
class ProfileTask:
    candidate: int | None = None
    allow_model: bool = False


QUERIES = {
    "identity": "身份 职务 担任 出任 所属 来自 化名 别名 本名 真名 自称",
    "appearance": "外貌 身材 头发 眉毛 穿着 身穿 身着 衣衫 长袍 手持 佩戴",
    "highlights": "说过什么 决定 选择 拒绝 保护 救下 交给 一同 承诺",
}


def collect(tools, candidate=None, *, follow=False):
    """Get ranked, attributable evidence. Keep exact matches for rare descriptions."""
    prefix, selection, name = tools.prefix, tools.sel, tools.term
    text = prefix.text
    # Derive even the location labels from the prefix. Later chapter headings
    # must not affect a previously issued card.
    starts = chapters(text)

    def source(p):
        chapter = bisect_right(starts, p.start)
        paragraph = prefix.line_at(p.start) - prefix.line_at(starts[chapter - 1]) + 1
        return {
            "start": p.start,
            "end": p.end,
            "chapter": chapter,
            "paragraph": paragraph,
            "text": p.text,
        }

    roles = namesakes(text, name)
    choices = []
    chosen = None
    if len(roles) > 1:
        choices = [{"value": value, "source": source(p)} for value, p in roles.items()]
        chosen = next((key for key, p in roles.items() if p.start == candidate), None)
    if candidate is not None and chosen is None:
        raise Problem()
    if choices and not chosen:
        return {
            "name": name,
            "choices": choices,
            "identity": [],
            "appearance": [],
            "highlights": [],
        }

    if follow:
        hits = tools.search(" ".join(QUERIES.values()))
        retrieval = dict.fromkeys(QUERIES, hits)
    else:
        retrieval = {field: tools.search(question) for field, question in QUERIES.items()}

    def rank(field, p):
        return next(
            (i for i, (a, b) in enumerate(retrieval[field]) if a <= p.start < b), MAX_QUOTES
        )

    identity = {}
    features = {}
    moments = {}
    additional = {}
    anchor = roles[chosen] if chosen else Passage(selection.start, name)

    def add(kind, value, p):
        if len(identity) < 8 and value and value != name and (kind, value) not in identity:
            identity[kind, value] = {"kind": kind, "value": value, "source": source(p)}

    for p, tail, role, certain in statements(text, name):
        if chosen and not belongs_to(chosen, roles, p, role):
            continue
        if certain and not re.search('[“「"]', p.text):
            for pattern in ALIAS_PAIRS:
                for pair in pattern.finditer(p.text):
                    if pair["name"] == name:
                        add("别名", pair["nick"], p)
                    if pair["nick"] == name:
                        add("本名", pair["name"], p)
        if certain:
            before, _, suffix = p.text.partition(name)
            # A form of address is evidence of a title in use, not a verified post.
            if before.endswith(("“", "「")) and (title := ADDRESS.match(suffix)):
                add("称谓", title[1], p)
        if tail is None:
            continue
        if certain:
            if role:
                claim = role.groupdict().get("claim")
                add("自称" if claim else "身份", role["role"], p)
                if role["org"] and not claim:
                    add("所属", role["org"], p)
            # BM25 can surface uncommon office names outside our role vocabulary.
            if not role and rank("identity", p) < MAX_QUOTES:
                office = re.match(r"^(?:被任命为|出任|担任)([\w·]{2,12})(?=[，。；！]|$)", tail)
                if office:
                    add("身份", office[1], p)
            if order := FAMILY_ORDER.match(tail):
                add("排行", order[1], p)
            if match := AFFILIATION.match(tail):
                add("所属", match[1], p)
            if match := re.match(
                r"^自称(?:自己)?(?:为|是)?(?:一名)?([\w·]{2,10})(?=[，。；！]|$)", tail
            ):
                add("自称", match[1], p)
            description = tail[role.end() :] if role and role.re is AFTER else tail
            if rank("appearance", p) < MAX_QUOTES:
                # A short movement may precede a description of the same subject.
                description = re.sub(
                    r"^(?:走进屋内|走上前来|站起身来|推门而入|转过身来|缓步走来)，", "", description
                )
            if not (role and role.groupdict().get("claim")):
                for kind, value in visual_details(description):
                    if name not in value:
                        features[kind] = {"kind": kind, "value": value, "source": source(p)}
        speech = SPEAK.match(tail) or (
            p.text.partition(name)[0].endswith(("”", "」")) and AFTER_QUOTE.match(tail)
        )
        if speech or ACTION.match(tail) or re.match("同行|一起|一同|并肩|结伴", tail):
            score = (
                3
                if speech
                else (2 if re.search("决定|拒绝|救|帮助|保护|一同|交给|选择", tail) else 1)
            )
            priority = (score, -rank("highlights", p), p.start)
            moments.setdefault(p.text, (priority, p, "对白" if speech else "行动"))
            if len(moments) > MAX_QUOTES:
                # Prefer to retain a mix of speech and action.
                weakest = min(
                    moments,
                    key=lambda k: (
                        sum(item[2] == moments[k][2] for item in moments.values()) == 1,
                        moments[k][0],
                        moments[k][1].start,
                    ),
                )
                del moments[weakest]
        elif (
            certain
            and rank("highlights", p) < MAX_QUOTES
            and re.match(r"^(?:把|将|替|为了|向|为)[^，。！？]{3,}", tail)
            and not role
        ):
            # A directly attributed action outside the local verb list may
            # still be representative. Let the selector judge the exact quote.
            additional.setdefault(p.text, p)

    ranked = sorted(moments.values(), key=lambda m: m[0], reverse=True)
    if ranked:
        # Keep one of each type in the local selection when both are available.
        other = next((m for m in ranked if m[2] != ranked[0][2]), None)
        if other:
            ranked.remove(other)
            ranked.insert(1, other)
    return {
        "name": name,
        "choices": [],
        "identity": [
            {"kind": "姓名", "value": name, "source": source(anchor)},
            *identity.values(),
        ],
        "appearance": list(features.values()),
        "highlights": [{"kind": kind, "source": source(p)} for _, p, kind in ranked]
        + [{"kind": "行动", "source": source(p), "review": True} for p in additional.values()],
    }


def interval(item):
    return item["source"]["start"], item["source"]["end"]


class ProfileSession(Session):
    """Three targeted searches, plus at most one grounded alias follow-up."""

    def __init__(self, tools, task):
        super().__init__(tools, "整理人物身份、立绘依据和代表性言行")
        self.task = task
        self.pool = {field: {} for field in QUERIES}
        self.aliases = []
        self.links = {}

    def prepare(self):
        self.tools.calls.append("disambiguate")
        self.base = collect(self.tools, self.task.candidate)
        if self.base["choices"]:
            return
        # Several facts can share one citation. Reserve space for later fields.
        self.anchor = self.base["identity"].pop(0)
        self.base["identity"].sort(key=lambda item: item["kind"] == "称谓")
        available = [field for field in QUERIES if self.base[field]]
        for field in QUERIES:
            if not self.remaining:
                break
            if field in available:
                available.remove(field)
            reserve = sum(min(480, len(self.base[f][0]["source"]["text"])) for f in available)
            count = MAX_QUOTES - len(self.spans) - len(available)
            budget = MAX_CHARS - self.chars - reserve
            if field != "highlights":
                count = min(3, count)
            elif self.aliases and count > 1:
                count -= 1
                budget = max(480, budget - 480)
            self.register(
                Action(tool="search"), self.tools, {field: self.base[field]}, count, budget
            )

    def register(self, action, target, fields, count, budget):
        spans = [interval(item) for items in fields.values() for item in items]
        known = set(self.spans)
        step = self.record(action, target, spans, count, budget)
        step["facet"] = "alias" if action.source else next(iter(fields))
        ids = {self.spans[eid]: eid for eid in step["ids"]}
        for field, items in fields.items():
            for item in items:
                eid = ids.get(interval(item))
                if not eid:
                    continue
                if action.source:
                    if eid in known:
                        continue
                    self.links[eid] = action.source
                elif (
                    field == "identity"
                    and item["kind"] in ("本名", "别名")
                    and self.task.candidate is None
                ):
                    self.aliases.append({"source": eid, "term": item["value"]})
                self.pool[field].setdefault(eid, []).append(item)

    def follow(self, action):
        if action.tool == "finish" and not action.source and not action.term:
            return
        if (
            action.tool != "search"
            or {"source": action.source, "term": action.term} not in self.aliases
        ):
            raise Rejected("invalid_action")
        target = self.resolve(action)
        data = collect(target, follow=True)
        if data["choices"]:
            return
        fields = {
            "appearance": data["appearance"],
            "highlights": data["highlights"],
            "identity": [i for i in data["identity"] if i["kind"] in ("身份", "所属")],
        }
        self.register(action, target, fields, MAX_QUOTES, MAX_CHARS)

    def payload(self):
        return {
            "task": "profile",
            "anchor": self.tools.term,
            "question": self.question,
            "observations": self.observations.copy(),
            "evidence": {eid: self.quote(eid) for eid in self.spans},
            "eligible": {k: list(v) for k, v in self.pool.items()},
            "aliases": self.aliases,
            "reading_order": sorted(self.spans, key=self.spans.get),
        }

    def trace(self):
        return [
            dict(step, facet=obs["facet"])
            for step, obs in zip(super().trace(), self.observations, strict=True)
        ]

    def local_selection(self):
        return ProfileSelection(
            **{
                field: [eid for eid, group in items.items() if not group[0].get("review")][:3]
                for field, items in self.pool.items()
            }
        )

    def materialize(self, selection):
        """Models may choose IDs only. Re-read every quotation from the snapshot."""
        if self.base["choices"]:
            return self.base
        output = {
            "name": self.tools.term,
            "choices": [],
            "identity": [self.anchor],
            "appearance": [],
            "highlights": [],
        }
        for field, ids in selection.model_dump().items():
            if not set(ids) <= self.pool[field].keys():
                raise Rejected("invalid_selection")
            if any(eid in self.links and self.links[eid] not in selection.identity for eid in ids):
                raise Rejected("invalid_selection")
            verified = {
                (item["start"], item["end"]): item for item in self.tools.verify(self.select(ids))
            }
            for eid in sorted(ids, key=self.spans.get):
                quote = verified[self.spans[eid]]
                for item in self.pool[field][eid]:
                    if item.get("value", "") not in quote["text"]:
                        raise Rejected("invalid_selection")
                    result = {**item, "source": {**item["source"], "text": quote["text"]}}
                    result.pop("review", None)
                    if eid in self.links:
                        proof = self.links[eid]
                        result["via"] = self.pool["identity"][proof][0]["source"]
                    output[field].append(result)
        return output
