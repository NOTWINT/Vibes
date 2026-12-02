"""Zero-latency safe AST voice calculator and unit converter (<5ms, zero eval)."""

from __future__ import annotations

import ast
import math
import operator
import re

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log10,
    "ln": math.log,
    "abs": abs,
    "round": round,
}

_SAFE_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _SAFE_CONSTS:
        return float(_SAFE_CONSTS[node.id])
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_eval_ast(node.operand)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        if node.keywords:
            raise ValueError("Keyword arguments not allowed")
        args = [_eval_ast(a) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    raise ValueError(f"Disallowed expression node: {type(node).__name__}")


def normalize_math_speech(expr: str) -> str:
    s = (expr or "").strip().lower()
    s = re.sub(r"[?!.,;]+$", "", s).strip()
    s = re.sub(r"\bsquare root of\s+([0-9.]+|\([^)]+\))", r"sqrt(\1)", s)
    s = re.sub(r"([0-9.]+)\s+percent of\s+([0-9.]+)", r"((\1/100)*\2)", s)
    s = re.sub(r"([0-9.]+)%\s*of\s*([0-9.]+)", r"((\1/100)*\2)", s)
    s = re.sub(r"\bto the power(?: of)?\b", "**", s)
    s = re.sub(r"\bdivided by\b", "/", s)
    s = re.sub(r"\bmultiplied by\b|\btimes\b|\bx\b", "*", s)
    s = re.sub(r"\bplus\b", "+", s)
    s = re.sub(r"\bminus\b", "-", s)
    s = re.sub(r"\bmod\b|\bmodulo\b", "%", s)
    return s.strip()


def safe_eval_math(expr: str) -> tuple[float, str]:
    """Safely evaluate math expression via ast.parse. Returns (numeric_val, formatted_str)."""
    norm = normalize_math_speech(expr)
    tree = ast.parse(norm, mode="eval")
    val = _eval_ast(tree)
    if abs(val - round(val)) < 1e-9:
        fmt = str(int(round(val)))
    else:
        fmt = f"{val:.6f}".rstrip("0").rstrip(".")
    return val, fmt


# Unit conversion tables -> base unit
_LENGTH_TO_M = {
    "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001,
    "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01,
    "m": 1.0, "meter": 1.0, "meters": 1.0,
    "km": 1000.0, "kilometer": 1000.0, "kilometers": 1000.0,
    "in": 0.0254, "inch": 0.0254, "inches": 0.0254,
    "ft": 0.3048, "foot": 0.3048, "feet": 0.3048,
    "yd": 0.9144, "yard": 0.9144, "yards": 0.9144,
    "mi": 1609.344, "mile": 1609.344, "miles": 1609.344,
}

_MASS_TO_G = {
    "mg": 0.001, "milligram": 0.001, "milligrams": 0.001,
    "g": 1.0, "gram": 1.0, "grams": 1.0,
    "kg": 1000.0, "kilogram": 1000.0, "kilograms": 1000.0,
    "oz": 28.349523125, "ounce": 28.349523125, "ounces": 28.349523125,
    "lb": 453.59237, "lbs": 453.59237, "pound": 453.59237, "pounds": 453.59237,
}

_DATA_TO_B = {
    "b": 1.0, "byte": 1.0, "bytes": 1.0,
    "kb": 1024.0, "mb": 1024.0 ** 2, "gb": 1024.0 ** 3, "tb": 1024.0 ** 4,
}

_TIME_TO_S = {
    "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0,
    "min": 60.0, "mins": 60.0, "minute": 60.0, "minutes": 60.0,
    "hr": 3600.0, "hrs": 3600.0, "hour": 3600.0, "hours": 3600.0,
    "day": 86400.0, "days": 86400.0,
}

_TEMP_ALIASES = {
    "c": "c", "celsius": "c",
    "f": "f", "fahrenheit": "f",
    "k": "k", "kelvin": "k",
}


def convert_units(value: float, src_unit: str, dst_unit: str) -> tuple[float, str]:
    u1 = src_unit.strip().lower()
    u2 = dst_unit.strip().lower()

    if u1 in _TEMP_ALIASES and u2 in _TEMP_ALIASES:
        t1, t2 = _TEMP_ALIASES[u1], _TEMP_ALIASES[u2]
        if t1 == t2:
            res = value
        else:
            c = value if t1 == "c" else ((value - 32.0) * 5.0 / 9.0 if t1 == "f" else value - 273.15)
            res = c if t2 == "c" else (c * 9.0 / 5.0 + 32.0 if t2 == "f" else c + 273.15)
    else:
        res = None
        for table in (_LENGTH_TO_M, _MASS_TO_G, _DATA_TO_B, _TIME_TO_S):
            if u1 in table and u2 in table:
                res = value * table[u1] / table[u2]
                break
        if res is None:
            raise ValueError(f"Unsupported unit conversion: {src_unit} -> {dst_unit}")

    fmt = str(int(round(res))) if abs(res - round(res)) < 1e-6 else f"{res:.4f}".rstrip("0").rstrip(".")
    return res, fmt

