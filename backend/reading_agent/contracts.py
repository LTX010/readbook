"""Shared types independent of provider transport and the execution loop."""

from dataclasses import dataclass, field
from typing import Annotated, Literal, NotRequired, Protocol, TypedDict
from unicodedata import category, normalize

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


MAX_SEARCH_TERM = 12
SearchTerm = Annotated[str, Field(min_length=1, max_length=MAX_SEARCH_TERM)]


class ToolAction(Strict):
    """A scoped, read-only action. Only the server can resolve a source to a position."""

    tool: Literal["search", "person", "relations", "memory", "finish", "first", "previous"]
    source: str = Field(default="", max_length=2)
    term: str = Field(default="", max_length=24)
    query_terms: list[SearchTerm] = Field(default_factory=list, min_length=1, max_length=3)

    @field_validator("query_terms")
    @classmethod
    def search_hints(cls, words, info):
        # Only a literal from an existing source can grant a new anchor.
        if info.data.get("tool") != "search":
            raise ValueError("Only search accepts query_terms")
        terms = {normalize("NFC", word.strip()) for word in words}
        if any(
            not 1 <= len(word) <= MAX_SEARCH_TERM
            or any(ch.isspace() or category(ch).startswith("C") for ch in word)
            for word in terms
        ):
            raise ValueError("Expected nonempty literal search terms")
        return sorted(terms)

    @field_validator("source", "term", mode="before")
    @classmethod
    def normalize_argument(cls, value, info):
        if value is None:
            return ""
        if not isinstance(value, str):
            return value
        value = value.strip()
        return value.upper() if info.field_name == "source" else value


class Observation(TypedDict):
    tool: str
    term: str
    source: str
    ids: list[str]
    goal: NotRequired[int]
    new_ids: NotRequired[list[str]]
    rewritten: NotRequired[bool]
    links: NotRequired[list[dict[str, str]]]
    outcome: NotRequired[Literal["not_applicable", "miss", "hit", "conflict", "error", "not_ready"]]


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
class VerificationIssue:
    """An actionable proof requirement. Never include model text or a new source."""

    code: Literal["position_mismatch", "missing_fact", "citation_limit", "event_proof"]
    goal: int | None = None
    tool: Literal["first", "previous"] | None = None
    target: Literal["anchor", "source"] | None = None
    origin: Literal["question", "intent", "position"] | None = None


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
        "safety_block",
        "incomplete_context",
    ]
    missing_ids: tuple[str, ...] = ()
    missing_facts: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    allowed_actions: tuple[str, ...] = ()
    groups: tuple[EvidenceGroup, ...] = ()
    issues: tuple[VerificationIssue, ...] = ()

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

    def search(self, question, limit, budget, *, query_terms=None) -> list[EvidenceSpan]: ...

    def mentions(self, before=None) -> dict: ...

    def relations(self, *, predicate, incoming, question, with_bounds=False) -> list[dict]: ...

    def person(self, limit: int) -> list[EvidenceSpan]: ...

    def memory(self) -> list[dict]: ...

    def memory_ready(self) -> bool: ...

    def context(self, start, end, *, complete) -> EvidenceSpan: ...

    def verify(self, spans) -> list[dict]: ...
