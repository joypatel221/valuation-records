"""The valuer's own formulas: new values worked out from the case, and changes to the program's own steps.

A formula is written like one in Excel, naming values the way his Word templates do:
    ROUND({land_area_doc} * {land_rate}, 0) + {x_parking_charge}
It is read by the small parser below, which knows only sums, comparisons and the functions listed in
FUNCTIONS: a formula can't run code or reach anything outside the case.

Each formula applies to cases valued on or after its own date, so changing one never alters the figures of
reports already sent. The program's own calculation (fields.compute) stays as it is wherever he has no
formula. When his formula can't be worked out, that value is left empty with the reason; the program's own
figure is never put in its place."""

from __future__ import annotations

import json
import math
import re
from datetime import date
from functools import lru_cache

LB, IND, COMP = "lb", "ind", "comp"
METHODS = {LB: "Land and building", IND: "Industrial land and building", COMP: "Composite"}
KINDS = {"money": "Amount ₹", "number": "Number", "text": "Words"}
OWN = "calc_"                                     # the names of his own values start with this
MAX_TEXT = 1500

# The steps he can replace, in the order the program works them out.
STEPS = {"land_value": "Land value", "building_value": "Building value", "composite_value": "Composite value",
         "total_value": "Total value", "market_value": "Market value", "insurance_value": "Insurance value",
         "jantri_value": "Jantri value", "realisable_value": "Realisable value", "distress_value": "Distress value"}
ORDER = list(STEPS)
# The program's own rule for each step, written as a formula: what he starts from when he changes one.
DEFAULTS = {
    ("land_value", LB): "ROUND({land_area_doc} * {land_rate}, 0)",
    ("land_value", IND): "ROUND({land_area_doc} * {land_rate}, 0)",
    ("building_value", LB): "ROUND({area_doc} * {replacement_rate} * (1 - MIN(IFBLANK({age}, 0), {total_life}) "
                            "* 90 / {total_life} / 100), 0)",
    ("building_value", IND): "{shed_cost} - {shed_cost} * {shed_discount_pct} / 100",
    ("composite_value", COMP): "ROUND({area_doc} * {const_rate}, 0)",
    ("total_value", LB): "IFBLANK({land_value}, 0) + IFBLANK({building_value}, 0) + {part_c}",
    ("total_value", IND): "IFBLANK({land_value}, 0) + IFBLANK({building_value}, 0) + {part_c}",
    ("total_value", COMP): "ROUND({composite_value} + {furniture}, 0)",
    ("market_value", LB): "ROUND({total_value}, -5)",
    ("market_value", IND): "ROUND({total_value}, -5)",
    ("market_value", COMP): "ROUND({total_value}, -4)",
    ("insurance_value", LB): "ROUND(IF({insurance_rate} < {replacement_rate}, {building_value}, "
                             "{insurance_rate} * {area_doc}), -5)",
    ("insurance_value", IND): "{shed_cost}",
    ("insurance_value", COMP): "ROUND(MIN({insurance_rate}, {const_rate}) * {area_doc}, -5)",
    ("jantri_value", LB): "ROUND({jantri_land_amt} + {jantri_const_amt} + {jantri_dep_amt}, 0)",
    ("jantri_value", IND): "ROUND({jantri_land_amt} + {jantri_const_amt} + {jantri_dep_amt}, 0)",
    ("jantri_value", COMP): "ROUND({jantri_flat_amt} + {jantri_dep_amt}, 0)",
    **{("realisable_value", m): "ROUND({market_value} * {realisable_pct} / 100, 0)" for m in METHODS},
    **{("distress_value", m): "ROUND({market_value} * {distress_pct} / 100, 0)" for m in METHODS},
}
# Worked-out figures a formula can use: name -> (label, the step from which it is known)
WORKED_OUT = {
    "age": ("Age of the building, years", 0), "total_life": ("Total life, years", 0),
    "balance_life": ("Balance life, years", 0), "area_sqm": ("Construction area in sq. m.", 0),
    "jantri_dep_pct": ("Jantri depreciation %", 0), "realisable_pct": ("Realisable %", 0),
    "distress_pct": ("Distress %", 0), "shed_cost": ("Industrial buildings, total cost", 0),
    "shed_area": ("Industrial buildings, total area", 0),
    "replacement_cost": ("Replacement cost of the building", ORDER.index("building_value")),
    "dep_pct": ("Depreciation %", ORDER.index("building_value")),
    "depreciation": ("Depreciation amount", ORDER.index("building_value")),
    "part_c": ("Part C, interiors", ORDER.index("total_value")),
    "furniture": ("Furniture etc. (composite)", ORDER.index("total_value")),
    **{k: (v, ORDER.index("jantri_value")) for k, v in {
        "jantri_land_amt": "Jantri, land amount", "jantri_const_amt": "Jantri, construction amount",
        "jantri_flat_amt": "Jantri, flat amount", "jantri_dep_amt": "Jantri, depreciation (a minus figure)"}.items()},
    **{k: (v, i + 1) for i, (k, v) in enumerate(STEPS.items())},
}


class FormulaError(ValueError):
    """The formula can't be read, or can't be worked out. The message is for the valuer."""


class Blank(Exception):
    """A box the formula needs is empty."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


# ---------------------------------------------------------------- reading a formula

_TOKEN = re.compile(r"""\s*(?:(?P<num>\d+(?:\.\d+)?|\.\d+)|\{\s*(?P<ref>[A-Za-z][A-Za-z0-9_]*)\s*\}
    |"(?P<str>[^"]*)"|(?P<word>[A-Za-z]+)|(?P<op><>|<=|>=|[-+*/^(),<>=%]))""", re.X)
FUNCTIONS = {"IF": (3, 3), "IFBLANK": (2, 2), "MIN": (1, 50), "MAX": (1, 50), "SUM": (1, 50), "ROUND": (1, 2),
             "ROUNDUP": (1, 2), "ROUNDDOWN": (1, 2), "ABS": (1, 1), "AND": (1, 50), "OR": (1, 50), "NOT": (1, 1),
             "YEAR": (1, 1)}


def _tokens(text: str) -> list[tuple[str, str]]:
    text = text.strip().replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-") \
        .replace("“", '"').replace("”", '"').replace("≤", "<=").replace("≥", ">=").replace("₹", "")
    if text.startswith("="):
        text = text[1:]
    if not text.strip():
        raise FormulaError("Write the formula.")
    if len(text) > MAX_TEXT:
        raise FormulaError("The formula is too long. Split it into two values.")
    out, i = [], 0
    text = text.rstrip()
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m:
            bad = text[i:].strip()[:1]
            raise FormulaError("A { is not closed, or the name inside it isn't one word." if bad == "{" else
                               f"“{bad}” can't be used in a formula.")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        i = m.end()
    return out


class _Reader:
    def __init__(self, text: str):
        self.toks, self.i, self.depth = _tokens(text), 0, 0

    def peek(self) -> tuple[str, str]:
        return self.toks[self.i] if self.i < len(self.toks) else ("end", "")

    def take(self, *ops: str) -> str | None:
        kind, v = self.peek()
        if kind == "op" and v in ops:
            self.i += 1
            return v
        return None

    def read(self):
        node = self.compare()
        kind, v = self.peek()
        if kind != "end":
            if v == ",":
                raise FormulaError("Write large numbers without commas: 100000, not 1,00,000.")
            if v == ")":
                raise FormulaError("There is a ) too many.")
            raise FormulaError(f"Something is missing before “{v}”, such as + or *.")
        return node

    def compare(self):
        self.depth += 1
        if self.depth > 40:
            raise FormulaError("There are too many brackets inside each other.")
        left = self.add()
        op = self.take("=", "<>", "<", ">", "<=", ">=")
        if op:
            left = ("cmp", op, left, self.add())
        self.depth -= 1
        return left

    def add(self):
        left = self.mul()
        while op := self.take("+", "-"):
            left = ("bin", op, left, self.mul())
        return left

    def mul(self):
        left = self.unary()
        while op := self.take("*", "/"):
            left = ("bin", op, left, self.unary())
        return left

    def unary(self):
        signs = 0
        while op := self.take("-", "+"):
            signs += op == "-"
        node = self.power()
        return ("neg", node) if signs % 2 else node

    def power(self):
        left = self.percent()
        if self.take("^"):
            minus = self.take("-")
            right = self.percent()
            left = ("bin", "^", left, ("neg", right) if minus else right)
        return left

    def percent(self):
        node = self.atom()
        while self.take("%"):
            node = ("bin", "/", node, ("num", 100.0))
        return node

    def atom(self):
        kind, v = self.peek()
        self.i += 1
        if kind == "num":
            return ("num", float(v))
        if kind == "str":
            return ("str", v)
        if kind == "ref":
            return ("ref", v)
        if kind == "word":
            name = v.upper()
            if name not in FUNCTIONS:
                raise FormulaError(f"“{v}” isn't a function. Put the name of a value in curly brackets: {{{v}}}. "
                                   f"The functions are {', '.join(FUNCTIONS)}.")
            if not self.take("("):
                raise FormulaError(f"{name} needs brackets after it, as in {name}(…).")
            args = [self.compare()]
            while self.take(","):
                args.append(self.compare())
            if not self.take(")"):
                raise FormulaError(f"The bracket after {name} isn't closed.")
            low, high = FUNCTIONS[name]
            if not low <= len(args) <= high:
                raise FormulaError(f"{name} needs {low if low == high else f'{low} to {high}'} "
                                   f"part{'s' if high > 1 else ''}, with commas between them; it has {len(args)}.")
            return ("call", name, args)
        if kind == "op" and v == "(":
            node = self.compare()
            if not self.take(")"):
                raise FormulaError("A ( isn't closed.")
            return node
        raise FormulaError("The formula stops too soon." if kind == "end" else f"Something is missing before “{v}”.")


@lru_cache(maxsize=512)
def parse(text: str):
    return _Reader(text).read()


def names_in(text: str) -> list[str]:
    out: list[str] = []

    def walk(n):
        if n[0] == "ref":
            if n[1] not in out:
                out.append(n[1])
        elif n[0] == "call":
            for a in n[2]:
                walk(a)
        else:
            for a in n[1:]:
                if isinstance(a, tuple):
                    walk(a)
    walk(parse(text))
    return out


def value_label(name: str, view=None) -> str:
    """What a value is called on the form, or in the list of worked-out values."""
    from .fields import ALL_FIELDS
    if name in WORKED_OUT:
        return WORKED_OUT[name][0]
    if view is not None:
        return view.label(name)
    return ALL_FIELDS[name].label if name in ALL_FIELDS else name


def in_words(text: str, label) -> str:
    """The formula with the names people use, to read back what it does."""
    s = re.sub(r"\{\s*([A-Za-z][A-Za-z0-9_]*)\s*\}", lambda m: f"[{label(m[1])}]", text.strip().lstrip("="))
    return re.sub(r"\s*/\s*", " ÷ ", re.sub(r"\s*\*\s*", " × ", s))


# ---------------------------------------------------------------- working one out

def _number(v, what: str = "") -> float:
    from .fields import to_number
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    n = to_number(v)
    if n is None:
        raise FormulaError(f"“{v}” is words, not a number, so it can't be used in a sum.")
    return n


def _round(x: float, digits: float, how: str) -> float:
    from .fields import xround
    d = max(-12, min(12, int(digits)))
    if how == "ROUND":
        return xround(x, d)
    m = 10.0 ** d
    y = abs(x) * m
    y = math.ceil(y - 1e-9) if how == "ROUNDUP" else math.floor(y + 1e-9)
    return math.copysign(y, x) / m


def evaluate(node, get, blanks_as_zero: bool = False):
    """get(name) gives a value, or None/"" when the box is empty."""
    def num(n) -> float:
        return _number(ev(n))

    def either(n):
        try:
            return ev(n)
        except Blank as b:
            return b

    def ev(n):
        kind = n[0]
        if kind in ("num", "str"):
            return n[1]
        if kind == "ref":
            v = get(n[1])
            if v is None or v == "":
                if blanks_as_zero:
                    return 0.0
                raise Blank(n[1])
            return v
        if kind == "neg":
            return -num(n[1])
        if kind == "bin":
            a, b = num(n[2]), num(n[3])
            if n[1] == "+":
                return a + b
            if n[1] == "-":
                return a - b
            if n[1] == "*":
                return a * b
            if n[1] == "/":
                if b == 0:
                    raise FormulaError("It divides by zero.")
                return a / b
            try:
                v = a ** b
            except (OverflowError, ZeroDivisionError):
                raise FormulaError("The result is too large.") from None
            if isinstance(v, complex):
                raise FormulaError("It takes a root of a minus figure.")
            return v
        if kind == "cmp":
            a, b = either(n[2]), either(n[3])
            if n[2][0] == "str" or n[3][0] == "str" or (isinstance(a, str) and isinstance(b, str)):
                a, b = ("" if isinstance(x, Blank) else str(x).strip().lower() for x in (a, b))
            else:
                for x in (a, b):
                    if isinstance(x, Blank):
                        raise x
                a, b = _number(a), _number(b)
            return {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[n[1]]
        name, args = n[1], n[2]
        if name == "IF":
            return ev(args[1]) if num(args[0]) else ev(args[2])
        if name == "IFBLANK":
            if args[0][0] == "ref":
                try:
                    v = get(args[0][1])
                except Blank:                     # one of his own values, itself waiting for an empty box
                    v = None
                return ev(args[1]) if v is None or v == "" else v
            v = either(args[0])
            return ev(args[1]) if isinstance(v, Blank) else v
        if name == "AND":
            return all(num(a) for a in args)
        if name == "OR":
            return any(num(a) for a in args)
        if name == "NOT":
            return not num(args[0])
        if name == "YEAR":
            v = str(ev(args[0]))
            try:
                return float(date.fromisoformat(v[:10]).year)
            except ValueError:
                raise FormulaError(f"YEAR needs a date, and “{v}” isn't one.") from None
        xs = [num(a) for a in args]
        if name == "MIN":
            return min(xs)
        if name == "MAX":
            return max(xs)
        if name == "SUM":
            return sum(xs)
        if name == "ABS":
            return abs(xs[0])
        return _round(xs[0], xs[1] if len(xs) > 1 else 0, name)

    return ev(node)


def work_out(f: dict, get):
    """The value of one stored formula, checked to be of its kind."""
    v = evaluate(parse(f["text"]), get, bool(f.get("blanks0")))
    if f.get("kind") == "text":
        return _plain(v)
    if isinstance(v, bool):
        raise FormulaError("It gives yes or no, not a figure. Use IF to choose between two figures.")
    x = _number(v)
    if not math.isfinite(x) or abs(x) >= 1e13:
        raise FormulaError("The result is too large.")
    return x


def _plain(v) -> str:
    from .fields import _num
    if isinstance(v, bool):
        return "Yes" if v else "No"
    return _num(v) if isinstance(v, (int, float)) else str(v)


# ---------------------------------------------------------------- the stored formulas

@lru_cache(maxsize=32)
def _load(raw: str) -> tuple:
    try:
        items = json.loads(raw)
    except ValueError:
        return ()
    return tuple(f for f in items if isinstance(f, dict) and f.get("target") and f.get("text")) \
        if isinstance(items, list) else ()


def stored(settings: dict) -> list[dict]:
    return [dict(f) for f in _load(settings.get("formulas") or "[]")]


def is_own(f: dict) -> bool:
    return f["target"] not in STEPS


def title(f: dict) -> str:
    return STEPS.get(f["target"]) or f.get("label") or f["target"]


def own_names(settings: dict) -> dict[str, dict]:
    """His own values by name, the latest wording of each."""
    out: dict[str, dict] = {}
    for f in sorted(stored(settings), key=lambda f: f.get("from", "")):
        if is_own(f):
            out[f["target"]] = f
    return out


def method_key(data: dict) -> str:
    from .fields import INDUSTRIAL_TYPES, LB as LAND, method_of
    if method_of(data) != LAND:
        return COMP
    return IND if data.get("property_type") in INDUSTRIAL_TYPES else LB


def choose(items, target: str, data: dict, on: date) -> dict | None:
    """The formula in force for a value: one for his report format before one for every format, then one for
    this kind of case before one for every kind, then the latest that had begun by the valuation date."""
    fmt, method, day = data.get("report_format") or "", method_key(data), on.isoformat()
    fits = [f for f in items if f["target"] == target and f.get("format", "") in ("", fmt)
            and f.get("method", "") in ("", method) and f.get("from", "") <= day]
    return max(fits, key=lambda f: (bool(f.get("format")), bool(f.get("method")), f.get("from", "")), default=None)


class Runner:
    """Used by fields.compute: puts his formulas in at each step."""

    def __init__(self, items, data: dict, r: dict, extras: dict, on: date):
        self.items, self.data, self.r, self.extras, self.on = items, data, r, extras, on
        self.cache: dict[str, object] = {}
        self.failed: set[str] = set()             # steps his formula should have given: nothing may skip over them
        self.busy: list[str] = []
        r["own_steps"], r["own_problems"], r["own_values"] = [], [], []

    def get(self, name: str):
        if name in self.failed:
            raise FormulaError(f"{STEPS[name]} couldn't be worked out.")
        if name.startswith(OWN):
            return self.own_value(name)
        for place in (self.r, self.extras, self.data):
            v = place.get(name)
            if v is not None and v != "":
                return v
        return None

    def own_value(self, name: str):
        if name in self.cache:
            return self.cache[name]
        f = choose(self.items, name, self.data, self.on)
        if f is None:
            return None
        if name in self.busy:
            raise FormulaError(f"{title(f)} depends on itself.")
        self.busy.append(name)
        try:
            v = work_out(f, self.get)
        finally:
            self.busy.pop()
        self.cache[name] = v
        return v

    def step(self, name: str) -> None:
        f = choose(self.items, name, self.data, self.on)
        if f is None:
            return
        self.r.pop(name, None)
        try:
            v = work_out(f, self.get)
            if v < 0:
                raise FormulaError("It comes to less than zero.")
            self.r[name] = v
            self.r["own_steps"].append(name)
        except Blank as b:
            from .fields import OPEN_LAND
            if name == "building_value" and self.data.get("property_type") in OPEN_LAND:
                return                            # open land: there is no building to value
            self.failed.add(name)
            self.r["own_problems"].append((name, title(f), b.name, ""))
        except FormulaError as e:
            self.failed.add(name)
            self.r["own_problems"].append((name, title(f), "", str(e)))

    def finish(self) -> None:
        self.cache = {}
        for name in dict.fromkeys(f["target"] for f in self.items if is_own(f)):
            f = choose(self.items, name, self.data, self.on)
            if f is None:
                continue
            try:
                v = self.own_value(name)
            except Blank:
                v = None                          # shown as empty: often it just doesn't apply to the case
            except FormulaError as e:
                v = None
                self.r["own_problems"].append((name, title(f), "", str(e)))
            if v is not None:
                self.r[name] = v
            self.r["own_values"].append((name, title(f), v, f.get("kind", "money")))


# ---------------------------------------------------------------- checks before a formula is kept

def problem_with(items: list[dict], known: dict[str, str]) -> str:
    """Why this set of formulas can't be used, or "". known: every name a case can hold, with its label."""
    own: dict[str, list[dict]] = {}
    for f in items:
        if is_own(f):
            own.setdefault(f["target"], []).append(f)

    def label(n):
        return known.get(n) or (WORKED_OUT[n][0] if n in WORKED_OUT else title(own[n][-1]) if n in own else n)

    def reach(text: str, path: tuple) -> set[str]:
        """Every value a formula rests on, through his own values too."""
        out = set()
        for n in names_in(text):
            if n in own:
                if n in path:
                    raise FormulaError(f"{label(n)} would depend on itself.")
                for g in own[n]:
                    out |= reach(g["text"], (*path, n))
            elif n not in known and n not in WORKED_OUT:
                raise FormulaError(f"There is no value called {{{n}}}. Use “Insert a value” to choose one.")
            out.add(n)
        return out

    for f in items:
        try:
            rests_on = reach(f["text"], (f["target"],))
        except FormulaError as e:
            return f"{title(f)}: {e}"
        if not is_own(f):
            at = ORDER.index(f["target"])
            late = next((n for n in rests_on if n in WORKED_OUT and WORKED_OUT[n][1] > at), None)
            if late:
                return (f"{title(f)} can't use its own result." if late == f["target"] else
                        f"{title(f)} is worked out before {label(late)}, so it can't use it.")
    return ""
