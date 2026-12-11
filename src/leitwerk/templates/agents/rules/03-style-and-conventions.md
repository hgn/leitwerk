---
description: Code style, documentation, naming, images, tooling, and git rules.
---

# Style, Naming, and Tooling Rules

## Language and Prose
- Write all repository files in plain English (~80% ASD-STE100): short sentences, active voice, one term per concept.
- Chat replies follow the user language. Repository content is always English.
- Never use em-dashes or en-dashes as punctuation. Cut filler words and AI phrasing.

## Filenames, Images, and Formatting
- Use hyphens (`-`) in factory-owned paths (`.agents/`, `.github/`, `specs/`, `.leitwerk/`, repo root). Never use underscores (`_`) there, except `__init__.py`, `ISSUE_TEMPLATE`, and `PULL_REQUEST_TEMPLATE.md`. Implementation code in `implementation/` and `tests/component/` follows its target language conventions.
- Importable Python modules use one lowercase word (`gates.py`, `podman.py`).
- Store diagrams as lossless **PNG at 300 DPI** (never JPEG), with no embedded title or heading, using the palette in `.leitwerk/config/diagram-palette.yaml`.
- Use UTF-8, LF, final newline, no trailing whitespace, max 100 columns.

## Code and Minimal Comments
- Standard library first. Add a third-party dependency only when it clearly earns its place.
- Self-documenting names over comments. Comment only why, never what. No banner comments.
- Docstrings only when a contract is not obvious from the signature.
- Shell only for trivial glue (< 10 lines); use Python otherwise.
- CLI: results to stdout, diagnostics to stderr, no logging framework, no emoji, respect `NO_COLOR` and `isatty()`, `LC_ALL=C`, `time.monotonic()`.

## Standard Tooling and Git
- Tooling: Python 3.12+, `uv`, `ruff`, `pytest`, Rootless `podman`, `gh`, GitHub Actions, `agy`.
- Git: Linux kernel commit style (`subsystem: imperative summary`, <= 75 chars, no period, body at 72 cols explaining why, `Signed-off-by:` via `git commit -s`).

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
