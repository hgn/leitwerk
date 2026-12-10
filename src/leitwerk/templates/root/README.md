# {{project_name}}

Software project managed by [Leitwerk](https://github.com/hgn/leitwerk) (`{{leitwerk_version}}`).

## Quick Start
```bash
leitwerk doctor
leitwerk selftest
leitwerk status
```

## Layout
- `specs/`: Implementation contract (high-level requirements, derived requirements, glossary, ADRs, spec).
- `implementation/`: Application source code and unit tests.
- `tests/component/`: Independent black-box component tests.
- `.leitwerk/`: Project configuration (`implementation.toml`, `roles.toml`, `budgets.toml`, `ratchet.json`, registries).
- `.agents/`: Rules, role cards, and core plus project-specific skills.
- Branch `holdout/main`: Isolated end-to-end acceptance tests.
