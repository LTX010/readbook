"""Request bodies. Reading limits come from the server, never the request."""

from pydantic import Field

from ..reading_agent.contracts import Strict


class Range(Strict):
    start: int
    end: int


class Version(Strict):
    revision: int


class Change(Version):
    view_offset: int | None = None
    cursor: int | None = None
    confirm: bool = False
    auto_chapter: int | None = Field(default=None, ge=1)


class Selected(Version):
    selection: Range


class Lookup(Selected):
    before: int | None = None


class Find(Version):
    term: str = Field(min_length=1, max_length=24)


class Ask(Version):
    selection: Range | None = None
    question: str = Field(min_length=1, max_length=200)
