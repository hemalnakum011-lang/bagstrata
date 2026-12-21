"""Read rosbag2 storage in message ID order, including recorder reversals."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from ..model import Sample
from .cdr import HEADER_FIRST, PREFIX, decode


def _incremental(db: sqlite3.Connection) -> bool:
    """Only real rowid tables can provide an unambiguous incremental BLOB handle."""
    if not hasattr(db, "blobopen"):
        return False
    # pragma_table_list is available from SQLite 3.37. Older libraries use substr.
    if sqlite3.sqlite_version_info < (3, 37):
        return False
    return bool(
        db.execute("""
        SELECT 1 FROM pragma_table_list
        WHERE schema='main' AND name='messages' AND type='table' AND wr=0
          AND NOT EXISTS (
            SELECT 1 FROM pragma_table_xinfo('messages') WHERE lower(name)='_rowid_'
          )
    """).fetchone()
    )


def read_db(path: Path) -> Iterator[Sample]:
    """Read CDR prefixes only. Never create a database or load unknown payloads."""
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            incremental = _incremental(db)
            rowid = "m._rowid_" if incremental else "NULL"
            placeholders = ",".join("?" for _ in HEADER_FIRST)
            # SQLite can materialize the entire BLOB inside substr. Only use
            # that fallback for large data when blobopen is unavailable.
            rows = db.execute(
                f"""
                SELECT t.name, t.type, t.serialization_format, m.timestamp,
                       length(m.data), typeof(m.data), {rowid},
                       CASE WHEN t.serialization_format='cdr' AND t.type IN ({placeholders})
                              AND (length(m.data)<=? OR ?)
                            THEN substr(m.data,1,?) END
                FROM messages m LEFT JOIN topics t ON t.id=m.topic_id
                ORDER BY m.id
            """,
                (*HEADER_FIRST, PREFIX, not incremental, PREFIX),
            )
            for topic, kind, encoding, time_ns, size, storage, key, data in rows:
                if topic is None or storage != "blob":
                    raise ValueError(f"{path.name}: orphan message or invalid payload")
                if (
                    incremental
                    and hasattr(db, "blobopen")
                    and size > PREFIX
                    and encoding == "cdr"
                    and kind in HEADER_FIRST
                ):
                    with db.blobopen("messages", "data", key, readonly=True) as blob:
                        data = blob.read(PREFIX)
                yield decode(topic, kind, encoding, time_ns, size, data or b"")
    except sqlite3.Error as exc:
        raise ValueError(f"{path.name}: cannot read rosbag2 database: {exc}") from exc
