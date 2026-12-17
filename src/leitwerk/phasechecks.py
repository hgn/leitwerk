"""The record of the two phase checks: `.leitwerk/phase-checks.yaml`.

Leitwerk writes the file and a pull request carries each change. Nobody edits it by hand.

    concept:   per HLR, REQ, ADR and glossary term: content hash, check date, test cases (REQ)
    quality:   per REQ: content hash and the date of its quality pass (`via: rating` when the
               test maturity rating gave it, else a full review)
    changes:   per merged pull request without a REQ that a quality check has covered
    ratings:   per REQ: content hash, test maturity rating, reason, missing test cases and the
               evidence counts it was based on

Content hash of an element (one canonical definition, used everywhere):

- HLR, REQ and glossary term: the model of the element (so unknown keys cannot sneak in) dumped
  to JSON with sorted keys and compact separators, hashed with SHA-256.
- ADR: the text of its file with LF line ends, no trailing whitespace on a line and no blank
  lines at the start or end, hashed with SHA-256.

The record keeps the first 16 hex digits. Any text change of an element changes its hash, so a
changed element counts as unchecked and a changed REQ loses its quality pass without any extra
bookkeeping. The pseudo element `DISCOVERY` holds the git tree hash of `discovery/`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import yaml
from pydantic import Field, ValidationError, field_validator

from leitwerk.config import factory_state_dir
from leitwerk.discoverygate import discovery_tree
from leitwerk.models import (
    BaselineLock,
    GlossaryFile,
    HlrFile,
    RequirementsFile,
    StrictModel,
)
from leitwerk.validate import sha256_file

FILE_NAME = "phase-checks.yaml"
DISCOVERY_KEY = "DISCOVERY"
HASH_LENGTH = 16
_PLAIN_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class PhaseChecksError(ValueError):
    """The record or the contract it hashes cannot be read."""


def _day(value: object) -> object:
    return value.isoformat() if isinstance(value, dt.date) else value


class ConceptEntry(StrictModel):
    hash: str = Field(min_length=1)
    checked: dt.date
    # Test cases of a REQ, each one text "Given ..., when ..., then ...". No test code.
    cases: list[str] = Field(default_factory=list)
    # Older records (before 0.25.1) hold test ideas. Read, kept and treated like cases.
    ideas: list[str] = Field(default_factory=list)


RATINGS = ("sufficient", "gaps", "none")


class QualityEntry(StrictModel):
    hash: str = Field(min_length=1)
    passed: dt.date
    via: str = ""  # "rating" when the test maturity rating gave the pass, empty for a review
    reason: str = ""


class RatingEntry(StrictModel):
    """Test maturity of one REQ at one content hash (the quality check triage)."""

    hash: str = Field(min_length=1)
    rating: str
    reason: str = ""
    missing: list[str] = Field(default_factory=list)  # test cases, "Given ..., when ..., then ..."
    # Evidence counts the rating was based on.
    tests: int = 0
    holdout: int = 0
    deferred: int = 0
    shortcuts: int = 0

    @field_validator("rating")
    @classmethod
    def _known_rating(cls, value: str) -> str:
        if value not in RATINGS:
            raise ValueError(f"rating must be one of {', '.join(RATINGS)}")
        return value


class ChangeEntry(StrictModel):
    checked: dt.date


class PhaseChecks(StrictModel):
    concept: dict[str, ConceptEntry] = Field(default_factory=dict)
    quality: dict[str, QualityEntry] = Field(default_factory=dict)
    changes: dict[str, ChangeEntry] = Field(default_factory=dict)
    ratings: dict[str, RatingEntry] = Field(default_factory=dict)

    @field_validator("concept", "quality", "changes", "ratings", mode="before")
    @classmethod
    def _empty_section(cls, value: object) -> object:
        return {} if value is None else value


def record_path(root: Path) -> Path:
    return factory_state_dir(root) / FILE_NAME


def record_rel(root: Path) -> str:
    """The record path relative to the repository, as git status lists it."""
    return record_path(root).relative_to(root).as_posix()


def today() -> dt.date:
    return dt.date.today()


def load_phase_checks(root: Path) -> PhaseChecks:
    """The record of this checkout. A missing file is an empty record, a broken one raises."""
    path = record_path(root)
    if not path.is_file():
        return PhaseChecks()
    try:
        # BaseLoader keeps every scalar a string: a hash of only digits must stay a string.
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader) or {}
        return PhaseChecks.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as exc:
        raise PhaseChecksError(f"{path}: {str(exc).splitlines()[0]}") from None


def _key(name: str) -> str:
    return name if _PLAIN_KEY.match(name) else json.dumps(name)


def _section(name: str, rows: list[tuple[str, str]]) -> list[str]:
    if not rows:
        return [f"{name}: {{}}"]
    return [f"{name}:", *(f"  {_key(key)}: {{{flow}}}" for key, flow in sorted(rows))]


def _rating_flow(entry: RatingEntry) -> str:
    missing = ", ".join(json.dumps(text, ensure_ascii=False) for text in entry.missing)
    return (
        f"hash: {entry.hash}, rating: {entry.rating}, "
        f"reason: {json.dumps(entry.reason, ensure_ascii=False)}, missing: [{missing}], "
        f"tests: {entry.tests}, holdout: {entry.holdout}, deferred: {entry.deferred}, "
        f"shortcuts: {entry.shortcuts}"
    )


def render_phase_checks(checks: PhaseChecks) -> str:
    """Deterministic text: sorted keys, one flow mapping per element, JSON strings for cases."""
    concept = []
    for key, entry in checks.concept.items():
        flow = f"hash: {entry.hash}, checked: {entry.checked.isoformat()}"
        for name, texts in (("cases", entry.cases), ("ideas", entry.ideas)):
            if texts:
                joined = ", ".join(json.dumps(text, ensure_ascii=False) for text in texts)
                flow += f", {name}: [{joined}]"
        concept.append((key, flow))
    quality = []
    for key, passed in checks.quality.items():
        flow = f"hash: {passed.hash}, passed: {passed.passed.isoformat()}"
        if passed.via:
            flow += f", via: {passed.via}, reason: {json.dumps(passed.reason, ensure_ascii=False)}"
        quality.append((key, flow))
    ratings = [(key, _rating_flow(entry)) for key, entry in checks.ratings.items()]
    changes = [
        (key, f"checked: {entry.checked.isoformat()}") for key, entry in checks.changes.items()
    ]
    lines = [*_section("concept", concept), *_section("quality", quality)]
    lines.extend(_section("changes", changes))
    if ratings:  # absent while empty, so a record without ratings keeps its old text
        lines.extend(_section("ratings", ratings))
    return "\n".join(lines) + "\n"


def save_phase_checks(root: Path, checks: PhaseChecks) -> bool:
    """Write the record when its text changed. Returns True when the file changed."""
    path = record_path(root)
    text = render_phase_checks(checks)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def _digest(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def hash_model(model: StrictModel) -> str:
    canonical = json.dumps(
        model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return _digest(canonical)


def hash_markdown(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return _digest("\n".join(lines).strip("\n"))


def _load_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PhaseChecksError(f"{path}: {str(exc).splitlines()[0]}") from None


def element_hashes(root: Path) -> dict[str, str]:
    """Hash of every HLR, REQ, ADR and glossary term of the contract, keyed by element ID."""
    specs = root / "specs"
    found: dict[str, str] = {}
    try:
        if (specs / "hlr.yaml").is_file():
            hlr = HlrFile.model_validate(_load_yaml(specs / "hlr.yaml"))
            found.update({item.id: hash_model(item) for item in hlr.hlr})
        if (specs / "requirements.yaml").is_file():
            reqs = RequirementsFile.model_validate(_load_yaml(specs / "requirements.yaml"))
            found.update({item.id: hash_model(item) for item in reqs.requirements})
        if (specs / "glossary.yaml").is_file():
            terms = GlossaryFile.model_validate(_load_yaml(specs / "glossary.yaml"))
            found.update({f"TERM:{item.term}": hash_model(item) for item in terms.terms})
    except ValidationError as exc:
        raise PhaseChecksError(f"specs: {str(exc).splitlines()[0]}") from None
    for adr in sorted((specs / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")):
        found[f"ADR-{adr.name[:4]}"] = hash_markdown(adr.read_text(encoding="utf-8"))
    return found


def requirement_ids(hashes: dict[str, str]) -> list[str]:
    return sorted(key for key in hashes if key.startswith("REQ-"))


def stale_elements(checks: PhaseChecks, hashes: dict[str, str]) -> list[str]:
    """Elements that are new or changed since their concept check, sorted."""
    return sorted(
        key
        for key, digest in hashes.items()
        if key not in checks.concept or checks.concept[key].hash != digest
    )


def discovery_changed(root: Path, checks: PhaseChecks) -> bool:
    tree = discovery_tree(root)
    known = checks.concept.get(DISCOVERY_KEY)
    if tree is None:
        return False
    return known is None or known.hash != tree


def freeze_needed(root: Path, hashes: dict[str, str]) -> bool:
    """True when the contract files differ from the last baseline lock (or there is none)."""
    lock_path = root / "specs/baseline.lock.json"
    if not lock_path.is_file():
        return bool(hashes)
    try:
        lock = BaselineLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        return True
    current = {
        path.relative_to(root).as_posix(): sha256_file(path)
        for path in sorted((root / "specs").rglob("*"))
        if path.is_file() and path.name != "baseline.lock.json"
    }
    return current != lock.files


def quality_valid(checks: PhaseChecks, hashes: dict[str, str], req_id: str) -> bool:
    entry = checks.quality.get(req_id)
    return entry is not None and req_id in hashes and entry.hash == hashes[req_id]


def grant_pass(
    checks: PhaseChecks, hashes: dict[str, str], req_id: str, *, via: str = "", reason: str = ""
) -> None:
    if req_id in hashes:
        checks.quality[req_id] = QualityEntry(
            hash=hashes[req_id], passed=today(), via=via, reason=reason
        )


def valid_rating(checks: PhaseChecks, hashes: dict[str, str], req_id: str) -> RatingEntry | None:
    """The recorded rating of a REQ when it was made for the current text of the REQ."""
    entry = checks.ratings.get(req_id)
    return entry if entry is not None and hashes.get(req_id) == entry.hash else None


def seed_record(root: Path, *, quality_for: list[str] | None = None) -> PhaseChecks:
    """Record that counts every current element as concept checked (upgrade, first adoption).

    `quality_for` lists the REQs that also get a quality pass (built REQs of a maintain project).
    """
    hashes = element_hashes(root)
    checks = PhaseChecks()
    day = today()
    for key, digest in hashes.items():
        checks.concept[key] = ConceptEntry(hash=digest, checked=day)
    tree = discovery_tree(root)
    if tree is not None:
        checks.concept[DISCOVERY_KEY] = ConceptEntry(hash=tree, checked=day)
    for req_id in quality_for or []:
        grant_pass(checks, hashes, req_id)
    return checks


def test_cases(checks: PhaseChecks, req_id: str) -> list[str]:
    """The recorded test cases of a REQ (older test ideas count as cases)."""
    entry = checks.concept.get(req_id)
    return [] if entry is None else [*entry.cases, *entry.ideas]


def test_cases_block(root: Path, req_ids: list[str]) -> str:
    """Prompt text with the recorded test cases of these REQs; empty when there are none."""
    try:
        checks = load_phase_checks(root)
    except PhaseChecksError:
        return ""
    lines: list[str] = []
    for req_id in sorted(set(req_ids)):
        lines.extend(f"- {req_id}: {case}" for case in test_cases(checks, req_id))
    return "\n".join(lines)


def record_ticket_phase(
    root: Path, req_ids: list[str], phase: str, *, quality_ticket: bool
) -> bool:
    """Pass bookkeeping of one ticket, made in the ticket branch so it merges with the code.

    A ticket reviewed in `develop` takes the quality pass from its REQs, unless it is a
    `quality` ticket. A ticket reviewed in `maintain` gives its REQs the pass. Returns True
    when the record changed. Without a record file nothing happens: `leitwerk upgrade` seeds it.
    """
    if not req_ids or not record_path(root).is_file():
        return False
    checks = load_phase_checks(root)
    if phase == "maintain":
        hashes = element_hashes(root)
        for req_id in req_ids:
            if not quality_valid(checks, hashes, req_id):
                grant_pass(checks, hashes, req_id)
    elif phase == "develop" and not quality_ticket:
        for req_id in req_ids:
            checks.quality.pop(req_id, None)
            checks.ratings.pop(req_id, None)  # the code changed: the tests are rated again
    else:
        return False
    return save_phase_checks(root, checks)
