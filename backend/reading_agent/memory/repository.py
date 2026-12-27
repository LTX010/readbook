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

    def lookup(self, scope: Snapshot, term, *, predicate=None, incoming=None):
        key, limit = scope.book_id, scope.cursor
        return [
            tuple(row)
            for row in self.db.execute(
                """SELECT DISTINCT subject,predicate,object,start,end
                 FROM facts WHERE book_id=? AND pipeline=? AND (subject=? OR object=?)
                 AND (? IS NULL OR predicate=?) AND end<=? AND max_input_end<=?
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
