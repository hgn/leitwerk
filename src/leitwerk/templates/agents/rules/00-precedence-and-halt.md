---
description: Precedence order on contradictions and mandatory halt rule.
---

# Precedence and Halt Rule

1. **Precedence (highest first):**
   `specs/hlr.yaml` > `specs/requirements.yaml` > `specs/adr/` > `specs/spec.md` > GitHub Issue > Plan.
2. **Do not resolve conflicts:** Stop immediately if any two levels contradict each other.
3. **Action on conflict:** Emit `status: "halt"` and `kind: "clarification"` with exact file paths, IDs, and one concrete recommendation.
4. **Escalation:** Stop the loop with `gate:halt` after 3 identical findings on the same ticket.
5. **Immutability:** Never edit accepted ADRs (`status: accepted`) or a frozen baseline (`specs/baseline.lock.json`).

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
