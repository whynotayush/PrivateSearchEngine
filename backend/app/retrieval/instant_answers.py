"""Zero-tracking local Instant Answers (safe AST math, unit & base conversions)."""

from __future__ import annotations

import ast
import colorsys
import hashlib
import ipaddress
import math
import operator
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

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


_HTTP_STATUS: dict[int, tuple[str, str]] = {
    200: ("OK", "Request succeeded."),
    201: ("Created", "New resource created."),
    204: ("No Content", "Succeeded with empty response body."),
    301: ("Moved Permanently", "Permanent redirect to a new URL."),
    302: ("Found", "Temporary redirect."),
    304: ("Not Modified", "Cached representation is still valid."),
    400: ("Bad Request", "Client sent malformed syntax or parameters."),
    401: ("Unauthorized", "Authentication is required."),
    403: ("Forbidden", "Authenticated caller lacks permission."),
    404: ("Not Found", "Requested resource does not exist."),
    409: ("Conflict", "Request conflicts with current state."),
    413: ("Payload Too Large", "Request body exceeds configured limit."),
    422: ("Unprocessable Entity", "Payload failed validation rules."),
    429: ("Too Many Requests", "Rate limit exceeded; honor Retry-After."),
    500: ("Internal Server Error", "Unhandled server error."),
    502: ("Bad Gateway", "Invalid upstream response."),
    503: ("Service Unavailable", "Server overloaded or temporarily unavailable."),
    504: ("Gateway Timeout", "Upstream service timed out."),
}

_PCT_OF_RE = re.compile(
    r"^\s*(?:what\s+is\s+)?(?P<pct>-?\d+(?:\.\d+)?)\s*%\s+of\s+(?P<base>-?\d+(?:\.\d+)?)\s*\??\s*$",
    re.IGNORECASE,
)
_AS_PCT_OF_RE = re.compile(
    r"^\s*(?P<part>-?\d+(?:\.\d+)?)\s+(?:is\s+what|as)\s+%\s+of\s+(?P<whole>-?\d+(?:\.\d+)?)\s*\??\s*$",
    re.IGNORECASE,
)
_HEX_COLOR_RE = re.compile(r"^\s*#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\s*$")
_RGB_COLOR_RE = re.compile(
    r"^\s*rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)\s*$",
    re.IGNORECASE,
)
_UNIX_TS_RE = re.compile(r"^\s*(?:unix|timestamp|epoch)\s+(\d{9,13})\s*$", re.IGNORECASE)
_DAYS_UNTIL_RE = re.compile(r"^\s*days\s+(?:until|to)\s+(\d{4}-\d{2}-\d{2})\s*$", re.IGNORECASE)
_DAYS_FROM_NOW_RE = re.compile(r"^\s*(\d{1,5})\s+days?\s+from\s+(?:now|today)\s*$", re.IGNORECASE)
_HTTP_STATUS_RE = re.compile(r"^\s*(?:http|status)\s+(\d{3})\s*$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^\s*sha256\s+(.{1,120})\s*$", re.IGNORECASE)


def _try_percentage(query: str) -> InstantAnswer | None:
    m = _PCT_OF_RE.match(query)
    if m:
        pct, base = float(m.group("pct")), float(m.group("base"))
        return InstantAnswer(
            kind="percentage",
            expression=f"{m.group('pct')}% of {m.group('base')}",
            value=_format_number((pct / 100.0) * base),
            detail="Computed locally",
        )
    m2 = _AS_PCT_OF_RE.match(query)
    if m2:
        part, whole = float(m2.group("part")), float(m2.group("whole"))
        if whole == 0:
            return None
        return InstantAnswer(
            kind="percentage",
            expression=f"{m2.group('part')} / {m2.group('whole')} × 100",
            value=f"{_format_number((part / whole) * 100.0)}%",
            detail="Computed locally",
        )
    return None


def _try_color(query: str) -> InstantAnswer | None:
    if not query.strip().startswith("#") and not query.strip().lower().startswith("rgb("):
        return None
    hm = _HEX_COLOR_RE.match(query)
    if hm:
        h = hm.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        hue, lum, sat = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        return InstantAnswer(
            kind="color",
            expression=f"#{h.lower()}",
            value=f"rgb({r}, {g}, {b})",
            detail=f"hsl({round(hue * 360)}, {round(sat * 100)}%, {round(lum * 100)}%)",
        )
    rm = _RGB_COLOR_RE.match(query)
    if rm:
        r, g, b = int(rm.group(1)), int(rm.group(2)), int(rm.group(3))
        if max(r, g, b) > 255:
            return None
        hue, lum, sat = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        return InstantAnswer(
            kind="color",
            expression=f"rgb({r}, {g}, {b})",
            value=f"#{r:02x}{g:02x}{b:02x}",
            detail=f"hsl({round(hue * 360)}, {round(sat * 100)}%, {round(lum * 100)}%)",
        )
    return None


def _try_date_time(query: str) -> InstantAnswer | None:
    low = query.strip().lower()
    if low in {"unix now", "timestamp now", "epoch now"}:
        now = datetime.now(UTC)
        return InstantAnswer(
            kind="timestamp",
            expression="Current UTC Unix timestamp",
            value=str(int(now.timestamp())),
            detail=now.isoformat().replace("+00:00", "Z"),
        )
    if low == "today":
        today = datetime.now(UTC).date()
        return InstantAnswer(
            kind="date",
            expression="Today (UTC)",
            value=today.isoformat(),
            detail=today.strftime("%A, %B %d, %Y"),
        )
    um = _UNIX_TS_RE.match(query)
    if um:
        raw = int(um.group(1))
        secs = raw / 1000.0 if len(um.group(1)) == 13 else float(raw)
        try:
            dt = datetime.fromtimestamp(secs, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
        return InstantAnswer(
            kind="timestamp",
            expression=f"Unix {raw} → UTC",
            value=dt.strftime("%Y-%m-%d %H:%M:%S UTC"),
            detail=dt.isoformat(),
        )
    dm = _DAYS_UNTIL_RE.match(query)
    if dm:
        try:
            target = date.fromisoformat(dm.group(1))
        except ValueError:
            return None
        delta = (target - datetime.now(UTC).date()).days
        return InstantAnswer(
            kind="date",
            expression=f"Days until {target.isoformat()}",
            value=f"{delta} day{'s' if abs(delta) != 1 else ''}",
            detail=f"Target weekday: {target.strftime('%A')} (UTC)",
        )
    fm = _DAYS_FROM_NOW_RE.match(query)
    if fm:
        n = int(fm.group(1))
        target = datetime.now(UTC).date() + timedelta(days=n)
        return InstantAnswer(
            kind="date",
            expression=f"{n} day(s) from today (UTC)",
            value=target.isoformat(),
            detail=target.strftime("%A, %B %d, %Y"),
        )
    return None


def _try_dev_utils(query: str) -> InstantAnswer | None:
    low = query.strip().lower()
    if low in {"uuid", "uuid4", "generate uuid"}:
        return InstantAnswer(
            kind="developer",
            expression="Random UUID v4",
            value=str(uuid.uuid4()),
            detail="Generated locally using OS CSPRNG",
        )
    hm = _HTTP_STATUS_RE.match(query)
    if hm:
        code = int(hm.group(1))
        info = _HTTP_STATUS.get(code)
        if info:
            return InstantAnswer(
                kind="developer",
                expression=f"HTTP {code}",
                value=f"{code} {info[0]}",
                detail=info[1],
            )
    sm = _SHA256_RE.match(query)
    if sm:
        text = sm.group(1)
        return InstantAnswer(
            kind="developer",
            expression=f"SHA-256 ({len(text)} chars)",
            value=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            detail="Computed locally (UTF-8)",
        )
    if "/" in query and " " not in query.strip():
        try:
            net = ipaddress.ip_network(query.strip(), strict=False)
            if isinstance(net, ipaddress.IPv4Network):
                usable = max(0, net.num_addresses - 2) if net.prefixlen < 31 else net.num_addresses
                return InstantAnswer(
                    kind="network",
                    expression=f"CIDR {net}",
                    value=f"{net.network_address} – {net.broadcast_address}",
                    detail=f"Mask {net.netmask} · {net.num_addresses} total · {usable} usable",
                )
        except ValueError:
            pass
    return None


def compute_instant_answer(query: str) -> InstantAnswer | None:
    """Return a zero-network instant answer for math, unit, color, date, or dev queries."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 128:
        return None
    return (
        _try_color(cleaned)
        or _try_date_time(cleaned)
        or _try_dev_utils(cleaned)
        or _try_percentage(cleaned)
        or _try_base_conversion(cleaned)
        or _try_unit_conversion(cleaned)
        or _try_math(cleaned)
    )
