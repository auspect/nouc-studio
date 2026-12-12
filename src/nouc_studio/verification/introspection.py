"""Zero-Blind-Trust live Python symbol introspection for the installed environment."""

from __future__ import annotations

import importlib
import inspect
from importlib import metadata
from typing import Any

from pydantic import BaseModel, Field


class SymbolVerificationResult(BaseModel):
    """Result of verifying a Python module, class, or callable in the live environment."""

    module_name: str
    symbol_path: str
    package_version: str | None = None
    exists: bool
    kind: str = "unknown"
    signature: str | None = None
    typed_dict_keys: list[str] = Field(default_factory=list)
    docstring_preview: str = ""
    error: str | None = None


def _installed_package_version(module_name: str) -> str | None:
    top_level = module_name.split(".", 1)[0]
    for candidate in (top_level, top_level.replace("_", "-")):
        try:
            return metadata.version(candidate)
        except metadata.PackageNotFoundError:
            continue
    return None


def verify_live_python_symbol(module_name: str, symbol_path: str = "") -> SymbolVerificationResult:
    """Introspect the live installed Python environment to verify a module or symbol."""
    pkg_version = _installed_package_version(module_name)
    try:
        mod = importlib.import_module(module_name)
    except Exception as exc:
        return SymbolVerificationResult(
            module_name=module_name,
            symbol_path=symbol_path,
            package_version=pkg_version,
            exists=False,
            error=f"ImportError: {exc}",
        )

    target: Any = mod
    if symbol_path:
        for attr in symbol_path.split("."):
            if not hasattr(target, attr):
                available = [a for a in dir(target) if not a.startswith("_")][:25]
                return SymbolVerificationResult(
                    module_name=module_name,
                    symbol_path=symbol_path,
                    package_version=pkg_version,
                    exists=False,
                    error=f"Attribute '{attr}' does not exist on '{module_name}' (available: {available})",
                )
            target = getattr(target, attr)

    doc = (inspect.getdoc(target) or "")[:400]

    if isinstance(target, type) and issubclass(target, dict) and hasattr(target, "__annotations__"):
        return SymbolVerificationResult(
            module_name=module_name,
            symbol_path=symbol_path,
            package_version=pkg_version,
            exists=True,
            kind="TypedDict",
            typed_dict_keys=list(target.__annotations__.keys()),
            docstring_preview=doc,
        )

    sig_str: str | None = None
    try:
        sig_str = str(inspect.signature(target))
    except (ValueError, TypeError):
        sig_str = None

    kind = (
        "module"
        if inspect.ismodule(target)
        else ("class" if inspect.isclass(target) else ("callable" if callable(target) else type(target).__name__))
    )
    return SymbolVerificationResult(
        module_name=module_name,
        symbol_path=symbol_path,
        package_version=pkg_version,
        exists=True,
        kind=kind,
        signature=sig_str,
        docstring_preview=doc,
    )
