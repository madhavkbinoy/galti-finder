"""Deterministic step checking with SymPy - no AI involved.

Gemini transcribes each line of working into SymPy syntax and tags its kind.
This module decides whether each line follows from the line before it.

Every check returns True (follows), False (does not follow) or None (can't
tell: words, a parse failure, or a shape we don't handle). None is never
treated as an error; the AI's judgement covers those lines.
"""

import random
from typing import List, Optional, Sequence, Tuple

import sympy as sp
from sympy.parsing.sympy_parser import convert_xor, parse_expr, standard_transformations

TRANSFORMS = standard_transformations + (convert_xor,)
ARITHMETIC_REL_TOL = 0.005  # students round when they use 3.14 or decimals

LineSpec = Tuple[Optional[str], str]  # (sympy text, kind)


def parse(text: Optional[str]):
    if not text or not isinstance(text, str):
        return None
    try:
        return parse_expr(text, transformations=TRANSFORMS)
    except Exception:
        return None


def parse_chain(text: Optional[str]):
    """Like parse(), but a numbers-only equation such as Eq(1 + 3 - 1/2, 7/2)
    becomes the list [1 + 3 - 1/2, 7/2] instead of SymPy's evaluated True/False,
    so the arithmetic in it can still be checked."""
    obj = parse(text)
    if obj is None and text and "=" in text and "==" not in text:
        return _parse_equals_form(text)
    if not isinstance(obj, sp.logic.boolalg.BooleanAtom) or not text:
        return obj
    inner = text.strip()
    if not (inner.startswith("Eq(") and inner.endswith(")")):
        return obj
    inner = inner[3:-1]
    depth = 0
    for i, ch in enumerate(inner):  # split on the top-level comma
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            lhs, rhs = parse(inner[:i]), parse(inner[i + 1:])
            if lhs is not None and rhs is not None:
                return [lhs, rhs]
            break
    return obj


def _parse_equals_form(text: str):
    """Plain '1 + 3 - 1/2 = 7/2' or 'x = 3' (the model sometimes skips SymPy
    syntax): numbers-only parts become a chain list; two parts with an unknown
    become Eq(lhs, rhs)."""
    parts = [parse(part) for part in text.split("=")]
    if len(parts) < 2 or any(part is None for part in parts):
        return None
    if any(getattr(part, "free_symbols", None) for part in parts):
        return sp.Eq(parts[0], parts[1], evaluate=False) if len(parts) == 2 else None
    return parts


def _as_list(obj) -> list:
    """Alternatives may arrive as a list [Eq(x, 0), Eq(x, 3)] or as SymPy's own
    Or(Eq(x, 0), Eq(x, 3)) (and a system as And(...)); treat them the same."""
    if isinstance(obj, (list, tuple)):
        return list(obj)
    if isinstance(obj, (sp.Or, sp.And)):
        return list(obj.args)
    return [obj]


def _all_equations(obj) -> bool:
    items = _as_list(obj)
    return bool(items) and all(isinstance(o, sp.Equality) for o in items)


def _free_symbols(obj) -> set:
    return set().union(*(sp.sympify(o).free_symbols for o in _as_list(obj)))


# --- single equations (alternatives joined by "or") -------------------------

def _solution_set(obj, var):
    result = sp.S.EmptySet
    for eq in _as_list(obj):
        result = result.union(sp.solveset(eq.lhs - eq.rhs, var, domain=sp.S.Reals))
    return result


def _equations_equivalent(a, b) -> Optional[bool]:
    symbols = _free_symbols(a) | _free_symbols(b)
    if len(symbols) == 1:
        var = symbols.pop()
        sa, sb = _solution_set(a, var), _solution_set(b, var)
        if isinstance(sa, sp.ConditionSet) or isinstance(sb, sp.ConditionSet):
            return None
        return bool(sa == sb)
    # Several unknowns, one equation each side: a valid rearrangement keeps
    # lhs - rhs the same up to a constant factor (2x + 3y = 7 -> 3y = 7 - 2x).
    if not isinstance(a, sp.Equality) or not isinstance(b, sp.Equality):
        return None
    da, db = a.lhs - a.rhs, b.lhs - b.rhs
    if sp.simplify(db) == 0:
        return None
    ratio = sp.simplify(da / db)
    if ratio != 0 and not ratio.free_symbols:
        return True
    return None  # not provably wrong; leave it to the AI


# --- systems (equations that hold together) ---------------------------------

def _solve_system(obj, symbols):
    solutions = sp.solve(_as_list(obj), sorted(symbols, key=str), dict=True)
    return {tuple(sorted((str(k), sp.nsimplify(v)) for k, v in s.items())) for s in solutions}


def _systems_equivalent(a, b) -> Optional[bool]:
    symbols = _free_symbols(a) | _free_symbols(b)
    if not symbols:
        return None
    return _solve_system(a, symbols) == _solve_system(b, symbols)


def _implied_by_system(system, line) -> Optional[bool]:
    """A line derived from simultaneous equations (e.g. after eliminating y)
    is valid if every solution of the system satisfies it."""
    symbols = _free_symbols(system)
    if not _free_symbols(line) <= symbols:
        return None
    solutions = sp.solve(_as_list(system), sorted(symbols, key=str), dict=True)
    if not solutions:
        return None
    for sol in solutions:
        for eq in _as_list(line):
            if sp.simplify((eq.lhs - eq.rhs).subs(sol)) != 0:
                return False
    return True


# --- expressions and arithmetic ---------------------------------------------

def _expressions_equal(a, b) -> Optional[bool]:
    diff = a - b
    if sp.simplify(diff) == 0:
        return True
    # simplify() can miss trig identities, so also spot-check numerically.
    symbols = list(diff.free_symbols)
    if not symbols:
        return bool(abs(complex(sp.N(diff))) < 1e-9)
    checked = 0
    for _ in range(12):
        point = {s: sp.Float(random.uniform(0.1, 1.4)) for s in symbols}
        try:
            value = complex(sp.N(diff.subs(point)))
        except (TypeError, ValueError):
            continue
        if value != value:  # NaN
            continue
        if abs(value) > 1e-6:
            return False
        checked += 1
    return True if checked >= 3 else None


def check_arithmetic(obj) -> Optional[bool]:
    """A calculation line stands on its own: are all the claimed-equal
    quantities actually equal? e.g. [22/7*7*7, 154] -> True."""
    items = _as_list(obj)
    if len(items) < 2:
        return None
    try:
        raw = [sp.sympify(v) for v in items]
    except (sp.SympifyError, TypeError, ValueError):
        return None
    if any(v.free_symbols for v in raw):
        return None
    if not all(isinstance(v, sp.Expr) for v in raw):
        return None  # e.g. a numbers-only Eq that SymPy already collapsed to True/False
    exact = not any(v.has(sp.Float) for v in raw)  # decimals mean the student rounded
    try:
        values = [sp.nsimplify(v) for v in raw]
    except (TypeError, ValueError, AttributeError):
        return None
    for left, right in zip(values, values[1:]):
        if exact:
            if left != right:
                return False
        else:
            lf, rf = float(left), float(right)
            if abs(lf - rf) > ARITHMETIC_REL_TOL * max(abs(lf), abs(rf), 1e-9):
                return False
    return True


# --- public API ----------------------------------------------------------------

def follows(prev, prev_kind: str, cur, cur_kind: str) -> Optional[bool]:
    """Does line `cur` validly follow from line `prev`?"""
    if prev is None or cur is None:
        return None
    try:
        if prev_kind == "system" and cur_kind == "system":
            return _systems_equivalent(prev, cur)
        if prev_kind == "system" and cur_kind == "equation" and _all_equations(cur):
            return _implied_by_system(prev, cur)
        if prev_kind == "equation" and cur_kind == "equation" and _all_equations(prev) and _all_equations(cur):
            return _equations_equivalent(prev, cur)
        if prev_kind == "expression" and cur_kind == "expression" and isinstance(prev, sp.Expr) and isinstance(cur, sp.Expr):
            return _expressions_equal(prev, cur)
    except Exception:
        return None
    return None


def check_lines(question: LineSpec, lines: Sequence[LineSpec]) -> List[Optional[bool]]:
    """Check every line; the question is the starting reference.

    - arithmetic lines are checked on their own and don't become the reference
    - reasoning or unparseable lines are skipped (None)
    - after a system of equations, single equations are checked against that
      system, since elimination naturally produces weaker equations
    - checking stops after the first broken line; later lines build on it
    """
    ref, ref_kind = parse(question[0]), question[1]
    system, statuses, broken = None, [], False
    if ref_kind == "system":
        system = ref

    for text, kind in lines:
        if broken:
            statuses.append(None)
            continue
        current = parse(text)
        if kind == "arithmetic":
            status = check_arithmetic(current) if current is not None else None
        elif kind in ("equation", "system") and system is not None:
            status = follows(system, "system", current, kind)
        else:
            status = follows(ref, ref_kind, current, kind)
        statuses.append(status)
        broken = status is False
        if current is not None and kind not in ("arithmetic", "reasoning"):
            ref, ref_kind = current, kind
            if kind == "system":
                system = current
    return statuses


def is_solved_form(obj, kind: str = "equation") -> bool:
    """Final-answer shapes: x = 3, [x = 2, x = -2], or a solved system."""
    items = _as_list(obj)
    if not items:
        return False
    for item in items:
        if not isinstance(item, sp.Equality):
            return False
        if not (isinstance(item.lhs, sp.Symbol) and not item.rhs.free_symbols):
            return False
    return True
