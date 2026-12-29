"""Cross-chapter follow-ups must resolve to exact visible objects and complete groups."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent
from backend.reading_agent.contracts import Span
from backend.reading_agent.llm.schemas import action_schema
from backend.storage import Store
from scripts.eval_semantic import advance

FIRST = "孟晴把玉扣锁进十二号柜子。"
NEXT = "后来，十二号柜子被运到西门仓库。"
QUESTION = "孟晴把玉扣锁进几号柜子，后来这个柜子被运到了哪里？"


@pytest.mark.parametrize("sel", [None, Span(0, 2)])
@pytest.mark.parametrize(
    "next_line,valid",
    [
        (NEXT, True),
        ("后来，二号柜子被运到西门仓库。", False),
        ("听说十二号柜子被运到西门仓库。", False),
        (NEXT + "\n十二号柜子被运到南门码头。", False),
    ],
)
def test_numbered_object_keeps_its_identity(tmp_path, sel, next_line, valid):
    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = FIRST + "\n第二章 搬运\n" + next_line
        key = store.add("货物.txt", text.encode())["id"]
        for cursor in (len(text), len(FIRST)):
            rev = advance(store, key, cursor)
            answer = asyncio.run(ReadingAgent(store).run(key, rev, sel, QUESTION))
            assert [x["text"] for x in answer["items"]] == (
                [FIRST, NEXT] if valid and cursor == len(text) else []
            )


def test_decoder_constrains_the_source_but_leaves_the_literal_term_to_the_model():
    schema = action_schema(
        {
            "tools": ["search", "person"],
            "replan_source": "E1",
            "anchor": "孟晴",
            "evidence": {"E1": "孟晴把信交给丁可。", "E2": "丁可跑到门外。"},
            "observations": [
                {"term": "孟晴", "links": [{"id": "E1", "subject": "孟晴", "object": "丁可"}]}
            ],
        }
    )
    root, search, follow = schema["anyOf"]
    assert "enum" not in search["properties"]["term"]
    assert search["properties"]["term"]["minLength"] == 1
    assert search["properties"]["tool"]["enum"] == ["search"]
    assert "query_terms" not in follow["properties"]
    assert root["properties"]["tool"]["enum"] == ["finish"]
    assert follow["properties"]["source"]["enum"] == ["E1"]
    assert "enum" not in follow["properties"]["term"]
    assert follow["properties"]["term"]["maxLength"] == 24


def test_duplicate_stops_search_but_still_requires_explicit_selection(tmp_path):
    class Planner:
        ready = True

        async def understand(self, data):
            return {"intent": "chain", "anchor": "孟晴", "goals": ["使用者", "编号", "去向"]}

        async def act(self, data):
            if data["goal"] == 1:
                return {"tool": "search"}
            return {"tool": "search", "source": "E1", "term": "十二号柜子"}

        async def analyze(self, data):
            return {"support": [["E1"], ["E1"], ["E2"]]}

        async def reflect(self, data):
            assert not data["can_replan"]
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}

    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = FIRST + "\n第二章 搬运\n" + NEXT
        key = store.add("货物.txt", text.encode())["id"]
        rev = advance(store, key, len(text))
        answer = asyncio.run(ReadingAgent(store, Planner()).run(key, rev, None, QUESTION))
        assert answer["fallback"] is None and len(answer["steps"]) == 2
        assert answer["tools"].count("plan") == 3 and answer["tools"].count("select") == 1
        assert [i["text"] for i in answer["items"]] == [FIRST, NEXT]


class SingleChoice:
    ready = True
    allow_reselection = True

    def __init__(self, anchor, tool, eid="E1", *, repeat=False):
        self.anchor = anchor
        self.tool = tool
        self.eid = eid
        self.repeat = repeat
        self.selects = 0
        self.calls = 0

    async def understand(self, payload):
        return {
            "intent": "search",
            "goals": ["查证"] * (2 if self.repeat else 1),
            "anchor": self.anchor,
        }

    async def act(self, payload):
        self.calls += 1
        return {"tool": self.tool}

    async def analyze(self, payload):
        return {"support": [list(payload["evidence"])] * len(payload["goals"])}

    async def reflect(self, payload):
        self.selects += 1
        if self.eid is None:
            return {"status": "INSUFFICIENT"}
        return {
            "status": "EVIDENCE",
            "items": [{"id": self.eid if self.selects == 1 else "G1", "kind": "QUOTE"}],
        }


def replay(tmp_path, text, q, model=None, sel=None):
    store = Store(tmp_path, "rules")
    with closing(store.db):
        key = store.add("测试.txt", text.encode())["id"]
        rev = advance(store, key, len(text))
        return asyncio.run(ReadingAgent(store, model).run(key, rev, sel, q))


TRANSFERS = "周岚把银钥匙交给林越。\n林越把铜钥匙交给方舟。\n林越把银钥匙交给许芒。"
LAST = "银钥匙最近一次交给了谁？"


@pytest.mark.parametrize("enabled", ["0", "1"])
@pytest.mark.parametrize("sel", [None, Span(28, 30), Span(27, 30)])
def test_most_recent_transfer_is_not_a_mention(tmp_path, monkeypatch, enabled, sel):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", enabled)
    result = replay(tmp_path, TRANSFERS, LAST, sel=sel)
    assert [i["text"] for i in result["items"]] == [TRANSFERS.splitlines()[-1]]
    assert "previous" not in result["tools"]


def test_planner_must_keep_specific_item(tmp_path):
    result = replay(tmp_path, TRANSFERS, LAST, SingleChoice("钥匙", "previous", None))
    assert result["status"] == "INSUFFICIENT" and not result["items"] and not result["fallback"]


def test_short_item_lookup_excludes_unrelated_transfers(tmp_path):
    # The specific item constrains the lookup itself. E2 is no longer a
    # selectable copper-key record and inventing it must abandon the attempt.
    model = SingleChoice("钥匙", "search", "E2")
    result = replay(tmp_path, TRANSFERS, LAST, model)
    assert not result["fallback"] and result["engine"] == "model"
    assert result["status"] == "INSUFFICIENT" and not result["items"]


@pytest.mark.parametrize("tool", ["search", "relations", "memory"])
@pytest.mark.parametrize("extra", ["接手者是否签收？", "接手者住在哪个城市？"])
def test_model_cannot_drop_second_part_of_question(tmp_path, tool, extra):
    model = SingleChoice("周岚", tool, None)
    result = replay(tmp_path, TRANSFERS.splitlines()[0], "周岚把银钥匙交给谁，" + extra, model)
    assert model.calls == 1 and not result["fallback"]
    assert result["status"] == "INSUFFICIENT" and not result["items"]


def test_duplicate_closes_reselection_even_with_complete_candidates(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")
    model = SingleChoice("许芒", "memory", repeat=True)
    result = replay(tmp_path, "许芒的化名是白帆。\n白帆救下唐梨。", "许芒救下了谁？", model)
    assert model.selects == 1 and model.calls == 2
    assert len(result["steps"]) == 1 and not result["fallback"] and not result["items"]


@pytest.mark.parametrize("sel", [None, Span(0, 2)])
@pytest.mark.parametrize("when", ["第一次", "上次"])
@pytest.mark.parametrize("omit", [True, False])
def test_two_questions_need_both_facts_even_if_the_model_plans_one(tmp_path, sel, when, omit):
    first = "叶航把硬纸和木条做成了一架风车。"
    distractor = "叶航把剩下的硬纸装回了箱子。"
    last = f"风车{when}转动时，屋顶的纸旗向东飘。"
    early = first + "\n" + distractor
    text = early + "\n第二章 起风\n" + last
    question = f"叶航用硬纸和木条做成了什么？作品{when}转动时，屋顶的纸旗往哪边飘？"

    class Choice(SingleChoice):
        async def understand(self, payload):
            assert payload["anchor"] == ("叶航" if sel else "")
            return await super().understand(payload)

        async def analyze(self, payload):
            by_line = {v: k for k, v in payload["evidence"].items()}
            required = [by_line[first], by_line[last]] if last in by_line else []
            return {"support": [required]}

        async def reflect(self, payload):
            self.selects += 1
            chosen = {first, distractor if omit else last}
            items = [
                {"id": eid, "kind": "QUOTE"}
                for eid, quote in payload["evidence"].items()
                if quote in chosen
            ]
            return {"status": "EVIDENCE", "items": items}

    store = Store(tmp_path, "rules")
    with closing(store.db):
        key = store.add("手工.txt", text.encode())["id"]
        for cursor in (len(text), len(early)):
            rev = advance(store, key, cursor)
            model = Choice("", "search")
            result = asyncio.run(ReadingAgent(store, model).run(key, rev, sel, question))
            assert model.calls == 1 and not result["fallback"]
            assert model.selects == 1
            expected = [first, last] if not omit and cursor == len(text) else []
            assert [item["text"] for item in result["items"]] == expected


@pytest.mark.parametrize("sep", ["，", "；", ","])
@pytest.mark.parametrize("sel", [None, Span(0, 4)])
@pytest.mark.parametrize("fail", [True, False])
@pytest.mark.parametrize(
    "tail", ["后来这家工坊的生意怎么样", "这家工坊搬走后改做了什么，最后搬到了哪里"]
)
def test_follow_up_still_needs_evidence_in_a_fresh_rules_session(tmp_path, sep, sel, fail, tail):
    text = "《信使》中的窗花来自松云镇的许家工坊。"
    q = "《信使》中的窗花来自哪家工坊" + sep + tail + "？"

    class Unavailable(SingleChoice):
        async def act(self, payload):
            raise TimeoutError

    model = Unavailable("", "search") if fail else None
    result = replay(tmp_path, text, q, model=model, sel=sel)
    assert result["fallback"] == ("timeout" if fail else None)
    assert result["engine"] == "rules"
    assert result["status"] == "INSUFFICIENT" and result["items"] == []


@pytest.mark.parametrize("visible", [True, False])
def test_a_model_supplied_title_must_be_visible_to_serve_as_an_anchor(tmp_path, visible):
    class Title(SingleChoice):
        async def act(self, payload):
            assert payload["anchor"] == ("《花月》" if visible else "")
            return {"tool": "finish"}

    question = "《花月》在哪一家报社连载？"
    text = "《花月》在晚报连载。" if visible else "他打开当天的晚报。"
    answer = replay(tmp_path, text, question, Title("《花月》", "finish"))
    assert not answer["fallback"] and not answer["items"]


def test_standalone_position_check_is_only_for_verifying_provenance():
    from backend.reading_agent.evidence.positions import explicit_position

    assert explicit_position("花船上次在哪提到？", "花船") == "previous"
    assert explicit_position("上次在哪提到？", "花船") == "previous"
    assert explicit_position("花船上次在哪提到？", "") == "previous"
    assert not explicit_position("上次在哪提到？", "")
    assert not explicit_position("花船上次在哪提到？当时是谁在划船？", "花船")


@pytest.mark.parametrize("change", ["", "subject", "medium", "action", "negation"])
def test_numbered_medium_requires_source_and_matching_use(tmp_path, change):
    question = "郑舒在展厅拍下了什么展品，使用的是几号胶卷，随后这张照片为哪部作品配了图？"
    first = "郑舒在展厅用十一号胶卷拍下了修复的瓷器展品。"
    later = "十一号胶卷上的照片为新出版的年鉴作品配图。"
    if change == "subject":
        first = first.replace("郑舒", "陈平")
    elif change == "medium":
        later = later.replace("十一号", "一号")
    elif change == "action":
        later = later.replace("配图", "存档")
    elif change == "negation":
        later = "听说" + later
    result = replay(tmp_path, first + "\n第二章 新书\n" + later, question)
    assert [q["text"] for q in result["items"]] == ([] if change else [first, later])
