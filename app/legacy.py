"""One-time import of an earlier MiniWiki database into a fresh PostgreSQL schema."""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql


def import_sqlite(db: psycopg.Connection, path: Path) -> None:
    tables = {
        "users": ("id", "username", "password_hash", "role"),
        "pages": ("id", "path", "title", "markdown", "updated_at"),
        "page_tags": ("page_id", "tag"),
        "sessions": ("token_hash", "user_id", "expires_at"),
    }
    # The previous wiki container has stopped. SQLite can replay its WAL in a writable copy.
    with TemporaryDirectory() as directory:
        snapshot = Path(directory) / "wiki.db"
        shutil.copyfile(path, snapshot)
        wal = Path(str(path) + "-wal")
        if wal.is_file():
            shutil.copyfile(wal, str(snapshot) + "-wal")
        with closing(sqlite3.connect(snapshot)) as old:
            _copy_tables(db, old, tables)


def _copy_tables(db, old, tables):
    old.execute("BEGIN")
    for table, fields in tables.items():
        columns = sql.SQL(", ").join(map(sql.Identifier, fields))
        insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table),
            columns,
            sql.SQL(", ").join(sql.Placeholder() for _ in fields),
        )
        rows = old.execute(f"SELECT {', '.join(fields)} FROM {table}")
        with db.cursor() as cursor:
            cursor.executemany(insert, rows)
    for table in ("users", "pages"):
        db.execute(
            sql.SQL(
                "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                "coalesce(max(id), 1), max(id) IS NOT NULL) FROM {}"
            ).format(sql.Identifier(table)),
            (table,),
        )
