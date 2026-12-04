import sqlite3
from contextlib import closing
from dataclasses import replace

from conftest import TEST_PASSWORD, login_api, make_page
from fastapi.testclient import TestClient

from app.auth import PASSWORDS
from app.main import create_app


def test_import_old_wiki_once(config, tmp_path):
    path = tmp_path / "wiki.db"
    with closing(sqlite3.connect(path)) as old, old:
        old.executescript("""
            CREATE TABLE users(id, username, password_hash, role);
            CREATE TABLE pages(id, path, title, markdown, updated_at);
            CREATE TABLE page_tags(page_id, tag);
            CREATE TABLE sessions(token_hash, user_id, expires_at);
            INSERT INTO pages VALUES (1, '/old', 'Архив', '# Текст', '2025-01-01T00:00:00Z');
            INSERT INTO page_tags VALUES (1, 'public');
        """)
        old.execute(
            "INSERT INTO users VALUES (1, 'legacy', ?, 'admin')", (PASSWORDS.hash(TEST_PASSWORD),)
        )
    settings = replace(config, legacy_path=path)
    with TestClient(create_app(settings)) as client:
        headers = login_api(client, "legacy")
        page = client.get("/api/v1/pages/old", headers=headers).json()
        assert page["tags"] == ["public"] and page["markdown"] == "# Текст"
        assert make_page(client, headers, "/new").status_code == 201
        assert client.delete("/api/v1/pages/old", headers=headers).status_code == 204
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/pages/old", headers=headers).status_code == 404
        assert client.get("/api/v1/pages/new", headers=headers).status_code == 200
