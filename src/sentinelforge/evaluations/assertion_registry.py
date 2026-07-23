"""Static assertion registry for Phase 6 evaluation."""

from __future__ import annotations

from collections.abc import Callable

from sentinelforge.evaluations.models import (
    AssertionResult,
    EvaluationAssertion,
    RunEvaluationContext,
)
from sentinelforge.exceptions import EvaluationAssertionError
from sentinelforge.models.enums import AssertionType

AssertionHandler = Callable[[EvaluationAssertion, RunEvaluationContext], AssertionResult]


class AssertionRegistry:
    """Deterministic static assertion handler registry."""

    def __init__(self) -> None:
        self._handlers: dict[AssertionType, AssertionHandler] = {}

    def register(self, assertion_type: AssertionType, handler: AssertionHandler) -> None:
        """Register one handler for an assertion type."""
        if assertion_type in self._handlers:
            msg = f"Assertion handler already registered: {assertion_type.value}"
            raise EvaluationAssertionError(msg)
        self._handlers[assertion_type] = handler

    def get(self, assertion_type: AssertionType) -> AssertionHandler:
        """Return a handler or raise a safe evaluation error."""
        handler = self._handlers.get(assertion_type)
        if handler is None:
            msg = f"Unsupported assertion type: {assertion_type.value}"
            raise EvaluationAssertionError(msg)
        return handler

    def supported_types(self) -> list[AssertionType]:
        """Return registered assertion types in deterministic order."""
        return sorted(self._handlers, key=lambda item: item.value)
