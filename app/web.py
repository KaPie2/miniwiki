import secrets
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app import auth, pages
from app.api import archive_response, tag_query_value
from app.db import Database
from app.markdown import OutlineHeading, render_markdown
from app.schemas import Credentials, PageInput, PreviewInput, PreviewOutput, Role, User, UserInput

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
LOGIN_COOKIE = "miniwiki_login"
FormToken = Annotated[str, Form(max_length=128)]


class LoginRequired(Exception):
    pass


def signed_in(user: Annotated[User | None, Depends(auth.web_user)]) -> User:
    if user is None:
        raise LoginRequired
    return user


WebUser = Annotated[User, Depends(signed_in)]


def session_csrf(request: Request) -> str:
    return auth.token_hash(f"csrf:{request.cookies.get(auth.COOKIE, '')}")


def verify_csrf(actual: str, expected: str) -> None:
    if not expected or not secrets.compare_digest(actual.encode(), expected.encode()):
        raise HTTPException(403, "Форма устарела. Обновите страницу и повторите действие.")


def render(
    request: Request, template: str, *, user: User | None = None, status: int = 200, **context
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name=template,
        status_code=status,
        context={"user": user, "csrf": session_csrf(request), **context},
    )


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def login_form(
    request: Request, *, error: str = "", status: int = 200, username: str = ""
) -> HTMLResponse:
    token = secrets.token_urlsafe(32)
    response = render(
        request, "login.html", status=status, login_csrf=token, error=error, username=username
    )
    response.set_cookie(
        LOGIN_COOKIE,
        token,
        max_age=900,
        httponly=True,
        samesite="strict",
        secure=request.app.state.settings.secure_cookie,
    )
    return response


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, user: Annotated[User | None, Depends(auth.web_user)]) -> Response:
    return redirect("/") if user else login_form(request)


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    db: Database,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    csrf: FormToken,
) -> Response:
    verify_csrf(csrf, request.cookies.get(LOGIN_COOKIE, ""))
    try:
        credentials = Credentials(username=username.strip(), password=password)
        user = auth.authenticate(db, credentials)
    except ValidationError:
        user = None
    if user is None:
        return login_form(request, error="Проверьте логин и пароль.", status=401, username=username)
    old_session = request.cookies.get(auth.COOKIE)
    if old_session:
        auth.end_session(db, old_session)
    response = redirect("/")
    response.set_cookie(
        auth.COOKIE,
        auth.new_session(db, user),
        max_age=auth.SESSION_TTL,
        httponly=True,
        samesite="lax",
        secure=request.app.state.settings.secure_cookie,
    )
    response.delete_cookie(LOGIN_COOKIE)
    return response


@router.post("/logout")
def logout(request: Request, db: Database, user: WebUser, csrf: FormToken) -> RedirectResponse:
    verify_csrf(csrf, session_csrf(request))
    auth.end_session(db, request.cookies[auth.COOKIE])
    response = redirect("/login")
    response.delete_cookie(auth.COOKIE)
    return response


def workspace(db: Database, user: User) -> dict:
    available = pages.list_pages(db, user.role)
    return {"tree": pages.page_tree(available), "tag_counts": pages.tag_counts(available)}


@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    db: Database,
    user: WebUser,
    q: Annotated[str, Query(max_length=200)] = "",
    tag: Annotated[str, Query(max_length=64)] = "",
) -> HTMLResponse:
    tag = tag_query_value(tag)
    return render(
        request,
        "home.html",
        user=user,
        q=q,
        selected_tag=tag,
        results=pages.list_pages(db, user.role, query=q, tag=tag),
        **workspace(db, user),
    )


@router.get("/wiki/{path:path}", response_class=HTMLResponse)
def read_page(request: Request, db: Database, user: WebUser, path: str) -> HTMLResponse:
    page = pages.get_page(db, f"/{path}", user.role)
    outline: list[OutlineHeading] = []
    rendered = render_markdown(page.markdown, outline=outline)
    return render(
        request,
        "page.html",
        user=user,
        page=page,
        active_path=page.path,
        rendered=rendered,
        **workspace(db, user),
    )


def editor_form(
    request: Request,
    db: Database,
    user: User,
    *,
    values: dict,
    current_path: str = "",
    error: str = "",
    status: int = 200,
) -> HTMLResponse:
    return render(
        request,
        "editor.html",
        user=user,
        values=values,
        current_path=current_path,
        active_path=current_path,
        error=error,
        status=status,
        **workspace(db, user),
    )


@router.get("/new", response_class=HTMLResponse)
def new_page(request: Request, db: Database, user: WebUser) -> HTMLResponse:
    auth.require_editor(user)
    return editor_form(
        request, db, user, values={"path": "", "title": "", "markdown": "", "tags": ""}
    )


@router.get("/edit/{path:path}", response_class=HTMLResponse)
def edit_page(request: Request, db: Database, user: WebUser, path: str) -> HTMLResponse:
    auth.require_editor(user)
    page = pages.get_page(db, f"/{path}", user.role)
    return editor_form(
        request,
        db,
        user,
        current_path=page.path,
        values={**page.model_dump(), "tags": ", ".join(page.tags)},
    )


def form_error(exc: ValidationError, labels: dict[str, str]) -> str:
    error = exc.errors(include_input=False)[0]
    message = error["msg"].removeprefix("Value error, ")
    if error["type"] != "value_error":
        message = "проверьте формат или длину"
    return f"{labels.get(error['loc'][0], 'Форма')}: {message}"


def save_page(
    request: Request, db: Database, user: User, csrf: str, values: dict, current_path: str = ""
) -> Response:
    auth.require_editor(user)
    verify_csrf(csrf, session_csrf(request))
    try:
        tags = [tag for tag in values["tags"].split(",") if tag.strip()]
        data = PageInput(**{**values, "path": values["path"].strip(), "tags": tags})
        page = (
            pages.update_page(db, current_path, data)
            if current_path
            else pages.create_page(db, data)
        )
    except ValidationError as exc:
        error = form_error(
            exc, {"path": "Путь", "title": "Заголовок", "tags": "Теги", "markdown": "Markdown"}
        )
        return editor_form(
            request, db, user, values=values, current_path=current_path, error=error, status=422
        )
    except HTTPException as exc:
        return editor_form(
            request,
            db,
            user,
            values=values,
            current_path=current_path,
            error=exc.detail,
            status=exc.status_code,
        )
    return redirect(f"/wiki{page.path}")


def page_fields(
    page_path: Annotated[str, Form()],
    title: Annotated[str, Form()],
    markdown: Annotated[str, Form()] = "",
    tags: Annotated[str, Form()] = "",
) -> dict:
    return {"path": page_path, "title": title, "markdown": markdown, "tags": tags}


PageFields = Annotated[dict, Depends(page_fields)]


@router.post("/new", response_class=HTMLResponse)
def create_page(
    request: Request, db: Database, user: WebUser, values: PageFields, csrf: FormToken
) -> Response:
    return save_page(request, db, user, csrf, values)


@router.post("/edit/{path:path}", response_class=HTMLResponse)
def update_page(
    request: Request, db: Database, user: WebUser, path: str, values: PageFields, csrf: FormToken
) -> Response:
    return save_page(request, db, user, csrf, values, current_path=f"/{path}")


@router.post("/delete/{path:path}")
def delete_page(
    request: Request, db: Database, user: WebUser, path: str, csrf: FormToken
) -> RedirectResponse:
    auth.require_editor(user)
    verify_csrf(csrf, session_csrf(request))
    pages.delete_page(db, f"/{path}")
    return redirect("/")


@router.post("/preview")
def preview(
    request: Request,
    user: WebUser,
    data: PreviewInput,
    x_csrf_token: Annotated[str, Header(max_length=128)] = "",
) -> PreviewOutput:
    auth.require_editor(user)
    verify_csrf(x_csrf_token, session_csrf(request))
    return PreviewOutput(html=render_markdown(data.markdown))


@router.get("/users", response_class=HTMLResponse)
def users(request: Request, db: Database, user: WebUser) -> HTMLResponse:
    auth.require_admin(user)
    return render(
        request,
        "users.html",
        user=user,
        users=auth.list_users(db),
        roles=Role,
        **workspace(db, user),
    )


@router.post("/users", response_class=HTMLResponse)
def create_user(
    request: Request,
    db: Database,
    user: WebUser,
    csrf: FormToken,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[str, Form()],
) -> Response:
    auth.require_admin(user)
    verify_csrf(csrf, session_csrf(request))
    try:
        data = UserInput(username=username.strip(), password=password, role=role)
        with db.transaction():
            auth.create_user(db, data)
    except (ValidationError, HTTPException) as exc:
        error = (
            form_error(exc, {"username": "Логин", "password": "Пароль", "role": "Роль"})
            if isinstance(exc, ValidationError)
            else exc.detail
        )
        return render(
            request,
            "users.html",
            user=user,
            users=auth.list_users(db),
            roles=Role,
            username=username,
            chosen_role=role,
            error=error,
            status=422 if isinstance(exc, ValidationError) else exc.status_code,
            **workspace(db, user),
        )
    return redirect("/users")


@router.get("/export")
def export(db: Database, user: WebUser) -> StreamingResponse:
    auth.require_admin(user)
    return archive_response(db)
