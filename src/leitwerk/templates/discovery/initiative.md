---
proposal: {{proposal}}
created: {{created}}
---

# Initiative: {{title}}

Each open marker below is a placeholder. The `discoverer` replaces each one with the confirmed
answer, or with a line that says `unknown` and what would settle it. `leitwerk validate` fails
while a marker is left.

## Source

Proposal: #{{proposal}}

[OPEN] Summary of the proposal in 3 to 5 lines, confirmed by the human.

## Frame

### Problem and users

[OPEN]

### Outcome

[OPEN] The observable result and how we would know it worked.

### Must, should, won't

[OPEN]

### Non-goals

[OPEN] At least one thing this initiative will not become.

### Fit with the vision

[OPEN] Fits `discovery/vision.md`, or changes it (a vision change is the human's decision).

## Placement

[OPEN] Components, events and terms that change, and what is new. Name at least one alternative
with its consequence, and give the confidence (low, medium, high).

## Impact

| Dimension | Change | Build new | Evidence |
|---|---|---|---|
| Domain | [OPEN] | | |
| Code | [OPEN] | | |
| Interfaces | [OPEN] | | |
| Data | [OPEN] | | |
| Rules | [OPEN] | | |
| Tests | [OPEN] | | |
| Ops | [OPEN] | | |

## Slices

Two to five independently useful slices, the smallest end-to-end one first. Give each one an
outcome, the components it touches, its dependencies, a size (XS to XL) and a confidence.

### Slice 1: [OPEN]

[OPEN]

### Slice 2: [OPEN]

[OPEN]

## Cost

- Scope: [OPEN]
- Range: [OPEN] (never a single number)
- Risk: [OPEN]
- Confidence: [OPEN]
- Basis: [OPEN] (counts of new events, REQs, ADRs, interfaces)
- Would raise confidence: [OPEN]

## Evidence

[OPEN] Links to `discovery/research/<topic>.md` for every external fact that carries the
placement or the cost, or the line `No external facts.`

## Recommendation

[OPEN] First line: exactly one of go, go with slice 1, spike first, more discovery, park, no.

The reasons follow here, after the first line.

## Change package

```yaml
# leitwerk:change-package
{{change_package}}
```
