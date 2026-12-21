"""Read rosbag2 storage directly, without loading image or point-cloud blobs."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from ..model import Sample
from .cdr import PREFIX, decode


def read_db(path: Path) -> Iterator[Sample]:
    """Use message ID order to retain clock reversals. Never create a database."""
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            rows = db.execute(
                """
                SELECT t.name, t.type, t.serialization_format, m.timestamp,
                       length(m.data), substr(m.data,1,?), typeof(m.data)
                FROM messages m LEFT JOIN topics t ON t.id=m.topic_id
                ORDER BY m.id
            """,
                (PREFIX,),
            )
            for topic, kind, encoding, time_ns, size, data, storage in rows:
                if topic is None or storage != "blob":
                    raise ValueError(f"{path.name}: orphan message or invalid payload")
                yield decode(topic, kind, encoding, time_ns, size, data)
    except sqlite3.Error as exc:
        raise ValueError(f"{path.name}: cannot read rosbag2 database: {exc}") from exc
