import os
import re
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.config import Settings
from app.main import create_app

TEST_PASSWORD = "miniwiki-test-password"
API = "/api/v1"


@pytest.fixture
def config():
    dsn = os.environ["MINIWIKI_TEST_DATABASE_URL"]
    schema = "wiki_test_" + uuid4().hex
    identifier = sql.Identifier(schema)
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            yield Settings(
                make_conninfo(dsn, options=f"-c search_path={schema}"), "admin", TEST_PASSWORD
            )
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


@pytest.fixture
def client(config):
    with TestClient(create_app(config)) as test_client:
        yield test_client


def login_api(client, username, password=TEST_PASSWORD):
    response = client.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def csrf_from(response):
    token = re.search(r'name="csrf" value="([^\"]+)"', response.text)
    assert token, response.text
    return token[1]


def login_web(client, username, password=TEST_PASSWORD):
    response = client.post(
        "/login",
        data={"username": username, "password": password, "csrf": csrf_from(client.get("/login"))},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return response


@pytest.fixture
def admin(client):
    return login_api(client, "admin")


@pytest.fixture
def roles(client, admin):
    result = {"admin": admin}
    for role in ("editor", "reader"):
        response = client.post(
            f"{API}/users",
            headers=admin,
            json={"username": role, "password": TEST_PASSWORD, "role": role},
        )
        assert response.status_code == 201, response.text
        result[role] = login_api(client, role)
    return result


def make_page(client, headers, path, title="Учебная страница", markdown="Текст", tags=()):
    return client.post(
        f"{API}/pages",
        headers=headers,
        json={
            "path": path,
            "title": title,
            "markdown": markdown,
            "tags": list(tags),
        },
    )
