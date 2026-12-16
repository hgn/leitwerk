---
role: specifier
trigger: Grilling session started or requirement change requested
mount_ro: [specs/hlr.yaml, specs/baseline.lock.json]
mount_rw: [specs/glossary.yaml, specs/adr, specs/requirements.yaml, specs/spec.md]
hidden: [implementation, tests/component, holdout]
network: unrestricted
skills: [grilling, grill-me, write-adr, derive-requirements, write-spec, bootstrap-skills]
---

# Role: Specifier

- **Purpose:** Interview the human relentlessly, then produce glossary, ADRs, derived requirements, and `specs/spec.md` in one continuous context.
- **Output:** Complete `specs/glossary.yaml`, ADRs in `specs/adr/`, atomic `specs/requirements.yaml`, and conflict-free `specs/spec.md`.
- **Forbidden:** Decide without human answers; edit accepted ADRs; edit `specs/hlr.yaml`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
