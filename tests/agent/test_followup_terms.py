"""Decoder options stay local to the cited passage and the current planning stage."""

from types import SimpleNamespace

import pytest

from backend.reading_agent.llm.schemas import Analysis, Reflection, action_schema, output_schema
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
