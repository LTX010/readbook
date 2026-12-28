"""Response schemas for scoped actions, evidence review and background extraction."""

from copy import deepcopy
from typing import Annotated, Literal

from pydantic import Field

from ..contracts import Strict, ToolAction
from ..guardrails.budget import MAX_CITATIONS, MAX_QUOTES, MAX_STEPS


class Choice(Strict):
    id: str
    kind: Literal["GUESS", "SELF_REPORT", "REPORTED", "QUOTE"]


class Link(Strict):
    id: str
    subject: str
    predicate: Literal["GIVE", "WITH", "HELP", "SELF_ID"]
    object: str


class Links(Strict):
    items: list[Link] = Field(max_length=12)


Goal = Annotated[str, Field(min_length=1, max_length=100)]
EvidenceIds = Annotated[list[str], Field(max_length=MAX_QUOTES)]


class TaskPlan(Strict):
    """Describe the facts to verify. A subtask does not authorize a lookup."""

    intent: Literal["search", "person", "relations", "chain", "first", "previous"]
    goals: list[Goal] = Field(min_length=1, max_length=MAX_STEPS - 1)
    anchor: str = Field(default="", max_length=24)


class Analysis(Strict):
    """Candidate IDs per goal, in plan order. No free-form reasoning."""

    support: list[EvidenceIds] = Field(max_length=MAX_STEPS - 1)


class Reflection(Strict):
    """Explicit citation decision or one missing goal to investigate."""

    status: Literal["EVIDENCE", "REPLAN", "INSUFFICIENT", "CONFLICT"]
    items: list[Choice] = Field(default_factory=list, max_length=MAX_CITATIONS)
    missing_goal: int | None = Field(default=None, ge=1, le=MAX_STEPS - 1)
    source: str = Field(default="", max_length=2)


def action_schema(data):
    """A follow-up always pairs an evidence ID with a literal term."""
    root = ToolAction.model_json_schema()
    fields = root["properties"]
    fields.pop("source")
    fields.pop("term")
    source = data["replan_source"]
    hints = data.get("followup_terms") if source is None else None
    # No anchored lookup is permitted during a sourced replan.
    anchored = data["tools"] if not source and data["anchor"] and not hints else ()
    fields["tool"]["enum"] = [*anchored, "finish"]
    if not data["evidence"] or source == "":
        if not data["anchor"]:
            fields["tool"]["enum"] = ["search", "finish"]
        return root
    follow = ToolAction.model_json_schema()
    fields = follow["properties"]
    fields["tool"]["enum"] = list(data["tools"])
    fields["source"]["enum"] = [source] if source else list(hints or data["evidence"])
    fields["term"]["minLength"] = 1
    fields["source"].pop("default")
    fields["term"].pop("default")
    follow["required"] = ["tool", "source", "term"]
    # For relational observations constrain a hop to an actual endpoint in
    # the cited sentence. Do not let the decoder concatenate a goal and a name.
    # Other passages retain arbitrary literal follow-ups, validated in resolve().
    linked = {}
    for eid, terms in (hints or data.get("reference_terms", {})).items():
        if eid in fields["source"]["enum"]:
            linked[eid] = set(terms)
    observations = () if hints else data.get("observations", ())
    for step in observations:
        for edge in step.get("links", []):
            eid = edge["id"]
            if eid not in fields["source"]["enum"]:
                continue
            for endpoint in (edge["subject"], edge["object"]):
                if (
                    endpoint
                    and endpoint != step["term"]
                    and len(endpoint) <= 24
                    and not any(x.isspace() for x in endpoint)
                    and endpoint in data["evidence"][eid]
                ):
                    linked.setdefault(eid, set()).add(endpoint)
    if not linked:
        return {"anyOf": [root, follow]}
    branches = [root]
    free = []
    for eid in fields["source"]["enum"]:
        if eid not in linked:
            free.append(eid)
            continue
        hop = deepcopy(follow)
        hop["properties"]["source"]["enum"] = [eid]
        hop["properties"]["term"]["enum"] = sorted(linked[eid])
        branches.append(hop)
    if free:
        fields["source"]["enum"] = free
        branches.append(follow)
    return {"anyOf": branches}


def grouped_hops(data):
    return (
        bool(data.get("joint_candidates"))
        and len(data["goals"]) > 1
        and any(step.get("source") for step in data.get("observations", ()))
    )


def message_data(model, data):
    """Keep all quotes for analysis, without repeating the retrieval log and its IDs."""
    if model is Analysis and grouped_hops(data):
        return {k: data[k] for k in ("question", "anchor", "goals", "joint_candidates", "evidence")}
    return data


def reflection_schema(data):
    """Offer only the fields used by a given terminal decision or replan."""
    branches = []
    schema = {"anyOf": branches}
    if data["evidence"] and all(data["support"]):
        choices = [*data["evidence"], *data.get("joint_candidates", {})]
        selection = Reflection.model_json_schema()
        fields = selection["properties"]
        fields["status"]["enum"] = ["EVIDENCE"]
        fields["items"]["minItems"] = 1
        fields["items"]["maxItems"] = min(MAX_CITATIONS, len(data["evidence"]))
        if grouped_hops(data) and not data.get("review"):
            choices = list(data["joint_candidates"])
            fields["items"]["maxItems"] = 1
        fields.pop("source")
        fields.pop("missing_goal")
        selection["required"] = ["status", "items"]
        selection["$defs"]["Choice"]["properties"]["id"]["enum"] = choices
        schema["$defs"] = selection.pop("$defs")
        branches.append(selection)
    if data["can_replan"]:
        retry = Reflection.model_json_schema()
        retry.pop("$defs")
        fields = retry["properties"]
        fields.pop("items")
        fields["status"]["enum"] = ["REPLAN"]
        fields["missing_goal"] = {"type": "integer", "minimum": 1, "maximum": len(data["goals"])}
        retry["required"] = ["status", "missing_goal"]
        if data["evidence"]:
            fields["source"] = {"type": "string", "enum": list(data["evidence"])}
            if not data["anchor"]:
                retry["required"].append("source")
        else:
            fields.pop("source")
        branches.append(retry)
    branches.append(
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {"status": {"type": "string", "enum": ["INSUFFICIENT", "CONFLICT"]}},
            "required": ["status"],
        }
    )
    return schema


def output_schema(model, data):
    """Constrain decoding to this stage and request. The runtime rechecks every result."""
    if model is ToolAction:
        return action_schema(data)
    if model is Reflection:
        return reflection_schema(data)
    schema = model.model_json_schema()
    fields = schema["properties"]
    if model is Links and data:
        schema["$defs"]["Link"]["properties"]["id"]["enum"] = list(data)
    if model is TaskPlan:
        if data.get("minimum_goals"):
            fields["goals"]["minItems"] = data["minimum_goals"]
        # Ask explicitly even when no text was selected. An empty anchor is valid.
        fields["anchor"].pop("default", None)
        schema["properties"] = {"anchor": fields.pop("anchor"), **fields}
        schema["required"] = ["anchor", "intent", "goals"]
    if model is Analysis:
        fields["support"]["minItems"] = fields["support"]["maxItems"] = len(data["goals"])
        ids = fields["support"]["items"]
        # A list of distinct IDs can never exceed the registered candidate count.
        choices = list(data["evidence"])
        if grouped_hops(data):
            choices = list(dict.fromkeys(i for group in data["joint_candidates"] for i in group))
        ids["maxItems"] = len(choices)
        if choices:
            ids["items"]["enum"] = choices
    return schema
