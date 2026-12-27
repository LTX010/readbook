"""Open a server-authorized prefix and revalidate its revision after waits."""

from collections.abc import Callable
from dataclasses import dataclass

from ...text import Prefix, Problem, Snapshot
from ..contracts import QuestionRequest


@dataclass(frozen=True)
class ScopeGuard:
    snapshot: Snapshot
    check: Callable

    def recheck(self):
        self.check(self.snapshot.book_id, self.snapshot.revision)


def open_prefix(store, request: QuestionRequest) -> Prefix:
    if not request.question.strip() or len(request.question) > 200:
        raise Problem()
    return store.visible(request.book_id, request.revision)
