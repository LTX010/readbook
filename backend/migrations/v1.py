"""Original reader schema, also used to bootstrap a new database before migrations."""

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
"""


def initialize(db, seed):
    """Called inside the same transaction that recovers interrupted work."""
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        if seed is not None:
            seed()
        db.execute("PRAGMA user_version = 1")
