"""Zero-tracking local Instant Answers (safe AST math, unit & base conversions)."""

from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass

_MAX_AST_NODES = 64
_MAX_EXPONENT = 64
_MAX_POWER_BASE = 1e12

_BINARY_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_FUNCS: dict[str, Callable[[float], float]] = {
    "sqrt": math.sqrt,
    "abs": abs,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "ceil": lambda x: float(math.ceil(x)),
    "floor": lambda x: float(math.floor(x)),
    "round": lambda x: float(round(x)),
}
_SAFE_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}

_MATH_CANDIDATE_RE = re.compile(r"^[0-9a-zA-Z_+\-*/%().,\s^]+$")
_HAS_MATH_SIGNAL_RE = re.compile(
    r"[+\-*/%^()]|\b(?:sqrt|abs|sin|cos|tan|log|log10|ceil|floor|round)\s*\(",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")

_BASE_CONV_RE = re.compile(
    r"^\s*(?:convert\s+)?(?P<value>-?(?:0x[0-9a-fA-F]+|0b[01]+|0o[0-7]+|[0-9]+))"
    r"\s+(?:to|in)\s+(?P<target>hex|hexadecimal|bin|binary|oct|octal|dec|decimal)\s*$",
    re.IGNORECASE,
)

_UNIT_CONV_RE = re.compile(
    r"^\s*(?:convert\s+)?(?P<value>-?\d+(?:\.\d+)?)\s*"
    r"(?P<src>[a-zA-Z°]+)\s+(?:to|in)\s+(?P<dst>[a-zA-Z°]+)\s*$",
    re.IGNORECASE,
)

# Canonical unit factors relative to a shared base unit within each category.
_UNIT_ALIASES: dict[str, str] = {
    "km": "km",
    "kilometer": "km",
    "kilometers": "km",
    "kilometre": "km",
    "kilometres": "km",
    "mi": "mi",
    "mile": "mi",
    "miles": "mi",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "cm": "cm",
    "centimeter": "cm",
    "centimeters": "cm",
    "ft": "ft",
    "foot": "ft",
    "feet": "ft",
    "in": "in",
    "inch": "in",
    "inches": "in",
    "kg": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "g",
    "gram": "g",
    "grams": "g",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "c": "c",
    "°c": "c",
    "celsius": "c",
    "f": "f",
    "°f": "f",
    "fahrenheit": "f",
    "k": "k",
    "kelvin": "k",
    "b": "b",
    "byte": "b",
    "bytes": "b",
    "kb": "kb",
    "mb": "mb",
    "gb": "gb",
    "tb": "tb",
    "kib": "kib",
    "mib": "mib",
    "gib": "gib",
    "tib": "tib",
}

_LINEAR_UNITS: dict[str, tuple[str, float]] = {
    # length -> meters
    "m": ("length", 1.0),
    "km": ("length", 1000.0),
    "cm": ("length", 0.01),
    "mi": ("length", 1609.344),
    "ft": ("length", 0.3048),
    "in": ("length", 0.0254),
    # mass -> grams
    "g": ("mass", 1.0),
    "kg": ("mass", 1000.0),
    "lb": ("mass", 453.59237),
    "oz": ("mass", 28.349523125),
    # storage -> bytes (SI decimal & IEC binary)
    "b": ("data", 1.0),
    "kb": ("data", 1_000.0),
    "mb": ("data", 1_000_000.0),
    "gb": ("data", 1_000_000_000.0),
    "tb": ("data", 1_000_000_000_000.0),
    "kib": ("data", 1024.0),
    "mib": ("data", 1024.0**2),
    "gib": ("data", 1024.0**3),
    "tib": ("data", 1024.0**4),
}


@dataclass(frozen=True, slots=True)
class InstantAnswer:
    """Computed local instant answer payload (never calls external services)."""

    kind: str
    expression: str
    value: str
    detail: str


def _format_number(val: float) -> str:
    if not math.isfinite(val):
        raise ValueError("Non-finite result")
    if abs(val) < 1e15 and abs(val - round(val)) < 1e-10:
        return str(int(round(val)))
    formatted = f"{val:.8g}"
    return formatted


def _eval_ast_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ValueError("Booleans are not numeric")
        return float(node.value)
    if isinstance(node, ast.Name) and node.id.lower() in _SAFE_CONSTS:
        return _SAFE_CONSTS[node.id.lower()]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
    if isinstance(node, ast.BinOp):
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT or abs(left) > _MAX_POWER_BASE:
                raise ValueError("Exponent or base exceeds safe evaluation limit")
            return float(operator.pow(left, right))
        if type(node.op) in _BINARY_OPS:
            if isinstance(node.op, ast.Div | ast.FloorDiv | ast.Mod) and right == 0:
                raise ValueError("Division by zero")
            return float(_BINARY_OPS[type(node.op)](left, right))
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id.lower() in _SAFE_FUNCS
        and len(node.args) == 1
        and not node.keywords
    ):
        arg_val = _eval_ast_node(node.args[0])
        return float(_SAFE_FUNCS[node.func.id.lower()](arg_val))
    raise ValueError("Unsupported expression")


def _try_math(query: str) -> InstantAnswer | None:
    expr = query.strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    if not expr or len(expr) > 128 or _ISO_DATE_RE.match(expr):
        return None
    if not _MATH_CANDIDATE_RE.match(expr) or not _HAS_MATH_SIGNAL_RE.search(expr):
        return None
    # Skip simple hyphenated search terms like "read-only" or "bm25-guide"
    if re.search(r"[a-zA-Z]-\w", expr) and not re.search(r"\b(?:pi|e)\s*-", expr, re.IGNORECASE):
        return None
    normalized = expr.replace("^", "**")
    try:
        tree = ast.parse(normalized, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > _MAX_AST_NODES:
            return None
        # Reject single bare literals or constants without an operation
        if isinstance(tree.body, ast.Constant | ast.Name):
            return None
        result = _eval_ast_node(tree)
        formatted = _format_number(result)
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return InstantAnswer(
        kind="calculator",
        expression=expr,
        value=formatted,
        detail="Evaluated locally via safe AST arithmetic",
    )


def _try_base_conversion(query: str) -> InstantAnswer | None:
    match = _BASE_CONV_RE.match(query)
    if not match:
        return None
    raw_val = match.group("value").lower()
    target = match.group("target").lower()
    try:
        num = int(raw_val, 0)
    except ValueError:
        return None
    if abs(num) > (1 << 128):
        return None

    if target in {"hex", "hexadecimal"}:
        out = hex(num)
        label = "hexadecimal"
    elif target in {"bin", "binary"}:
        out = bin(num)
        label = "binary"
    elif target in {"oct", "octal"}:
        out = oct(num)
        label = "octal"
    else:
        out = str(num)
        label = "decimal"
    return InstantAnswer(
        kind="base_conversion",
        expression=f"{raw_val} → {label}",
        value=out,
        detail=f"Decimal value: {num}",
    )


def _convert_temperature(value: float, src: str, dst: str) -> float:
    if src == dst:
        return value
    celsius = value
    if src == "f":
        celsius = (value - 32.0) * (5.0 / 9.0)
    elif src == "k":
        celsius = value - 273.15
    if dst == "c":
        return celsius
    if dst == "f":
        return celsius * (9.0 / 5.0) + 32.0
    return celsius + 273.15


def _try_unit_conversion(query: str) -> InstantAnswer | None:
    match = _UNIT_CONV_RE.match(query)
    if not match:
        return None
    raw_val = match.group("value")
    src_alias = _UNIT_ALIASES.get(match.group("src").lower())
    dst_alias = _UNIT_ALIASES.get(match.group("dst").lower())
    if not src_alias or not dst_alias:
        return None
    try:
        value = float(raw_val)
    except ValueError:
        return None

    if src_alias in {"c", "f", "k"} and dst_alias in {"c", "f", "k"}:
        converted = _convert_temperature(value, src_alias, dst_alias)
        try:
            formatted = f"{_format_number(converted)} {dst_alias.upper()}"
        except ValueError:
            return None
        return InstantAnswer(
            kind="unit_conversion",
            expression=f"{raw_val} {src_alias.upper()} → {dst_alias.upper()}",
            value=formatted,
            detail="Temperature conversion (local)",
        )

    src_spec = _LINEAR_UNITS.get(src_alias)
    dst_spec = _LINEAR_UNITS.get(dst_alias)
    if not src_spec or not dst_spec or src_spec[0] != dst_spec[0]:
        return None
    converted = (value * src_spec[1]) / dst_spec[1]
    try:
        formatted = f"{_format_number(converted)} {dst_alias}"
    except ValueError:
        return None
    return InstantAnswer(
        kind="unit_conversion",
        expression=f"{raw_val} {src_alias} → {dst_alias}",
        value=formatted,
        detail=f"{src_spec[0].capitalize()} conversion (local)",
    )


def compute_instant_answer(query: str) -> InstantAnswer | None:
    """Return a deterministic, zero-network instant answer for math, unit, or base queries."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 128:
        return None
    return _try_base_conversion(cleaned) or _try_unit_conversion(cleaned) or _try_math(cleaned)
