"""Decoder options stay local to the cited passage and the current planning stage."""

from types import SimpleNamespace

import pytest

from backend.reading_agent.llm.schemas import (
    Analysis,
    Reflection,
    TaskPlan,
    action_schema,
    output_schema,
)
from backend.reading_agent.runtime import planner


def test_direction_and_source_are_bound_separately_for_each_lookup():
    passages = {
        "E1": "何杨把地图交给方岩。",
        "E2": "方岩把图纸交给贝宁。",
        "E3": "方岩把木板交给齐兰。",
        "E4": "贝宁帮助朱泉。",
        "E5": "庄捷帮助贝宁。",
    }
    observations = [{"tool": "search", "term": "方岩", "ids": ["E1", "E2", "E3"]}]
    session = SimpleNamespace(
        observations=observations,
        question="方岩把图纸交给谁，谁帮助了对方？",
        role=("", None),
        quote=passages.__getitem__,
    )
    terms = planner.followup_terms(session)
    assert terms == {"E2": ["贝宁"], "E3": ["齐兰"]}
    data = {
        "tools": ["search", "relations"],
        "anchor": "方岩",
        "evidence": {k: passages[k] for k in observations[0]["ids"]},
        "observations": observations,
        "followup_terms": terms,
        "replan_source": None,
    }
    root, *hops = action_schema(data)["anyOf"]
    assert root["properties"]["tool"]["enum"] == ["finish"]
    assert len(hops) == 2
    for branch in hops:
        fields = branch["properties"]
        (eid,) = fields["source"]["enum"]
        assert fields["term"]["enum"] == terms[eid]
        assert fields["tool"]["enum"] == data["tools"]
    observations.append({"tool": "search", "term": "贝宁", "ids": ["E2", "E4", "E5"]})
    assert planner.followup_terms(session) == {"E5": ["庄捷"]}


@pytest.mark.parametrize("tool", ["search", "person", "relations"])
def test_no_reliable_new_endpoint_does_not_invent_one(tool):
    quotes = {"E1": "安平没有把雨衣交给余芳。", "E2": "安平留下了一把伞。"}
    session = SimpleNamespace(
        observations=[{"tool": tool, "term": "安平", "ids": list(quotes)}],
        question="安平把雨衣交给谁，对方又交给谁？",
        role=("", None),
        quote=quotes.__getitem__,
    )
    assert planner.followup_terms(session) == {}


@pytest.mark.parametrize("source", ["", "E1"])
def test_only_sourced_groups_narrow_analysis_and_first_selection(source):
    evidence = {"E1": "苏淮的教练是余珊。", "E2": "苏淮牵着狗。", "E3": "余珊帮助莫岩。"}
    payload = {
        "question": "苏淮的教练帮助了谁？",
        "anchor": "苏淮",
        "observations": [{"source": source}],
        "goals": ["教练", "受助者"],
        "joint_candidates": [["E1", "E3"]],
        "evidence": evidence,
    }
    ids = output_schema(Analysis, payload)["properties"]["support"]["items"]["items"]["enum"]
    assert ids == (["E1", "E3"] if source else list(evidence))
    payload.update(
        joint_candidates={"G1": ["E1", "E3"]}, support=[["E1"], ["E3"]], can_replan=False
    )
    choices = output_schema(Reflection, payload)["$defs"]["Choice"]["properties"]["id"]
    assert choices["enum"] == (["G1"] if source else [*evidence, "G1"])
    payload["review"] = {"code": "incomplete_selection"}
    choices = output_schema(Reflection, payload)["$defs"]["Choice"]["properties"]["id"]
    assert choices["enum"] == [*evidence, "G1"]


@pytest.mark.parametrize(
    "question,maximum",
    [
        ("修好旧钟的是哪位？", 1),
        ("谁把水壶借给了白林？", 1),
        ("许洛修好旧钟了吗？", 1),
        ("许洛修好旧钟了吗，钟表后来送去了哪里？", 3),
        ("白林把水壶借给谁，对方又交给了谁？", 3),
    ],
)
def test_one_question_does_not_force_a_chain_or_collapse_other_followups(question, maximum):
    plan = output_schema(TaskPlan, {"question": question})["properties"]["goals"]
    assert (plan["minItems"], plan["maxItems"]) == (1, maximum)


def test_actor_choice_needs_explicit_support_and_can_still_abstain():
    data = {
        "question": "修好旧钟的是哪位？",
        "goals": ["维修者"],
        "evidence": {"E1": "任松捡到旧钟。", "E2": "唐云修好了旧钟。"},
        "can_replan": False,
    }
    ids = output_schema(Analysis, data)["properties"]["support"]["items"]
    assert ids["maxItems"] == 1 and ids["items"]["enum"] == ["E1", "E2"]
    data["support"] = [["E2"]]
    decision = output_schema(Reflection, data)
    assert decision["$defs"]["Choice"]["properties"]["id"]["enum"] == ["E2"]
    assert decision["anyOf"][0]["properties"]["items"]["maxItems"] == 1
    data["support"] = [[]]
    (abstain,) = output_schema(Reflection, data)["anyOf"]
    assert set(abstain["properties"]["status"]["enum"]) == {"INSUFFICIENT", "CONFLICT"}


def test_review_only_offers_the_recipient_in_the_authorized_source():
    data = {
        "anchor": "夏云",
        "tools": ["search"],
        "evidence": {"E1": "夏云把油灯交给朱宏。", "E2": "星图由夏云递给卫谦。"},
        "followup_terms": {"E1": ["朱宏"]},
        "replan_source": "E2",
        "review": {"missing_facts": ["recipient_action"]},
    }
    root, hop = action_schema(data)["anyOf"]
    assert root["properties"]["tool"]["enum"] == ["finish"]
    assert hop["properties"]["source"]["enum"] == ["E2"]
    assert hop["properties"]["term"]["enum"] == ["卫谦"]
    data["review"] = {"missing_facts": ["time_source"]}
    _, other = action_schema(data)["anyOf"]
    assert other["properties"]["source"]["enum"] == ["E2"]
    assert "enum" not in other["properties"]["term"]
