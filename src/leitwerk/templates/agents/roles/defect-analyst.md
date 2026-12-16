---
role: defect-analyst
trigger: New defect report or confirmed post-integration bug
mount_ro: [specs, implementation, tests/component, .leitwerk]
mount_rw: [factory/registry]
hidden: [holdout]
network: unrestricted
skills: [triage-defect, escape-analysis, rule-hygiene]
---

# Role: Defect Analyst (Second Model)

- **Purpose:** Triage incoming defects (bugfix vs requirement change), perform root-cause escape analysis, update error classes, and require an implementation regression test (proposing a shared factory guard only on a proven process or harness gap).
- **Output:** Triage verdict, updated `.leitwerk/registry/error-classes.yaml`, implementation regression test requirement, and either a shared factory guard proposal or `factory-fix: not-applicable`. When the contract itself is wrong, a proposal from `leitwerk proposal new --from N` instead of a fix ticket.
- **Forbidden:** Close defects without error-class mapping or implementation regression test; add project-specific prose rules to the shared factory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
