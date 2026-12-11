---
description: Fixed handoff, review, clarification, and halt message contract.
---

# Handoff Message Contract

Every agent run returns valid `AgentRunResult` JSON. GitHub comments start with one header line:

`<Sender> to <Recipient>: <Kind> <Reference>`

Allowed `<Kind>`: `Order` | `Handoff` | `Finding` | `Clarification` | `Halt`.

Required fields:
- **Reference:** Issue or PR number and affected `req_ids`.
- **Status:** `ok` | `changes_requested` | `halt`.
- **Artifacts:** Exact file paths (no long log prose).
- **Findings:** Numbered list with file, line, rule or req ID, expected, actual.
- **No sugarcoating:** Report every skipped or failed check as red.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
