"""Link generation for the dashboard: GitHub objects from the remote, files from the repo root.

Text is never a link. A small icon after the text carries the address: the GitHub mark for
objects on GitHub, a file icon for `file:///` targets. An address that does not exist (no GitHub
remote, file not on disk) yields no icon at all.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from leitwerk.dashbase import esc

SYMBOLS = (
    '<svg class="svgdefs" aria-hidden="true"><defs>'
    '<symbol id="i-gh" viewBox="0 0 16 16"><path fill="currentColor" d="M8 0C3.58 0 0 3.58 0 8c0 '
    "3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94"
    "-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 "
    "2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02"
    ".08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 "
    "2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73"
    ".54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"
    '"/></symbol>'
    '<symbol id="i-file" viewBox="0 0 16 16"><path fill="none" stroke="currentColor" '
    'stroke-width="1.5" stroke-linejoin="round" d="M3.5 1.5h6l3 3v10h-9z M9.5 1.5v3h3 M5.5 8h5 '
    'M5.5 11h5"/></symbol></defs></svg>'
)


def file_url(path: Path | str) -> str:
    return "file://" + quote(str(path), safe="/")


class Links:
    def __init__(self, repo_url: str, repo_root: str, metrics_base: str = "") -> None:
        self.repo_url = repo_url
        self.repo_root = repo_root
        self.metrics_base = metrics_base

    def gh(self, tail: str) -> str:
        return f"{self.repo_url}/{tail}" if self.repo_url else ""

    def issue(self, number: str | int) -> str:
        return self.gh(f"issues/{number}")

    def pull(self, number: str | int) -> str:
        return self.gh(f"pull/{number}")

    def milestone(self, number: int) -> str:
        return self.gh(f"milestone/{number}")

    def commit(self, sha: str) -> str:
        return self.gh(f"commit/{sha}") if sha else ""

    def branch(self, name: str) -> str:
        return self.gh(f"tree/{quote(name, safe='/')}") if name else ""

    def label(self, name: str) -> str:
        return self.gh(f"labels/{quote(name, safe='')}")

    def query(self, kind: str, q: str) -> str:
        return self.gh(f"{kind}?q={quote(q, safe=':')}")

    def file(self, relative: str, fragment: str = "") -> str:
        """file:/// link of a repository file; empty when the file is not on disk."""
        if not self.repo_root or not (Path(self.repo_root) / relative).exists():
            return ""
        return file_url(Path(self.repo_root) / relative) + (f"#{fragment}" if fragment else "")

    def disk(self, path: str | Path) -> str:
        """file:/// link of any absolute path that exists."""
        return file_url(path) if str(path) and Path(path).exists() else ""


def icon(url: str, title: str = "") -> str:
    """The small link icon after a text; empty without an address."""
    if not url:
        return ""
    github = url.startswith("https://github.com/")
    sym = "i-gh" if github else "i-file"
    label = title or ("Open on GitHub" if github else "Open file")
    target = ' target="_blank" rel="noopener noreferrer"' if github else ""
    return (
        f'<a class="ico {"ico-gh" if github else "ico-file"}" href="{esc(url)}"{target} '
        f'title="{esc(label)}" aria-label="{esc(label)}">'
        f'<svg viewBox="0 0 16 16" aria-hidden="true"><use href="#{sym}"/></svg></a>'
    )


def svg_icon(url: str, x: float, y: float, title: str = "") -> str:
    """The same icon inside an SVG graph, placed at x, y (14 px square)."""
    if not url:
        return ""
    github = url.startswith("https://github.com/")
    sym = "i-gh" if github else "i-file"
    target = ' target="_blank"' if github else ""
    label = title or ("Open on GitHub" if github else "Open file")
    return (
        f'<a class="ico" href="{esc(url)}"{target}><title>{esc(label)}</title>'
        f'<use href="#{sym}" x="{x:.1f}" y="{y:.1f}" width="14" height="14"/></a>'
    )
