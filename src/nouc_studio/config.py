"""Configuration and environment settings for Nouc Studio."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class NoucConfig(BaseSettings):
    """Project configuration for Nouc Studio (offline-first by default)."""

    model_config = SettingsConfigDict(
        env_prefix="NOUC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_root: Path = Field(
        default_factory=Path.cwd,
        description="Current workspace root directory.",
    )
    default_llm_model: str = Field(
        default="offline",
        description=(
            "Optional PydanticAI model identifier (requires the 'llm' extra). "
            "Defaults to 'offline' for fully deterministic execution."
        ),
    )
    llm_base_url: str | None = Field(
        default=None,
        description="Optional OpenAI-compatible or Ollama base URL when default_llm_model != 'offline'.",
    )
    llm_api_key: str | None = Field(
        default=None,
        description="Optional explicit API key override for optional LLM enrichment.",
    )
    monty_timeout_ms: int = Field(
        default=2000,
        description="Execution timeout in milliseconds for Pydantic Monty sandbox evaluations.",
    )
    strict_verification: bool = Field(
        default=True,
        description="Enforce marimo check --strict, isolated session run, ruff, Monty, and Pointblank gates.",
    )
    package_manager: Literal["uv", "pixi"] = Field(
        default="uv",
        description="Allowed package and environment manager (pip is never used).",
    )

    def apply_llm_environment(self) -> dict[str, str]:
        """Inspect active LLM runtime mode without initiating network calls."""
        model_str = self.default_llm_model.strip()
        mode = "deterministic_offline"
        resolved_url = (
            self.llm_base_url
            or os.environ.get("OPENAI_BASE_URL")
            or os.environ.get("OLLAMA_BASE_URL")
            or ""
        )

        if model_str.lower() == "offline":
            return {"mode": mode, "model": "offline", "endpoint": "none"}

        if model_str.startswith("ollama:"):
            mode = "local_self_hosted (Ollama)"
            resolved_url = resolved_url or "http://localhost:11434/v1"
            os.environ.setdefault("OLLAMA_BASE_URL", resolved_url)
            os.environ.setdefault("OLLAMA_API_KEY", self.llm_api_key or "ollama-local")
        elif self.llm_base_url:
            if "models.github.ai" in self.llm_base_url or "inference.ai.azure.com" in self.llm_base_url:
                mode = "github_models"
                os.environ["OPENAI_BASE_URL"] = self.llm_base_url
                gh_token = self.llm_api_key or os.environ.get("GITHUB_TOKEN") or os.environ.get("OPENAI_API_KEY")
                if gh_token:
                    os.environ["OPENAI_API_KEY"] = gh_token
            else:
                mode = "local_self_hosted (OpenAI-compatible)"
                os.environ["OPENAI_BASE_URL"] = self.llm_base_url
                os.environ.setdefault("OPENAI_API_KEY", self.llm_api_key or "local-no-key")
        elif any(
            os.environ.get(k)
            for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
        ):
            mode = "cloud_api"
        elif os.environ.get("GITHUB_TOKEN") and model_str.startswith("openai:"):
            mode = "github_models"
            resolved_url = "https://models.github.ai/inference"
            os.environ.setdefault("OPENAI_BASE_URL", resolved_url)
            os.environ.setdefault("OPENAI_API_KEY", os.environ["GITHUB_TOKEN"])

        return {
            "mode": mode,
            "model": model_str,
            "endpoint": resolved_url or "provider-default",
        }
