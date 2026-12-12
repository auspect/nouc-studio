---
name: nouc-workflow-adaptation
description: >-
  Diagnose workflow friction after rework, user corrections, or code reviews,
  distinguish repeatable irritants from external incidents, and apply the
  smallest durable adaptation (executable check, code fix, narrow skill edit,
  or instruction trim) while keeping local logs private.
---

# Workflow Adaptation: From Friction to Checks and Lean Instructions

Use this skill after a task required avoidable rework, after a review caught a
missed invariant, or when instructions grow long or contradictory. Do **not**
treat this as a passive memory dump: every adaptation must either tighten an
executable check or simplify the narrowest instruction file.

## 1. Irritant vs Incident

- **Irritant (`kind=irritant`)**: avoidable rework or a late-caught defect that
  will recur if nothing changes (e.g., scaling counts under a percentage shock,
  missing element-level overflow checks, duplicated SQL executors).
- **Incident (`kind=incident`, `cause=environment`)**: an external outage or
  environment limitation (network timeout, unavailable service, missing local
  binary). Log it if helpful, and **never** edit agent instructions or skills
  for an incident. (A bad workaround such as guessing instead of verifying is a
  separate irritant.)

## 2. Privacy Boundary (Public Package Rule)

`nouc friction` writes to `.nouc-studio/friction/journal.jsonl` with a local
`.gitignore` (`*`). To share one local journal across multiple Git worktrees on
the same machine, point `NOUC_FRICTION_JOURNAL` to a local file outside the
repository. Never commit `.nouc-studio/friction/` to Git, never copy it
into `nouc build` outputs or packages, and never log credentials, client names,
or raw business records. Only the resulting **generic adaptation** (a test,
validator rule, or concise English instruction/skill update) belongs in Git.

## 3. Adaptation Workflow

1. **Check recurrence first**:
   ```bash
   uv run nouc friction summary
   ```
   Reuse an existing kebab-case `pattern` name when the same class of defect
   recurs.
2. **Log observable facts** (symptom, measurable cost, evidence):
   ```bash
   uv run nouc friction log \
     --kind irritant \
     --pattern "<kebab-case-pattern>" \
     --cause tooling \
     --origin review \
     --symptom "<what failed>" \
     --cost "<rework or risk>" \
     --evidence "<file:line or command>"
   ```
3. **Choose the smallest effective layer** (stop at the first layer that works):

| Cause | Signal | Target layer |
| --- | --- | --- |
| `environment` | Network outage, permissions, missing local tool | `none` (incident — never edit prose) |
| `specification` | Ambiguous requirement caused wrong formula or unit | Narrow clarifying choice question or acceptance check |
| `tooling` | Repeated manual step or late-caught defect | `check` or `code` (`pytest`, `nouc verify`, `nouc check-browser`) |
| `instruction` | Missing, misleading, or duplicated rule; wrong skill trigger | Fix or merge in the narrowest `SKILL.md`, then `AGENTS.md` |
| `execution` | Rule was clear and loaded, yet ignored | `none` on first occurrence; promote to `check` on recurrence |

4. **Promote prose to executable checks on recurrence**: prose never reliably
   prevents what prose already failed to prevent. Run `uv run nouc friction summary --strict`
   (exits `1` whenever any recurring pattern still lacks an executable `check`
   or `code` adaptation); write a failing test or gate check instead of adding
   another paragraph to `AGENTS.md`.
5. **Enforce instruction line budgets before adding prose**:
   ```bash
   uv run nouc friction audit-instructions
   ```
   Keep always-loaded files (`AGENTS.md`) at or below **80 lines** (enforced in
   CI). Before adding a sentence, delete an obsolete or duplicated sentence.
   Write imperative rules with brief reasons; keep anecdotes and dates in the
   local log or ADRs.
6. **Show the exact change and obtain user approval before editing**: present
   the exact target file and proposed diff (or lines to add/remove) and apply it
   only after explicit user agreement. If the user declines, record
   `--layer none --status rejected` so the same proposal is not repeated without
   new evidence.
7. **Record the adaptation decision**:
   ```bash
   uv run nouc friction adapt <event_id> \
     --layer check \
     --status applied \
     --file tests/test_metric_planning.py \
     --summary "Added regression test asserting count columns stay non-scalable."
   ```
