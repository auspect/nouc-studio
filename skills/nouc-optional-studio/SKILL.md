---
name: nouc-optional-studio
description: >-
  Opt into `marimo-studio` as an isolated, optional presentation layer without
  pinning or blocking the core Marimo 0.26+ backend.
---

# Optional `marimo-studio` Presentation Layer

`marimo-studio` is **not** a core dependency of `nouc-studio`.

## Why It Is Optional

- As of December 2026, `marimo-studio==0.4.2` pins `marimo==0.25.2` and
  `marimo-export<0.3,>=0.2.2`, which conflicts with `marimo>=0.26.1` and
  `marimo-export>=0.3.0` in the same Python environment.
- Native `marimo run` (0.26+) and `marimo-export` (0.3+) cover interactive
  desktop apps, `marimo pair`, and SHA-256 verified multi-state static exports
  with zero Deno toolchain and zero Studio build latency.

## When to Opt In

Use `marimo-studio` only when a deliverable specifically requires multi-format
editorial views (e.g., Reveal.js slides, Typst PDF reports, Quarto articles, or
custom React layouts) that native Marimo tabs or `marimo-export` recordings do
not cover.

## How to Run Without Blocking Core

1. Keep the notebook's data contract clean (named cells + typed exported
   variables) so it works unchanged on Marimo 0.26+ and under `marimo-export`.
2. Check environment availability with `uv run nouc studio --check <app.py>`.
3. While `marimo-studio 0.4.2` still pins `marimo==0.25.2`, invoke it in an
   isolated `uvx` environment (and set a short `MARIMO_STUDIO_STATE_DIR` on
   Windows to stay below the 260-character path limit):

```powershell
$env:MARIMO_STUDIO_STATE_DIR = "C:\mss\my_app"
uvx --with "marimo-studio==0.4.2" marimo run --no-sandbox path/to/app.py
```

When a future `marimo-studio` release supports `marimo>=0.26`, `nouc studio`
will detect it automatically via `importlib.util.find_spec("marimo_studio")`.
