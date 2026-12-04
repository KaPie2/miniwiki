import pytest
from conftest import API, TEST_PASSWORD, csrf_from, login_web, make_page


@pytest.mark.parametrize(
    "role,can_edit,can_admin",
    [
        ("admin", True, True),
        ("editor", True, False),
        ("reader", False, False),
    ],
)
def test_role_permissions(client, roles, role, can_edit, can_admin):
    admin = roles["admin"]
    user = roles[role]
    assert (
        make_page(client, admin, "/docs", "Закрытый заголовок", tags=["private"]).status_code == 201
    )
    assert make_page(client, admin, "/docs/nlp", tags=["public"]).status_code == 201
    assert client.get(f"{API}/pages/docs/nlp", headers=user).status_code == 200
    assert client.get(f"{API}/pages/docs", headers=user).status_code == (200 if can_edit else 404)
    expected_paths = ["/docs", "/docs/nlp"] if can_edit else ["/docs/nlp"]
    assert [
        item["path"] for item in client.get(f"{API}/pages", headers=user).json()
    ] == expected_paths
    assert client.get(f"{API}/tree", headers=user).json()[0]["title"] == (
        "Закрытый заголовок" if can_edit else None
    )
    result = client.get(f"{API}/pages", headers=user, params={"q": "закрытый"}).json()
    assert bool(result) == can_edit
    assert ("private" in client.get(f"{API}/tags", headers=user).text) == can_edit
    assert make_page(client, user, "/new").status_code == (201 if can_edit else 403)
    payload = {"path": "/docs/nlp", "title": "Изменения", "tags": ["public"]}
    assert client.put(f"{API}/pages/docs/nlp", headers=user, json=payload).status_code == (
        200 if can_edit else 403
    )
    assert client.delete(f"{API}/pages/docs/nlp", headers=user).status_code == (
        204 if can_edit else 403
    )
    assert client.get(f"{API}/export", headers=user).status_code == (200 if can_admin else 403)
    assert client.post(
        f"{API}/users",
        headers=user,
        json={
            "username": "new-user",
            "password": TEST_PASSWORD,
            "role": "reader",
        },
    ).status_code == (201 if can_admin else 403)


def test_public_tag_is_required_in_web_and_api(client, roles):
    assert (
        make_page(client, roles["admin"], "/private", "Закрытая", tags=["not-public"]).status_code
        == 201
    )
    assert (
        make_page(
            client,
            roles["admin"],
            "/public",
            markdown="# **Раздел**\n\n## Раздел\n\nТекст",
            tags=["public"],
        ).status_code
        == 201
    )
    assert (
        make_page(
            client, roles["admin"], "/plain", markdown="Обычный текст", tags=["public"]
        ).status_code
        == 201
    )
    login_web(client, "reader")
    article = client.get("/wiki/public")
    assert article.status_code == 200
    assert '<nav class="page-outline"' not in article.text
    assert '<h1 id="section-1"><strong>Раздел</strong></h1>' in article.text
    assert '<h2 id="section-2">Раздел</h2>' in article.text
    assert '<nav class="page-outline"' not in client.get("/wiki/plain").text
    assert "Закрытая" not in client.get("/").text
    assert client.get("/wiki/private").status_code == 404
    assert client.get("/new").status_code == 403
    assert client.get("/export").status_code == 403
    assert client.get(f"{API}/pages").status_code == 401  # A web cookie is not an API token.


def test_markdown_escapes_script_in_preview_and_page(client, admin):
    markdown = "# Привет\n\n<script>alert(1)</script>\n\n**Жирный**"
    preview = client.post(f"{API}/preview", headers=admin, json={"markdown": markdown})
    html = preview.json()["html"]
    assert "<h1>Привет</h1>" in html and "<strong>Жирный</strong>" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert make_page(client, admin, "/docs/xss", markdown=markdown).status_code == 201
    login_web(client, "admin")
    page = client.get("/wiki/docs/xss")
    assert html.replace("<h1>", '<h1 id="section-1">', 1) in page.text
    assert "<script>alert(1)</script>" not in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


def test_csrf_and_logout(client, admin):
    assert (
        client.post(
            "/login",
            data={
                "username": "admin",
                "password": TEST_PASSWORD,
                "csrf": "wrong",
            },
        ).status_code
        == 403
    )
    login = login_web(client, "admin")
    assert "HttpOnly" in login.headers["set-cookie"]
    csrf = csrf_from(client.get("/new"))
    assert client.post("/preview", json={"markdown": "# Тест"}).status_code == 403
    preview = client.post("/preview", json={"markdown": "# Тест"}, headers={"X-CSRF-Token": csrf})
    assert preview.json()["html"] == "<h1>Тест</h1>\n"
    assert (
        client.post(
            "/new",
            data={
                "csrf": "wrong",
                "title": "Статья",
                "page_path": "/docs",
            },
        ).status_code
        == 403
    )
    assert client.post("/logout", data={"csrf": csrf}, follow_redirects=False).status_code == 303
    assert client.get("/", follow_redirects=False).status_code == 303
    assert client.post(f"{API}/auth/logout", headers=admin).status_code == 204
    assert client.get(f"{API}/auth/me", headers=admin).status_code == 401


def test_invalid_credentials_are_hidden_in_error(client, admin):
    password = "A" * 257
    response = client.post(f"{API}/auth/login", json={"username": "admin", "password": password})
    assert response.status_code == 422
    assert password not in response.text
    response = client.post(f"{API}/auth/login", json={"username": "admin", "password": "wrong"})
    assert response.status_code == 401
