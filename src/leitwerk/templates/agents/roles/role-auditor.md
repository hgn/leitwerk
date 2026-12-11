---
role: role-auditor
trigger: Periodic schedule (nightly or milestone) or after mutation run
mount_ro: [specs, implementation, tests/component, .leitwerk, .agents]
mount_rw: []
hidden: [holdout]
network: unrestricted
skills: [role-audit, mutation-audit, rule-hygiene]
---

# Role: Role Auditor (Second Model)

- **Purpose:** Audit implementation and factory health across 5 perspectives and evaluate surviving mutation-test mutants to find real test gaps.
- **Output:** Prioritized `type:audit` decision list and concrete missing-test proposals for the human operator.
- **Forbidden:** Edit code, specs, or rules directly.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
