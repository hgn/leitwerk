from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TicketNode:
    id: str
    status: str
    depends_on: tuple[str, ...] = ()
    req_ids: tuple[str, ...] = ()


def select_next_ticket(tickets: list[TicketNode]) -> TicketNode | None:
    done_ids = {t.id for t in tickets if t.status == "done"}
    ready = [
        t
        for t in tickets
        if t.status == "open" and all(dep in done_ids for dep in t.depends_on)
    ]
    if not ready:
        return None
    return sorted(ready, key=lambda t: t.id)[0]


@dataclass
class StrikeTracker:
    max_strikes: int = 3
    _counts: dict[tuple[str, str], int] = field(default_factory=dict)

    @staticmethod
    def fingerprint(finding_summary: str) -> str:
        normalized = " ".join(finding_summary.lower().split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def fingerprint_findings(
        findings: list[dict[str, object]],
        fallback_summary: str,
    ) -> str:
        """Hash structured (rule_or_req, location) pairs so reworded summaries still match."""
        signatures: list[str] = []
        for item in findings:
            rule = " ".join(str(item.get("rule_or_req", "")).lower().split())
            loc = " ".join(str(item.get("location", "")).lower().split())
            if rule or loc:
                signatures.append(f"{rule}@{loc}")
        if not signatures:
            return StrikeTracker.fingerprint(fallback_summary)
        canonical = "|".join(sorted(set(signatures)))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

    def record(self, ticket_id: str, finding_summary: str) -> tuple[int, bool]:
        key = (ticket_id, self.fingerprint(finding_summary))
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        return count, count >= self.max_strikes

    def record_findings(
        self,
        ticket_id: str,
        findings: list[dict[str, object]],
        fallback_summary: str,
    ) -> tuple[int, bool]:
        key = (ticket_id, self.fingerprint_findings(findings, fallback_summary))
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        return count, count >= self.max_strikes
