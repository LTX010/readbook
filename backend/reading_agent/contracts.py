"""Shared types independent of provider transport and the execution loop."""

from dataclasses import dataclass, field
from typing import Literal, NotRequired, Protocol, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..text import Prefix, Snapshot


class Rejected(ValueError):
    """An untrusted planner tried an invalid action."""


@dataclass(frozen=True)
class Span:
    start: int
    end: int


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ReadAction(Strict):
    tool: str
    source: str = Field(default="", max_length=2)
    term: str = Field(default="", max_length=24)

    @field_validator("source", "term", mode="before")
    @classmethod
    def normalize_argument(cls, value, info):
        if value is None:
            return ""
        if not isinstance(value, str):
            return value
        value = value.strip()
        return value.upper() if info.field_name == "source" else value


class Action(ReadAction):
    """One request for a read-only tool. The server resolves all positions."""

    tool: Literal["search", "relations", "first", "previous", "finish"]


class Observation(TypedDict):
    tool: str
    term: str
    source: str
    ids: list[str]
    links: NotRequired[list[dict[str, str]]]
    outcome: NotRequired[Literal["not_applicable", "miss", "hit", "conflict", "error", "not_ready"]]


class ToolAction(ReadAction):
    """The reader capabilities. Finish only returns control to the runtime."""

    tool: Literal["search", "person", "relations", "memory", "finish", "first", "previous"]


@dataclass(frozen=True)
class Origin:
    """One independently valid route to a literal span in this attempt."""

    tool: str
    dependencies: tuple[str, ...]
    max_input_end: int


@dataclass
class Evidence:
    start: int
    end: int
    max_input_end: int
    kind: str
    tools: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)
    origins: list[Origin] = field(default_factory=list)


class FactLookup(Protocol):
    def __call__(
        self, scope: Snapshot, term: str, *, predicate=None, incoming=None
    ) -> list[tuple[str, str, str, int, int, int]]: ...


EvidenceSpan = tuple[int, int]


@dataclass(frozen=True)
class EvidenceGroup:
    required_ids: tuple[str, ...]
    context_ids: tuple[str, ...] = ()
    display_ids: tuple[str, ...] = ()

    def __post_init__(self):
        required = set(self.required_ids)
        if not self.display_ids:
            object.__setattr__(
                self,
                "display_ids",
                tuple(i for i in self.required_ids if i not in self.context_ids),
            )
        if (
            not self.display_ids
            or len(required) != len(self.required_ids)
            or len(set(self.display_ids)) != len(self.display_ids)
            or len(set(self.context_ids)) != len(self.context_ids)
            or set(self.context_ids) & set(self.display_ids)
            or set(self.context_ids) | set(self.display_ids) != required
        ):
            raise Rejected("invalid_selection")


@dataclass(frozen=True)
class QuestionRequest:
    book_id: str
    revision: int
    selection: Span | None
    question: str


@dataclass(frozen=True)
class ReviewResult:
    code: Literal[
        "complete",
        "incomplete_selection",
        "abstain",
        "ready",
        "verified",
        "missing_fact",
        "conflict",
        "unverified",
        "not_applicable",
    ]
    missing_ids: tuple[str, ...] = ()
    missing_facts: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    allowed_actions: tuple[str, ...] = ()
    groups: tuple[EvidenceGroup, ...] = ()

    def feedback(self):
        return {
            "code": self.code,
            "missing_ids": list(self.missing_ids),
            "missing_facts": list(self.missing_facts),
            "source_ids": list(self.source_ids),
            "allowed_actions": list(self.allowed_actions),
        }


class QuestionTools(Protocol):
    """Capabilities available to a question session on a single prefix."""

    prefix: Prefix
    sel: Span | None
    term: str
    calls: list[str]

    def focus(self, selection: Span) -> "QuestionTools": ...

    def search(self, question, limit, budget) -> list[EvidenceSpan]: ...

    def mentions(self, before=None) -> dict: ...

    def relations(self, *, predicate, incoming, question, with_bounds=False) -> list[dict]: ...

    def person(self, limit: int) -> list[EvidenceSpan]: ...

    def memory(self) -> list[dict]: ...

    def memory_ready(self) -> bool: ...

    def context(self, start, end, *, complete) -> EvidenceSpan: ...

    def verify(self, spans) -> list[dict]: ...
