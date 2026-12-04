from dataclasses import dataclass

import nh3
from markdown_it import MarkdownIt
from markdown_it.token import Token


@dataclass(frozen=True)
class OutlineHeading:
    anchor: str
    title: str
    level: int


_parser = MarkdownIt("commonmark", {"html": False}).enable("table")
_heading_tags = {f"h{level}" for level in range(1, 7)}
_cleaner = nh3.Cleaner(
    tags={
        "a",
        "blockquote",
        "br",
        "code",
        "del",
        "em",
        *_heading_tags,
        "hr",
        "img",
        "li",
        "ol",
        "p",
        "pre",
        "s",
        "strong",
        "table",
        "tbody",
        "td",
        "th",
        "thead",
        "tr",
        "ul",
    },
    attributes={
        "a": {"href", "title"},
        "img": {"src", "alt", "title"},
        "ol": {"start"},
        **{tag: {"id"} for tag in _heading_tags},
    },
    url_schemes={"http", "https", "mailto"},
)


def _heading_text(tokens: list[Token]) -> str:
    parts = []
    for token in tokens:
        if token.type in {"text", "code_inline"}:
            parts.append(token.content)
        elif token.type == "image" and token.children:
            parts.append(_heading_text(token.children))
        elif token.type in {"softbreak", "hardbreak"}:
            parts.append(" ")
    return "".join(parts).strip()


def render_markdown(source: str, *, outline: list[OutlineHeading] | None = None) -> str:
    env: dict = {}
    tokens = _parser.parse(source, env)
    if outline is not None:
        for token, inline in zip(tokens, tokens[1:]):
            if token.type == "heading_open":
                title = _heading_text(inline.children or [])
                if title:
                    anchor = f"section-{len(outline) + 1}"
                    token.attrSet("id", anchor)
                    outline.append(OutlineHeading(anchor, title, int(token.tag[1])))
    return _cleaner.clean(_parser.renderer.render(tokens, _parser.options, env))
