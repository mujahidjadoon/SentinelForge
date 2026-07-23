"""Deterministic arithmetic calculator tool."""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from decimal import Decimal, DivisionByZero, InvalidOperation, getcontext
from typing import ClassVar

from pydantic import BaseModel

from sentinelforge.exceptions import CalculatorExpressionError
from sentinelforge.models.enums import EvidenceType, ToolRiskLevel
from sentinelforge.tools.base import BaseTool, ToolExecutionContext
from sentinelforge.tools.evidence import build_evidence
from sentinelforge.tools.models import CalculatorArguments, ToolDefinition, ToolExecutionOutput

getcontext().prec = 40


class CalculatorTool(BaseTool):
    """Perform bounded arithmetic using Python AST inspection and Decimal math."""

    _binary_ops: ClassVar[dict[type[ast.operator], Callable[[Decimal, Decimal], Decimal]]] = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }
    _unary_ops: ClassVar[dict[type[ast.unaryop], Callable[[Decimal], Decimal]]] = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    @property
    def definition(self) -> ToolDefinition:
        """Return static calculator metadata."""
        return ToolDefinition(
            tool_name="calculator.execute",
            display_name="Calculator",
            description="Perform bounded deterministic arithmetic without dynamic execution.",
            version="1.0.0",
            risk_level=ToolRiskLevel.LOW,
            argument_schema_name="CalculatorArguments",
            enabled=True,
            deterministic=True,
            read_only=True,
            requires_network=False,
            requires_approval=False,
            metadata={"phase": "3", "operators": ["+", "-", "*", "/", "//", "%", "**"]},
        )

    @property
    def argument_model(self) -> type[BaseModel]:
        """Return calculator argument schema."""
        return CalculatorArguments

    def execute(
        self,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> ToolExecutionOutput:
        """Evaluate a bounded arithmetic expression."""
        if not isinstance(arguments, CalculatorArguments):
            msg = "calculator.execute received invalid argument model"
            raise CalculatorExpressionError(msg)
        expression = arguments.expression
        settings = context.calculator
        if len(expression) > settings.maximum_expression_length:
            msg = "Calculator expression exceeds configured length"
            raise CalculatorExpressionError(msg)
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            msg = "Calculator expression is not valid arithmetic syntax"
            raise CalculatorExpressionError(msg) from exc
        nodes = list(ast.walk(tree))
        if len(nodes) > settings.maximum_ast_nodes:
            msg = "Calculator expression is too complex"
            raise CalculatorExpressionError(msg)
        if _ast_depth(tree) > settings.maximum_ast_depth:
            msg = "Calculator expression is too deeply nested"
            raise CalculatorExpressionError(msg)

        try:
            result = self._evaluate(tree.body, context)
        except (DivisionByZero, InvalidOperation, OverflowError, ZeroDivisionError) as exc:
            msg = "Calculator expression could not be evaluated safely"
            raise CalculatorExpressionError(msg) from exc
        _assert_magnitude(result, context)
        output_value: int | float
        if result == result.to_integral_value():
            output_value = int(result)
        else:
            output_value = float(result)
        evidence = build_evidence(
            evidence_type=EvidenceType.CALCULATION,
            source=self.definition.tool_name,
            reference={"expression_hash_scope": "expression_and_result"},
            content=f"{expression}={output_value}",
            metadata={"result_type": type(output_value).__name__},
        )
        return ToolExecutionOutput(output={"result": output_value}, evidence=[evidence])

    def _evaluate(self, node: ast.AST, context: ToolExecutionContext) -> Decimal:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, int | float):
                msg = "Calculator supports numeric literals only"
                raise CalculatorExpressionError(msg)
            value = Decimal(str(node.value))
            _assert_magnitude(value, context)
            return value
        if isinstance(node, ast.UnaryOp):
            unary_op = self._unary_ops.get(type(node.op))
            if unary_op is None:
                msg = "Unsupported unary operator"
                raise CalculatorExpressionError(msg)
            value = unary_op(self._evaluate(node.operand, context))
            _assert_magnitude(value, context)
            return value
        if isinstance(node, ast.BinOp):
            binary_op = self._binary_ops.get(type(node.op))
            if binary_op is None:
                msg = "Unsupported arithmetic operator"
                raise CalculatorExpressionError(msg)
            left = self._evaluate(node.left, context)
            right = self._evaluate(node.right, context)
            if isinstance(node.op, ast.Pow) and abs(right) > context.calculator.maximum_exponent:
                msg = "Calculator exponent exceeds configured limit"
                raise CalculatorExpressionError(msg)
            value = binary_op(left, right)
            _assert_magnitude(value, context)
            return value
        msg = "Calculator expression contains unsupported syntax"
        raise CalculatorExpressionError(msg)


def _ast_depth(node: ast.AST) -> int:
    children = list(ast.iter_child_nodes(node))
    if not children:
        return 1
    return 1 + max(_ast_depth(child) for child in children)


def _assert_magnitude(value: Decimal, context: ToolExecutionContext) -> None:
    if abs(value) > Decimal(context.calculator.maximum_absolute_number):
        msg = "Calculator result exceeds configured magnitude"
        raise CalculatorExpressionError(msg)
