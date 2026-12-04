import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

PATH_SEGMENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESERVED_SEGMENT = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])")
USERNAME = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$"
MARKDOWN_LIMIT = 200_000

MarkdownText = Annotated[str, StringConstraints(max_length=MARKDOWN_LIMIT)]


class Role(StrEnum):
    ADMIN = "admin"
    EDITOR = "editor"
    READER = "reader"


def normalize_tag(value: str) -> str:
    tag = value.strip().casefold()
    if not 1 <= len(tag) <= 32 or not all(char.isalnum() or char == "-" for char in tag):
        raise ValueError("Тег должен содержать от 1 до 32 букв, цифр или дефисов")
    return tag


class PageInput(BaseModel):
    path: Annotated[str, StringConstraints(max_length=240)]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    markdown: MarkdownText = ""
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("path")
    @classmethod
    def check_path(cls, path: str) -> str:
        segments = path[1:].split("/")
        if (
            not path.startswith("/")
            or len(segments) > 20
            or any(
                not PATH_SEGMENT.fullmatch(segment) or RESERVED_SEGMENT.fullmatch(segment)
                for segment in segments
            )
        ):
            raise ValueError(
                "Укажите путь как /docs/nlp. Используйте строчные латинские буквы, "
                "цифры, дефисы и подчёркивания"
            )
        return path

    @field_validator("tags")
    @classmethod
    def check_tags(cls, tags: list[str]) -> list[str]:
        return sorted({normalize_tag(value) for value in tags})


class PageSummary(BaseModel):
    path: str
    title: str
    tags: list[str]
    updated_at: datetime


class Page(PageSummary):
    markdown: str


class TreeNode(BaseModel):
    segment: str
    path: str
    title: str | None = None
    children: list["TreeNode"] = Field(default_factory=list)


class TagCount(BaseModel):
    name: str
    count: int


class PreviewInput(BaseModel):
    markdown: MarkdownText


class PreviewOutput(BaseModel):
    html: str


class Credentials(BaseModel):
    username: Annotated[str, StringConstraints(pattern=USERNAME)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class UserInput(Credentials):
    password: Annotated[str, StringConstraints(min_length=12, max_length=256)]
    role: Role


class User(BaseModel):
    id: int
    username: str
    role: Role


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: User


class ErrorResponse(BaseModel):
    detail: str
