"""Nouc Studio: Auditable analysis and evidence compiler on Marimo 0.26+ with marimo-export."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nouc-studio")
except PackageNotFoundError:  # pragma: no cover - direct source import without metadata
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
