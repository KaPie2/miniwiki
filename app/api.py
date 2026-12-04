from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from starlette.background import BackgroundTask

from app import auth, pages
from app.db import Database
from app.markdown import render_markdown
from app.schemas import (
    Credentials,
    ErrorResponse,
    Page,
    PageInput,
    PageSummary,
    PreviewInput,
    PreviewOutput,
    TagCount,
    TokenResponse,
    TreeNode,
    User,
    UserInput,
    normalize_tag,
)

UNAUTHORIZED = {401: {"model": ErrorResponse, "description": "Требуется вход"}}
FORBIDDEN = {403: {"model": ErrorResponse, "description": "Недостаточно прав"}}
NOT_FOUND = {404: {"model": ErrorResponse, "description": "Страница не найдена"}}
CONFLICT = {409: {"model": ErrorResponse, "description": "Запись уже существует"}}
router = APIRouter(prefix="/api/v1")
ApiUser = Annotated[User, Depends(auth.api_user)]
QueryText = Annotated[str, Query(max_length=200, description="Подстрока в заголовке или Markdown")]
QueryTag = Annotated[str, Query(max_length=64, description="Тег страницы")]


def tag_query_value(tag: str) -> str:
    try:
        return normalize_tag(tag) if tag.strip() else ""
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/auth/login", tags=["Вход"], summary="Получить токен", responses=UNAUTHORIZED)
def login(db: Database, data: Credentials) -> TokenResponse:
    user = auth.authenticate(db, data)
    if user is None:
        raise HTTPException(
            401, "Неверный логин или пароль", headers={"WWW-Authenticate": "Bearer"}
        )
    return TokenResponse(
        access_token=auth.new_session(db, user), expires_in=auth.SESSION_TTL, user=user
    )


@router.get("/auth/me", tags=["Вход"], summary="Профиль", responses=UNAUTHORIZED)
def profile(user: ApiUser) -> User:
    return user


@router.post(
    "/auth/logout", status_code=204, tags=["Вход"], summary="Отозвать токен", responses=UNAUTHORIZED
)
def logout(
    db: Database,
    user: ApiUser,
    token: Annotated[HTTPAuthorizationCredentials, Depends(auth.bearer)],
) -> Response:
    auth.end_session(db, token.credentials)
    return Response(status_code=204)


@router.post(
    "/users",
    status_code=201,
    tags=["Пользователи"],
    summary="Добавить пользователя",
    responses=UNAUTHORIZED | FORBIDDEN | CONFLICT,
)
def add_user(db: Database, user: ApiUser, data: UserInput) -> User:
    auth.require_admin(user)
    with db.transaction():
        return auth.create_user(db, data)


@router.get("/pages", tags=["Страницы"], summary="Найти страницы", responses=UNAUTHORIZED)
def list_pages(
    db: Database, user: ApiUser, q: QueryText = "", tag: QueryTag = ""
) -> list[PageSummary]:
    return pages.list_pages(db, user.role, query=q, tag=tag_query_value(tag))


@router.post(
    "/pages",
    status_code=201,
    tags=["Страницы"],
    summary="Создать страницу",
    responses=UNAUTHORIZED | FORBIDDEN | CONFLICT,
)
def add_page(db: Database, user: ApiUser, data: PageInput, response: Response) -> Page:
    auth.require_editor(user)
    page = pages.create_page(db, data)
    response.headers["Location"] = f"/api/v1/pages{page.path}"
    return page


@router.get(
    "/pages/{path:path}",
    tags=["Страницы"],
    summary="Получить страницу по пути",
    responses=UNAUTHORIZED | NOT_FOUND,
)
def read_page(db: Database, user: ApiUser, path: str) -> Page:
    return pages.get_page(db, f"/{path}", user.role)


@router.put(
    "/pages/{path:path}",
    tags=["Страницы"],
    summary="Изменить страницу",
    responses=UNAUTHORIZED | FORBIDDEN | NOT_FOUND | CONFLICT,
)
def update_page(db: Database, user: ApiUser, path: str, data: PageInput) -> Page:
    """Если в теле передан новый путь, перемещает страницу. Дочерние пути сохраняются."""
    auth.require_editor(user)
    return pages.update_page(db, f"/{path}", data)


@router.delete(
    "/pages/{path:path}",
    status_code=204,
    tags=["Страницы"],
    summary="Удалить страницу",
    responses=UNAUTHORIZED | FORBIDDEN | NOT_FOUND,
)
def delete_page(db: Database, user: ApiUser, path: str) -> Response:
    auth.require_editor(user)
    pages.delete_page(db, f"/{path}")
    return Response(status_code=204)


@router.get("/tree", tags=["Навигация"], summary="Дерево видимых страниц", responses=UNAUTHORIZED)
def tree(db: Database, user: ApiUser) -> list[TreeNode]:
    return pages.page_tree(pages.list_pages(db, user.role))


@router.get("/tags", tags=["Навигация"], summary="Теги видимых страниц", responses=UNAUTHORIZED)
def tags(db: Database, user: ApiUser) -> list[TagCount]:
    return pages.tag_counts(pages.list_pages(db, user.role))


@router.post(
    "/preview",
    tags=["Страницы"],
    summary="Предпросмотр Markdown",
    responses=UNAUTHORIZED | FORBIDDEN,
)
def preview(user: ApiUser, data: PreviewInput) -> PreviewOutput:
    auth.require_editor(user)
    return PreviewOutput(html=render_markdown(data.markdown))


def archive_response(db: Database) -> StreamingResponse:
    archive = pages.markdown_archive(db)
    return StreamingResponse(
        iter(lambda: archive.read(65536), b""),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="miniwiki.zip"'},
        background=BackgroundTask(archive.close),
    )


@router.get(
    "/export",
    tags=["Экспорт"],
    summary="Скачать все страницы в ZIP",
    response_class=Response,
    responses=UNAUTHORIZED
    | FORBIDDEN
    | {
        200: {
            "description": "Архив Markdown",
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
)
def export(db: Database, user: ApiUser) -> StreamingResponse:
    auth.require_admin(user)
    return archive_response(db)
