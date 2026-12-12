"""Project-local friction journal and workflow adaptation loop for Nouc Studio.

Records observable workflow friction (`irritant`) and external outages (`incident`)
in an untracked local JSONL log under `.nouc-studio/friction/journal.jsonl` so
private consumer paths or business snippets never leak into Git, wheels, or
generated analysis deliverables.

Key invariants enforced in code:
- External incidents (`kind="incident"` or `cause="environment"`) must NEVER
  mutate agent instructions or skills.
- Recurring irritants (`count >= 2` or repeated after an adaptation) are flagged
  for promotion from prose to an executable check (`layer="check"` or `"code"`).
- Rejected adaptations are recorded so agents do not endlessly re-propose them.
- Obvious credential patterns are rejected before writing.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

FrictionKind = Literal["irritant", "incident"]
FrictionCause = Literal["environment", "instruction", "tooling", "specification", "execution"]
FrictionOrigin = Literal["user", "agent", "review"]
AdaptationLayer = Literal["none", "skill", "instruction", "check", "code"]
AdaptationStatus = Literal["proposed", "applied", "rejected"]

FRICTION_DIR_REL = Path(".nouc-studio") / "friction"
FRICTION_JOURNAL_REL = FRICTION_DIR_REL / "journal.jsonl"
DEFAULT_AGENTS_LINE_BUDGET = 80

_PATTERN_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SECRET_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z]{16,}|gh[pousr]_[0-9A-Za-z]{16,}|BEGIN [A-Z ]*PRIVATE KEY)"
)


def _reject_secrets(value: str) -> str:
    if _SECRET_RE.search(value):
        raise ValueError("Refusing to record text matching a credential or private-key pattern.")
    return value


class FrictionEvent(BaseModel):
    """Single observable workflow friction event or external incident."""

    record_type: Literal["event"] = "event"
    event_id: str
    date: str
    kind: FrictionKind
    pattern: str = Field(description="Short kebab-case pattern key used to detect recurrence.")
    cause: FrictionCause
    origin: FrictionOrigin
    symptom: str = Field(min_length=3, max_length=500)
    cost: str = Field(min_length=1, max_length=300)
    evidence: str = Field(default="", max_length=400)
    recurrence_of: str | None = None

    @field_validator("pattern")
    @classmethod
    def _validate_pattern(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _PATTERN_RE.fullmatch(cleaned):
            raise ValueError("Pattern must be lowercase kebab-case (e.g. 'count-scaled-in-scenario').")
        return cleaned

    @field_validator("symptom", "cost", "evidence")
    @classmethod
    def _validate_no_secrets(cls, value: str) -> str:
        return _reject_secrets(value.strip())


class AdaptationDecision(BaseModel):
    """Recorded decision to adapt (or deliberately leave unchanged) one workflow layer."""

    record_type: Literal["adaptation"] = "adaptation"
    event_id: str
    date: str
    layer: AdaptationLayer
    target_file: str = Field(default="", max_length=300)
    status: AdaptationStatus
    summary: str = Field(min_length=3, max_length=500)

    @field_validator("target_file", "summary")
    @classmethod
    def _validate_no_secrets(cls, value: str) -> str:
        return _reject_secrets(value.strip())


class InstructionFileStat(BaseModel):
    """Size and budget status for an agent instruction or skill file."""

    path: str
    lines: int
    always_loaded: bool
    over_budget: bool


class InstructionAuditReport(BaseModel):
    """Audit of instruction footprint to prevent unbounded prompt bloat."""

    max_always_loaded_lines: int
    always_loaded_total_lines: int
    files: list[InstructionFileStat] = Field(default_factory=list)
    over_budget_files: list[str] = Field(default_factory=list)


class FrictionSummary(BaseModel):
    """Actionable retrospective summary derived from the local friction journal."""

    journal_path: str
    total_events: int
    irritant_count: int
    incident_count: int
    recurring_patterns: dict[str, int] = Field(default_factory=dict)
    promote_to_check: list[str] = Field(default_factory=list)
    ineffective_adaptations: list[str] = Field(default_factory=list)
    open_proposals: list[str] = Field(default_factory=list)
    rejected_proposals: list[str] = Field(default_factory=list)


def journal_path_for(project_dir: Path) -> Path:
    """Return the untracked friction journal path (or `NOUC_FRICTION_JOURNAL` for shared local worktrees)."""
    override = os.environ.get("NOUC_FRICTION_JOURNAL", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return project_dir.resolve() / FRICTION_JOURNAL_REL


def _ensure_ignored_dir(journal_path: Path, project_dir: Path) -> None:
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    default_dir = (project_dir.resolve() / FRICTION_DIR_REL).resolve()
    if journal_path.parent.resolve() == default_dir:
        gitignore = journal_path.parent / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text("*\n", encoding="utf-8")


def load_journal(project_dir: Path) -> tuple[list[FrictionEvent], list[AdaptationDecision]]:
    """Load all events and adaptation decisions from the local JSONL journal."""
    path = journal_path_for(project_dir)
    if not path.is_file():
        return [], []
    events: list[FrictionEvent] = []
    adaptations: list[AdaptationDecision] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except ValueError as exc:
            raise ValueError(f"Malformed JSON in {path} at line {line_no}: {exc}") from exc
        kind = payload.get("record_type")
        if kind == "event":
            events.append(FrictionEvent.model_validate(payload))
        elif kind == "adaptation":
            adaptations.append(AdaptationDecision.model_validate(payload))
        else:
            raise ValueError(f"Unknown record_type {kind!r} in {path} at line {line_no}")
    return events, adaptations


def _next_event_id(existing: list[FrictionEvent], today: str) -> str:
    prefix = f"{today}-"
    seq = sum(1 for item in existing if item.event_id.startswith(prefix)) + 1
    return f"{prefix}{seq:02d}"


def log_friction_event(
    project_dir: Path,
    *,
    kind: FrictionKind,
    pattern: str,
    cause: FrictionCause,
    origin: FrictionOrigin,
    symptom: str,
    cost: str,
    evidence: str = "",
    recurrence_of: str | None = None,
) -> FrictionEvent:
    """Append one validated friction event or external incident to the untracked local journal."""
    if cause == "environment" and kind != "incident":
        raise ValueError("Environment outages must be logged with kind='incident', never 'irritant'.")

    events, _ = load_journal(project_dir)
    if recurrence_of is not None and not any(e.event_id == recurrence_of for e in events):
        raise ValueError(f"Unknown recurrence_of event_id: {recurrence_of}")

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    event = FrictionEvent(
        event_id=_next_event_id(events, today),
        date=today,
        kind=kind,
        pattern=pattern,
        cause=cause,
        origin=origin,
        symptom=symptom,
        cost=cost,
        evidence=evidence,
        recurrence_of=recurrence_of,
    )
    path = journal_path_for(project_dir)
    _ensure_ignored_dir(path, project_dir)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(event.model_dump_json() + "\n")
    return event


def record_adaptation(
    project_dir: Path,
    *,
    event_id: str,
    layer: AdaptationLayer,
    status: AdaptationStatus,
    summary: str,
    target_file: str = "",
) -> AdaptationDecision:
    """Record an adaptation decision for an existing event, blocking incident-driven prose rules."""
    events, _ = load_journal(project_dir)
    event = next((e for e in events if e.event_id == event_id), None)
    if event is None:
        raise ValueError(f"Unknown event_id: {event_id}")

    if (event.kind == "incident" or event.cause == "environment") and layer in ("instruction", "skill"):
        raise ValueError(
            f"Event {event_id} is an external incident (cause={event.cause}); "
            "incidents must never modify agent instructions or skills (use layer='none', 'check', or 'code')."
        )

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    decision = AdaptationDecision(
        event_id=event_id,
        date=today,
        layer=layer,
        target_file=target_file,
        status=status,
        summary=summary,
    )
    path = journal_path_for(project_dir)
    _ensure_ignored_dir(path, project_dir)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(decision.model_dump_json() + "\n")
    return decision


def summarize_friction(project_dir: Path) -> FrictionSummary:
    """Analyze the local journal for recurrence, ineffective prose adaptations, and open proposals."""
    events, adaptations = load_journal(project_dir)
    irritants = [e for e in events if e.kind == "irritant"]
    incidents = [e for e in events if e.kind == "incident"]

    pattern_counts: dict[str, int] = {}
    for ev in irritants:
        pattern_counts[ev.pattern] = pattern_counts.get(ev.pattern, 0) + 1
    recurring = {p: c for p, c in sorted(pattern_counts.items()) if c >= 2}

    event_by_id = {e.event_id: e for e in events}
    adaptations_by_event: dict[str, list[AdaptationDecision]] = {}
    for dec in adaptations:
        adaptations_by_event.setdefault(dec.event_id, []).append(dec)

    applied_prose_patterns: set[str] = set()
    applied_check_patterns: set[str] = set()
    open_proposals: list[str] = []
    rejected_proposals: list[str] = []
    for dec in adaptations:
        ev = event_by_id.get(dec.event_id)
        if dec.status == "proposed":
            open_proposals.append(f"{dec.event_id} [{dec.layer}]: {dec.summary}")
        elif dec.status == "rejected":
            rejected_proposals.append(f"{dec.event_id} [{dec.layer}]: {dec.summary}")
        elif dec.status == "applied" and ev is not None:
            if dec.layer in ("instruction", "skill"):
                applied_prose_patterns.add(ev.pattern)
            elif dec.layer in ("check", "code"):
                applied_check_patterns.add(ev.pattern)

    promote_to_check = sorted(p for p in recurring if p not in applied_check_patterns)

    # An adaptation is ineffective if the same pattern recurred on a later event after a prose change was applied
    ineffective: list[str] = []
    for ev in irritants:
        if ev.recurrence_of and ev.recurrence_of in adaptations_by_event:
            prior_applied = [
                d for d in adaptations_by_event[ev.recurrence_of] if d.status == "applied"
            ]
            if prior_applied:
                ineffective.append(
                    f"{ev.event_id} recurred after applied adaptation on {ev.recurrence_of} (pattern={ev.pattern})"
                )

    return FrictionSummary(
        journal_path=str(journal_path_for(project_dir)),
        total_events=len(events),
        irritant_count=len(irritants),
        incident_count=len(incidents),
        recurring_patterns=recurring,
        promote_to_check=promote_to_check,
        ineffective_adaptations=ineffective,
        open_proposals=open_proposals,
        rejected_proposals=rejected_proposals,
    )


def audit_instruction_files(
    project_dir: Path,
    *,
    max_always_loaded_lines: int = DEFAULT_AGENTS_LINE_BUDGET,
) -> InstructionAuditReport:
    """Measure line counts of always-loaded instructions and skills to detect instruction bloat."""
    root = project_dir.resolve()
    candidates: list[tuple[Path, bool]] = [
        (root / "AGENTS.md", True),
        (root / ".github" / "copilot-instructions.md", True),
        (root / ".github" / "agents" / "nouc-studio.agent.md", False),
    ]
    skills_dir = root / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            candidates.append((skill_md, False))

    stats: list[InstructionFileStat] = []
    over_budget: list[str] = []
    always_total = 0
    for path, always in candidates:
        if not path.is_file():
            continue
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        exceeded = always and line_count > max_always_loaded_lines
        rel = path.relative_to(root).as_posix()
        stats.append(
            InstructionFileStat(
                path=rel,
                lines=line_count,
                always_loaded=always,
                over_budget=exceeded,
            )
        )
        if always:
            always_total += line_count
        if exceeded:
            over_budget.append(rel)

    return InstructionAuditReport(
        max_always_loaded_lines=max_always_loaded_lines,
        always_loaded_total_lines=always_total,
        files=stats,
        over_budget_files=over_budget,
    )


def format_summary_dict(project_dir: Path) -> dict[str, Any]:
    """Convenience helper returning JSON-serializable summary."""
    return summarize_friction(project_dir).model_dump(mode="json")
