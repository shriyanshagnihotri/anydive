"""MkDocs hooks for the AnyDive docs site (A-12).

The site reuses the repo's Markdown in place; nothing is copied or forked:

- Repo files (README.md, docs/, proto/rfcs/, examples/, plugin/ and a few more) are mounted at
  their repo paths, so every relative link that works on GitHub works on the site too.
- ``docs/site/`` (the ``docs_dir``) holds only site-specific files: the landing page, two stubs,
  styles and the font. Its links are written relative to where the files sit in the repo, so
  ``make docs-check`` checks them like any other doc.
- A link to a repo file that is not part of the site (source code, LICENSE, a directory) becomes
  a link to the file on GitHub.
- ``<!-- anydive:include README.md#quick-start-browser -->`` on the landing page is replaced by
  that README section (``#_intro`` is the text before the first ``##`` heading).
- ``<!-- anydive:records -->`` and ``<!-- anydive:licence -->`` in the stubs
  ``docs/site/records.md`` and ``docs/site/licence.md`` become the RFC and ADR tables and the
  licence text, read from the files they list each time the site is built.
- List items are re-indented to Python-Markdown's 4-space rule, so GitHub-style lists whose
  continuation lines and code blocks sit under the item text (3 spaces after ``1.``) keep their
  numbering.
- The brand images in ``assets/brand/`` are published as they are (provenance and licence in
  assets/brand/README.md).
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable
from pathlib import Path

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import File, Files
from mkdocs.structure.pages import Page

ROOT = Path(__file__).resolve().parents[2]
SITE_SRC = "docs/site"

# Repo files published on the site, as globs relative to the repo root.
INCLUDE = (
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "THIRD_PARTY.md",
    "docs/*.md",
    "docs/adr/*.md",
    "docs/gates/*.md",
    "docs/status/*.md",
    "docs/targets/*.md",
    "proto/README.md",
    "proto/rfcs/*.md",
    "examples/**/*.md",
    "plugin/**/*.md",
    "bench/README.md",
    "bench/fixtures/web/README.md",
    "bench/heldout/README.md",
    "executor/targets/browser/README.md",
    "tests/conformance/README.md",
    "docker/executor-browser/README.md",
    "assets/brand/README.md",
    "assets/brand/*.png",
)
# docs/handover/ is internal background for the build agents and stays on GitHub only.
# Its findings-and-sources.md lists sources that must not be opened (clean room D-1).
EXCLUDE_PREFIXES = ("docs/handover/", f"{SITE_SRC}/")

# The root README is the repo overview; the landing page owns the site root.
DEST_OVERRIDES = {"README.md": "readme/index.html"}

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
INLINE_LINK = re.compile(r"(\]\(\s*<?)([^)\s>]+)")
REF_DEF = re.compile(r"^(\s{0,3}\[[^\]]+\]:\s*<?)(\S+?)(?=>?(?:\s|$))")
HTML_ATTR = re.compile(r"""(\b(?:href|src)\s*=\s*["'])([^"']+)""", re.IGNORECASE)
EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#)", re.IGNORECASE)
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
INCLUDE_MARKER = re.compile(
    r"^([ \t]*)<!--\s*anydive:include\s+(\S+?)#(\S+)\s*-->[ \t]*$", re.MULTILINE
)
GENERATED_MARKER = re.compile(r"^<!--\s*anydive:(records|licence)\s*-->[ \t]*$", re.MULTILINE)
INTRO_IMAGE = re.compile(r"\A\s*<p align=\"center\">.*?</p>\s*", re.DOTALL)

_site_paths: dict[str, str] = {}  # repo path -> site src_uri
_repo_url = ""


# --------------------------------------------------------------------------- files


def _repo_markdown() -> list[str]:
    found: set[str] = set()
    for pattern in INCLUDE:
        for path in ROOT.glob(pattern):
            rel = path.relative_to(ROOT).as_posix()
            if path.is_file() and not rel.startswith(EXCLUDE_PREFIXES):
                found.add(rel)
    return sorted(found)


def on_files(files: Files, config: MkDocsConfig) -> Files:
    global _repo_url
    _repo_url = (config.repo_url or "").rstrip("/")
    for rel in _repo_markdown():
        files.append(
            File(
                rel,
                str(ROOT),
                config.site_dir,
                config.use_directory_urls,
                dest_uri=DEST_OVERRIDES.get(rel),
            )
        )
    _site_paths.clear()
    _site_paths.update((_real_path(f), f.src_uri) for f in files)
    return files


def _real_path(file: File) -> str:
    """Where a site file lives in the repo (docs_dir files sit under docs/site/)."""
    if file.abs_src_path and Path(file.abs_src_path).resolve().is_relative_to(ROOT / SITE_SRC):
        return f"{SITE_SRC}/{file.src_uri}"
    return file.src_uri


# --------------------------------------------------------------------------- links


def _map_links(markdown: str, fn: Callable[[str], str]) -> str:
    """Apply ``fn`` to every link target outside code."""
    out: list[str] = []
    fence: str | None = None
    for line in markdown.split("\n"):
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            fence = marker if fence is None else (None if marker == fence else fence)
            out.append(line)
            continue
        if fence is not None:
            out.append(line)
            continue
        pieces, last = [], 0
        for code in INLINE_CODE.finditer(line):
            pieces.append(_map_segment(line[last : code.start()], fn))
            pieces.append(code.group(0))
            last = code.end()
        pieces.append(_map_segment(line[last:], fn))
        out.append("".join(pieces))
    return "\n".join(out)


def _map_segment(text: str, fn: Callable[[str], str]) -> str:
    sub = lambda m: m.group(1) + fn(m.group(2))  # noqa: E731
    text = INLINE_LINK.sub(sub, text)
    text = HTML_ATTR.sub(sub, text)
    return REF_DEF.sub(sub, text)


def _resolve(target: str, base_dir: str) -> tuple[str, str] | None:
    """Repo path and '#fragment' for a relative link, or None for external links."""
    if EXTERNAL.match(target):
        return None
    path, sep, fragment = target.partition("#")
    repo_path = posixpath.normpath(posixpath.join(base_dir, path)) if path else ""
    return repo_path, sep + fragment


def _site_target(repo_path: str, fragment: str, from_virtual_dir: str) -> str | None:
    """Relative site link to ``repo_path`` when the site has it, else None."""
    candidates = [repo_path]
    if (ROOT / repo_path).is_dir():
        candidates = [f"{repo_path}/README.md", f"{repo_path}/index.md"]
    for candidate in candidates:
        if candidate in _site_paths:
            return posixpath.relpath(_site_paths[candidate], from_virtual_dir or ".") + fragment
    return None


def _github_url(repo_path: str, fragment: str) -> str:
    kind = "tree" if (ROOT / repo_path).is_dir() else "blob"
    return f"{_repo_url}/{kind}/main/{repo_path}{fragment}"


def _rebase_links(markdown: str, real_dir: str, virtual_dir: str) -> str:
    """Point every relative link at the site page, or at GitHub when the site lacks the file."""

    def fix(target: str) -> str:
        resolved = _resolve(target, real_dir)
        if resolved is None or not resolved[0]:
            return target
        repo_path, fragment = resolved
        if repo_path.startswith(".."):
            return target
        site = _site_target(repo_path, fragment, virtual_dir)
        if site is not None:
            return site
        if (ROOT / repo_path).exists() and _repo_url:
            return _github_url(repo_path, fragment)
        return target  # broken: leave it for mkdocs --strict and make docs-check to report

    return _map_links(markdown, fix)


# --------------------------------------------------------------------------- lists

LIST_MARKER = re.compile(r"^([-*+]|\d{1,9}[.)])([ \t]+)(?=\S)")
FENCE_OPEN = re.compile(r"^(```|~~~)")


def _normalise_lists(markdown: str) -> str:
    """Re-indent list items so each level's content starts 4 columns in (Python-Markdown's rule).

    GitHub follows CommonMark, where an item's content starts after its marker (3 columns for
    ``1. ``). Python-Markdown needs 4, and otherwise ends the list at the first indented code block,
    so every step of a numbered list renders as "1.". CommonMark also lets an item interrupt a
    paragraph; Python-Markdown does not, so a blank line is added before an item that follows a
    plain paragraph or an item's second paragraph. Lines outside lists, and top-level code fences,
    are left alone.
    """
    out: list[str] = []
    stack: list[tuple[int, int]] = []  # (original content column, new content column)
    fence: str | None = None
    fence_shift = 0
    # What the last non-blank line was: a "top" paragraph, an item's "lead" text, a "later"
    # paragraph in an item, or a "fence" line.
    state = "top"
    blank_before = False
    for line in markdown.split("\n"):
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if fence is not None:
            if stripped.startswith(fence):
                fence, state = None, "fence"
            out.append(" " * fence_shift + line if fence_shift and line else line)
            continue
        if not stripped:
            blank_before = True
            out.append(line)
            continue
        while stack and indent < stack[-1][0]:
            stack.pop()
        shift = stack[-1][1] - stack[-1][0] if stack else 0
        opening = FENCE_OPEN.match(stripped)
        marker = LIST_MARKER.match(stripped)
        if opening:
            fence, fence_shift, state = opening.group(1), shift, "fence"
            out.append(" " * shift + line if shift else line)
        elif marker and (stack or indent < 4):
            new_indent = indent + shift
            if not blank_before and state in ("top", "later") and out and out[-1].strip():
                out.append("")
            stack.append((indent + marker.end(), new_indent + 4))
            out.append(" " * new_indent + stripped)
            state = "lead"
        else:
            if not stack:
                state = "top"
            elif blank_before or state == "fence":
                state = "later"
            out.append(" " * shift + line if shift else line)
        blank_before = False
    return "\n".join(out)


# --------------------------------------------------------------------------- includes


def _section(source: str, slug: str) -> str:
    """Body of the section whose GitHub anchor is ``slug``; ``_intro`` is the text before any."""
    lines = (ROOT / source).read_text(encoding="utf-8").split("\n")
    start, level = None, 0
    if slug == "_intro":
        start, level = 0, 2
    for index, line in enumerate(lines):
        match = HEADING.match(line)
        if not match:
            continue
        depth = len(match.group(1))
        if start is None and _slugify(match.group(2)) == slug:
            start, level = index + 1, depth
        elif start is not None and depth <= level and (slug != "_intro" or depth == 2):
            if index >= start:
                return "\n".join(lines[start:index]).strip("\n")
    if start is None:
        raise ValueError(f"anydive:include: no section #{slug} in {source}")
    return "\n".join(lines[start:]).strip("\n")


def _slugify(text: str) -> str:
    text = re.sub(r"[`*_]", "", text).lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _expand_includes(markdown: str, real_dir: str) -> str:
    def include(match: re.Match[str]) -> str:
        indent, source, slug = match.group(1), match.group(2), match.group(3)
        source_path = posixpath.normpath(posixpath.join(real_dir, source))
        body = _section(source_path, slug)
        if slug == "_intro":
            body = INTRO_IMAGE.sub("", body)  # the landing page has its own hero image
        # Links in the section are relative to its own file: make them relative to the includer.
        body = _map_links(body, lambda t: _relocate(t, posixpath.dirname(source_path), real_dir))
        return "\n".join(indent + line if line else line for line in body.split("\n"))

    return INCLUDE_MARKER.sub(include, markdown)


def _relocate(target: str, from_dir: str, to_dir: str) -> str:
    resolved = _resolve(target, from_dir)
    if resolved is None or not resolved[0]:
        return target
    return posixpath.relpath(resolved[0], to_dir or ".") + resolved[1]


# --------------------------------------------------------------------------- pages


def on_page_markdown(markdown: str, page: Page, config: MkDocsConfig, files: Files) -> str:
    real = _real_path(page.file)
    real_dir = posixpath.dirname(real)
    markdown = _normalise_lists(_expand_includes(markdown, real_dir))
    markdown = GENERATED_MARKER.sub(lambda m: _generated(m.group(1), real_dir), markdown)
    return _rebase_links(markdown, real_dir, posixpath.dirname(page.file.src_uri))


def on_page_context(context, page: Page, config: MkDocsConfig, nav):  # type: ignore[no-untyped-def]
    """Edit links point at the file in the repo, wherever it is mounted on the site."""
    if not _repo_url:
        page.edit_url = None
    else:
        page.edit_url = f"{_repo_url}/edit/main/{_real_path(page.file)}"
    return context


# --------------------------------------------------------------------------- generated pages


def _generated(kind: str, real_dir: str) -> str:
    """Tables or text for a marker; links are written relative to the page's place in the repo."""
    body = _records() if kind == "records" else _licence()
    return _map_links(body, lambda t: _relocate(t, "", real_dir))


def _record_rows(folder: str) -> list[str]:
    rows = []
    for path in sorted((ROOT / folder).glob("[0-9][0-9][0-9][0-9]-*.md")):
        if path.name.startswith("0000"):
            continue
        text = path.read_text(encoding="utf-8")
        title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
        status_match = re.search(r"^-\s*Status:\s*(.+)$", text, re.MULTILINE | re.IGNORECASE)
        title = title_match.group(1).strip() if title_match else path.stem
        status = status_match.group(1).strip() if status_match else ""
        rows.append(f"| [{title.replace('|', '/')}]({folder}/{path.name}) | {status} |")
    return rows


def _records() -> str:
    """Repo-relative Markdown: one table of RFCs, one of ADRs."""
    return "\n".join(
        [
            "## Contract RFCs",
            "",
            "| RFC | Status |",
            "| --- | --- |",
            *_record_rows("proto/rfcs"),
            "",
            "## Architecture decision records",
            "",
            "| ADR | Status |",
            "| --- | --- |",
            *_record_rows("docs/adr"),
        ]
    )


def _licence() -> str:
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8").rstrip()
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8").rstrip()
    return "\n".join(
        ["## NOTICE", "", "```text", notice, "```", "", "## LICENSE", "", "```text", licence, "```"]
    )
