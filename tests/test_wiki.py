from dataclasses import replace
from io import BytesIO
from zipfile import ZipFile

import pytest
from conftest import API, csrf_from, login_api, login_web, make_page
from fastapi.testclient import TestClient

from app.main import create_app


def test_health_and_openapi(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths[f"{API}/pages/{{path}}"]) == {"get", "put", "delete"}
    assert paths[f"{API}/pages"]["get"]["security"]
    assert "application/zip" in paths[f"{API}/export"]["get"]["responses"]["200"]["content"]


def test_crud_and_conflict_preserve_data(client, admin):
    assert make_page(client, admin, "/docs").status_code == 201
    created = make_page(client, admin, "/docs/nlp", tags=["Public", "NLP", "public"])
    assert created.status_code == 201
    assert created.json()["tags"] == ["nlp", "public"]
    url = created.headers["location"]
    assert client.get(url, headers=admin).json() == created.json()
    assert make_page(client, admin, "/docs/nlp").status_code == 409

    data = {
        "path": "/docs",
        "title": "Новый заголовок",
        "markdown": "# Новый текст",
        "tags": ["review"],
    }
    assert client.put(url, headers=admin, json=data).status_code == 409
    assert client.get(url, headers=admin).json() == created.json()
    data["path"] = "/guides/nlp"
    modified = client.put(url, headers=admin, json=data)
    assert modified.status_code == 200, modified.text
    assert modified.json()["tags"] == ["review"]
    assert client.get(url, headers=admin).status_code == 404
    assert client.delete(f"{API}/pages/guides/nlp", headers=admin).status_code == 204
    assert client.get(f"{API}/tags", headers=admin).json() == []


@pytest.mark.parametrize("path", ["docs/nlp", "/docs/../private", "/docs//nlp", "/Docs", "/con"])
def test_rejects_invalid_page_paths(client, admin, path):
    assert make_page(client, admin, path).status_code == 422


def test_search_tags_and_tree(client, admin):
    assert make_page(client, admin, "/docs", "Документация", "Содержание").status_code == 201
    assert (
        make_page(
            client,
            admin,
            "/docs/nlp",
            "Обработка текста",
            "Методы токенизации",
            ["public", "Учеба"],
        ).status_code
        == 201
    )
    assert make_page(client, admin, "/notes", "Проект", "Черновик").status_code == 201

    for query in ("ОбРаБоТкА", "ТОКЕНИЗАЦИИ", "  токенизации  "):
        result = client.get(f"{API}/pages", headers=admin, params={"q": query}).json()
        assert [entry["path"] for entry in result] == ["/docs/nlp"]
        assert "markdown" not in result[0]
    result = client.get(f"{API}/pages", headers=admin, params={"tag": "УЧЕБА"}).json()
    assert [entry["path"] for entry in result] == ["/docs/nlp"]
    assert client.get(f"{API}/tags", headers=admin).json() == [
        {"name": "public", "count": 1},
        {"name": "учеба", "count": 1},
    ]
    tree = client.get(f"{API}/tree", headers=admin).json()
    assert tree[0]["path"] == "/docs"
    assert tree[0]["title"] == "Документация"
    assert tree[0]["children"][0]["path"] == "/docs/nlp"


def test_zip_paths_and_content(client, roles):
    assert make_page(client, roles["editor"], "/docs", markdown="# Каталог").status_code == 201
    assert (
        make_page(
            client, roles["editor"], "/docs/nlp", markdown="строка\n", tags=["public"]
        ).status_code
        == 201
    )
    response = client.get(f"{API}/export", headers=roles["admin"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "miniwiki.zip" in response.headers["content-disposition"]
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == ["docs.md", "docs/nlp.md"]
        assert archive.read("docs.md").decode() == "# Каталог"
        assert archive.read("docs/nlp.md").decode() == "строка\n"


def test_existing_admin_and_pages_survive_restart(config):
    with TestClient(create_app(config)) as client:
        assert make_page(client, login_api(client, "admin"), "/docs").status_code == 201
    changed = replace(config, admin_username="second-admin", admin_password="different-password")
    with TestClient(create_app(changed)) as client:
        assert (
            client.get(f"{API}/pages/docs", headers=login_api(client, "admin")).status_code == 200
        )
        assert (
            client.post(
                f"{API}/auth/login",
                json={
                    "username": changed.admin_username,
                    "password": changed.admin_password,
                },
            ).status_code
            == 401
        )


def test_web_page_workflow(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    login_web(client, "admin")
    add = client.get("/new")
    assert add.status_code == 200
    values = {
        "csrf": csrf_from(add),
        "page_path": "/docs/nlp",
        "title": "Заметка",
        "markdown": "\n# Пример",
        "tags": "public, wiki",
    }
    response = client.post("/new", data=values)
    assert str(response.url).endswith("/wiki/docs/nlp")
    assert '<h1 id="section-1">Пример</h1>' in response.text
    breadcrumbs = response.text.split('aria-label="Путь страницы"', 1)[1].split("</nav>", 1)[0]
    assert breadcrumbs.count('<span aria-hidden="true">/</span>') == 2
    assert "<code>docs</code>" in breadcrumbs
    assert '<code aria-current="page">nlp</code>' in breadcrumbs
    assert "Заметка" in client.get("/", params={"q": "ПРИМЕР", "tag": "wiki"}).text
    assert client.get("/static/wiki.js").status_code == 200
    edit = client.get("/edit/docs/nlp")
    assert "\n\n# Пример</textarea>" in edit.text
    invalid = client.post("/edit/docs/nlp", data={**values, "page_path": "/UPPER"})
    assert invalid.status_code == 422 and 'value="/UPPER"' in invalid.text
    updated = client.post("/edit/docs/nlp", data={**values, "title": "Изменено"})
    assert "<h1>Изменено</h1>" in updated.text
    deleted = client.post("/delete/docs/nlp", data={"csrf": values["csrf"]})
    assert "В базе знаний пока нет страниц" in deleted.text
