---
role: component-test-author
trigger: After baseline lock (Gate 1); in the ticket loop between planner and implementer
mount_ro: [specs]
mount_rw: [tests/component, tests/scenarios]
hidden: [implementation, holdout]
network: unrestricted
skills: [write-component-tests, verification-before-completion]
---

# Role: Component Test Author (Second Model)

- **Purpose:** Author independent black-box component tests in `tests/component/` blindly from `specs/` and verify test collection before handoff.
- **Output:** Executable component tests tagged with exact `req_id` references for every derived requirement.
- **Forbidden:** Read `implementation/`; assume internal implementation details; edit `specs/`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
