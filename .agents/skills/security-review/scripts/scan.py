"""Highlight HTML sinks and SQL calls in MiniWiki for manual review."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE_SINK = re.compile(r"\|\s*safe\b|autoescape\s+false")


def main() -> None:
    for path in sorted((ROOT / "app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in {"execute", "executemany", "executescript"}:
                print(f"{path.relative_to(ROOT)}:{node.lineno} SQL: {ast.unparse(node.args[0])}")
    for path in sorted((ROOT / "app").rglob("*")):
        if path.suffix not in {".js", ".html"}:
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "innerHTML" in line or TEMPLATE_SINK.search(line):
                print(f"{path.relative_to(ROOT)}:{line_number} HTML: {line.strip()}")


if __name__ == "__main__":
    main()
