"""A candidate for a later clue must prove the requested fact, even before group selection."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent
from backend.reading_agent.contracts import Span
from backend.reading_agent.evidence.checks import numbered
from backend.reading_agent.evidence.checks.role_chain import review_occupations
from backend.storage import Store
from scripts.eval_agent import load_story
from scripts.eval_semantic import advance

JOB = "秦岚赠送画册的对象帮助了谁，受助者在剧团担任什么？"
GIFT = "秦岚把画册送给柳嘉。"
HELP = "柳嘉帮助方竹。"
POST = "方竹是剧团的灯光师。"
MOVE = "沈凌把印章锁进几号箱子，后来这个箱子被运到了哪里？"
LOCK = "沈凌把印章锁进十五号箱子。"
PLACE = "后来，十五号箱子被运到东港仓库。"


def pool(*lines):
    # Retrieval order is independent of reading order.
    return {(i * 100, i * 100 + len(s)): s for i, s in reversed(list(enumerate(lines)))}


@pytest.mark.parametrize(
    "line",
    [
        "秦岚把画册寄给柳嘉。",
        "秦岚把画册借给柳嘉。",
        "秦岚把画册还给柳嘉。",
        "柳嘉把画册送给秦岚。",
        "秦岚把相册送给柳嘉。",
        "秦岚没有把画册送给柳嘉。",
    ],
)
def test_wrong_transfer_cannot_start_occupation_chain(line):
    assert review_occupations(JOB, pool(line, HELP, POST)) == []


@pytest.mark.parametrize(
    "conflict",
    [
        "秦岚并未把画册赠给柳嘉。",
        "柳嘉从未帮助过方竹。",
        "方竹不是剧团的灯光师。",
        "后来，方竹并非剧团的灯光师。",
        "方竹并未在剧团担任灯光师。",
        "方竹是剧团的导演。",
        "另一个方竹也在这里。",
        "这里有两位柳嘉。",
        "另一个秦岚也来了。",
    ],
)
def test_entire_pool_is_checked_before_discarding_negatives(conflict):
    assert review_occupations(JOB, pool(GIFT, HELP, POST, conflict)) == []


def test_unrelated_negatives_do_not_change_the_requested_position():
    quotes = pool(
        GIFT,
        HELP,
        "方竹在剧团担任灯光师。",
        "方竹不是剧团的导演。",
        "方竹不是舞团的灯光师。",
        "方竹没有带钱。",
        "另一位柳梅也来了。",
    )
    assert review_occupations(JOB, quotes) == sorted(quotes)[:3]
    assert review_occupations(JOB, pool(GIFT, HELP, "方竹是剧团的灯光师的朋友。")) == []
    assert review_occupations(JOB, pool(GIFT, HELP, "方竹是青年剧团的灯光师。")) == []
    assert review_occupations(JOB, pool(GIFT, "柳嘉扶起方竹。", POST)) == []
    assert review_occupations(JOB, pool(GIFT, HELP, "方竹是剧团的访客。")) == []
    assert review_occupations(JOB.replace("受助者", "赠送者"), pool(GIFT, HELP, POST)) == []


@pytest.mark.parametrize(
    "line",
    [
        "沈凌看见韩青把印章锁进十五号箱子。",
        "沈凌把铜盘锁进十五号箱子。",
        "沈凌把印章放进十五号箱子。",
        "沈凌把印章锁进十五号箱子旁的抽屉。",
        "沈凌把印章放好，韩青把印章锁进十五号箱子。",
    ],
)
def test_number_is_only_a_lookup_clue(line):
    assert numbered.identifiers(MOVE, {"E1": line}) == {"E1": ["十五号箱子"]}
    assert numbered.assess(MOVE, "沈凌", pool(line, PLACE)) == []


@pytest.mark.parametrize(
    "line",
    [
        "十五号箱子只剩一件东西。",
        "十五号箱子仍在原地，五号货车被运到东港仓库。",
        "十五号箱子里的印章被运到东港仓库。",
        "十五号箱子被运走了。",
        "十五号箱子被运到了。",
        "十五号箱子被运到了某处。",
        "十五号箱子被运到了哪里？",
        "十五号箱子计划被运到东港仓库。",
        "十五号箱子被放在东港仓库。",
        "此前，十五号箱子被运到东港仓库。",
        "十五号箱子被运到东港仓库的消息被证伪。",
        "十五号箱子被运到一半。",
        "十五号箱子被要求运到东港仓库。",
        "十五号箱子被运到三点。",
    ],
)
def test_destination_must_be_bound_to_the_numbered_object(line):
    assert numbered.assess(MOVE, "沈凌", pool(LOCK, line)) == []


def test_numbered_counterevidence_and_action_binding():
    assert numbered.assess(MOVE, "沈凌", pool(LOCK, PLACE, "十五号箱子并未被运到东港仓库。")) == []
    assert numbered.assess(MOVE, "沈凌", pool(LOCK, PLACE, "沈凌没有把印章锁进十五号箱子。")) == []
    assert numbered.assess(MOVE.replace("运到", "寄到"), "沈凌", pool(LOCK, PLACE)) == []
    story = pool("沈凌将印章放入8号货舱。", "随后，工人把8号货舱搬到了北站。")
    q = "沈凌把印章放入几号货舱，随后该货舱被搬到了哪里？"
    assert numbered.assess(q, "沈凌", story) == sorted(story)


class SelectGroup:
    """The fixture decides from visible candidates, including contrary statements."""

    ready = True

    def __init__(self, hops, conflict):
        self.conflict = conflict
        self.reviewed = False
        self.hops = hops
        self.selected = False

    async def understand(self, data):
        return {
            "intent": "chain",
            "goals": ["起点", *self.hops],
            "anchor": data["anchor"] or data["question"][:2],
        }

    async def act(self, data):
        if data["goal"] == 1:
            return {"tool": "search"}
        term = self.hops[data["goal"] - 2]
        source = next(eid for eid, quote in data["evidence"].items() if term in quote)
        return {"tool": "search", "source": source, "term": term}

    async def analyze(self, data):
        return {"support": [list(data["evidence"]) for _ in data["goals"]]}

    async def reflect(self, data):
        self.reviewed = True
        if self.conflict in data["evidence"].values():
            return {"status": "CONFLICT"}
        self.selected = True
        return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}


@pytest.mark.parametrize("selection", [None, Span(0, 2)])
@pytest.mark.parametrize("use_adapter", [False, True])
@pytest.mark.parametrize(
    "question,hops,facts,conflict",
    [
        (JOB, ["柳嘉", "方竹"], [GIFT, HELP, POST], "方竹不是剧团的灯光师。"),
        (JOB, ["柳嘉", "方竹"], [GIFT, HELP, POST], "另一个方竹也来了。"),
        (MOVE, ["十五号箱子"], [LOCK, PLACE], "十五号箱子从未被运到东港仓库。"),
    ],
)
def test_conflict_blocks_group_until_rollback(
    tmp_path, selection, use_adapter, question, hops, facts, conflict
):
    visible = "\n第二章 进展\n".join(facts)
    text = visible + "\n" + conflict
    store = Store(tmp_path, "rules")
    with closing(store.db):
        key = store.add("story.txt", text.encode())["id"]
        for cursor, expected in [(len(text), []), (len(visible), facts)]:
            rev = advance(store, key, cursor)
            model = SelectGroup(hops, conflict) if use_adapter else None
            result = asyncio.run(ReadingAgent(store, model).run(key, rev, selection, question))
            assert result["fallback"] is None
            assert [item["text"] for item in result["items"]] == expected
            if model:
                assert model.reviewed and model.selected == bool(expected)


@pytest.mark.parametrize("selection", [None, Span(101, 103)])
def test_public_seed_occupation_and_rollback_without_a_model(tmp_path, selection):
    story, cases = load_story("seed")
    store = Store(tmp_path, "rules")
    with closing(store.db):
        key = store.add("seed.txt", story)["id"]
        agent = ReadingAgent(store)
        for case in cases:
            rev = advance(store, key, case["cursor"])
            answer = asyncio.run(agent.run(key, rev, selection, case["question"]))
            assert [[i["start"], i["end"]] for i in answer["items"]] == case["evidence"]


def test_matching_actor_and_item_do_not_override_the_requested_verb():
    q = JOB.replace("赠送", "寄")
    assert review_occupations(q, pool(GIFT, HELP, POST)) == []
    quotes = pool("秦岚把画册寄给柳嘉。", HELP, POST)
    assert review_occupations(q, quotes) == sorted(quotes)
    assert review_occupations(JOB.replace("帮助", "没有帮助"), pool(GIFT, HELP, POST)) == []


def test_numbered_destination_is_a_specific_attribute():
    quotes = pool(LOCK, PLACE, "十五号箱子没有被运到西港。", "十六号箱子被运到南港。")
    assert numbered.assess(MOVE, "沈凌", quotes) == sorted(quotes)[:2]
    assert numbered.assess(MOVE.replace("哪里", "哪里，谁签收"), "沈凌", quotes) == []
    assert numbered.assess(MOVE, "沈凌", pool(LOCK, PLACE, "十五号箱子没有被运走。")) == []
    assert numbered.assess(MOVE, "沈凌", pool(PLACE, LOCK)) == []
