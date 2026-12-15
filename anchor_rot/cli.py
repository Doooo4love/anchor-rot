"""anchor-rot: check Markdown docs for link rot GitHub won't warn you about.

Offline only. No network calls, ever: external http(s) links are counted
as skipped, not checked. What gets checked is everything that can be
verified from the files on disk -- relative links and images pointing at
files that don't exist, in-page and cross-file anchors that don't match
any heading (using GitHub's slug rules), reference-style links with
undefined labels, empty targets, empty image alt text, leaked absolute
local paths, and placeholder/TODO links left over from a template.

Standard library only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import difflib
import html
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

__all__ = ["Finding", "Result", "scan", "slugify", "collect_anchors",
           "main"]

MARKDOWN_EXTS = {".md", ".markdown", ".mdown", ".mkd"}
DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__",
    ".venv", "venv", ".tox", "vendor", ".idea", ".vscode",
}

ERROR = "error"
WARNING = "warning"


@dataclass
class Finding:
    path: str          # display path, as given / relative to cwd if possible
    line: int          # 1-based
    severity: str      # ERROR or WARNING
    kind: str          # short machine-readable category
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.severity}: {self.message}"


@dataclass
class Result:
    findings: List[Finding] = field(default_factory=list)
    files_checked: int = 0
    external_skipped: int = 0   # http(s) links, deliberately not fetched
    other_skipped: int = 0      # mailto:, tel:, data:, line anchors, ...

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == WARNING]


# ---------------------------------------------------------------------------
# GitHub heading slugs
# ---------------------------------------------------------------------------

_IMG_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_REF_LINK_RE = re.compile(r"\[([^\]]*)\]\[[^\]]*\]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def clean_heading_text(text: str) -> str:
    """Reduce inline Markdown in a heading to its rendered plain text."""
    text = _IMG_RE.sub(r"\1", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _REF_LINK_RE.sub(r"\1", text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    # Emphasis/code markers. Single underscores are kept: they are part of
    # words like snake_case, and GitHub keeps them in the slug.
    text = text.replace("**", "").replace("__", "").replace("~~", "")
    text = text.replace("`", "").replace("*", "")
    return text.strip()


def slugify(heading_text: str) -> str:
    """GitHub's anchor slug for one heading (without duplicate suffix).

    Lowercase, drop punctuation (anything that is not a letter, digit,
    underscore, hyphen, or space), then turn each space into a hyphen.
    That is why "Foo & Bar" becomes "foo--bar": the ampersand is dropped
    but both surrounding spaces survive and each becomes a hyphen.
    """
    text = clean_heading_text(heading_text).lower()
    kept = []
    for ch in text:
        if ch.isalnum() or ch in "_- ":
            kept.append(ch)
        elif ch == "\t":
            kept.append(" ")
        # everything else (punctuation, symbols, emoji) is dropped
    return "".join(kept).replace(" ", "-")


class _Slugger:
    """Assign slugs the way GitHub does when headings repeat.

    First "Install" is #install, the next is #install-1, then
    #install-2. If a later heading literally slugs to a name already
    taken (e.g. "Install 1" after two "Install" headings), it gets its
    own suffix too, matching github-slugger's behaviour.
    """

    def __init__(self) -> None:
        self._seen: Dict[str, int] = {}

    def slug(self, heading_text: str) -> str:
        base = slugify(heading_text)
        slug = base
        while slug in self._seen:
            self._seen[base] = self._seen.get(base, 0) + 1
            slug = f"{base}-{self._seen[base]}"
        self._seen.setdefault(slug, 0)
        return slug


# ---------------------------------------------------------------------------
# Markdown scanning (regex-based, code fences and inline code skipped)
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_ATX_RE = re.compile(r"^\s{0,3}(#{1,6})(?:\s+(.*?))?\s*$")
_SETEXT_RE = re.compile(r"^\s{0,3}(=+|-+)\s*$")
_HTML_ANCHOR_RE = re.compile(
    r"<a\b[^>]*\b(?:name|id)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
_HTML_ID_RE = re.compile(
    r"<[a-z][^>]*\bid\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")
# [label]: target "optional title"   (footnotes [^x]: handled separately)
_REF_DEF_RE = re.compile(
    r"^\s{0,3}\[([^\]]+)\]:[ \t]*(<[^>]*>|\S+)?"
    r"(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?[ \t]*$")

# One pass over a line: image/inline link, full/collapsed reference link,
# or a bare shortcut reference. Alternation order matters.
_LINK_TOKEN_RE = re.compile(
    r"(?P<bang>!)?\[(?P<text>(?:[^\[\]\\]|\\.|\[[^\]]*\])*)\]"
    r"(?:"
    r"\(\s*(?P<target><[^>]*>|(?:[^\s()]|\([^()\s]*\))*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
    r"|\[(?P<label>[^\]]*)\]"
    r")"
)
_SHORTCUT_RE = re.compile(r"(?P<bang>!)?\[(?P<text>[^\[\]]+)\](?![\[(|:])")
_HTML_LINK_RE = re.compile(
    r"<a\b[^>]*\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
_HTML_ATTR_RE = lambda name: re.compile(  # noqa: E731
    r"\b" + name + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
_AUTOLINK_RE = re.compile(r"<((?:https?|ftp)://[^>\s]+)>", re.I)
_BARE_URL_RE = re.compile(r"https?://[^\s<>\")\]]+")


def _strip_inline_code(line: str) -> str:
    """Blank out `code spans` (keeping length) so links inside them,
    which are examples rather than links, are not checked."""
    return _INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)


def _visible_lines(text: str) -> List[Tuple[int, str]]:
    """(line_number, line) pairs outside fenced code blocks and YAML
    front matter. Inline code is left in; callers strip it as needed
    (headings need the text inside backticks, links must ignore it)."""
    lines = text.splitlines()
    out: List[Tuple[int, str]] = []
    start = 0
    # YAML front matter: --- ... --- (or ...) at the very top.
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                start = i + 1
                break
    fence_char = ""
    fence_len = 0
    for idx in range(start, len(lines)):
        line = lines[idx]
        m = _FENCE_RE.match(line)
        if fence_char:
            if (m and m.group(1)[0] == fence_char
                    and len(m.group(1)) >= fence_len):
                fence_char = ""
            continue
        if m:
            # A backtick fence's info string may not contain backticks;
            # ```code``` on one line is inline code, not a fence.
            if m.group(1)[0] == "`" and "`" in line[m.end():]:
                out.append((idx + 1, line))
                continue
            fence_char = m.group(1)[0]
            fence_len = len(m.group(1))
            continue
        out.append((idx + 1, line))
    return out


def collect_anchors(text: str) -> Set[str]:
    """All fragment anchors a Markdown file exposes on GitHub: heading
    slugs (with duplicate suffixes) plus explicit HTML name/id anchors."""
    anchors: Set[str] = set()
    slugger = _Slugger()
    prev_text: Optional[str] = None
    for _lineno, raw in _visible_lines(text):
        line = _COMMENT_RE.sub("", raw)
        m = _ATX_RE.match(line)
        if m and (m.group(2) is not None or line.strip().strip("#") == ""):
            heading = (m.group(2) or "").strip()
            heading = re.sub(r"\s+#+\s*$", "", heading)  # closing hashes
            if heading:
                anchors.add(slugger.slug(heading))
            prev_text = None
        elif _SETEXT_RE.match(line) and prev_text:
            anchors.add(slugger.slug(prev_text))
            prev_text = None
        else:
            stripped = line.strip()
            # Candidate setext heading text: a plain paragraph line.
            if (stripped and not stripped.startswith(("#", "-", "*", ">",
                                                      "|", "[", "<"))
                    and not re.match(r"^\d+[.)]\s", stripped)):
                prev_text = stripped
            else:
                prev_text = None
        for rx in (_HTML_ANCHOR_RE, _HTML_ID_RE):
            for am in rx.finditer(line):
                name = am.group(1) if am.group(1) is not None else am.group(2)
                if name:
                    anchors.add(name)
    return anchors


def _normalize_label(label: str) -> str:
    return " ".join(label.split()).casefold()


# ---------------------------------------------------------------------------
# Target classification
# ---------------------------------------------------------------------------

_LOCAL_PATH_RE = re.compile(
    r"^(?:[A-Za-z]:[\\/]|\\\\|~/|file://"
    r"|/(?:Users|home|root|tmp|private|etc|opt|usr|var/folders)/)", re.I)
_PLACEHOLDER_RE = re.compile(
    r"(example\.(?:com|org|net)|your[-_](?:username|user|org|name|repo|"
    r"project|account)|username/repo|path/to/|<[^>]+>|\bTODO\b|"
    r"\bplaceholder\b|changeme)", re.I)
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")


def _display(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


class _Checker:
    def __init__(self, root: Path, excludes: Sequence[str]) -> None:
        self.root = root
        self.excludes = list(excludes)
        self.result = Result()
        self._anchor_cache: Dict[Path, Set[str]] = {}

    # -- helpers ------------------------------------------------------
    def add(self, path: Path, line: int, severity: str, kind: str,
            message: str) -> None:
        self.result.findings.append(
            Finding(_display(path), line, severity, kind, message))

    def anchors_for(self, path: Path) -> Set[str]:
        key = path.resolve()
        if key not in self._anchor_cache:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            self._anchor_cache[key] = collect_anchors(text)
        return self._anchor_cache[key]

    # -- one link target ----------------------------------------------
    def check_target(self, source: Path, line: int, target: str,
                     is_image: bool = False) -> None:
        what = "image" if is_image else "link"
        target = target.strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1].strip()
        if not target:
            self.add(source, line, ERROR, "empty-target",
                     f"{what} has an empty target: []() goes nowhere")
            return
        if target == "#":
            self.add(source, line, WARNING, "empty-anchor",
                     f"{what} target is just '#', a placeholder anchor")
            return
        if _LOCAL_PATH_RE.match(target):
            self.add(source, line, ERROR, "local-path",
                     f"{what} target looks like an absolute path from "
                     f"someone's machine, leaked into the docs: {target}")
            return
        scheme_m = _SCHEME_RE.match(target)
        if _PLACEHOLDER_RE.search(target) and (
                scheme_m or target.startswith("//")):
            self.add(source, line, WARNING, "placeholder",
                     f"{what} target looks like a placeholder that was "
                     f"never filled in: {target}")
            return

        if scheme_m and not target.startswith("#"):
            scheme = scheme_m.group(1).lower()
            if scheme in ("http", "https", "ftp"):
                # Deliberately unchecked: no network, no flaky CI.
                self.result.external_skipped += 1
            else:
                self.result.other_skipped += 1
            return
        if target.startswith("//"):  # protocol-relative URL
            self.result.external_skipped += 1
            return

        path_part, _, fragment = target.partition("#")
        path_part = path_part.split("?", 1)[0]  # ?raw=true and friends
        fragment = unquote(fragment)
        decoded = unquote(path_part)

        if not decoded:
            # In-page anchor.
            self._check_anchor(source, line, source, fragment, target)
            return

        if decoded.startswith("/"):
            # Site/repo-root-relative: resolve against the scan root.
            resolved = (self.root / decoded.lstrip("/"))
        else:
            resolved = source.parent / decoded
        resolved = Path(os.path.normpath(resolved))

        if not resolved.exists():
            if _PLACEHOLDER_RE.search(target):
                # e.g. path/to/file.md, TODO.md that doesn't exist yet.
                # (An existing TODO.md is a real file, not a placeholder,
                # which is why this check lives after the existence one.)
                self.add(source, line, WARNING, "placeholder",
                         f"{what} target looks like a placeholder that "
                         f"was never filled in: {target}")
                return
            hint = self._case_hint(resolved)
            msg = (f"{what} target does not exist: {target} "
                   f"(looked for {_display(resolved)})")
            if hint:
                msg += f"; a file with different casing exists: {hint}"
            self.add(source, line, ERROR, "missing-file", msg)
            return
        if resolved.is_dir():
            if not decoded.endswith("/") and decoded not in (".", ".."):
                self.add(source, line, WARNING, "dir-no-slash",
                         f"{what} target is a directory without a "
                         f"trailing slash: {target} (use {target}/)")
            return
        if fragment:
            if resolved.suffix.lower() in MARKDOWN_EXTS:
                self._check_anchor(source, line, resolved, fragment, target)
            else:
                # e.g. file.py#L10 -- GitHub line anchors, not ours to judge.
                self.result.other_skipped += 1

    def _case_hint(self, resolved: Path) -> Optional[str]:
        parent = resolved.parent
        try:
            names = os.listdir(parent)
        except OSError:
            return None
        for name in names:
            if name.casefold() == resolved.name.casefold() \
                    and name != resolved.name:
                return name
        return None

    def _check_anchor(self, source: Path, line: int, target_file: Path,
                      fragment: str, raw_target: str) -> None:
        anchors = self.anchors_for(target_file)
        if fragment in anchors:
            return
        where = ("this file" if target_file.resolve() == source.resolve()
                 else _display(target_file))
        msg = (f"anchor #{fragment} does not match any heading in "
               f"{where}: {raw_target}")
        close = difflib.get_close_matches(fragment, sorted(anchors),
                                          n=1, cutoff=0.6)
        if close:
            msg += f"; did you mean #{close[0]}?"
        elif fragment.lower() in anchors:
            msg += f"; anchors are lowercase, try #{fragment.lower()}"
        self.add(source, line, ERROR, "missing-anchor", msg)

    def _count_external(self, source: Path, line: int, url: str) -> None:
        if _PLACEHOLDER_RE.search(url):
            self.add(source, line, WARNING, "placeholder",
                     f"link target looks like a placeholder that was "
                     f"never filled in: {url}")
        else:
            self.result.external_skipped += 1

    # -- one file ------------------------------------------------------
    def check_file(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.add(path, 1, ERROR, "unreadable", f"cannot read file: {exc}")
            return
        self.result.files_checked += 1
        visible = _visible_lines(text)
        # Comments may span lines; blank them before per-line work while
        # keeping line numbers. Fences are already excluded, so a comment
        # marker inside a fence cannot eat real content here.
        joined = "\n".join(line for _n, line in visible)
        joined = _COMMENT_RE.sub(
            lambda m: "\n" * m.group(0).count("\n"), joined)
        visible = [(n, l) for (n, _), l in
                   zip(visible, joined.split("\n"))]

        # Pass 1: reference definitions.
        definitions: Dict[str, Tuple[str, int]] = {}
        def_lines: Set[int] = set()
        for lineno, raw in visible:
            line = _strip_inline_code(raw)
            m = _REF_DEF_RE.match(line)
            if not m:
                continue
            label = m.group(1)
            if label.startswith("^"):
                def_lines.add(lineno)  # footnote definition, not a link
                continue
            def_lines.add(lineno)
            key = _normalize_label(label)
            target = (m.group(2) or "").strip()
            if key in definitions:
                self.add(path, lineno, WARNING, "duplicate-definition",
                         f"reference [{label}] is defined more than once; "
                         f"only the first definition is used")
                continue
            definitions[key] = (target, lineno)
            if target:
                self.check_target(path, lineno, target)
            else:
                self.add(path, lineno, ERROR, "empty-target",
                         f"reference [{label}] is defined with no target")

        used_labels: Set[str] = set()

        # Pass 2: link usages.
        for lineno, raw in visible:
            if lineno in def_lines:
                continue
            line = _strip_inline_code(raw)
            consumed: List[Tuple[int, int]] = []

            for m in _LINK_TOKEN_RE.finditer(line):
                consumed.append(m.span())
                is_image = bool(m.group("bang"))
                link_text = m.group("text") or ""
                if m.group("target") is not None:
                    target = m.group("target")
                    if is_image and not link_text.strip():
                        self.add(path, lineno, WARNING, "empty-alt",
                                 "image has empty alt text: "
                                 f"![]({target})")
                    if not is_image and not link_text.strip():
                        self.add(path, lineno, WARNING, "empty-link-text",
                                 f"link has no visible text: []"
                                 f"({target})")
                    self.check_target(path, lineno, target, is_image)
                else:
                    label = m.group("label") or link_text
                    if label.startswith("^"):
                        continue  # footnote reference
                    key = _normalize_label(label)
                    if key in definitions:
                        used_labels.add(key)
                        if is_image and not link_text.strip():
                            self.add(path, lineno, WARNING, "empty-alt",
                                     "image has empty alt text: "
                                     f"![][{label}]")
                    else:
                        self.add(path, lineno, ERROR, "undefined-reference",
                                 f"reference link [{link_text}][{label}] "
                                 f"has no definition; it renders as "
                                 f"literal text")

            rest = list(line)
            for a, b in consumed:
                rest[a:b] = " " * (b - a)
            rest_line = "".join(rest)

            # Shortcut references [label]: only meaningful when defined;
            # an undefined one is usually just bracketed prose.
            for m in _SHORTCUT_RE.finditer(rest_line):
                label = m.group("text")
                if label.startswith("^"):
                    continue
                key = _normalize_label(label)
                if key in definitions:
                    used_labels.add(key)

            for m in _HTML_LINK_RE.finditer(rest_line):
                self.check_target(path, lineno,
                                  m.group(1) if m.group(1) is not None
                                  else m.group(2))
            for m in _HTML_IMG_RE.finditer(rest_line):
                tag = m.group(0)
                src_m = _HTML_ATTR_RE("src").search(tag)
                alt_m = _HTML_ATTR_RE("alt").search(tag)
                alt = ""
                if alt_m:
                    alt = alt_m.group(1) if alt_m.group(1) is not None \
                        else alt_m.group(2)
                if src_m:
                    src = src_m.group(1) if src_m.group(1) is not None \
                        else src_m.group(2)
                    if not alt.strip():
                        self.add(path, lineno, WARNING, "empty-alt",
                                 f"image has empty alt text: {src}")
                    self.check_target(path, lineno, src, is_image=True)
            for m in _AUTOLINK_RE.finditer(rest_line):
                self._count_external(path, lineno, m.group(1))
            # Bare URLs GitHub would autolink (outside link syntax).
            bare = _AUTOLINK_RE.sub(" ", rest_line)
            bare = _HTML_LINK_RE.sub(" ", bare)
            bare = _HTML_IMG_RE.sub(" ", bare)
            for m in _BARE_URL_RE.finditer(bare):
                self._count_external(
                    path, lineno, m.group(0).rstrip(".,;:!?"))

        for key, (target, lineno) in definitions.items():
            if key not in used_labels:
                self.add(path, lineno, WARNING, "unused-definition",
                         f"reference [{key}] is defined but never used")


# ---------------------------------------------------------------------------
# File discovery + top-level scan
# ---------------------------------------------------------------------------

def _is_excluded(path: Path, excludes: Sequence[str]) -> bool:
    parts = set(path.parts)
    if parts & DEFAULT_EXCLUDE_DIRS:
        return True
    return any(pat in parts or path.match(pat) for pat in excludes)


def collect_files(paths: Sequence[Path],
                  excludes: Sequence[str]) -> Tuple[List[Path], List[Path]]:
    """(markdown files to check, paths that don't exist)."""
    files: List[Path] = []
    missing: List[Path] = []
    seen: Set[Path] = set()
    for p in paths:
        if not p.exists():
            missing.append(p)
        elif p.is_file():
            if p.resolve() not in seen:
                seen.add(p.resolve())
                files.append(p)
        else:
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if not d.startswith(".")
                    and d not in DEFAULT_EXCLUDE_DIRS
                    and not _is_excluded(Path(dirpath) / d, excludes))
                for name in sorted(filenames):
                    fp = Path(dirpath) / name
                    if fp.suffix.lower() in MARKDOWN_EXTS \
                            and not _is_excluded(fp, excludes) \
                            and fp.resolve() not in seen:
                        seen.add(fp.resolve())
                        files.append(fp)
    return sorted(files), missing


def scan(paths: Sequence[str | Path],
         excludes: Sequence[str] = ()) -> Result:
    """Check the given files/directories (directories recursively)."""
    path_objs = [Path(p) for p in paths] or [Path(".")]
    # Root for /absolute links: the single directory given, else cwd.
    root = path_objs[0] if len(path_objs) == 1 and path_objs[0].is_dir() \
        else Path.cwd()
    checker = _Checker(root=root, excludes=excludes)
    files, missing = collect_files(path_objs, excludes)
    for p in missing:
        checker.result.findings.append(Finding(
            str(p), 0, ERROR, "missing-path",
            f"path does not exist: {p}"))
    for fp in files:
        checker.check_file(fp)
    checker.result.findings.sort(key=lambda f: (f.path, f.line, f.kind))
    return checker.result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_text(result: Result, paths: Sequence[str]) -> None:
    label = " ".join(paths) if paths else "."
    print(f"anchor-rot: {label}")
    current = None
    for f in result.findings:
        if f.path != current:
            current = f.path
            print(f"\n{current}")
        loc = f":{f.line}" if f.line else ""
        print(f"  {current}{loc}: {f.severity}: {f.message}")
    print()
    print(f"{result.files_checked} file(s) checked, "
          f"{len(result.errors)} error(s), "
          f"{len(result.warnings)} warning(s), "
          f"{result.external_skipped} external link(s) skipped "
          f"(not checked: no network)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="anchor-rot",
        description="Check Markdown docs for broken relative links, "
                    "dead anchors, undefined references, and other "
                    "link rot. Offline: external links are counted, "
                    "never fetched.")
    parser.add_argument("paths", nargs="*", metavar="PATH",
                        help="Markdown files or directories to check "
                             "recursively (default: current directory)")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 on warnings too, not just errors")
    parser.add_argument("--exclude", action="append", default=[],
                        metavar="PATTERN",
                        help="skip paths matching this name or glob "
                             "(repeatable)")
    parser.add_argument("--json", action="store_true",
                        help="print findings as JSON")
    args = parser.parse_args(argv)

    result = scan(args.paths, excludes=args.exclude)
    if args.json:
        print(json.dumps({
            "files_checked": result.files_checked,
            "external_skipped": result.external_skipped,
            "other_skipped": result.other_skipped,
            "errors": len(result.errors),
            "warnings": len(result.warnings),
            "findings": [vars(f) for f in result.findings],
        }, indent=2))
    else:
        _print_text(result, args.paths)

    if any(f.kind == "missing-path" for f in result.findings):
        return 2
    if result.errors or (args.strict and result.warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
