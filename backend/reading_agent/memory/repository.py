"""SQLite facts for one analysis pipeline. The caller owns the transaction."""

import sqlite3
from dataclasses import dataclass

from ...text import Snapshot


@dataclass(frozen=True)
class FactRepository:
    db: sqlite3.Connection
    pipeline: str

    def add(self, key, max_input_end, edges):
        self.db.executemany(
            "INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,?,?,?)",
            [
                (key, x, y, max_input_end, self.pipeline, sub, pred, obj)
                for sub, pred, obj, x, y in edges
            ],
        )

    def covered(self, scope: Snapshot) -> bool:
        """An empty query is conclusive only after the current prefix is indexed."""
        row = self.db.execute(
            """SELECT MAX(end), SUM(state != 'done') FROM jobs
               WHERE book_id=? AND pipeline=? AND end<=?""",
            (scope.book_id, self.pipeline, scope.cursor),
        ).fetchone()
        return row[0] == scope.cursor and row[1] == 0

    def lookup(self, scope: Snapshot, term, *, predicate=None, incoming=None):
        rows = self.lookup_scoped(scope, term, predicate=predicate, incoming=incoming)
        return [row[:5] for row in rows]

    def lookup_scoped(
        self, scope: Snapshot, term, *, predicate=None, incoming=None
    ) -> list[tuple[str, str, str, int, int, int]]:
        """Filter inputs before grouping identical facts, preserving their upper bound."""
        key, limit = scope.book_id, scope.cursor
        return [
            tuple(row)
            for row in self.db.execute(
                """SELECT subject,predicate,object,start,end,MAX(max_input_end)
                 FROM facts WHERE book_id=? AND pipeline=? AND (subject=? OR object=?)
                 AND (? IS NULL OR predicate=?) AND end<=? AND max_input_end<=?
                 GROUP BY subject,predicate,object,start,end
                 ORDER BY end DESC,start DESC,subject,predicate,object LIMIT 8""",
                (
                    key,
                    self.pipeline,
                    None if incoming is True else term,
                    None if incoming is False else term,
                    predicate,
                    predicate,
                    limit,
                    limit,
                ),
            )
        ]
