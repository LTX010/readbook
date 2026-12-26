import json
import logging
import sqlite3
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .text import MAX_BYTES, Problem, Snapshot, TextIndex, chapters, chunks, decode

GUIDE = Path(__file__).resolve().parents[1] / "samples" / "0-斗破苍穹（剧情导读）.txt"
FULL_NAME = "斗破苍穹.txt"
LEGACY_DIGEST = "1e23e961c73b2e26ba7853facab5abd39b2853805b6435c25eb1ddd519b50725"


def local_sample(directory):
    path = directory / "imports" / FULL_NAME
    try:
        with path.open("rb") as source:
            return path.name, decode(source.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return None
    except (OSError, Problem):
        logging.getLogger(__name__).warning(
            "Cannot load local sample. Check UTF-8 and 50 MiB limit."
        )
        return None


DDL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS books(
 id TEXT PRIMARY KEY, filename TEXT, n_chars INTEGER, starts TEXT,
 cover INTEGER, touched INTEGER, cursor INTEGER DEFAULT 0,
 view_offset INTEGER DEFAULT 0, revision INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS seeded_guide(
 book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS originals(
 book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portraits(
 book_id TEXT REFERENCES books(id) ON DELETE CASCADE,
 subject TEXT NOT NULL, prompt TEXT NOT NULL, evidence_end INTEGER NOT NULL,
 image TEXT NOT NULL, PRIMARY KEY(book_id,subject)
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
"""
META = """SELECT id, filename, n_chars, cover, touched, cursor, view_offset, revision,
          json_array_length(starts) AS chapter_count FROM books"""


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
            if samples:
                self._seed_sample(directory, version)
            if version < 2:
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

    def _seed_sample(self, directory, version):
        old = None
        if version == 1:
            # Never identify a reader's own import by filename alone.
            books = self.books()
            if len(books) != 1 or books[0]["filename"] != "雾港来信.txt":
                return
            old = books[0]
            if old["cover"] != 0 or old["n_chars"] != 821:
                return
            body = self.db.execute(
                "SELECT body FROM originals WHERE book_id=?", (old["id"],)
            ).fetchone()[0]
            if sha256(body.encode()).hexdigest() != LEGACY_DIGEST:
                return
        elif version >= 2:
            # A local copy may arrive after first launch. Only the bundled
            # guide can be upgraded, and an explicitly deleted book stays gone.
            row = self.db.execute("SELECT book_id FROM seeded_guide").fetchone()
            if not row:
                return
            old = self.meta(row[0])

        sample = local_sample(directory)
        if sample is None and version >= 2:
            return
        if old and not (old["cursor"] or old["revision"] or old["view_offset"]):
            self.db.execute("DELETE FROM books WHERE id=?", (old["id"],))
        touched = old["touched"] + 1 if old else 0
        if sample:
            self._add(*sample, 0, touched)
            self.db.execute("DELETE FROM seeded_guide")
        else:
            guide = self._add(GUIDE.name[2:], decode(GUIDE.read_bytes()), 0, touched)
            self.db.execute("INSERT INTO seeded_guide VALUES(?)", (guide["id"],))

    def books(self):
        return [dict(row) for row in self.db.execute(META + " ORDER BY touched DESC, rowid")]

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
            if filename == FULL_NAME:
                self.db.execute("DELETE FROM seeded_guide")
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
            if cursor < prev["cursor"]:
                self.db.execute(
                    "DELETE FROM portraits WHERE book_id=? AND evidence_end>?", (key, cursor)
                )
            if changed:
                self.queue(key, cursor)
        return self.meta(key)

    def portrait(self, scope, subject, prompt):
        row = self.db.execute(
            """SELECT image FROM portraits
               WHERE book_id=? AND subject=? AND prompt=? AND evidence_end<=?""",
            (scope.book_id, subject, prompt, scope.cursor),
        ).fetchone()
        return row[0] if row else None

    def save_portrait(self, scope, subject, prompt, end, image):
        self.meta(scope.book_id, scope.revision)
        with self.db:
            self.db.execute(
                """INSERT OR REPLACE INTO portraits
                   (book_id,subject,prompt,evidence_end,image) VALUES(?,?,?,?,?)""",
                (scope.book_id, subject, prompt, end, image),
            )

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
