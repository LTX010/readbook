"""Response schemas for scoped actions, evidence review and background extraction."""

import json
from copy import deepcopy
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from ..contracts import Rejected, Strict, ToolAction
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


Support = Annotated[list[EvidenceIds], Field(max_length=MAX_STEPS - 1)]


class Analysis(Strict):
    """Each row is conjunctive. Alternatives replace the entire matrix."""

    support: Support
    alternatives: list[Support] = Field(default_factory=list, max_length=2)
    context: EvidenceIds = Field(default_factory=list)


class Reflection(Strict):
    """Explicit citation decision or one missing goal to investigate."""

    status: Literal["EVIDENCE", "REPLAN", "INSUFFICIENT", "CONFLICT"]
    items: list[Choice] = Field(default_factory=list, max_length=MAX_QUOTES)
    missing_goal: int | None = Field(default=None, ge=1, le=MAX_STEPS - 1)
    source: str = Field(default="", max_length=2)


def _check_references(schema, raw, data):
    """Check recognizable IDs even if another field failed schema validation."""
    evidence = data["evidence"]
    if schema is Analysis:
        pending = [raw.get(k) for k in ("support", "alternatives", "context")]
        while pending:
            value = pending.pop()
            if isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str) and value not in evidence:
                raise Rejected("invalid_selection") from None
        return

    source = raw.get("source")
    if isinstance(source, str) and source and source not in evidence:
        raise Rejected("invalid_action") from None
    items = raw.get("items")
    if isinstance(items, list):
        allowed = set(evidence).union(data.get("joint_candidates", {}))
        for item in items:
            eid = item.get("id") if isinstance(item, dict) else None
            if isinstance(eid, str) and eid not in allowed:
                raise Rejected("invalid_selection") from None


def validate_response(schema, raw, data, *, from_json=False):
    """Keep ordinary format failures retryable without masking forged IDs."""
    try:
        if from_json:
            return schema.model_validate_json(raw)
        return schema.model_validate(raw)
    except ValidationError as exc:
        if schema not in (Analysis, Reflection) or any(
            e["type"] in {"json_invalid", "json_type"} for e in exc.errors(include_input=False)
        ):
            raise
        if from_json:
            raw = json.loads(raw)
        if isinstance(raw, dict):
            _check_references(schema, raw, data)
        raise


def action_schema(data):
    """Constrain search hints independently from root and sourced permissions."""
    base = ToolAction.model_json_schema()
    hints = base["properties"].pop("query_terms")
    branches = []
    for branch in _action_branches(data, base):
        tools = branch["properties"]["tool"]["enum"]
        if "search" in tools:
            search = deepcopy(branch)
            fields = search["properties"]
            fields["tool"]["enum"] = ["search"]
            fields["query_terms"] = hints
            if data.get("rewrite_only"):
                search["required"].append("query_terms")
            branches.append(search)
            tools.remove("search")
        if tools:
            branches.append(branch)
    return {"anyOf": branches}


def _action_branches(data, base):
    """A follow-up always pairs an evidence ID with a literal term."""
    root = deepcopy(base)
    fields = root["properties"]
    fields.pop("source")
    fields.pop("term")
    source = data["replan_source"]
    # No anchored lookup is permitted during a sourced replan.
    available = data["tools"] if data["anchor"] else ("search",)
    fields["tool"]["enum"] = ["finish"] if source else [*available, "finish"]
    if not data["evidence"] or source == "":
        return [root]
    follow = base
    fields = follow["properties"]
    fields["tool"]["enum"] = list(data["tools"])
    fields["source"]["enum"] = [source] if source else list(data["evidence"])
    fields["term"]["minLength"] = 1
    fields["source"].pop("default")
    fields["term"].pop("default")
    follow["required"] = ["tool", "source", "term"]
    # For relational observations constrain a hop to an actual endpoint in
    # the cited sentence. Do not let the decoder concatenate a goal and a name.
    # Other passages retain arbitrary literal follow-ups, validated in resolve().
    linked = {}
    for eid, terms in data.get("reference_terms", {}).items():
        if eid in fields["source"]["enum"]:
            linked[eid] = set(terms)
    for step in data.get("observations", []):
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
        return [root, follow]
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
    return branches


def reflection_schema(data):
    """Offer only the fields used by a given terminal decision or replan."""
    branches = []
    schema = {"anyOf": branches}
    if data["evidence"] and all(data["support"]) and data.get("can_select", True):
        choices = [*data["evidence"], *data.get("joint_candidates", {})]
        selection = Reflection.model_json_schema()
        fields = selection["properties"]
        fields["status"]["enum"] = ["EVIDENCE"]
        fields["items"]["minItems"] = 1
        fields["items"]["maxItems"] = min(
            MAX_QUOTES, len(data["evidence"]), MAX_CITATIONS + len(data.get("context", ()))
        )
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
        # Ask explicitly even when no text was selected. An empty anchor is valid.
        fields["anchor"].pop("default", None)
        schema["properties"] = {"anchor": fields.pop("anchor"), **fields}
        schema["required"] = ["anchor", "intent", "goals"]
    if model is Analysis:
        support = fields["support"]
        support["minItems"] = support["maxItems"] = len(data["goals"])
        ids = support["items"]
        ids["maxItems"] = len(data["evidence"])
        if data["evidence"]:
            ids["items"]["enum"] = list(data["evidence"])
        fields["alternatives"]["items"] = deepcopy(support)
        fields["context"] = deepcopy(ids)
    return schema
