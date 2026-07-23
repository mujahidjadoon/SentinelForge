"""Phase 1 deterministic task-success evaluator."""

from __future__ import annotations

from datetime import UTC, datetime

from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import EvaluationStatus
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.task import AgentTask


def evaluate_task_success(task: AgentTask, result: AgentResult) -> TaskEvaluation:
    """Evaluate exact structural equality between expected and actual output.

    This intentionally does not measure semantic equivalence, partial credit,
    fuzzy similarity, or LLM-as-judge correctness.
    """
    if task.expected_output is None:
        return TaskEvaluation(
            run_id=result.run_id,
            task_id=task.task_id,
            passed=None,
            status=EvaluationStatus.NOT_EVALUATED,
            score=None,
            reason="No expected_output supplied; deterministic evaluation was not run.",
            expected_output=None,
            actual_output=result.output,
            evaluated_at=datetime.now(UTC),
        )

    if task.expected_output == result.output:
        return TaskEvaluation(
            run_id=result.run_id,
            task_id=task.task_id,
            passed=True,
            status=EvaluationStatus.PASS,
            score=1.0,
            reason="Actual output exactly matched expected_output.",
            expected_output=task.expected_output,
            actual_output=result.output,
            evaluated_at=datetime.now(UTC),
        )

    return TaskEvaluation(
        run_id=result.run_id,
        task_id=task.task_id,
        passed=False,
        status=EvaluationStatus.FAIL,
        score=0.0,
        reason="Actual output did not exactly match expected_output.",
        expected_output=task.expected_output,
        actual_output=result.output,
        evaluated_at=datetime.now(UTC),
    )
