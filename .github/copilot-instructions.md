# GitHub Copilot Instructions for Nouc Studio

Follow [`AGENTS.md`](../AGENTS.md) as the single source of truth for need
clarification, architecture, skills, and verification.

Copilot-specific notes:
- Use `vscode/askQuestions` with `allowFreeformInput` enabled for each choice
  question during need clarification; do not add companion *"If other, specify"*
  questions.
- Answer in the user's language; keep repository source code and documentation in
  English.
- Deliver a verified Marimo 0.26+ notebook (plus `marimo-export` recording when
  static distribution is needed). Only introduce `marimo-studio` when the user
  explicitly requests multi-format Studio views (`skills/nouc-optional-studio/SKILL.md`).
