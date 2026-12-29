"""Response schemas for scoped actions, evidence review and background extraction."""

import json
from copy import deepcopy
from typing import Annotated, Literal, get_args

from pydantic import Field, ValidationError, field_validator, model_validator

from ..contracts import Rejected, Strict, ToolAction
from ..guardrails.actions import ActionScope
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


class PositionGoal(Strict):
    """A location claim to verify, not permission to use a tool."""

    goal: int = Field(ge=1, le=MAX_STEPS - 1)
    tool: Literal["first", "previous"]
    target: Literal["anchor", "source"]


class TaskPlan(Strict):
    """Describe the facts to verify. A subtask does not authorize a lookup."""

    intent: Literal["search", "person", "relations", "chain", "first", "previous"]
    goals: list[Goal] = Field(min_length=1, max_length=MAX_STEPS - 1)
    anchor: str = Field(default="", max_length=24)
    positions: list[PositionGoal] = Field(default_factory=list, max_length=MAX_STEPS - 1)


Support = Annotated[list[EvidenceIds], Field(max_length=MAX_STEPS - 1)]


class Analysis(Strict):
    """Each row is conjunctive. Alternatives replace the entire matrix."""

    support: Support
    alternatives: list[Support] = Field(default_factory=list, max_length=2)
    context: EvidenceIds = Field(default_factory=list)


Gap = Literal["missing_fact", "missing_link", "wrong_target", "position_mismatch", "ambiguous"]


class Reflection(Strict):
    """A terminal decision, one lookup request or a revision on the current pool."""

    status: Literal["EVIDENCE", "REPLAN", "REVISE_PLAN", "INSUFFICIENT", "CONFLICT"]
    items: list[Choice] = Field(default_factory=list, max_length=MAX_QUOTES)
    missing_goal: int | None = Field(default=None, ge=1, le=MAX_STEPS - 1)
    source: str = Field(default="", max_length=2)
    gap: Gap | None = None
    need: str = Field(default="", min_length=1, max_length=80)

    @field_validator("need")
    @classmethod
    def bounded_need(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Expected a single non-blank verification target")
        return value.strip()

    @model_validator(mode="after")
    def check_fields(self):
        if self.status == "REVISE_PLAN" and (
            self.model_fields_set != {"status", "missing_goal", "gap", "need"}
            or self.missing_goal is None
        ):
            raise ValueError("A plan revision can only describe a goal and its problem")
        if self.status in {"CONFLICT", "INSUFFICIENT"} and (
            self.items or self.source or self.missing_goal is not None
        ):
            raise ValueError("A terminal refusal cannot authorize another action")
        if {"gap", "need"} & self.model_fields_set and (
            self.status not in {"REPLAN", "REVISE_PLAN"} or self.gap is None or not self.need
        ):
            raise ValueError("Only a correction can give a complete evidence gap")
        return self


def _check_references(schema, raw, data):
    """Check recognizable IDs even if another field failed schema validation."""
    evidence = data["evidence"]
    if schema is Analysis:
        pending = [raw.get(k) for k in ("support", "alternatives", "context")]
        while pending:
            value = pending.pop()
            if isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, dict):
                # An ID must be a literal string, never a nested action or reference.
                raise Rejected("invalid_selection") from None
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
    """Use the same per-route permissions as the server, with no semantic term filter."""
    scope = ActionScope.from_context(data)
    base = ToolAction.model_json_schema()
    hints = base["properties"].pop("query_terms")
    branches = []
    for sourced, tools in ((False, scope.root), (True, scope.follow)):
        if sourced and not tools:
            continue
        branch = deepcopy(base)
        fields = branch["properties"]
        if sourced:
            fields["source"] = {"type": "string", "enum": list(scope.sources)}
            fields["term"].pop("default")
            fields["term"]["minLength"] = 1
            branch["required"] = ["tool", "source", "term"]
        else:
            fields.pop("source")
            fields.pop("term")
        if "search" in tools:
            search = deepcopy(branch)
            search["properties"]["tool"]["enum"] = ["search"]
            search["properties"]["query_terms"] = hints
            if scope.rewrite_only:
                search["required"].append("query_terms")
            branches.append(search)
        others = [tool for tool in tools if tool != "search"]
        if not sourced:
            others.append("finish")
        if others:
            fields["tool"]["enum"] = others
            branches.append(branch)
    return {"anyOf": branches}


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
        fields.pop("gap")
        fields.pop("need")
        selection["required"] = ["status", "items"]
        selection["$defs"]["Choice"]["properties"]["id"]["enum"] = choices
        schema["$defs"] = selection.pop("$defs")
        branches.append(selection)
    if data.get("can_revise_plan"):
        branches.append(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "status": {"type": "string", "enum": ["REVISE_PLAN"]},
                    "missing_goal": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": len(data["goals"]),
                    },
                    "gap": {"type": "string", "enum": list(get_args(Gap))},
                    "need": {"type": "string", "minLength": 1, "maxLength": 80},
                },
                "required": ["status", "missing_goal", "gap", "need"],
            }
        )
    if data["can_replan"]:
        retry = Reflection.model_json_schema()
        retry.pop("$defs")
        fields = retry["properties"]
        fields.pop("items")
        fields["status"]["enum"] = ["REPLAN"]
        fields["missing_goal"] = {"type": "integer", "minimum": 1, "maximum": len(data["goals"])}
        retry["required"] = ["status", "missing_goal"]
        if data.get("request_gap", True):
            fields["gap"] = {"type": "string", "enum": list(get_args(Gap))}
            fields["need"].pop("default")
            retry["required"].extend(["gap", "need"])
        else:
            fields.pop("gap")
            fields.pop("need")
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
        if "previous_plan" in data:
            schema["properties"]["anchor"]["enum"] = [data["anchor"]]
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
