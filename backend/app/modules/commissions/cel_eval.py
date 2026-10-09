"""Sandboxed rule expressions for CUSTOM commission lines (T-119, ADR-09, design §11.2).

A small, integer-only subset of CEL, implemented here so that nothing outside this file can run:

* literals: integers, single- or double-quoted strings, ``true``, ``false``, lists ``[a, b]``
* ``event.<field>`` for an explicit allow-list of fields, and nothing else: no other variables,
  no attribute access beyond one level, no I/O, no imports
* operators ``?:``, ``||``, ``&&``, ``!``, ``== != < <= > >=``, ``in`` (list membership),
  ``+ - * / %`` (integers only; ``/`` truncates toward zero, as CEL does)
* functions ``min(a, b)`` and ``max(a, b)``

Every program is parsed when a plan is validated, so a plan with an unknown variable or a syntax
error is never published. Evaluation counts steps (one per node, and one per list element
compared by ``in``) and fails past the step budget; integers outside
the signed 64-bit range fail as CEL overflow does. Deviation from the spec: this is a subset, not
the full CEL language (no macros, maps, floats or timestamps); see design §14.4.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_SOURCE = 500
MAX_TOKENS = 200
MAX_DEPTH = 32
MAX_STEPS = 1000
INT_MIN, INT_MAX = -(2**63), 2**63 - 1

# The event context a CUSTOM line may read (all integers are paise or counts).
EVENT_FIELDS: dict[str, type] = {
    "type": str,  # SUBSCRIPTION_PAID | SUBSCRIPTION_RENEWED
    "plan_code": str,
    "campaign_code": str,
    "gross_minor": int,
    "tax_minor": int,
    "net_minor": int,
    "months_since_signup": int,
    "paid_referrals_quarter": int,
}
FUNCTIONS = frozenset({"min", "max"})


class CelError(ValueError):
    """A program is invalid, or it failed while running (cost limit, type error, overflow)."""


_TOKEN = re.compile(
    r"""\s*(?:
        (?P<int>\d+)
      | (?P<str>'[^'\\\n]{0,200}'|"[^"\\\n]{0,200}")
      | (?P<op>\|\||&&|==|!=|<=|>=|[-+*/%<>!?:()\[\],.])
      | (?P<name>[A-Za-z_][A-Za-z0-9_]{0,40})
    )""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class _Tok:
    kind: str  # int | str | op | name | end
    value: str


def _tokenize(source: str) -> list[_Tok]:
    if len(source) > MAX_SOURCE:
        raise CelError("expression is too long")
    out: list[_Tok] = []
    pos = 0
    while pos < len(source):
        if source[pos:].strip() == "":
            break
        m = _TOKEN.match(source, pos)
        if m is None or m.end() == pos:
            raise CelError(f"unexpected character at {pos}")
        kind = m.lastgroup or "op"
        out.append(_Tok(kind, m.group(kind)))
        pos = m.end()
        if len(out) > MAX_TOKENS:
            raise CelError("expression is too long")
    out.append(_Tok("end", ""))
    return out


# AST: tuples, so a parsed program is plain immutable data.
Node = tuple[Any, ...]


class _Parser:
    def __init__(self, tokens: list[_Tok]) -> None:
        self.t = tokens
        self.i = 0
        self.depth = 0

    def peek(self) -> _Tok:
        return self.t[self.i]

    def take(self, value: str | None = None) -> _Tok:
        tok = self.t[self.i]
        if value is not None and tok.value != value:
            raise CelError(f"expected {value!r}")
        self.i += 1
        return tok

    def at(self, *values: str) -> bool:
        tok = self.peek()
        return tok.kind in ("op", "name") and tok.value in values

    def parse(self) -> Node:
        node = self.expr()
        if self.peek().kind != "end":
            raise CelError("unexpected input after the expression")
        return node

    def expr(self) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise CelError("expression is nested too deeply")
        cond = self.or_()
        if self.at("?"):
            self.take("?")
            yes = self.expr()
            self.take(":")
            no = self.expr()
            cond = ("if", cond, yes, no)
        self.depth -= 1
        return cond

    def _binary(self, sub: Callable[[], Node], ops: tuple[str, ...]) -> Node:
        left = sub()
        while self.at(*ops):
            op = self.take().value
            left = ("bin", op, left, sub())
        return left

    def or_(self) -> Node:
        return self._binary(self.and_, ("||",))

    def and_(self) -> Node:
        return self._binary(self.rel, ("&&",))

    def rel(self) -> Node:
        left = self.add()
        if self.at("==", "!=", "<", "<=", ">", ">=", "in"):
            op = self.take().value
            left = ("bin", op, left, self.add())
        return left

    def add(self) -> Node:
        return self._binary(self.mul, ("+", "-"))

    def mul(self) -> Node:
        return self._binary(self.unary, ("*", "/", "%"))

    def unary(self) -> Node:
        if self.at("!", "-"):
            op = self.take().value
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise CelError("expression is nested too deeply")
            node = ("un", op, self.unary())
            self.depth -= 1
            return node
        return self.primary()

    def primary(self) -> Node:  # noqa: PLR0911, PLR0912 - one branch per literal kind
        tok = self.take()
        if tok.kind == "int":
            value = int(tok.value)
            if value > INT_MAX:
                raise CelError("integer literal out of range")
            return ("lit", value)
        if tok.kind == "str":
            return ("lit", tok.value[1:-1])
        if tok.kind == "op" and tok.value == "(":
            node = self.expr()
            self.take(")")
            return node
        if tok.kind == "op" and tok.value == "[":
            items: list[Node] = []
            if not self.at("]"):
                items.append(self.expr())
                while self.at(","):
                    self.take(",")
                    items.append(self.expr())
            self.take("]")
            return ("list", tuple(items))
        if tok.kind == "name":
            if tok.value in ("true", "false"):
                return ("lit", tok.value == "true")
            if tok.value in FUNCTIONS and self.at("("):
                self.take("(")
                a = self.expr()
                self.take(",")
                b = self.expr()
                self.take(")")
                return ("call", tok.value, a, b)
            if tok.value == "event":
                self.take(".")
                field = self.take()
                if field.kind != "name" or field.value not in EVENT_FIELDS:
                    raise CelError(f"unknown field event.{field.value}")
                if self.at("."):
                    raise CelError("only event.<field> may be read")
                return ("var", field.value)
            raise CelError(f"unknown name {tok.value!r}")
        raise CelError(f"unexpected {tok.value or 'end of expression'!r}")


def compile_cel(source: str) -> Node:
    """Parse and check a program. Raises ``CelError``; the result is reusable data."""
    return _Parser(_tokenize(source)).parse()


class _Run:
    def __init__(self, event: dict[str, Any], max_steps: int) -> None:
        self.event = event
        self.steps = 0
        self.max_steps = max_steps

    def step(self) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise CelError("cost limit exceeded")

    def eval(self, node: Node) -> Any:  # noqa: PLR0911, PLR0912 - one branch per node kind
        self.step()
        kind = node[0]
        if kind == "lit":
            return node[1]
        if kind == "var":
            value = self.event.get(node[1])
            if value is None or type(value) is not EVENT_FIELDS[node[1]]:
                raise CelError(f"event.{node[1]} is not available")
            return value
        if kind == "list":
            return [self.eval(n) for n in node[1]]
        if kind == "if":
            cond = self.eval(node[1])
            if type(cond) is not bool:
                raise CelError("a condition must be true or false")
            return self.eval(node[2] if cond else node[3])
        if kind == "un":
            value = self.eval(node[2])
            if node[1] == "!":
                if type(value) is not bool:
                    raise CelError("! needs true or false")
                return not value
            return _int(-_need_int(value))
        if kind == "call":
            a, b = _need_int(self.eval(node[2])), _need_int(self.eval(node[3]))
            return min(a, b) if node[1] == "min" else max(a, b)
        op = node[1]
        if op in ("&&", "||"):
            left = self.eval(node[2])
            if type(left) is not bool:
                raise CelError(f"{op} needs true or false")
            if (op == "&&" and not left) or (op == "||" and left):
                return left
            right = self.eval(node[3])
            if type(right) is not bool:
                raise CelError(f"{op} needs true or false")
            return right
        return _binary(op, self.eval(node[2]), self.eval(node[3]))


def _need_int(value: Any) -> int:
    if type(value) is not int:
        raise CelError("arithmetic needs integers")
    return value


def _int(value: int) -> int:
    if not INT_MIN <= value <= INT_MAX:
        raise CelError("integer overflow")
    return value


def _binary(op: str, a: Any, b: Any) -> Any:  # noqa: PLR0911 - one branch per operator
    if op == "in":
        if not isinstance(b, list):
            raise CelError("in needs a list")
        return any(type(x) is type(a) and x == a for x in b)  # elements were counted when built
    if op in ("==", "!="):
        if type(a) is not type(b):
            raise CelError(f"{op} compares values of the same type")
        return (a == b) == (op == "==")
    if op in ("<", "<=", ">", ">="):
        if type(a) is not type(b) or type(a) not in (int, str):
            raise CelError(f"{op} compares two integers or two strings")
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    x, y = _need_int(a), _need_int(b)
    if op == "+":
        return _int(x + y)
    if op == "-":
        return _int(x - y)
    if op == "*":
        return _int(x * y)
    if y == 0:
        raise CelError("division by zero")
    quotient = abs(x) // abs(y) * (1 if (x >= 0) == (y >= 0) else -1)  # truncate toward zero
    if op == "/":
        return _int(quotient)
    return _int(x - quotient * y)


def evaluate(program: Node, event: dict[str, Any], *, max_steps: int = MAX_STEPS) -> int:
    """Run a compiled program. The result is a commission amount: a non-negative integer.

    Programs are bounded by ``MAX_TOKENS`` already; the step budget is the second, run-time limit.
    """
    result = _Run(event, max_steps).eval(program)
    if type(result) is not int:
        raise CelError("the expression must give an integer amount")
    if result < 0:
        raise CelError("the expression gave a negative amount")
    return result
