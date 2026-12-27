"""Install the rebuildable event index in the same transaction as the schema version."""

import re
import sqlite3
from contextlib import closing
from functools import cache

from .v1 import DDL

VERSION = 3
EVENT_VERSION = 2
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


# Published #42 schema (599a6da). Its primary key differs from the v3 key.
V2_EVENTS = """
    CREATE TABLE events(
        book_id TEXT NOT NULL, pipeline TEXT NOT NULL, block_start INTEGER NOT NULL,
        start INTEGER NOT NULL, end INTEGER NOT NULL, max_input_end INTEGER NOT NULL,
        subject TEXT NOT NULL, verb TEXT NOT NULL, object TEXT NOT NULL, item TEXT NOT NULL,
        CHECK(block_start <= start AND start < end AND end <= max_input_end),
        PRIMARY KEY(book_id,pipeline,start,end),
        FOREIGN KEY(book_id,block_start,max_input_end,pipeline)
            REFERENCES jobs(book_id,start,end,pipeline) ON DELETE CASCADE
    )
"""
V2_PENDING = "CREATE INDEX pending_events ON jobs(pipeline,book_id,end) WHERE events_ready=0"
ADD_VERSION = "ALTER TABLE jobs ADD COLUMN event_version INTEGER NOT NULL DEFAULT 0"
ADD_CLAIM = "ALTER TABLE jobs ADD COLUMN claim_id TEXT"


def _tokens(sql):
    # SQLite has no PRAGMA for CHECK expressions. Compare the complete known
    # definitions, including keys, defaults, nullability and FK actions.
    return re.findall(r"\w+|\S", sql.lower())


def _tables(db):
    return {
        name: _tokens(sql)
        for name, sql in db.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )
    }


@cache
def _expected(version):
    # Use SQLite's own serialization of ALTER TABLE, not the spelling of the DDL.
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(DDL)
        if version == 2:
            reference.execute("ALTER TABLE jobs ADD COLUMN events_ready INTEGER NOT NULL DEFAULT 0")
            reference.execute(V2_EVENTS)
        if version == VERSION:
            reference.execute(ADD_VERSION)
            reference.execute(ADD_CLAIM)
            reference.execute(EVENTS)
        return _tables(reference)


def preflight(db):
    """Reject unknown schemas before enabling WAL or installing missing tables."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = _tables(db)
    if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
        return version
    if version not in (1, 2, VERSION):
        raise sqlite3.DatabaseError("Unsupported reader database version")
    expected = _expected(version)
    for table, definition in expected.items():
        if tables.get(table) != definition:
            raise sqlite3.DatabaseError(f"Incompatible reader table {table}")
    if version == 1 and "events" in tables:
        raise sqlite3.DatabaseError("Unknown event schema")
    if version == 2:
        # Dropping a parent can cascade to an unrelated table. Only replace
        # the known experiment, never an extension that depends on it.
        if tables.keys() != expected.keys():
            raise sqlite3.DatabaseError("Unexpected tables in experimental database")
        pending = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='pending_events' COLLATE NOCASE"
        ).fetchone()
        if pending and _tokens(pending[0]) != _tokens(V2_PENDING):
            raise sqlite3.DatabaseError("Incompatible pending_events index")
    return version


def migrate(db, version):
    if version == VERSION:
        return
    if version == 2:
        # Recheck under the migration write lock before any destructive DDL.
        if preflight(db) != version:
            raise sqlite3.DatabaseError("Reader database changed during migration")
        # Only the experimental derived index is disposable. Do not replay extraction.
        db.execute("DROP TABLE events")
        db.execute("DROP INDEX IF EXISTS pending_events")
        db.execute("ALTER TABLE jobs DROP COLUMN events_ready")
    db.execute(ADD_VERSION)
    db.execute(ADD_CLAIM)
    db.execute(EVENTS)
    db.execute("CREATE INDEX pending_events ON jobs(pipeline,event_version,book_id,end)")
    for field in ("subject", "object", "item"):
        db.execute(f"CREATE INDEX event_{field} ON events(book_id,pipeline,{field},max_input_end)")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Reader has orphaned records")
    db.execute(f"PRAGMA user_version = {VERSION}")
