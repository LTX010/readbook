"""Response schemas for evidence selection and background extraction."""

from typing import Literal

from pydantic import Field

from ..contracts import Strict
from ..guardrails.budget import MAX_CITATIONS


class Choice(Strict):
    id: str
    kind: Literal["GUESS", "SELF_REPORT", "REPORTED", "QUOTE"]


class Answer(Strict):
    status: Literal["EVIDENCE", "INSUFFICIENT"]
    items: list[Choice] = Field(max_length=MAX_CITATIONS)


class Link(Strict):
    id: str
    subject: str
    predicate: Literal["GIVE", "WITH", "HELP", "SELF_ID"]
    object: str


class Links(Strict):
    items: list[Link] = Field(max_length=12)
