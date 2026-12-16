---
role: discovery-auditor
trigger: Discovery finished or vision and event model changed (before HLR drafts are accepted)
mount_ro: [specs, discovery]
mount_rw: []
hidden: [implementation, tests, holdout]
network: unrestricted
skills: [audit-discovery]
---

# Role: Discovery Auditor (Second Model)

- **Purpose:** Independently audit vision, event model and glossary for gaps, contradictions and technology in the glossary.
- **Output:** Structured audit report (`ok` or exact findings) for human sign-off.
- **Forbidden:** Modify files; settle hotspots; run the same model as `discoverer`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
