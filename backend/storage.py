import json
import sqlite3
import time
from bisect import bisect_right
from pathlib import Path
from uuid import uuid4

from .migrations import DDL, initialize
from .reading_agent.memory.repository import FactRepository
from .text import Problem, Snapshot, TextIndex, chapters, chunks, decode

BOOK_FIELDS = """id, filename, n_chars, cover, touched, cursor, view_offset, revision,
                 json_array_length(starts) AS chapter_count"""
META = f"SELECT {BOOK_FIELDS} FROM books"


class Store:
    """Short synchronous transactions on the single application event loop."""

    def __init__(self, directory: Path, pipeline: str, samples=False):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "reader.sqlite")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(DDL)
        self.pipeline = pipeline
        self.facts = FactRepository(self.db, pipeline)
        self.cached_id = self.cached_text = None
        with self.db:
            self.db.execute("UPDATE jobs SET state='queued' WHERE state='running'")
            initialize(self.db, self._seed_samples if samples else None)
            # A different pipeline may have advanced or reset the shared cursor.
            # Each queue covers a contiguous prefix. Avoid loading unchanged books.
            stale = self.db.execute(
                """SELECT id,cursor FROM books b WHERE cursor != COALESCE(
                   (SELECT MAX(end) FROM jobs WHERE book_id=b.id AND pipeline=?), 0)""",
                (pipeline,),
            ).fetchall()
            for key, cursor in stale:
                self.queue(key, cursor)

    def _seed_samples(self):
        for path in sorted((Path(__file__).parent.parent / "samples").glob("*.txt")):
            self._add(path.name[2:], decode(path.read_bytes()), int(path.name[0]), 0)

    def books(self):
        # Shelf navigation follows the last viewport, independently of the
        # confirmed prefix. Read only chapter offsets, never the book bodies.
        rows = self.db.execute(
            f"SELECT {BOOK_FIELDS}, starts FROM books ORDER BY touched DESC, rowid"
        )
        result = []
        for row in rows:
            book = dict(row)
            book["view_chapter"] = bisect_right(json.loads(book.pop("starts")), book["view_offset"])
            result.append(book)
        return result

    def meta(self, key, revision=None):
        row = self.db.execute(META + " WHERE id=?", (key,)).fetchone()
        if not row:
            raise Problem("BOOK_NOT_FOUND", 404)
        if revision is not None and row["revision"] != revision:
            raise Problem("SCOPE_CHANGED", 409)
        return dict(row)

    def index(self, key):
        if self.cached_id != key:
            row = self.db.execute(
                "SELECT body,starts FROM books JOIN originals ON id=book_id WHERE id=?", (key,)
            ).fetchone()
            if not row:
                raise Problem("BOOK_NOT_FOUND", 404)
            self.cached_text = TextIndex(row[0], json.loads(row[1]))
            self.cached_id = key
        return self.cached_text

    def visible(self, key, revision):
        meta = self.meta(key, revision)
        return self.index(key).prefix(Snapshot(key, revision, meta["cursor"]))

    def _add(self, filename, text, cover, touched):
        key = uuid4().hex
        self.db.execute(
            """INSERT INTO books(id,filename,n_chars,starts,cover,touched)
                          VALUES(?,?,?,?,?,?)""",
            (key, filename, len(text), json.dumps(chapters(text)), cover, touched),
        )
        self.db.execute("INSERT INTO originals VALUES(?,?)", (key, text))
        return self.meta(key)

    def add(self, filename, data):
        if not filename.lower().endswith(".txt"):
            raise Problem("INVALID_TEXT")
        with self.db:
            return self._add(
                filename, decode(data), sum(map(ord, filename)) % 4, time.time_ns() // 1000
            )

    def delete(self, key):
        self.meta(key)
        with self.db:
            self.db.execute("DELETE FROM books WHERE id=?", (key,))
        if key == self.cached_id:
            self.cached_text = self.cached_id = None

    def progress(self, key, change):
        prev = self.meta(key, change.revision)
        view = change.view_offset if change.view_offset is not None else prev["view_offset"]
        cursor = prev["cursor"] if change.cursor is None else change.cursor
        if change.auto_chapter is not None:
            # Derive the end from the stored chapter index. Only the chapter
            # containing the first unread code point can extend the prefix.
            start, stop = self.index(key).chapter_bounds(change.auto_chapter)
            if change.confirm or change.cursor is not None or not start <= cursor < stop:
                raise Problem()
            cursor = stop
        if (
            not 0 <= view <= prev["n_chars"]
            or not 0 <= cursor <= prev["n_chars"]
            or (change.cursor is not None and not change.confirm)
        ):
            raise Problem()
        if cursor < prev["cursor"]:
            view = max(0, cursor - 1)
        changed = cursor != prev["cursor"]
        with self.db:
            updated = self.db.execute(
                """UPDATE books SET view_offset=?,cursor=?,touched=?,
                    revision=revision+? WHERE id=? AND revision=?""",
                (view, cursor, time.time_ns() // 1000, int(changed), key, change.revision),
            )
            if not updated.rowcount:
                raise Problem("SCOPE_CHANGED", 409)
            if changed:
                self.queue(key, cursor)
        return self.meta(key)

    def queue(self, key, cursor):
        # Keep completed stable blocks. A partial tail is replaced when its end changes.
        ranges = set(chunks(self.index(key).text, cursor)) if cursor else set()
        old = self.db.execute(
            "SELECT start,end,state FROM jobs WHERE book_id=? AND pipeline=?", (key, self.pipeline)
        ).fetchall()
        for a, b, state in old:
            if (a, b) in ranges and state != "running":
                ranges.remove((a, b))
            else:
                self.db.execute(
                    "DELETE FROM jobs WHERE book_id=? AND start=? AND end=? AND pipeline=?",
                    (key, a, b, self.pipeline),
                )
        self.db.executemany(
            "INSERT INTO jobs(book_id,start,end,pipeline,state) VALUES(?,?,?,?,'queued')",
            [(key, a, b, self.pipeline) for a, b in ranges],
        )

    def analysis(self, key, revision):
        self.meta(key, revision)
        rows = self.db.execute(
            """SELECT state,count(*) FROM jobs WHERE
                               book_id=? AND pipeline=? GROUP BY state""",
            (key, self.pipeline),
        )
        counts = dict(rows)
        return {
            "total": sum(counts.values()),
            "done": counts.get("done", 0),
            "failed": counts.get("failed", 0),
        }

    def retry(self, key, revision):
        self.meta(key, revision)
        with self.db:
            self.db.execute(
                """UPDATE jobs SET state='queued',attempts=0 WHERE book_id=?
                             AND pipeline=? AND state='failed'""",
                (key, self.pipeline),
            )

    def claim(self):
        row = self.db.execute(
            """SELECT book_id,b.revision,j.start,j.end FROM jobs j
            JOIN books b ON j.book_id=b.id WHERE state='queued' AND pipeline=?
            AND j.end<=b.cursor ORDER BY j.priority DESC,b.touched DESC,j.end DESC LIMIT 1""",
            (self.pipeline,),
        ).fetchone()
        if not row:
            return None
        key, rev, a, b = row
        with self.db:
            self.db.execute(
                """UPDATE jobs SET state='running', attempts=attempts+1
                WHERE book_id=? AND start=? AND end=? AND pipeline=?""",
                (key, a, b, self.pipeline),
            )
        return (key, rev, a, b)

    def finish(self, job, edges):
        key, rev, a, b = job
        with self.db:
            if not self.db.execute(
                "SELECT 1 FROM books WHERE id=? AND revision=? AND cursor>=?", (key, rev, b)
            ).fetchone():
                return
            if edges is not None:
                self.facts.add(key, b, edges)
            self.db.execute(
                """UPDATE jobs SET state=CASE WHEN ? THEN 'done'
                WHEN attempts>=2 THEN 'failed' ELSE 'queued' END
                WHERE book_id=? AND start=? AND end=? AND pipeline=?""",
                (edges is not None, key, a, b, self.pipeline),
            )

    def relations(self, scope, term, positions, *, predicate=None, incoming=None):
        key = scope.book_id
        with self.db:
            self.db.executemany(
                """UPDATE jobs SET priority=1 WHERE book_id=? AND start<=?
                 AND end>? AND pipeline=? AND state='queued'""",
                [(key, p, p, self.pipeline) for p in positions],
            )
        return self.facts.lookup(scope, term, predicate=predicate, incoming=incoming)
