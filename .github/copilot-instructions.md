# GitHub Copilot Instructions for Nouc Studio

Follow [`AGENTS.md`](../AGENTS.md) as the single source of truth for need
clarification, architecture, skills, and verification.

Copilot-specific notes:
- Use `vscode/askQuestions` with `allowFreeformInput` enabled for each choice
  question during need clarification; do not add companion *"If other, specify"*
  questions.
- Answer in the user's language; keep repository source code and documentation in
  English.
- Deliver a verified Marimo 0.26+ notebook (plus `marimo-export` recording and
  offline HTML when static distribution is needed). Do not add `marimo-studio`
  dependencies or views; `marimo-studio` is retired from this repository.
