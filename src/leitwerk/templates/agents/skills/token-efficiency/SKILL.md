---
name: token-efficiency
description: >-
  Minimize input and output token consumption in isolated agent loops using
  ripgrep-first search, targeted line reads, compact test output, and terse
  structured summaries without losing verification rigor.
---

# Skill: Token Efficiency and Context Hygiene

Treat the context window as scarce RAM. Load only high-signal lines and keep command output compact so reasoning stays sharp and ticket costs stay low.

## Rules for Reading Files
1. **Locate before reading:** Use `rg --files` or `rg -n "<symbol>"` to find exact file paths and line numbers before opening any file.
2. **Read narrow slices:** Read only the relevant line range (for example `sed -n '1,80p'`), never dump large files or full test suites when only one function or failure matters.
3. **Never re-read unchanged files:** Keep notes from your first read instead of printing the same file twice.
4. **Stay inside ticket scope:** Read only the `REQ-*`, ADRs, and implementation files referenced by the current ticket.

## Rules for Running Commands and Tests
1. **Use quiet, short-traceback flags:** Run tests with compact output (for example `pytest -q --tb=short --no-header`, `go test ./...`, `cargo test -q`).
2. **Filter passing noise:** On failures, re-run only the failing test target (`pytest -k <name> --tb=short`) while iterating, then run one final compact full verification pass.
3. **Use `rtk` when installed:** If a verified `rtk` (Rust Token Killer) binary is present on `PATH`, prefix noisy test or diff commands with `rtk` to strip passing boilerplate.
4. **Cap diff and log output:** Use `git diff --stat` or file-scoped diffs instead of dumping massive logs into context.

## Rules for Output
1. Keep JSON `summary` fields to 1 to 3 crisp sentences citing exact counts and verified behavior.
2. Omit conversational filler, greetings, and restatements of the prompt.
3. Never sacrifice verification accuracy for brevity: every claimed pass must still come from a fresh exit-0 command.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
