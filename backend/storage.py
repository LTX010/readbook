import json
import sqlite3
import time
from bisect import bisect_right
from pathlib import Path
from uuid import uuid4

from .memory import Event, extract_events
from .text import Problem, Snapshot, TextIndex, chapters, chunks, decode

DDL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS books(
 id TEXT PRIMARY KEY, filename TEXT, n_chars INTEGER, starts TEXT,
 cover INTEGER, touched INTEGER, cursor INTEGER DEFAULT 0,
 view_offset INTEGER DEFAULT 0, revision INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS originals(
 book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs(
 book_id TEXT REFERENCES books(id) ON DELETE CASCADE,
 start INTEGER, end INTEGER, pipeline TEXT,
 state TEXT, attempts INTEGER DEFAULT 0, priority INTEGER DEFAULT 0,
 PRIMARY KEY(book_id,start,end,pipeline)
);
CREATE TABLE IF NOT EXISTS facts(
 book_id TEXT REFERENCES books(id) ON DELETE CASCADE,
 start INTEGER, end INTEGER, max_input_end INTEGER, pipeline TEXT,
 subject TEXT, predicate TEXT, object TEXT,
 CHECK(start >= 0 AND start < end AND end <= max_input_end),
 PRIMARY KEY(book_id,pipeline,start,end,max_input_end,subject,predicate,object)
);
CREATE INDEX IF NOT EXISTS left_term ON facts(book_id,subject,max_input_end);
CREATE INDEX IF NOT EXISTS right_term ON facts(book_id,object,max_input_end);
CREATE TABLE IF NOT EXISTS events(
 book_id TEXT NOT NULL, pipeline TEXT NOT NULL, block_start INTEGER NOT NULL,
 start INTEGER NOT NULL, end INTEGER NOT NULL, max_input_end INTEGER NOT NULL,
 subject TEXT NOT NULL, verb TEXT NOT NULL, object TEXT NOT NULL, item TEXT NOT NULL,
 CHECK(block_start <= start AND start < end AND end <= max_input_end),
 PRIMARY KEY(book_id,pipeline,start,end),
 FOREIGN KEY(book_id,block_start,max_input_end,pipeline)
   REFERENCES jobs(book_id,start,end,pipeline) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS event_block ON events(book_id,block_start,max_input_end,pipeline);
CREATE INDEX IF NOT EXISTS event_subject ON events(book_id,pipeline,subject);
CREATE INDEX IF NOT EXISTS event_object ON events(book_id,pipeline,object);
CREATE INDEX IF NOT EXISTS event_item ON events(book_id,pipeline,item);
"""
BOOK_FIELDS = """id, filename, n_chars, cover, touched, cursor, view_offset, revision,
                 json_array_length(starts) AS chapter_count"""
META = f"SELECT {BOOK_FIELDS} FROM books"
# A single OR scans every event for the book in SQLite. Each arm below can
# seek its own term index. Empty subjects flag possible identity conflicts.
EVENTS_BY_TERM = " UNION ALL ".join(
    f"""SELECT start,end,max_input_end,subject,verb,object,item FROM events
        WHERE book_id=?1 AND pipeline=?2 AND max_input_end<=?3 AND {condition}"""
    for condition in ("subject IN (?4, '')", "object=?4", "item=?4")
)


class Store:
    """Short synchronous transactions on the single application event loop."""

    def __init__(self, directory: Path, pipeline: str, samples=False):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "reader.sqlite")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(DDL)
        self.pipeline = pipeline
        self.cached_id = self.cached_text = None
        with self.db:
            self.db.execute("UPDATE jobs SET state='queued' WHERE state='running'")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and samples:
                for path in sorted((Path(__file__).parent.parent / "samples").glob("*.txt")):
                    self._add(path.name[2:], decode(path.read_bytes()), int(path.name[0]), 0)
            if version < 2:
                # Existing relation jobs keep their results. Only the new, local index is missing.
                self.db.execute(
                    "ALTER TABLE jobs ADD COLUMN events_ready INTEGER NOT NULL DEFAULT 0"
                )
                self.db.execute(
                    """CREATE INDEX pending_events ON jobs(pipeline,book_id,end)
                       WHERE events_ready=0"""
                )
                self.db.execute("PRAGMA user_version = 2")
            # A different pipeline may have advanced or reset the shared cursor.
            # Each queue covers a contiguous prefix. Avoid loading unchanged books.
            stale = self.db.execute(
                """SELECT id,cursor FROM books b WHERE cursor != COALESCE(
                   (SELECT MAX(end) FROM jobs WHERE book_id=b.id AND pipeline=?), 0)""",
                (pipeline,),
            ).fetchall()
            for key, cursor in stale:
                self.queue(key, cursor)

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
            current = self.db.execute(
                """SELECT events_ready FROM jobs j JOIN books b ON b.id=j.book_id
                   WHERE book_id=? AND revision=? AND cursor>=? AND j.start=? AND j.end=?
                   AND pipeline=? AND state='running'""",
                (key, rev, b, a, b, self.pipeline),
            ).fetchone()
            if not current:
                return
            if not current["events_ready"]:
                self._index_events(key, a, b)
            if edges is not None:
                self.db.executemany(
                    """INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,?,?,?)""",
                    [
                        (key, x, y, b, self.pipeline, sub, pred, obj)
                        for sub, pred, obj, x, y in edges
                    ],
                )
            self.db.execute(
                """UPDATE jobs SET state=CASE WHEN ? THEN 'done'
                WHEN attempts>=2 THEN 'failed' ELSE 'queued' END
                WHERE book_id=? AND start=? AND end=? AND pipeline=?""",
                (edges is not None, key, a, b, self.pipeline),
            )

    def _index_events(self, key, start, end):
        # The index and its coverage flag commit together, including blocks with no events.
        text = self.index(key).text
        self.db.executemany(
            """INSERT INTO events(book_id,pipeline,block_start,start,end,max_input_end,
                                  subject,verb,object,item) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ((key, self.pipeline, start, *e) for e in extract_events(text, start, end)),
        )
        self.db.execute(
            """UPDATE jobs SET events_ready=1 WHERE book_id=? AND pipeline=? AND start=? AND end=?""",
            (key, self.pipeline, start, end),
        )

    def backfill_events(self):
        """Index one legacy or model-blocked job locally, without replaying model extraction."""
        with self.db:
            block = self.db.execute(
                """SELECT book_id,start,end FROM jobs JOIN books ON id=book_id
                   WHERE pipeline=? AND events_ready=0 AND end<=cursor
                   ORDER BY touched DESC,end DESC LIMIT 1""",
                (self.pipeline,),
            ).fetchone()
            if not block:
                return False
            self._index_events(*block)
            return True

    def events(self, prefix, term):
        """Merge indexed events with matching pending blocks from the same read snapshot."""
        scope = prefix.scope
        self.meta(scope.book_id, scope.revision)
        args = (scope.book_id, self.pipeline, scope.cursor)
        for row in self.db.execute(EVENTS_BY_TERM, (*args, term)):
            yield Event(*row)
        for start, end in self.db.execute(
            """SELECT start,end FROM jobs WHERE book_id=? AND pipeline=? AND end<=?
               AND events_ready=0""",
            args,
        ):
            if prefix.text.find(term, start, end) >= 0:
                for event in extract_events(prefix.text, start, end):
                    if event.verb == "ambiguous" or term in (
                        event.subject,
                        event.object,
                        event.item,
                    ):
                        yield event

    def relations(self, scope, term, positions, *, predicate=None, incoming=None):
        key, limit = scope.book_id, scope.cursor
        with self.db:
            self.db.executemany(
                """UPDATE jobs SET priority=1 WHERE book_id=? AND start<=?
                 AND end>? AND pipeline=? AND state='queued'""",
                [(key, p, p, self.pipeline) for p in positions],
            )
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
