import json
import sqlite3
import time
from bisect import bisect_right
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

from .migrations import DDL, initialize
from .migrations.events import EVENT_VERSION, migrate, preflight
from .reading_agent.memory.claim_context import QuoteIndex
from .reading_agent.memory.events import Event, extract_events
from .reading_agent.memory.repository import FactRepository
from .text import Problem, Snapshot, TextIndex, chapters, chunks, decode

BOOK_FIELDS = """id, filename, n_chars, cover, touched, cursor, view_offset, revision,
                 json_array_length(starts) AS chapter_count"""
META = f"SELECT {BOOK_FIELDS} FROM books"


class Claim(NamedTuple):
    key: str
    revision: int
    start: int
    end: int
    pipeline: str
    token: str


class Store:
    """Short synchronous transactions on the single application event loop."""

    def __init__(self, directory: Path, pipeline: str, samples=False):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "reader.sqlite")
        self.db.row_factory = sqlite3.Row
        self.pipeline = pipeline
        self.facts = FactRepository(self.db, pipeline)
        self.cached_id = self.cached_text = None
        self._quotes = None
        try:
            version = preflight(self.db)
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.execute("PRAGMA journal_mode = WAL")
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if version == 0:
                    for statement in DDL.split(";"):
                        if statement.strip().startswith("CREATE"):
                            self.db.execute(statement)
                    initialize(self.db, self._seed_samples if samples else None)
                migrate(self.db, version)
                self.db.execute(
                    "UPDATE jobs SET state='queued',claim_id=NULL WHERE state='running' AND pipeline=?",
                    (pipeline,),
                )
                self._repair_queue()
            self._checked_changes = self._change_stamp()
        except BaseException:
            self.db.close()
            raise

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
            self._quotes = QuoteIndex()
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
            self._quotes = None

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

    def _covered(self, key, cursor, *, require_events=False):
        """Every block must start at the previous end, including the first at zero."""
        position = 0
        for start, end, version in self.db.execute(
            """SELECT start,end,event_version FROM jobs
               WHERE book_id=? AND pipeline=? ORDER BY start,end""",
            (key, self.pipeline),
        ):
            if start != position or not isinstance(end, int) or not position < end <= cursor:
                return False
            if require_events and version != EVENT_VERSION:
                return False
            position = end
        return position == cursor

    def _change_stamp(self):
        # total_changes covers this connection, data_version covers other writers.
        return self.db.total_changes, self.db.execute("PRAGMA data_version").fetchone()[0]

    def _repair_queue(self):
        for key, cursor in self.db.execute("SELECT id,cursor FROM books"):
            if not self._covered(key, cursor):
                self.queue(key, cursor, preserve_running=True)

    def queue(self, key, cursor, *, preserve_running=False):
        # Keep completed stable blocks. A partial tail is replaced when its end changes.
        ranges = set(chunks(self.index(key).text, cursor)) if cursor else set()
        old = self.db.execute(
            "SELECT start,end,state FROM jobs WHERE book_id=? AND pipeline=?", (key, self.pipeline)
        ).fetchall()
        for a, b, state in old:
            if (a, b) in ranges and (preserve_running or state != "running"):
                ranges.remove((a, b))
            else:
                self.db.execute(
                    "DELETE FROM jobs WHERE book_id=? AND start IS ? AND end IS ? AND pipeline=?",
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
        token = uuid4().hex
        with self.db:
            taken = self.db.execute(
                """UPDATE jobs SET state='running', attempts=attempts+1, claim_id=?
                WHERE book_id=? AND start=? AND end=? AND pipeline=? AND state='queued'
                AND EXISTS(SELECT 1 FROM books WHERE id=? AND revision=? AND cursor>=?)""",
                (token, key, a, b, self.pipeline, key, rev, b),
            )
            if taken.rowcount:
                return Claim(key, rev, a, b, self.pipeline, token)

    def release(self, job):
        """After rollback only the owner may relinquish this exact claim."""
        if self.pipeline != job.pipeline:
            return
        with self.db:
            self.db.execute(
                """UPDATE jobs SET claim_id=NULL,
                   state=CASE WHEN attempts>=2 THEN 'failed' ELSE 'queued' END
                   WHERE book_id=? AND start=? AND end=? AND pipeline=?
                     AND state='running' AND claim_id=?""",
                (job.key, job.start, job.end, job.pipeline, job.token),
            )

    def finish(self, job, edges):
        try:
            self._commit_job(job, edges)
        except Exception:
            # The claim was committed before extraction. Release it separately
            # after the entire facts/events transaction has rolled back.
            self.release(job)
            raise

    def _commit_job(self, job, edges):
        key, rev, a, b, pipeline, token = job
        if self.pipeline != pipeline:
            return
        with self.db:
            # Claim consumption, coverage and writes form one guarded transaction.
            current = self.db.execute(
                """UPDATE jobs SET state=CASE WHEN ? THEN 'done'
                   WHEN attempts>=2 THEN 'failed' ELSE 'queued' END, claim_id=NULL
                   WHERE book_id=? AND start=? AND end=? AND pipeline=?
                     AND state='running' AND claim_id=?
                     AND EXISTS(SELECT 1 FROM books WHERE id=? AND revision=? AND cursor>=?)
                   RETURNING event_version""",
                (edges is not None, key, a, b, pipeline, token, key, rev, b),
            ).fetchone()
            if current is None:
                return
            if edges is not None:
                if any(not a <= x < y <= b for *_, x, y in edges):
                    raise ValueError("Invalid fact scope")
                self.facts.add(key, b, edges)
            if current[0] != EVENT_VERSION:
                self._index_events(key, a, b)

    def _index_events(self, key, a, b):
        text = self.index(key).text
        block = (key, self.pipeline, a, b)
        self.db.execute(
            """DELETE FROM events WHERE book_id=? AND pipeline=?
               AND block_start=? AND max_input_end=?""",
            block,
        )
        self.db.executemany(
            """INSERT OR IGNORE INTO events(book_id,pipeline,block_start,start,end,max_input_end,
               subject,verb,object,item,kind,event_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                (key, self.pipeline, a, *event, "QUOTE", EVENT_VERSION)
                for event in extract_events(text, a, b, quotes=self._quotes)
            ),
        )
        self.db.execute(
            """UPDATE jobs SET event_version=? WHERE book_id=? AND pipeline=? AND start=? AND end=?""",
            (EVENT_VERSION, *block),
        )

    def backfill_events(self):
        """Rebuild one missing block locally without repeating a model relation job."""
        row = self._pending_event()
        if row is None:
            # Repair holes even without a restart. Avoid scanning unchanged
            # libraries on every idle worker tick or after each rebuilt block.
            stamp = self._change_stamp()
            if self._checked_changes == stamp:
                return False
            with self.db:
                if not self.db.in_transaction:
                    self.db.execute("BEGIN IMMEDIATE")
                self._repair_queue()
            self._checked_changes = stamp
            row = self._pending_event()
        if row is None:
            return False
        with self.db:
            self._index_events(*row)
        return True

    def _pending_event(self):
        return self.db.execute(
            """SELECT book_id,start,end FROM jobs j JOIN books b ON b.id=j.book_id
                   WHERE pipeline=? AND event_version!=? AND end<=b.cursor
                   ORDER BY b.touched DESC,end DESC LIMIT 1""",
            (self.pipeline, EVENT_VERSION),
        ).fetchone()

    def events_ready(self, scope):
        meta = self.meta(scope.book_id, scope.revision)
        return (
            scope.cursor > 0
            and scope.cursor == meta["cursor"]
            and self._covered(scope.book_id, scope.cursor, require_events=True)
        )

    def events(self, prefix, term):
        scope = prefix.scope
        self.meta(scope.book_id, scope.revision)
        args = (scope.book_id, self.pipeline, scope.cursor, EVENT_VERSION)
        for row in self.db.execute(
            """SELECT start,end,max_input_end,subject,
                      CASE WHEN kind='QUOTE' THEN verb ELSE NULL END,object,item FROM events
               WHERE book_id=? AND pipeline=? AND max_input_end<=? AND event_version=?
                 AND (subject IN (?, '') OR object=? OR item=?) ORDER BY start,end""",
            (*args, term, term, term),
        ):
            yield Event(*row)

    def relations(self, scope, term, positions, *, predicate=None, incoming=None):
        """Legacy read interface. Locations no longer change queue ordering."""
        return self.facts.lookup(scope, term, predicate=predicate, incoming=incoming)
