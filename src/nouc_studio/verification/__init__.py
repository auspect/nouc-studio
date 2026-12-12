"""Deterministic verification gates for Marimo 0.26+ notebooks, numeric oracles, QA, and browser checks."""

from nouc_studio.verification.browser import (
    BrowserCheckReport,
    BrowserScenarioStep,
    ElementOverflowIssue,
    run_browser_check,
)
from nouc_studio.verification.disclosure import DisclosureAuditReport, audit_explanation_disclosure
from nouc_studio.verification.gate import (
    AcceptanceCheck,
    GateCheckResult,
    VerificationGate,
    VerificationStage,
    VerificationSuiteReport,
    load_acceptance_checks,
)
from nouc_studio.verification.introspection import (
    SymbolVerificationResult,
    verify_live_python_symbol,
)
from nouc_studio.verification.monty_sandbox import MontyExecutionResult, MontySandboxRunner
from nouc_studio.verification.pointblank_qa import (
    PointblankValidationReport,
    run_pointblank_validation,
)

__all__ = [
    "AcceptanceCheck",
    "BrowserCheckReport",
    "BrowserScenarioStep",
    "DisclosureAuditReport",
    "ElementOverflowIssue",
    "GateCheckResult",
    "MontyExecutionResult",
    "MontySandboxRunner",
    "PointblankValidationReport",
    "SymbolVerificationResult",
    "VerificationGate",
    "VerificationStage",
    "VerificationSuiteReport",
    "audit_explanation_disclosure",
    "load_acceptance_checks",
    "run_browser_check",
    "run_pointblank_validation",
    "verify_live_python_symbol",
]
