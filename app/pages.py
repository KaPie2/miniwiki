from collections import Counter
from datetime import UTC, datetime
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile

import psycopg
from fastapi import HTTPException

from app.schemas import Page, PageInput, PageSummary, Role, TagCount, TreeNode

VISIBLE = """(%s <> 'reader' OR EXISTS (
    SELECT 1 FROM page_tags WHERE page_id = p.id AND tag = 'public'
))"""
TAG_LIST = (
    '(SELECT array_agg(tag ORDER BY tag COLLATE "C") FROM page_tags WHERE page_id = p.id) AS tags'
)


def page_data(row: dict) -> dict:
    return {**row, "tags": row["tags"] or [], "updated_at": row["updated_at"].astimezone(UTC)}


def get_page(db: psycopg.Connection, path: str, role: Role) -> Page:
    row = db.execute(
        f"""SELECT p.path, p.title, p.markdown, p.updated_at, {TAG_LIST} FROM pages p
            WHERE p.path = %s AND {VISIBLE}""",
        (path, role.value),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Страница не найдена")
    return Page(**page_data(row))


def list_pages(
    db: psycopg.Connection, role: Role, *, query: str = "", tag: str = ""
) -> list[PageSummary]:
    term = query.strip().casefold()
    rows = db.execute(
        f"""SELECT p.path, p.title, p.updated_at, {TAG_LIST} FROM pages p
            WHERE {VISIBLE}
            AND (strpos(casefold(p.title COLLATE "pg_unicode_fast"), %s) > 0
                 OR strpos(casefold(p.markdown COLLATE "pg_unicode_fast"), %s) > 0)
            AND (%s = '' OR EXISTS (SELECT 1 FROM page_tags WHERE page_id = p.id AND tag = %s))
            ORDER BY p.path COLLATE "C" """,
        (role.value, term, term, tag, tag),
    )
    return [PageSummary(**page_data(row)) for row in rows]


def set_tags(db: psycopg.Connection, page_id: int, tags: list[str]) -> None:
    db.execute("DELETE FROM page_tags WHERE page_id = %s", (page_id,))
    db.cursor().executemany(
        "INSERT INTO page_tags (page_id, tag) VALUES (%s, %s)", [(page_id, tag) for tag in tags]
    )


def create_page(db: psycopg.Connection, data: PageInput) -> Page:
    now = datetime.now(UTC)
    try:
        with db.transaction():
            page_id = db.execute(
                "INSERT INTO pages (path, title, markdown, updated_at) VALUES (%s, %s, %s, %s) RETURNING id",
                (data.path, data.title, data.markdown, now.isoformat()),
            ).fetchone()["id"]
            set_tags(db, page_id, data.tags)
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "Страница с таким путём уже существует") from exc
    return Page(**data.model_dump(), updated_at=now)


def update_page(db: psycopg.Connection, path: str, data: PageInput) -> Page:
    now = datetime.now(UTC)
    try:
        with db.transaction():
            row = db.execute(
                """UPDATE pages SET path = %s, title = %s, markdown = %s, updated_at = %s
                   WHERE path = %s RETURNING id""",
                (data.path, data.title, data.markdown, now.isoformat(), path),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Страница не найдена")
            set_tags(db, row["id"], data.tags)
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "Страница с таким путём уже существует") from exc
    return Page(**data.model_dump(), updated_at=now)


def delete_page(db: psycopg.Connection, path: str) -> None:
    with db.transaction():
        if not db.execute("DELETE FROM pages WHERE path = %s", (path,)).rowcount:
            raise HTTPException(404, "Страница не найдена")


def page_tree(pages: list[PageSummary]) -> list[TreeNode]:
    roots: list[TreeNode] = []
    nodes: dict[str, TreeNode] = {}
    for page in pages:
        parent = ""
        for segment in page.path[1:].split("/"):
            path = f"{parent}/{segment}"
            if path not in nodes:
                node = TreeNode(segment=segment, path=path)
                siblings = nodes[parent].children if parent else roots
                siblings.append(node)
                nodes[path] = node
            parent = path
        nodes[page.path].title = page.title
    return roots


def tag_counts(pages: list[PageSummary]) -> list[TagCount]:
    counts = Counter(tag for page in pages for tag in page.tags)
    return [TagCount(name=tag, count=counts[tag]) for tag in sorted(counts)]


def markdown_archive(db: psycopg.Connection) -> BinaryIO:
    archive = SpooledTemporaryFile(max_size=2 * 1024 * 1024)
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
            for row in db.execute("SELECT path, markdown FROM pages ORDER BY path"):
                zip_file.writestr(f"{row['path'][1:]}.md", row["markdown"])
        archive.seek(0)
    except BaseException:
        archive.close()
        raise
    return archive
