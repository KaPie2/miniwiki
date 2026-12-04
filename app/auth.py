import hashlib
import secrets
import time
from typing import Annotated

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError

from app.config import Settings
from app.db import Database
from app.schemas import Credentials, Role, User, UserInput

COOKIE = "miniwiki_session"
SESSION_TTL = 60 * 60 * 12
PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))
bearer = HTTPBearer(auto_error=False, description="Токен из POST /api/v1/auth/login")


def create_user(db: psycopg.Connection, data: UserInput) -> User:
    try:
        user_id = db.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s) RETURNING id",
            (data.username, PASSWORDS.hash(data.password), data.role.value),
        ).fetchone()["id"]
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "Такой пользователь уже существует") from exc
    return User(id=user_id, username=data.username, role=data.role)


def bootstrap_admin(db: psycopg.Connection, settings: Settings) -> None:
    with db.transaction():
        db.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
        if db.execute("SELECT 1 FROM users WHERE role = %s LIMIT 1", (Role.ADMIN.value,)).fetchone():
            return
        try:
            data = UserInput(
                username=settings.admin_username, password=settings.admin_password, role=Role.ADMIN
            )
        except ValidationError:
            raise RuntimeError(
                "Проверьте MINIWIKI_ADMIN_USERNAME и MINIWIKI_ADMIN_PASSWORD "
                "(минимум 12 символов для пароля)."
            ) from None
        create_user(db, data)


def list_users(db: psycopg.Connection) -> list[User]:
    rows = db.execute("SELECT id, username, role FROM users ORDER BY username")
    return [User(**dict(row)) for row in rows]


def authenticate(db: psycopg.Connection, data: Credentials) -> User | None:
    row = db.execute(
        "SELECT id, username, role, password_hash FROM users WHERE lower(username) = lower(%s)", (data.username,)
    ).fetchone()
    try:
        PASSWORDS.verify(row["password_hash"] if row else DUMMY_HASH, data.password)
    except VerifyMismatchError:
        return None
    return User(id=row["id"], username=row["username"], role=row["role"]) if row else None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(db: psycopg.Connection, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db.transaction():
        db.execute("DELETE FROM sessions WHERE expires_at <= %s", (now,))
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
            (token_hash(token), user.id, now + SESSION_TTL),
        )
    return token


def session_user(db: psycopg.Connection, token: str) -> User | None:
    if len(token) != 43:
        return None
    row = db.execute(
        """SELECT users.id, users.username, users.role FROM sessions
           JOIN users ON users.id = sessions.user_id
           WHERE sessions.token_hash = %s AND sessions.expires_at > %s""",
        (token_hash(token), int(time.time())),
    ).fetchone()
    return User(**dict(row)) if row else None


def end_session(db: psycopg.Connection, token: str) -> None:
    with db.transaction():
        db.execute("DELETE FROM sessions WHERE token_hash = %s", (token_hash(token),))


def web_user(request: Request, db: Database) -> User | None:
    return session_user(db, request.cookies.get(COOKIE, ""))


def api_user(
    db: Database,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if credentials and (user := session_user(db, credentials.credentials)):
        return user
    raise HTTPException(401, "Требуется вход", headers={"WWW-Authenticate": "Bearer"})


def require_editor(user: User) -> None:
    if user.role not in (Role.ADMIN, Role.EDITOR):
        raise HTTPException(403, "Требуется роль editor или admin")


def require_admin(user: User) -> None:
    if user.role != Role.ADMIN:
        raise HTTPException(403, "Требуется роль admin")
