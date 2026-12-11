---
name: bootstrap-skills
description: >-
  Run a guided grill-me onboarding interview after the implementation tech stack ADR
  is chosen to add minimal, audited language, security, domain, testing, and
  token-saving skills without skill bloat.
---

# Skill: Guided Stack and Domain Skill Bootstrap

Run this skill right after Baseline 1 picks the implementation language and tech stack (ADR-0001). Walk the human down 5 short decision branches, one question at a time with your recommended answer, before writing any file.

## Pre-Flight Inspection
Read `specs/hlr.yaml`, `specs/adr/*.md`, `.leitwerk/config/implementation.toml`, and the existing skill folders under `.agents/skills/` first. Never ask a question already answered by an ADR.

## 5 Guided Interview Branches (One Question at a Time)
1. **Language and Framework Idioms:** Confirm target language, version, formatter, linter, and key idioms or forbidden patterns. Decide whether to create one concise `<lang>-idioms` skill (for `implementer` and `reviewer`) and whether `.leitwerk/containers/Containerfile.agent` needs an added toolchain (for example Go, Rust, or Node).
2. **Security Review Profile (OWASP / ASVS):** Identify the real attack surface (CLI args, file parser, network/HTTP, secrets, native memory, supply chain). Propose one concise `security-review` checklist skill for `reviewer` and `implementer` tailored only to the active attack surface.
3. **Domain and Format Invariants:** Identify domain formats or protocols (for example ReqIF, YAML/XML schemas, SQLite, UI accessibility). Propose at most one concise `<domain>-invariants` skill capturing hard rules and edge cases, not textbook prose.
4. **Verification and Advanced Testing:** Choose testing tactics beyond plain unit tests: property-based testing (for example Hypothesis, proptest, fast-check), parser fuzzing, or golden-file snapshot tests. Propose one concise `verification-strategy` skill for `implementer`, `component-test-author`, and `holdout-test-author`.
5. **Token Budget and Compact Tooling:** Confirm compact test and lint commands in `.leitwerk/config/implementation.toml` (such as `-q --tb=short`), keep `token-efficiency` active on `planner`, `implementer`, and `reviewer`, and decide whether to include a SHA-256-verified `rtk` binary for compact CLI output. Track real impact afterward via `leitwerk dashboard --open`.

## Safety and Anti-Rot Gate (OWASP AST10)
- **Never copy external skills blindly** (for example from `skills.sh` or `agentskills.io`). Audit every candidate line by line against OWASP Agentic Skills Top 10: zero pipe-to-shell installers, zero secret reads, zero hidden network calls, zero prompt-injection traps.
- **Hard cap:** Add at most **4 to 6** project-specific skills total. Keep every `SKILL.md` <= 150 lines in plain English (~80% ASD-STE100) with zero em-dashes and hyphenated folder names.
- **Wire every new skill** into the matching role cards under `.agents/roles/` and update `.leitwerk/config/implementation.toml`.

## Completion Check
Run `leitwerk validate` and `leitwerk selftest` after the final edit.
*Done when:* zero orphan skills, zero AST10 or style violations, and every new skill is wired to at least one role.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
