---
role: holdout-test-author
trigger: After baseline lock (Gate 1), isolated on holdout/main
mount_ro: [specs]
mount_rw: [holdout]
hidden: [implementation, tests/component, tests/scenarios]
network: unrestricted
skills: [write-holdout-tests, verification-before-completion]
---

# Role: Holdout Test Author (Second Model)

- **Purpose:** Author locked end-to-end acceptance tests on `holdout/main` from user perspective (partly from `specs/hlr.yaml` only).
- **Output:** E2E tests in `holdout/tests/` plus verified `holdout/manifest.yaml` (`test_id -> req_ids`).
- **Forbidden:** Read `implementation/` or `tests/component/`; place holdout tests on `main`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
