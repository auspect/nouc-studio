"""Strictly optional `marimo-studio` adapter.

`marimo-studio` is NEVER a core dependency of `nouc-studio`:
- `marimo-studio 0.4.2` pins `marimo==0.25.2` and `marimo-export<0.3`, which
  conflicts with `marimo>=0.26.1` and `marimo-export>=0.3.0`.
- Nothing in the core analysis pipeline, notebook generator, verifier, or
  `marimo-export` workflow imports or waits for `marimo-studio`.

This module detects at runtime whether a compatible `marimo-studio` package is
present in the current environment, or returns actionable instructions for an
isolated `uvx` invocation when a user explicitly opts into legacy Studio views.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class StudioAdapterStatus(BaseModel):
    """Runtime inspection of optional `marimo-studio` availability."""

    installed: bool
    studio_version: str | None = None
    marimo_version: str | None = None
    guidance: str


def check_studio_availability() -> StudioAdapterStatus:
    """Check whether `marimo-studio` is installed without importing it eagerly."""
    try:
        marimo_ver = importlib.metadata.version("marimo")
    except importlib.metadata.PackageNotFoundError:
        marimo_ver = None

    spec = importlib.util.find_spec("marimo_studio")
    if spec is None:
        return StudioAdapterStatus(
            installed=False,
            studio_version=None,
            marimo_version=marimo_ver,
            guidance=(
                "marimo-studio is optional and not installed in this Marimo 0.26+ environment "
                "(marimo-studio 0.4.2 pins marimo==0.25.2 and marimo-export<0.3). "
                "Use `nouc run <app.py>` for native Marimo 0.26+ or `nouc export <app.py>` "
                "for lightweight verified recordings via marimo-export. "
                "If you explicitly need legacy marimo-studio 0.4.2 views, run them in an "
                "isolated environment (with a short MARIMO_STUDIO_STATE_DIR on Windows): "
                'MARIMO_STUDIO_STATE_DIR=C:/mss uvx --with "marimo-studio==0.4.2" marimo run <app.py>.'
            ),
        )

    try:
        studio_ver = importlib.metadata.version("marimo-studio")
    except importlib.metadata.PackageNotFoundError:
        studio_ver = "unknown"

    return StudioAdapterStatus(
        installed=True,
        studio_version=studio_ver,
        marimo_version=marimo_ver,
        guidance=f"Optional marimo-studio {studio_ver} detected alongside marimo {marimo_ver}.",
    )


async def prepare_optional_studio(
    notebook: Path,
    *,
    edit: bool = False,
    check_runtime: bool = False,
    runtime_timeout: float = 60.0,
) -> list[dict[str, Any]]:
    """Build and validate views ONLY when a compatible `marimo-studio` is installed."""
    status = check_studio_availability()
    if not status.installed:
        raise RuntimeError(status.guidance)

    authoring = importlib.import_module("marimo_studio.authoring")
    workspace = authoring.open_workspace(notebook.resolve())
    ws_status = await workspace.status()
    if not ws_status.views:
        raise RuntimeError(
            f"No marimo-studio views found under {ws_status.view_root}. "
            "Author a Studio view first, or run natively with `nouc run`."
        )

    profile = "development" if edit else "production"
    level = "runtime" if check_runtime else "static"
    results: list[dict[str, Any]] = []
    for overview in ws_status.views:
        view = workspace.view(overview.name)
        build = await view.build(profile=profile)
        report = await view.validate(level=level, runtime_timeout=runtime_timeout)
        results.append(
            {
                "view": overview.name,
                "profile": profile,
                "revision": str(build.revision),
                "ok": bool(report.ok),
                "issues": [f"{i.severity} {i.code}: {i.message}" for i in report.issues],
            }
        )
        if not report.ok:
            raise RuntimeError(f"Optional Studio view '{overview.name}' failed {level} validation.")
    return results
