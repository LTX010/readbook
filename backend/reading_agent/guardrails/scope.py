"""Open a server-authorized prefix and revalidate its revision after waits."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from ...text import Prefix, Problem, Snapshot
from ..contracts import QuestionRequest


@dataclass(frozen=True)
class ScopeGuard:
    snapshot: Snapshot
    check: Callable

    def recheck(self):
        state = self.check(self.snapshot.book_id, self.snapshot.revision)
        if (state["id"], state["revision"], state["cursor"]) != (
            self.snapshot.book_id,
            self.snapshot.revision,
            self.snapshot.cursor,
        ):
            raise Problem("SCOPE_CHANGED", 409)

    @contextmanager
    def activate(self):
        # Per-task state keeps simultaneous requests on the same model isolated.
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)


_current: ContextVar[ScopeGuard | None] = ContextVar("reading_scope", default=None)


def check_before_send():
    """The user may have rolled back or removed the book while we waited."""
    guard = _current.get()
    if guard is not None:
        guard.recheck()


def open_prefix(store, request: QuestionRequest) -> Prefix:
    if not request.question.strip() or len(request.question) > 200:
        raise Problem()
    return store.visible(request.book_id, request.revision)
