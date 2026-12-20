"""Offline link checker for README.md, docs/ and examples/ (A-11).

Checks every relative link and image in Markdown files: the target file or directory must exist in the
repo, and a ``#fragment`` pointing into a Markdown file must match one of its headings (GitHub's anchor
rules) or an explicit ``<a id="...">``. External links (http, https, mailto) are not fetched.

Usage, from anywhere in the repo:

    python3 docs/tools/check_links.py              # README.md, docs/**/*.md, examples/**/*.md
    python3 docs/tools/check_links.py FILE.md ...  # only these files

Exit status 1 when any link is broken. Standard library only.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
# [text](target "title") and ![alt](target). Text may hold one level of nested brackets.
INLINE_LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
REF_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s+.*)?$")
HTML_ATTR = re.compile(
    r"""<(?:a|img|source)\b[^>]*?\b(?:href|src|srcset)\s*=\s*["']([^"']+)["']""", re.IGNORECASE
)
HTML_ID = re.compile(r"""<[a-z]+\b[^>]*?\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
EXTERNAL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def strip_code(lines: list[str]) -> Iterator[tuple[int, str]]:
    """Yield (line number, text) outside fenced code blocks, with inline code removed."""
    fence: str | None = None
    for number, line in enumerate(lines, 1):
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is None:
            yield number, INLINE_CODE.sub("", line)


def slugify(text: str) -> str:
    """GitHub heading anchor: lowercase, drop punctuation, spaces to hyphens."""
    text = re.sub(r"<[^>]+>", "", text)  # inline HTML
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links keep their text
    text = text.replace("`", "").lower()
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if char in "-_" or char == " " or category[0] in "LN" or category == "Mn":
            kept.append(char)
    return "".join(kept).replace(" ", "-")


@cache
def anchors(path: Path) -> frozenset[str]:
    """All anchors GitHub generates for ``path``, plus explicit HTML ids."""
    found: set[str] = set()
    seen: dict[str, int] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    fence: str | None = None
    for line in lines:
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            fence = marker if fence is None else (None if marker == fence else fence)
            continue
        if fence is not None:
            continue
        found.update(HTML_ID.findall(line))
        heading = HEADING.match(line)
        if heading:
            slug = slugify(heading.group(2))
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            found.add(slug if count == 0 else f"{slug}-{count}")
    return frozenset(found)


def targets(path: Path) -> Iterator[tuple[int, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, line in strip_code(lines):
        for regex in (INLINE_LINK, HTML_ATTR):
            for target in regex.findall(line):
                yield number, target
        ref = REF_DEF.match(line)
        if ref:
            yield number, ref.group(1)


def check_link(source: Path, target: str) -> str | None:
    """Return an error message, or None when the link is fine."""
    if EXTERNAL.match(target) or target.startswith("//"):
        return None
    raw_path, _, fragment = target.partition("#")
    raw_path = unquote(raw_path.split("?", 1)[0])
    if raw_path.startswith("/"):
        resolved = ROOT / raw_path.lstrip("/")
    elif raw_path:
        resolved = (source.parent / raw_path).resolve()
    else:
        resolved = source
    try:
        resolved.relative_to(ROOT)
    except ValueError:
        return f"points outside the repo: {target}"
    if not resolved.exists():
        return f"missing file: {target}"
    is_markdown = resolved.is_file() and resolved.suffix.lower() == ".md"
    if fragment and is_markdown and unquote(fragment).lower() not in anchors(resolved):
        return f"missing anchor #{fragment} in {resolved.relative_to(ROOT)}"
    return None


def default_files() -> list[Path]:
    files = [ROOT / "README.md"]
    files += sorted((ROOT / "docs").rglob("*.md"))
    files += sorted((ROOT / "examples").rglob("*.md"))
    return [f for f in files if f.is_file()]


def main(argv: list[str]) -> int:
    files = [Path(a).resolve() for a in argv] if argv else default_files()
    errors = 0
    links = 0
    for path in files:
        for number, target in targets(path):
            links += 1
            problem = check_link(path, target)
            if problem:
                errors += 1
                print(f"{path.relative_to(ROOT)}:{number}: {problem}")
    print(f"check_links: {len(files)} files, {links} links, {errors} broken")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
