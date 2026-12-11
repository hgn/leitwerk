---
description: Mandatory glossary terms and requirement traceability.
---

# Glossary and Traceability Rule

1. **Glossary terms:** Use only approved terms from `specs/glossary.yaml` in specs, tickets, code identifiers, and tests.
2. **Forbidden aliases:** Never use any term listed under `forbidden_aliases` (CI fails).
3. **Requirement IDs:** Every derived requirement names a valid `parent_id` in `specs/hlr.yaml`. Every ticket and test links at least one valid `req_id`.
4. **No unlinked code:** Make no change in `implementation/` without a ticket and a valid `req_id`.
5. **Strict brevity:** Avoid filler text and duplicate rules. Obey all CI line limits.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
