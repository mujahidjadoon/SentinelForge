"""Assertion-engine facade for Phase 6 evaluations."""

from __future__ import annotations

from sentinelforge.evaluations.assertion_registry import AssertionRegistry
from sentinelforge.evaluations.assertions import build_default_assertion_registry
from sentinelforge.evaluations.models import (
    AssertionResult,
    EvaluationAssertion,
    RunEvaluationContext,
)


class EvaluationEngine:
    """Evaluate deterministic assertions against collected run artifacts."""

    def __init__(self, registry: AssertionRegistry | None = None) -> None:
        self.registry = registry or build_default_assertion_registry()

    def evaluate(
        self,
        assertions: list[EvaluationAssertion],
        context: RunEvaluationContext,
    ) -> list[AssertionResult]:
        """Evaluate assertions in dataset order."""
        from sentinelforge.evaluations.assertions import evaluate_assertion

        return [
            evaluate_assertion(assertion, context, self.registry)
            for assertion in assertions
        ]
