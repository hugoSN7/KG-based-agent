"""First-order formulas (Z3 terms) in readable notation.

``show`` renders quantifiers, connectives, predicates, bit-vector comparisons
(written ≤ᵤ) and IPv4 constants (dotted quads), e.g.::

    ∀d₁:Ind, d₂:Ind. Dmz(d₁) ∧ Dmz(d₂) ∧ d₁ ≠ d₂ → PolicyBetween(d₁, d₂)
"""

from __future__ import annotations

import ipaddress

import z3

_INFIX = {
    z3.Z3_OP_LE: "≤", z3.Z3_OP_GE: "≥", z3.Z3_OP_LT: "<", z3.Z3_OP_GT: ">",
    z3.Z3_OP_ULEQ: "≤ᵤ", z3.Z3_OP_UGEQ: "≥ᵤ", z3.Z3_OP_ULT: "<ᵤ", z3.Z3_OP_UGT: ">ᵤ",
    z3.Z3_OP_ADD: "+", z3.Z3_OP_SUB: "-", z3.Z3_OP_MUL: "·", z3.Z3_OP_BADD: "+", z3.Z3_OP_BSUB: "-",
}
_PRECEDENCE = {"↔": 1, "→": 2, "∨": 3, "∧": 4}
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


def _name(name: str) -> str:
    # x1 -> x₁ for readability; other names are kept as they are.
    head = name.rstrip("0123456789")
    tail = name[len(head):]
    return head + tail.translate(_SUB) if head and tail else name


def show(expr: z3.ExprRef, bound: list[str] | None = None) -> str:
    return _show(expr, list(bound or []), 0)


def _wrap(text: str, prec: int, outer: int) -> str:
    return f"({text})" if prec < outer else text


def _show(e: z3.ExprRef, bound: list[str], outer: int) -> str:
    if z3.is_quantifier(e):
        names = []
        for i in range(e.num_vars()):
            # Fresh variables are named hint!N: show the hint, primed when an
            # enclosing quantifier already binds that name.
            name = _name(e.var_name(i).split("!", 1)[0])
            while name in bound or name in names:
                name += "′"
            names.append(name)
        sorts = [str(e.var_sort(i)) for i in range(e.num_vars())]
        symbol = "∀" if e.is_forall() else ("∃" if e.is_exists() else "λ")
        # De Bruijn index 0 is the last bound variable.
        scope = bound + names
        body = _show(e.body(), scope, 0)
        head = ", ".join(f"{n}:{_sort(s)}" for n, s in zip(names, sorts))
        return _wrap(f"{symbol}{head}. {body}", 0, outer)
    if z3.is_var(e):
        index = z3.get_var_index(e)
        return bound[len(bound) - 1 - index] if index < len(bound) else f"#{index}"
    if z3.is_true(e):
        return "⊤"
    if z3.is_false(e):
        return "⊥"
    if z3.is_bv_value(e):
        value = e.as_long()
        return str(ipaddress.ip_address(value)) if e.size() == 32 and value > 255 else str(value)
    if z3.is_int_value(e):
        return str(e.as_long())
    if z3.is_string_value(e):
        return f'"{e.as_string()}"'
    if z3.is_const(e) and e.num_args() == 0:
        return _name(str(e).split("!", 1)[0])
    kind = e.decl().kind()
    args = e.children()
    if kind == z3.Z3_OP_NOT:
        child = args[0]
        if z3.is_eq(child) and child.num_args() == 2 and not z3.is_bool(child.arg(0)):
            return _wrap(f"{_show(child.arg(0), bound, 6)} ≠ {_show(child.arg(1), bound, 6)}", 5, outer)
        return f"¬{_show(child, bound, 6)}"
    if kind in (z3.Z3_OP_AND, z3.Z3_OP_OR):
        op = "∧" if kind == z3.Z3_OP_AND else "∨"
        prec = _PRECEDENCE[op]
        return _wrap(f" {op} ".join(_show(a, bound, prec + 1) for a in args), prec, outer)
    if kind == z3.Z3_OP_IMPLIES:
        return _wrap(f"{_show(args[0], bound, 3)} → {_show(args[1], bound, 2)}", 2, outer)
    if kind == z3.Z3_OP_EQ:
        if z3.is_bool(args[0]):
            return _wrap(f"{_show(args[0], bound, 2)} ↔ {_show(args[1], bound, 2)}", 1, outer)
        return _wrap(f"{_show(args[0], bound, 6)} = {_show(args[1], bound, 6)}", 5, outer)
    if kind == z3.Z3_OP_DISTINCT:
        return _wrap(" ≠ ".join(_show(a, bound, 6) for a in args), 5, outer)
    if kind in _INFIX and len(args) == 2:
        return _wrap(f"{_show(args[0], bound, 6)} {_INFIX[kind]} {_show(args[1], bound, 6)}", 5, outer)
    if kind == z3.Z3_OP_ITE:
        return f"(if {_show(args[0], bound, 0)} then {_show(args[1], bound, 0)} else {_show(args[2], bound, 0)})"
    name = e.decl().name()
    return f"{name}({', '.join(_show(a, bound, 0) for a in args)})"


def _sort(name: str) -> str:
    if name.startswith("Ind"):
        return "Ind"
    if name == "BitVec(32)":
        return "BV32"
    return name
