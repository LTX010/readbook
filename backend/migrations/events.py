"""Install the rebuildable event index in the same transaction as the schema version."""

import sqlite3

VERSION = 3
EVENT_VERSION = 1
BASE = {
    "books": "id filename n_chars starts cover touched cursor view_offset revision",
    "originals": "book_id body",
    "jobs": "book_id start end pipeline state attempts priority",
    "facts": "book_id start end max_input_end pipeline subject predicate object",
}
COLUMNS = "book_id pipeline block_start start end max_input_end subject verb object item"
EVENTS = """
    CREATE TABLE events(
        book_id TEXT NOT NULL, pipeline TEXT NOT NULL, block_start INTEGER NOT NULL,
        start INTEGER NOT NULL, end INTEGER NOT NULL, max_input_end INTEGER NOT NULL,
        subject TEXT NOT NULL, verb TEXT NOT NULL, object TEXT NOT NULL, item TEXT NOT NULL,
        kind TEXT NOT NULL, event_version INTEGER NOT NULL,
        CHECK(block_start<=start AND start<end AND end<=max_input_end),
        PRIMARY KEY(book_id,pipeline,block_start,max_input_end,start,end,verb,subject,object,item),
        FOREIGN KEY(book_id,block_start,max_input_end,pipeline)
            REFERENCES jobs(book_id,start,end,pipeline) ON DELETE CASCADE
    )
"""


def preflight(db):
    """Reject unknown schemas before enabling WAL or installing missing tables."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if version == 0 and not tables:
        return version
    if version not in (1, 2, VERSION):
        raise sqlite3.DatabaseError("Unsupported reader database version")
    expected = dict(BASE)
    if version == 2:
        expected["jobs"] += " events_ready"
        expected["events"] = COLUMNS
    if version == VERSION:
        expected["jobs"] += " event_version claim_id"
        expected["events"] = COLUMNS + " kind event_version"
    if version == 1 and "events" in tables:
        raise sqlite3.DatabaseError("Unknown event schema")
    for table, names in expected.items():
        if {r[1] for r in db.execute(f"PRAGMA table_info({table})")} != set(names.split()):
            raise sqlite3.DatabaseError(f"Incompatible reader table {table}")
    return version


def migrate(db, version):
    if version == VERSION:
        return
    if version == 2:
        # Only the experimental derived index is disposable. Do not replay extraction.
        db.execute("DROP TABLE events")
        db.execute("DROP INDEX IF EXISTS pending_events")
        db.execute("ALTER TABLE jobs DROP COLUMN events_ready")
    db.execute("ALTER TABLE jobs ADD COLUMN event_version INTEGER NOT NULL DEFAULT 0")
    db.execute("ALTER TABLE jobs ADD COLUMN claim_id TEXT")
    db.execute(EVENTS)
    db.execute("CREATE INDEX pending_events ON jobs(pipeline,event_version,book_id,end)")
    for field in ("subject", "object", "item"):
        db.execute(f"CREATE INDEX event_{field} ON events(book_id,pipeline,{field},max_input_end)")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Reader has orphaned records")
    db.execute(f"PRAGMA user_version = {VERSION}")
