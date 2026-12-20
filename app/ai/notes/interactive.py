"""The small interactive figure a note section may carry.

A diagram shows a student the shape of a process. It cannot show them what
happens to the numbers when the input grows, and that is most of what an
engineering lecture is about: naive matching costs n*m, KMP costs n+m, and the
gap between those two only means something once you have moved n yourself.

So a section may carry an *explorer*: named quantities the student can change,
and expressions recomputed as they do. It is deliberately not code. The model
returns a declaration — variables, expressions, ranges — and this module is the
gate it has to pass:

* every expression parses with the tiny grammar below, and nothing else;
* every name in an expression is either a declared variable or a function on
  the whitelist, so no expression can reach anything;
* ranges are finite, ordered and bounded, so no slider can produce infinity.

Anything that fails is dropped, not corrected. A section without an explorer is
an ordinary section; a section with a broken one would be a broken page, and the
model is not a trusted author.
"""
from __future__ import annotations

import math
import re
from typing import Any

# Only these. Each is total over the numbers a slider can produce, except where
# `evaluate` guards it (log of a non-positive number, division by zero).
FUNCTIONS: dict[str, Any] = {
    "abs": abs,
    "ceil": math.ceil,
    "exp": math.exp,
    "floor": math.floor,
    "ln": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "max": max,
    "min": min,
    # Half away from zero, because that is what the reader's JavaScript does.
    # Python's own round() sends 2.5 to 2, and the same figure would then show
    # one number on the server and another in the browser.
    "round": lambda x: math.floor(x + 0.5) if x >= 0 else math.ceil(x - 0.5),
    "sqrt": math.sqrt,
}
ARITY_ANY = {"min", "max"}

MAX_VARIABLES = 3
MAX_OUTPUTS = 4
MAX_EXPRESSION = 120
MAX_MAGNITUDE = 1e12
NAME = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
TOKEN = re.compile(r"\s*(?:(\d+\.?\d*)|([A-Za-z_][A-Za-z0-9_]*)|(\*\*|[-+*/%^(),]))")


class BadExpression(ValueError):
    """The expression is not one this module will store or evaluate."""


# --------------------------------------------------------------------------
# The grammar
#
#   expr   := term (('+' | '-') term)*
#   term   := unary (('*' | '/' | '%') unary)*
#   unary  := ('-' | '+')* power
#   power  := atom ('^' unary)?            -- right associative
#   atom   := number | name | name '(' expr (',' expr)* ')' | '(' expr ')'
# --------------------------------------------------------------------------


def _tokenise(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    at = 0
    while at < len(text):
        if text[at].isspace():
            at += 1
            continue
        match = TOKEN.match(text, at)
        if not match or match.end() == at:
            raise BadExpression(f"Unexpected character {text[at]!r}")
        number, name, symbol = match.groups()
        if number is not None:
            tokens.append(("number", number))
        elif name is not None:
            tokens.append(("name", name.lower()))
        else:
            tokens.append(("symbol", "^" if symbol == "**" else symbol))
        at = match.end()
    return tokens


class _Parser:
    """Parses to a tuple tree, checking every name as it goes."""

    def __init__(self, tokens: list[tuple[str, str]], variables: set[str]):
        self.tokens = tokens
        self.at = 0
        self.variables = variables

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self, symbol: str) -> bool:
        if self.peek() == ("symbol", symbol):
            self.at += 1
            return True
        return False

    def expect(self, symbol: str) -> None:
        if not self.take(symbol):
            raise BadExpression(f"Expected {symbol!r}")

    def parse(self) -> tuple:
        tree = self.expr()
        if self.at != len(self.tokens):
            raise BadExpression("Trailing characters")
        return tree

    def expr(self) -> tuple:
        left = self.term()
        while True:
            for symbol in ("+", "-"):
                if self.take(symbol):
                    left = (symbol, left, self.term())
                    break
            else:
                return left

    def term(self) -> tuple:
        left = self.unary()
        while True:
            for symbol in ("*", "/", "%"):
                if self.take(symbol):
                    left = (symbol, left, self.unary())
                    break
            else:
                return left

    def unary(self) -> tuple:
        if self.take("-"):
            return ("neg", self.unary())
        if self.take("+"):
            return self.unary()
        return self.power()

    def power(self) -> tuple:
        base = self.atom()
        # Right associative, and the exponent may be signed: 2^-n.
        if self.take("^"):
            return ("^", base, self.unary())
        return base

    def atom(self) -> tuple:
        token = self.peek()
        if token is None:
            raise BadExpression("Expression ends early")
        kind, value = token
        self.at += 1
        if kind == "number":
            return ("num", float(value))
        if kind == "name":
            if self.take("("):
                if value not in FUNCTIONS:
                    raise BadExpression(f"Unknown function {value!r}")
                args = [self.expr()]
                while self.take(","):
                    args.append(self.expr())
                self.expect(")")
                if value not in ARITY_ANY and len(args) != 1:
                    raise BadExpression(f"{value} takes one argument")
                return ("call", value, args)
            if value not in self.variables:
                # A bare function name, or a quantity the section never declared.
                raise BadExpression(f"Unknown name {value!r}")
            return ("var", value)
        if value == "(":
            inner = self.expr()
            self.expect(")")
            return inner
        raise BadExpression(f"Unexpected {value!r}")


def parse(expression: str, variables: set[str]) -> tuple:
    """The expression's tree, or BadExpression. Names are checked here, once."""
    if not expression or len(expression) > MAX_EXPRESSION:
        raise BadExpression("Expression is empty or too long")
    return _Parser(_tokenise(expression), variables).parse()


def evaluate(tree: tuple, values: dict[str, float]) -> float | None:
    """The tree's value, or None where arithmetic has no answer to give.

    None is a real outcome, not a failure: 1/0 and log2(0) happen the moment a
    student drags a slider to its floor, and the reader shows a dash for them.
    """
    kind = tree[0]
    try:
        if kind == "num":
            return tree[1]
        if kind == "var":
            return float(values[tree[1]])
        if kind == "neg":
            inner = evaluate(tree[1], values)
            return None if inner is None else -inner
        if kind == "call":
            args = [evaluate(arg, values) for arg in tree[2]]
            if any(arg is None for arg in args):
                return None
            result = FUNCTIONS[tree[1]](*args)
        else:
            left = evaluate(tree[1], values)
            right = evaluate(tree[2], values)
            if left is None or right is None:
                return None
            if kind == "+":
                result = left + right
            elif kind == "-":
                result = left - right
            elif kind == "*":
                result = left * right
            elif kind in ("/", "%"):
                if right == 0:
                    return None
                result = left / right if kind == "/" else math.fmod(left, right)
            else:
                # A fractional power of a negative number is complex; 2^5000 is
                # an integer with 1,500 digits and a frozen browser.
                if left < 0 and right != int(right):
                    return None
                if abs(right) > 64 and abs(left) > 1:
                    return None
                result = left ** right
        value = float(result)
    except (ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError):
        return None
    if not math.isfinite(value) or abs(value) > MAX_MAGNITUDE:
        return None
    return value


# --------------------------------------------------------------------------
# The declaration
# --------------------------------------------------------------------------


def _text(raw: Any, limit: int) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())[:limit].strip()
    return cleaned or None


def _number(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    if not math.isfinite(value) or abs(value) > MAX_MAGNITUDE:
        return None
    return value


def _variable(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = _text(raw.get("name"), 16)
    label = _text(raw.get("label"), 60)
    if not name or not label or not NAME.match(name.lower()):
        return None
    name = name.lower()
    if name in FUNCTIONS:
        return None
    low, high = _number(raw.get("min")), _number(raw.get("max"))
    if low is None or high is None or not low < high:
        return None
    step = _number(raw.get("step")) or 0.0
    if step <= 0 or step > (high - low):
        step = (high - low) / 20
    value = _number(raw.get("value"))
    if value is None or not low <= value <= high:
        value = low + (high - low) / 2
    variable = {"name": name, "label": label, "min": low, "max": high,
                "step": step, "value": value}
    unit = _text(raw.get("unit"), 20)
    if unit:
        variable["unit"] = unit
    return variable


def sanitise(raw: Any) -> dict | None:
    """The explorer a section may keep, or None.

    Every reason to return None is a reason the figure would not have worked:
    there is nothing here to repair, and a half-repaired figure teaches the
    wrong number.
    """
    if not isinstance(raw, dict):
        return None
    title = _text(raw.get("title"), 90)
    if not title:
        return None

    variables: list[dict] = []
    seen: set[str] = set()
    for item in raw.get("variables") or []:
        variable = _variable(item)
        if variable and variable["name"] not in seen:
            seen.add(variable["name"])
            variables.append(variable)
        if len(variables) == MAX_VARIABLES:
            break
    if not variables:
        return None

    names = {variable["name"] for variable in variables}
    outputs: list[dict] = []
    for item in raw.get("outputs") or []:
        if not isinstance(item, dict) or len(outputs) == MAX_OUTPUTS:
            continue
        label = _text(item.get("label"), 48)
        expression = _text(item.get("expression"), MAX_EXPRESSION)
        if not label or not expression:
            continue
        try:
            parse(expression, names)
        except BadExpression:
            continue
        output = {"label": label, "expression": expression}
        unit = _text(item.get("unit"), 20)
        if unit:
            output["unit"] = unit
        outputs.append(output)
    if not outputs:
        return None

    explorer: dict[str, Any] = {"title": title, "variables": variables,
                                "outputs": outputs}
    caption = _text(raw.get("caption"), 220)
    if caption:
        explorer["caption"] = caption

    # Plotting is optional, and only against a variable that exists. A figure
    # whose x-axis names nothing still has its sliders and its numbers.
    plot = raw.get("plot")
    against = _text(plot.get("against"), 16).lower() if isinstance(plot, dict) and _text(
        plot.get("against"), 16) else None
    if against in names:
        explorer["plot"] = {"against": against}
    return explorer


def sanitise_sections(sections: Any) -> None:
    """Drop every explorer a list of generated sections cannot keep, in place."""
    if not isinstance(sections, list):
        return
    for section in sections:
        if not isinstance(section, dict) or "interactive" not in section:
            continue
        explorer = sanitise(section.get("interactive"))
        if explorer:
            section["interactive"] = explorer
        else:
            section.pop("interactive", None)
