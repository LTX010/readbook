"""V2 review protocol, scope priority and bounded correction (#41, #46)."""

import asyncio
from contextlib import closing
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.contracts import Span
from backend.reading_agent.observations import observer
from backend.storage import Store
from backend.text import Problem

HAND = "赵青把铜铃交给宋山。"
HIDE = "宋山把铜铃藏进了木柜里。"
BOOK = HAND + "\n" + HIDE
QUESTION = "赵青把铜铃交给了谁，接手者将它藏在哪里？"
ROOT = {"tool": "relations"}
FOLLOW = {"tool": "search", "source": "E1", "term": "宋山"}
END = {"tool": "finish"}
SEARCH = {"tool": "search"}
TICKET = "车票写着客车八点到站。"
LOG = "车站日志记载客车九点到站。"
WHEN = "车票和车站日志记载的客车到站时间一致吗？"


def answer(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": i, "kind": "GUESS"} for i in ids],
    }


class Model:
    ready = True
    allow_reselection = True

    def __init__(self, *choices, actions=(ROOT, FOLLOW), anchor="赵青"):
        self.actions = iter(actions)
        self.choices = iter(choices)
        self.anchor = anchor
        self.plans = []
        self.selections = []
        self.stages = []

    async def understand(self, data):
        self.stages.append("understand")
        return {"intent": "chain", "goals": ["人物", "动作"], "anchor": self.anchor}

    async def act(self, data):
        self.stages.append("review_search" if data.get("review") else "act")
        self.plans.append(data)
        return next(self.actions)

    async def analyze(self, data):
        self.stages.append("analyze")
        return {"support": [list(data["evidence"])] * 2}

    async def reflect(self, data):
        self.stages.append("reselect" if data.get("review") else "reflect")
        self.selections.append(data)
        choice = next(self.choices)
        if isinstance(choice, Exception):
            raise choice
        return choice


@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")
    monkeypatch.delenv("ENABLE_REVIEW_SEARCH", raising=False)
    store = Store(tmp_path, "rules")
    with closing(store.db):

        def run(model=None, *, text=BOOK, q=QUESTION, selected=False, cursor=None):
            key = store.add("review.txt", text.encode())["id"]
            store.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
            if isinstance(selected, str):
                start = text.index(selected)
                span = Span(start, start + len(selected))
            else:
                span = Span(0, 2) if selected else None
            agent = ReadingAgent(store, model)
            return asyncio.run(agent.run(key, 1, span, q))

        yield run


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("choice", [answer("G1"), answer("E2", "E1"), answer("E1")])
def test_early_finish_permits_only_a_sourced_search(ask, selected, choice):
    model = Model(choice, actions=[ROOT, END, FOLLOW])
    result = ask(model, selected=selected)
    assert model.stages == ["understand", "act", "act", "review_search", "analyze", "reflect"]
    review = model.plans[-1]
    assert review["tools"] == ("search",)
    assert review["review"]["missing_facts"] == ["recipient_action"]
    assert review["review"]["source_ids"] == ["E1"]
    assert result["fallback"] is None
    assert len(result["steps"]) == 2
    assert result["steps"][1]["source"] == "E1"
    assert result["status"] == ("INSUFFICIENT" if choice == answer("E1") else "EVIDENCE")


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("second", [answer("G1"), answer("E2", "E1"), answer("E2"), answer()])
def test_independent_reselection(ask, selected, second):
    model = Model(answer("E1"), second)
    result = ask(model, selected=selected)
    assert len(model.plans) == 2 and len(model.selections) == 2
    first, retry = model.selections
    assert first == {k: v for k, v in retry.items() if k != "review"}
    assert retry["review"]["missing_ids"] == ["E2"]
    assert not retry["can_replan"]
    assert len(result["steps"]) == 2 and result["fallback"] is None
    expected = [HAND, HIDE] if second in (answer("G1"), answer("E2", "E1")) else []
    assert [i["text"] for i in result["items"]] == expected
    assert all(i["kind"] == "QUOTE" for i in result["items"])


@pytest.mark.parametrize(
    "local,flag,choice",
    [
        (True, "0", answer("E2")),
        (False, "1", answer("E1")),
        (True, "1", answer()),
        (True, "1", answer("G1")),
    ],
)
def test_no_implicit_retry(ask, monkeypatch, local, flag, choice):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", flag)
    model = Model(choice)
    model.allow_reselection = local
    result = ask(model)
    assert len(model.selections) == 1 and result["fallback"] is None
    assert bool(result["items"]) == (choice == answer("G1"))


@pytest.mark.parametrize(
    "failure,reason",
    [
        (answer("G1", "E1"), "invalid_selection"),
        (answer("E9"), "invalid_selection"),
        ({"status": "EVIDENCE", "items": []}, "invalid_selection"),
        ({"bad": True}, "invalid_response"),
        (httpx.ConnectError("offline"), "unavailable"),
        (TimeoutError(), "timeout"),
    ],
)
def test_reselection_fault_restarts_independent_rules(ask, failure, reason):
    expected = ask()
    model = Model(answer("E2"), failure)
    result = ask(model)
    assert result["engine"] == "rules" and result["fallback"] == reason
    assert result["items"] == expected["items"] and len(result["items"]) == 2
    assert result["steps"] == expected["steps"]
    assert len(model.selections) == 2


@pytest.mark.parametrize("action", [END, FOLLOW, {**FOLLOW, "term": "赵青"}])
def test_repair_without_new_evidence(ask, action):
    model = Model(actions=[ROOT, END, action])
    result = ask(model, cursor=len(HAND))
    assert not model.selections and not result["items"] and not result["fallback"]
    assert len(model.plans) == 3
    assert not any(HIDE in str(p) for p in model.plans)


def test_disabled_search_and_forged_repair(ask, monkeypatch):
    for action in (
        {**FOLLOW, "source": "E9"},
        {**FOLLOW, "tool": "relations"},
        {**FOLLOW, "term": "假词"},
    ):
        result = ask(Model(actions=[ROOT, END, action]))
        assert result["fallback"] == "invalid_action"
    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "0")
    model = Model(actions=[ROOT, END])
    assert not ask(model)["items"] and not model.selections


@pytest.mark.parametrize(
    "tail",
    [
        "另一个宋山站在门外。",
        "宋山把铜铃交给张甲。",
        "宋山把铜铃藏在地窖。",
        "宋山此前把铜铃藏在地窖。",
    ],
)
def test_unselected_conflict_precedes_model_decision(ask, tail):
    model = Model()
    result = ask(model, text=f"{HAND}\n{tail}\n{HIDE}")
    assert not result["items"] and not result["fallback"] and not model.selections


@pytest.mark.parametrize("selected", [False, True])
def test_time_source_review_then_first_selection(ask, selected):
    gap = "\n" + "旅人停住了脚步。\n" * 40
    text = TICKET + gap + LOG
    follow = {**FOLLOW, "term": "到站"}
    model = Model(answer("G1"), actions=[{"tool": "person"}, END, follow], anchor="车票")
    result = ask(model, text=text, q=WHEN, selected=selected)
    assert model.plans[-1]["review"]["missing_facts"] == ["time_source"]
    assert len(model.selections) == 1
    assert [i["text"] for i in result["items"]] == [TICKET, LOG]
    assert ask(q=WHEN, text=text, selected=selected)["items"] == result["items"]


@pytest.mark.parametrize("other", ["十点", "下午九点", "九点十五分"])
def test_unselected_time_conflict(ask, other):
    text = "\n".join([TICKET, LOG, LOG.replace("九点", other)])
    model = Model(actions=[SEARCH, END], anchor="车票")
    for adapter in (None, model):
        result = ask(adapter, text=text, q=WHEN)
        assert not result["items"] and result["fallback"] is None
    assert not model.selections


@pytest.mark.parametrize("stage", ["review_search", "reflect", "reselect"])
@pytest.mark.parametrize("code,status", [("SCOPE_CHANGED", 409), ("BOOK_NOT_FOUND", 404)])
def test_scope_failure_beats_simultaneous_timeout(ask, stage, code, status, monkeypatch):
    original = Store.meta
    model = Model(
        answer("E1"),
        TimeoutError(),
        actions=[ROOT, END, FOLLOW] if stage == "review_search" else [ROOT, FOLLOW],
    )

    def check(store, *args, **kwargs):
        if stage in model.stages:
            raise Problem(code, status)
        return original(store, *args, **kwargs)

    monkeypatch.setattr(Store, "meta", check)
    with pytest.raises(Problem) as exc:
        ask(model)
    assert exc.value.code == code and model.stages[-1] == stage


PROMPT = "“周岚，巡展每次持续几天？”"
REPLY = "“巡展每次持续七天。”她回答道。"
DURATION = "周岚说巡展每次持续几天？"


@pytest.mark.parametrize("highlight", [False, True])
def test_speaker_context_is_required_but_not_displayed(tmp_path, highlight, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "0")
    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = PROMPT + "\n" + REPLY
        key = store.add("speech.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        for choice in ("group", "reply", "context", "rules"):
            model = Model(actions=[SEARCH, END], anchor="周岚") if choice != "rules" else None
            if model:

                async def choose(data, choice=choice):
                    group = data["evidence_groups"]["G1"]
                    assert len(group["required_ids"]) == 2
                    assert [data["evidence"][i] for i in group["context_ids"]] == [PROMPT]
                    assert [data["evidence"][i] for i in group["display_ids"]] == [REPLY]
                    return answer(
                        {
                            "group": "G1",
                            "reply": group["display_ids"][0],
                            "context": group["context_ids"][0],
                        }[choice]
                    )

                model.reflect = choose
            agent = ReadingAgent(store, model)
            result = asyncio.run(agent.run(key, 1, Span(1, 3) if highlight else None, DURATION))
            assert not result["fallback"]
            assert result["items"] == (
                [{"text": REPLY, "start": 15, "end": 31, "line": 2, "kind": "QUOTE"}]
                if choice in {"group", "rules"}
                else []
            )


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "q,lines,indices",
    [
        ("陈星的老师把笔借给谁？", ["陈星的老师是许安。", "许安把笔借给江兰。"], [0, 1]),
        ("陈星的老师把笔借给谁？", ["陈星的老师是许安。", "许安把笔寄给江兰。"], []),
        (
            "陈星的老师把笔借给谁？",
            ["陈星的老师是许安。", "华青是陈星的老师。", "许安把笔借给江兰。"],
            [],
        ),
        (
            "魏松在测试时说至少要达到几段才能留队？",
            ["魏松测试得了四段。", "魏松说：“如果下周达不到六段，那么就要离队。”"],
            [1],
        ),
        ("魏松测试得了几段？", ["魏松测试得了四段。", "魏松说最低六段才能留队。"], [0]),
        ("魏松测试得了几分？", ["魏松测试至少得九分。"], []),
        ("魏松说测试至少要几分才能留队？", ["魏松说测试至少要九分钟。"], []),
        ("魏松说测试至少要几分才能留队？", ["魏松在场，沈遥说测试至少要九分。"], []),
        ("黎东为古琴出价多少？", ["黎东为古琴出价八十两，余钱不多。"], [0]),
        ("黎东为古琴出价多少？", ["黎东为古琴出价八十两。", "黎东否认了这次古琴报价。"], []),
        ("黎东为古琴出价多少？", ["黎东为古琴出价八十两。", "他手头没有多少钱。"], [0]),
        ("黎东为古琴出价多少？", ["黎东为玉佩出价三十两。"], []),
        (
            "沈兰猜测文保员曾经拥有哪种乐器？",
            ["沈兰说：“文保员以前可能是霜叶的主人。”", "霜叶是一种乐器。"],
            [0],
        ),
        (
            "沈兰猜测文保员曾经拥有哪种乐器？",
            ["沈兰说：“文保员以前可能是霜叶的主人。”", "霜叶是一种宝石。"],
            [],
        ),
        (QUESTION, ["赵青把铜铃交给宋山。", "铜铃被宋山藏在了书柜里。"], [0, 1]),
    ],
)
def test_rule_semantics_at_both_entries(ask, selected, q, lines, indices):
    result = ask(text="\n".join(lines), q=q, selected=selected)
    assert result["engine"] == "rules"
    assert [r["text"] for r in result["items"]] == [lines[i] for i in indices]


@pytest.mark.parametrize("selected", [True, False])
def test_passive_transfer_and_destination(ask, selected):
    q = "铜铃被赵青交给了谁，接手者把它藏在哪里？"
    text = "铜铃被赵青交给了宋山。\n铜铃被宋山藏在了仓库里。"
    result = ask(text=text, q=q, selected=selected)
    assert [r["text"] for r in result["items"]] == text.splitlines()


@pytest.mark.parametrize("when,accepted", [("八点", False), ("十点", True), ("次日八点", True)])
def test_explicit_time_must_not_reverse_the_transfer(ask, when, accepted):
    text = f"九点，{HAND}\n{when}，{HIDE}"
    assert bool(ask(text=text)["items"]) == accepted


@pytest.mark.parametrize("selected", [True, False])
def test_unrelated_member_blocks_reselection(ask, selected):
    model = Model(actions=[ROOT, FOLLOW])

    async def unrelated(data):
        model.selections.append(data)
        extra = next(i for i, line in data["evidence"].items() if "钟声" in line)
        return answer("E1", extra)

    model.reflect = unrelated
    result = ask(model, text=f"{BOOK}\n宋山听到了钟声。", selected=selected)
    assert not result["items"] and not result["fallback"]
    assert len(model.selections) == 1


@pytest.mark.parametrize("selected", [True, False])
def test_first_not_last_arrival(ask, selected):
    q = "车票和车站日志记载的客车首次到站时间一致吗？"
    for ordinal in ("首次", "末次"):
        text = TICKET.replace("到站", "首次到站") + "\n" + LOG.replace("到站", ordinal + "到站")
        result = ask(q=q, text=text, selected=selected)
        assert bool(result["items"]) == (ordinal == "首次")


@pytest.mark.parametrize("selected", [True, False])
def test_no_approval_for_missing_or_contradictory_second_half(ask, selected):
    model = Model(actions=[ROOT, END])
    result = ask(model, selected=selected, q="赵青把铜铃交给谁，接手者把银铃藏在哪里？")
    assert not result["items"] and result["fallback"] is None and not model.selections


@pytest.mark.parametrize("selected", [True, False])
def test_two_part_price_requires_price_and_attribution(ask, selected):
    q = "竞拍古琴时，黎东头一回出价多少？"
    text = "“八十两。”\n观众骚动起来。\n喊价之人，正是黎东，对于这把古琴，他没有多少预算。"
    result = ask(q=q, text=text, selected="古琴" if selected else False)
    assert [item["text"] for item in result["items"]] == text.splitlines()[::2]


@pytest.mark.parametrize("selected", [True, False])
def test_time_reselection_does_not_search(ask, selected):
    model = Model(answer("E1"), answer("G1"), actions=[SEARCH, END], anchor="车票")
    result = ask(model, text=f"{TICKET}\n{LOG}", q=WHEN, selected=selected)
    assert len(model.selections) == 2 and len(result["steps"]) == 1
    assert [i["text"] for i in result["items"]] == [TICKET, LOG]


@pytest.mark.parametrize("term", ["测试", False])
def test_named_threshold_speaker_is_independent_of_search_anchor(ask, term):
    result = ask(
        text="沈遥说测试至少要九分才能留队。", q="魏松说测试至少要几分才能留队？", selected=term
    )
    assert not result["items"]


def test_duplicate_correction_does_not_charge_a_lookup(ask):
    model = Model(actions=[SEARCH, END, {**FOLLOW, "term": "赵青"}])
    result = ask(model, cursor=len(HAND))
    assert len(result["steps"]) == 1 and len(model.plans) == 3
    assert not result["fallback"] and not result["items"]


def test_existing_group_when_search_budget_is_exhausted(ask, monkeypatch):
    monkeypatch.setattr("backend.reading_agent.runtime.state.MAX_STEPS", 2)
    model = Model(answer("G1"))
    result = ask(model)
    assert result["status"] == "EVIDENCE" and len(result["steps"]) == 2
    assert model.selections[0]["remaining"] == 0
    monkeypatch.setattr("backend.reading_agent.runtime.state.MAX_STEPS", 1)
    model = Model(actions=[ROOT])
    result = ask(model)
    assert not result["items"] and not model.selections and len(model.plans) == 1


def test_long_gap_rewind_and_replaced_suffix(ask):
    lead = HAND + "\n" + "远处飘起了雨。\n" * 500 + "第十章 归来\n"
    for tail in (HIDE, "宋山把铜铃交给了别的旅客。"):
        model = Model(actions=[ROOT, END, FOLLOW])
        result = ask(model, text=lead + tail, cursor=len(lead))
        assert not result["items"] and not model.selections
        assert all(tail not in str(p) for p in model.plans)
    result = ask(Model(answer("G1")), text=lead + HIDE)
    assert [i["start"] for i in result["items"]] == [0, len(lead)]
    assert result["items"][-1]["line"] == lead.count("\n") + 1


@pytest.mark.parametrize("enabled", [True, False])
def test_local_adapter_reselection_requires_explicit_opt_in(ask, enabled, monkeypatch):
    # Exercise the real local adapter methods with no client or transport.
    from backend.reading_agent.llm.schemas import Analysis, Reflection, TaskPlan, ToolAction
    from backend.reading_agent.llm.sglang import Model as LocalAdapter

    if enabled:
        monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")
    else:
        monkeypatch.delenv("ENABLE_LOCAL_RESELECTION", raising=False)
    script = Model(answer("E1"), answer("G1"))
    adapter = LocalAdapter.__new__(LocalAdapter)
    adapter.ready = True

    async def controlled(schema, prompt, data, tokens):
        handler = {
            TaskPlan: script.understand,
            ToolAction: script.act,
            Analysis: script.analyze,
            Reflection: script.reflect,
        }[schema]
        return schema.model_validate(await handler(data))

    monkeypatch.setattr(adapter, "foreground", controlled)
    result = ask(adapter)
    assert bool(result["items"]) == enabled
    assert len(script.selections) == 1 + enabled and result["fallback"] is None


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("full", [False, True])
def test_last_lookup_allows_first_selection_only(ask, selected, full):
    text = BOOK + "".join(f"\n宋山读了第{n}封信。" for n in range(6))
    model = Model(answer("G1" if full else "E1"), answer("G1"))
    trace = Mock()
    token = observer.set(trace)
    try:
        result = ask(model, text=text, selected=selected)
    finally:
        observer.reset(token)
    assert len(model.selections[0]["evidence"]) == 8
    assert len(model.selections) == 1 and len(result["steps"]) == 2
    assert result["fallback"] is None
    assert [item["text"] for item in result["items"]] == ([HAND, HIDE] if full else [])
    final = trace.record_review.call_args.args[0]
    assert final["remaining_quotes"] == final["remaining"] == 0
    assert final["code"] == ("verified" if full else "incomplete_selection")
    assert final["reason"] == ("" if full else "budget")
    assert not final["eligible"] and not final["action"]
    assert HAND not in str(final) and QUESTION not in str(final)


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("extra", [False, True])
def test_model_omitting_a_subquestion_cannot_approve_a_partial_time_answer(ask, selected, extra):
    model = Model(answer("G1"), actions=[SEARCH], anchor="车票")

    async def one_goal(data):
        return {"intent": "search", "goals": ["核对时间"], "anchor": "车票"}

    async def support(data):
        return {"support": [list(data["evidence"])]}

    model.understand, model.analyze = one_goal, support
    q = WHEN + ("谁签发了车票？" if extra else "")
    for adapter in (None, model):
        result = ask(adapter, text=f"{TICKET}\n{LOG}", q=q, selected=selected)
        assert result["fallback"] is None
        assert [item["text"] for item in result["items"]] == ([] if extra else [TICKET, LOG])
    assert len(model.selections) == int(not extra)
    assert len(model.plans) == 1


@pytest.mark.parametrize("selected", [False, True])
def test_silver_key_api_review_and_rewind(tmp_path, monkeypatch, selected):
    first = "周岚把银钥匙交给林越。"
    second = "林越把银钥匙藏进了第三座灯塔的石壁里。"
    text = first + "\n" + second
    question = "周岚把银钥匙交给了谁，接手者将它藏在哪里？"
    follow = {**FOLLOW, "term": "林越"}
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "1")
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")
    with TestClient(create_app(tmp_path, samples=False)) as client:
        book = client.post("/api/books", files={"file": ("key.txt", text.encode())}).json()
        path = "/api/books/" + book["id"]
        for cursor in (31, 11, 31):
            book = client.patch(
                path + "/progress",
                json={"revision": book["revision"], "cursor": cursor, "confirm": True},
            ).json()
            body = {"revision": book["revision"], "question": question}
            if selected:
                body["selection"] = {"start": 0, "end": 2}
            for mode in ("rules", "search", "reselect", "group"):
                repair = mode == "search"
                choices = [answer("E1"), answer("G1")] if mode == "reselect" else [answer("G1")]
                actions = [ROOT, END, follow] if repair else [ROOT, follow]
                if cursor == 11 and not repair:
                    actions.append(END)
                model = None if mode == "rules" else Model(*choices, actions=actions, anchor="周岚")
                client.app.state.agent.model = model
                result = client.post(path + "/ask", json=body).json()
                assert result["fallback"] is None and result["revision"] == book["revision"]
                assert result["engine"] == ("model" if model else "rules")
                assert len(result["steps"]) == 2
                if cursor == 11:
                    assert result["items"] == [] and result["status"] == "INSUFFICIENT"
                    if model:
                        assert model.stages.count("review_search") == 1
                        assert not model.selections and second not in str(model.plans)
                    continue
                assert result["status"] == ("EVIDENCE" if model else "RAW_ONLY")
                assert result["items"] == [
                    {"start": 0, "end": 11, "line": 1, "kind": "QUOTE", "text": first},
                    {"start": 12, "end": 31, "line": 2, "kind": "QUOTE", "text": second},
                ]
                if model:
                    assert model.stages.count("review_search") == int(repair)
                    assert len(model.selections) == 1 + (mode == "reselect")


@pytest.mark.parametrize("highlight", [False, True])
@pytest.mark.parametrize(
    "anchor,question,lines,wrong",
    [
        (
            "通告",
            "通告的发出时间与值班记录一致吗？",
            ["文员发出通告，时间为08:20。", "值班记录显示通告于八点二十分发出。"],
            "文员发出通告，开会时间为08:20。",
        ),
        (
            "姜叔",
            "姜叔给谁修补过雨伞，收了酬金吗？",
            ["姜叔给陶平修补了雨伞，却没收酬金。"],
            "姜叔给陶平修补了雨伞，陶平收了酬金。",
        ),
    ],
)
def test_same_event_across_clauses_at_both_entries(ask, highlight, anchor, question, lines, wrong):
    selected = anchor if highlight else False
    for first, expected in [(lines[0], lines), (wrong, [])]:
        text = "\n".join([first, *lines[1:]])
        model = Model(answer("G1"), actions=[SEARCH, END], anchor=anchor)
        for adapter in (None, model):
            result = ask(adapter, text=text, q=question, selected=selected)
            assert result["fallback"] is None
            assert [item["text"] for item in result["items"]] == expected
            assert all(text[i["start"] : i["end"]] == i["text"] for i in result["items"])
        assert len(model.selections) == int(bool(expected))
        assert "review_search" not in model.stages
    early = ask(text="\n".join(lines), q=question, selected=selected, cursor=lines[0].index("，"))
    assert not early["items"]


class InscriptionModel(Model):
    """Deliberately plan a single goal and select by passage, independent of search rank."""

    async def understand(self, data):
        return {"intent": "search", "goals": ["核对原文"], "anchor": self.anchor}

    async def analyze(self, data):
        return {"support": [list(data["evidence"])]}

    async def reflect(self, data):
        self.selections.append(data)
        choice = next(self.choices)
        if choice == "group":
            return answer("G1")
        order = data["reading_order"]
        if choice == "both":
            return answer(*reversed(order))
        return answer(order[0] if choice == "action" else order[-1])


@pytest.mark.parametrize("selected", [None, "段秋", "木牌"])
@pytest.mark.parametrize("choice", ["rules", "action", "mark", "both", "group"])
def test_inscription_selection_and_rewind(tmp_path, monkeypatch, selected, choice):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "0")
    first = "段秋取出一块白色木牌。"
    last = "白色木牌背面刻着晨星。"
    text = first + "\n第二章 山路\n" + last
    q = "段秋取出的木牌背面刻了什么？"
    store = Store(tmp_path, "rules")
    with closing(store.db):
        book = store.add("inscription.txt", text.encode())
        selection = None
        if selected:
            start = first.index(selected)
            selection = Span(start, start + len(selected))
        for cursor in (len(text), len(first), len(text)):
            book = store.progress(
                book["id"], Change(revision=book["revision"], cursor=cursor, confirm=True)
            )
            full = cursor == len(text)
            model = None
            if choice != "rules":
                model = InscriptionModel(choice, actions=[SEARCH], anchor="段秋")
            result = asyncio.run(
                ReadingAgent(store, model).run(book["id"], book["revision"], selection, q)
            )
            assert result["fallback"] is None and result["revision"] == book["revision"]
            assert result["engine"] == ("model" if model else "rules")
            if model:
                assert len(model.selections) == int(full)
                if full:
                    data = model.selections[0]
                    assert [data["evidence"][i] for i in data["reading_order"]] == [first, last]
                else:
                    assert last not in str(model.plans)
            if not full or choice in {"action", "mark"}:
                assert result["status"] == "INSUFFICIENT" and result["items"] == []
            else:
                assert result["status"] == ("EVIDENCE" if model else "RAW_ONLY")
                assert [item["text"] for item in result["items"]] == [first, last]
                assert [item["line"] for item in result["items"]] == [1, 3]
                for item in result["items"]:
                    assert text[item["start"] : item["end"]] == item["text"]


@pytest.mark.parametrize("selected", [False, True, "木牌"])
@pytest.mark.parametrize(
    "second",
    [
        "黑色木牌背面刻着晨星。",
        "背面刻着晨星。",
        "它的背面刻着晨星。",
        "白色木牌背面刻着晨星。\n白色木牌背面刻着暮云。",
    ],
)
def test_inscription_rejects_wrong_object_ellipsis_across_chapters_or_conflict(
    ask, selected, second
):
    text = "段秋取出一块白色木牌。\n第二章 山路\n" + second
    q = "段秋取出的木牌背面刻了什么？"
    model = InscriptionModel("action", actions=[SEARCH], anchor="段秋")
    for adapter in (None, model):
        result = ask(adapter, text=text, q=q, selected=selected)
        assert result["fallback"] is None
        assert result["status"] == "INSUFFICIENT" and result["items"] == []
    assert not model.selections


@pytest.mark.parametrize("selected", [False, True, "木牌"])
@pytest.mark.parametrize("second", ["mark", "both"])
def test_inscription_reselection_cannot_merge_partial_choices(ask, selected, second):
    lines = ["段秋取出一块白色木牌。", "背面刻着晨星。"]
    model = InscriptionModel("action", second, actions=[SEARCH], anchor="段秋")
    result = ask(model, text="\n".join(lines), q="段秋取出的木牌背面刻了什么？", selected=selected)
    assert result["fallback"] is None and len(result["steps"]) == 1
    assert [i["text"] for i in result["items"]] == (lines if second == "both" else [])
    first, retry = model.selections
    assert retry["review"]["missing_ids"] == first["reading_order"][1:]
