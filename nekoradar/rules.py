"""Rule engine.

A rule matches a deal through `conditions` (a list, easy to edit by hand or
from a UI) and/or `expr` (a Python-like boolean expression, for anything the
list cannot say). Both are evaluated without eval(): expressions are parsed
with `ast` and only a whitelist of node types is accepted.
"""
from __future__ import annotations

import ast
import operator
import re
from dataclasses import dataclass, field
from typing import Any

from . import registry
from .models import Deal


class RuleError(ValueError):
    pass


# Deal.extra flag: this deal only reaches rules that ask about "kind" (unless it is a giveaway).
KIND_RULES_ONLY = "kind_rules_only"


# ---------------------------------------------------------------- conditions

def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _cmp(fn):
    def run(a, b):
        if a is None or b is None:
            return False
        try:
            return fn(a, b)
        except TypeError:
            return False
    return run


def _lower(v: Any) -> Any:
    if isinstance(v, str):
        return v.casefold()
    if isinstance(v, (list, tuple, set)):
        return [x.casefold() if isinstance(x, str) else x for x in v]
    return v


def _contains(a, b):
    if a is None:
        return False
    a, b = _lower(a), _lower(b)
    return b in a


def _contains_any(a, b):
    if a is None:
        return False
    a = _lower(a)
    items = b if isinstance(b, (list, tuple)) else [b]
    return any(_lower(x) in a for x in items)


def _contains_all(a, b):
    if a is None:
        return False
    a = _lower(a)
    items = b if isinstance(b, (list, tuple)) else [b]
    return all(_lower(x) in a for x in items)


def _regex(a, b):
    if a is None:
        return False
    text = " ".join(map(str, a)) if isinstance(a, (list, tuple)) else str(a)
    return re.search(b, text, re.IGNORECASE) is not None


def _in(a, b):
    if a is None:
        return False
    items = b if isinstance(b, (list, tuple)) else [b]
    return _lower(a) in _lower(list(items))


OPS = {
    "==": lambda a, b: _lower(a) == _lower(b),
    "!=": lambda a, b: _lower(a) != _lower(b),
    ">": _cmp(operator.gt), ">=": _cmp(operator.ge),
    "<": _cmp(operator.lt), "<=": _cmp(operator.le),
    "in": _in,
    "not_in": lambda a, b: a is not None and not _in(a, b),
    "contains": _contains,
    "not_contains": lambda a, b: not _contains(a, b),
    "contains_any": _contains_any,
    "contains_all": _contains_all,
    "contains_none": lambda a, b: not _contains_any(a, b),
    "regex": _regex,
    "not_regex": lambda a, b: not _regex(a, b),
    "exists": lambda a, b: (a not in (None, "", [])) == bool(b if b is not None else True),
}


@dataclass
class Condition:
    field: str
    op: str
    value: Any = None

    def test(self, values: dict[str, Any]) -> bool:
        return OPS[self.op](values.get(self.field), self.value)


# ---------------------------------------------------------------- expressions

def _fn_has(seq, *items):
    return _contains_any(seq, list(items))


def _fn_has_all(seq, *items):
    return _contains_all(seq, list(items))


def _fn_match(pattern, text):
    return _regex(text, pattern)


BUILTIN_FUNCS = {
    "has": _fn_has, "has_all": _fn_has_all, "match": _fn_match,
    "lower": lambda s: str(s).casefold(), "len": len, "min": min, "max": max,
    "abs": abs, "round": round, "int": int, "float": float, "str": str,
}

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
_CMP = {ast.Eq: "==", ast.NotEq: "!=", ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<="}
_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
            ast.BinOp, ast.Compare, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple,
            ast.Call, ast.IfExp, ast.In, ast.NotIn, ast.Is, ast.IsNot, *_BIN, *_CMP)


def compile_expr(text: str) -> ast.Expression:
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as e:
        raise RuleError(f"運算式語法錯誤：{text!r} ({e.msg})") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise RuleError(f"運算式不允許使用 {type(node).__name__}：{text!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise RuleError(f"只能呼叫內建函式：{text!r}")
    return tree


def eval_expr(tree: ast.Expression, values: dict[str, Any]) -> Any:
    funcs = {**BUILTIN_FUNCS, **registry.FUNCTIONS}

    def ev(n: ast.AST) -> Any:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            if n.id in ("true", "True"):
                return True
            if n.id in ("false", "False"):
                return False
            if n.id in ("none", "None", "null"):
                return None
            if n.id not in values:
                raise RuleError(f"未知欄位：{n.id}")
            return values[n.id]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(e) for e in n.elts]
        if isinstance(n, ast.BoolOp):
            if isinstance(n.op, ast.And):
                return all(ev(v) for v in n.values)
            return any(ev(v) for v in n.values)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return (not v) if isinstance(n.op, ast.Not) else (None if v is None else -v)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            if isinstance(n.op, ast.Mult):
                seq = next((x for x in (a, b) if isinstance(x, (str, list, tuple))), None)
                times = next((x for x in (a, b) if isinstance(x, int) and not isinstance(x, bool)), None)
                if seq is not None and times is not None and len(seq) * times > 100_000:
                    raise RuleError("運算式的結果太大")
            try:
                return _BIN[type(n.op)](a, b)
            except ZeroDivisionError:
                return None  # e.g. price / price_original for a game whose original price is 0
        if isinstance(n, ast.IfExp):
            return ev(n.body) if ev(n.test) else ev(n.orelse)
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, comp in zip(n.ops, n.comparators):
                right = ev(comp)
                if isinstance(op, ast.In):
                    ok = _contains(right, left) if isinstance(right, str) else _in(left, right)
                elif isinstance(op, ast.NotIn):
                    ok = not (_contains(right, left) if isinstance(right, str) else _in(left, right))
                elif isinstance(op, ast.Is):
                    ok = left is right
                elif isinstance(op, ast.IsNot):
                    ok = left is not right
                else:
                    ok = OPS[_CMP[type(op)]](left, right)
                if not ok:
                    return False
                left = right
            return True
        if isinstance(n, ast.Call):
            name = n.func.id  # type: ignore[attr-defined]
            if name not in funcs:
                raise RuleError(f"未知函式：{name}")
            return funcs[name](*[ev(a) for a in n.args])
        raise RuleError(f"不支援的語法：{type(n).__name__}")

    return ev(tree)


# ---------------------------------------------------------------- rule

@dataclass
class Rule:
    name: str
    enabled: bool = True
    sources: list[str] = field(default_factory=list)   # empty = every source
    stores: list[str] = field(default_factory=list)    # empty = every store
    match: str = "all"                                  # all | any (for conditions)
    conditions: list[Condition] = field(default_factory=list)
    expr: str = ""
    notify: list[str] = field(default_factory=list)    # notifier names; empty = defaults
    renotify: str = "better"   # never | better | always
    cooldown_hours: float = 0  # with renotify=always: minimum gap
    priority: int = 0
    template: str = ""          # overrides notifier template for this rule
    stop: bool = False          # matched deals are not offered to lower-priority rules
    sort: str = ""              # field to sort by, "-field" for descending
    limit: int = 0              # at most this many deals per run (0 = all)
    _tree: ast.Expression | None = field(default=None, repr=False)
    _mentions_kind: bool = field(default=False, repr=False)

    @classmethod
    def from_config(cls, d: dict[str, Any]) -> "Rule":
        if "name" not in d:
            raise RuleError("每條規則都需要 name")
        conds = []
        for c in d.get("conditions", []):
            if c.get("op") in ("regex", "not_regex"):
                try:
                    re.compile(str(c.get("value", "")))
                except re.error as e:
                    raise RuleError(f"規則「{d['name']}」的正規表示式寫錯了：{c.get('value')}（{e}）") from None
            if c.get("op") not in OPS:
                raise RuleError(f"規則「{d['name']}」的條件運算子無效：{c.get('op')!r}，可用：{', '.join(OPS)}")
            if not c.get("field"):
                raise RuleError(f"規則「{d['name']}」有條件缺少 field")
            conds.append(Condition(c["field"], c["op"], c.get("value")))
        match = d.get("match", "all")
        if match not in ("all", "any"):
            raise RuleError(f"規則「{d['name']}」的 match 只能是 all 或 any")
        renotify = d.get("renotify", "better")
        if renotify not in ("never", "better", "always"):
            raise RuleError(f"規則「{d['name']}」的 renotify 只能是 never / better / always")
        rule = cls(
            name=d["name"], enabled=d.get("enabled", True),
            sources=_as_list(d.get("sources")), stores=_as_list(d.get("stores")),
            match=match, conditions=conds, expr=d.get("expr", ""),
            notify=_as_list(d.get("notify")), renotify=renotify,
            cooldown_hours=float(d.get("cooldown_hours", 0)), priority=int(d.get("priority", 0)),
            template=d.get("template", ""), stop=bool(d.get("stop", False)),
            sort=d.get("sort", ""), limit=int(d.get("limit", 0)),
        )
        if rule.expr:
            rule._tree = compile_expr(rule.expr)
        rule._mentions_kind = any(c.field == "kind" for c in conds) or (
            rule._tree is not None and any(isinstance(n, ast.Name) and n.id == "kind" for n in ast.walk(rule._tree)))
        return rule

    def applies_to(self, deal: Deal) -> bool:
        if self.sources and not ({deal.source, *deal.sources} & set(self.sources)):
            return False
        if self.stores and deal.store not in self.stores:
            return False
        return True

    @property
    def mentions_kind(self) -> bool:
        """The rule asks about the deal's type ("kind") in a condition or as a name in its expression
        (a "kind" inside a string doesn't count). Worked out once, when the rule is loaded."""
        return self._mentions_kind

    def matches(self, deal: Deal, values: dict[str, Any] | None = None) -> bool:
        if not self.enabled or not self.applies_to(deal):
            return False
        # A source can mark deals that should only reach rules asking for their type
        # (e.g. Steam bundles: their review counts add up every game inside).
        if deal.extra.get(KIND_RULES_ONLY) and not self._mentions_kind:
            return False
        values = deal.fields() if values is None else values
        if self.conditions:
            results = (c.test(values) for c in self.conditions)
            if not (all(results) if self.match == "all" else any(results)):
                return False
        if self._tree is not None:
            return bool(eval_expr(self._tree, values))
        return True


def sort_values(items: list[dict[str, Any]], spec: str) -> list[dict[str, Any]]:
    if not spec:
        return items
    desc = spec.startswith("-")
    name = spec.lstrip("-+")
    present = [v for v in items if v.get(name) is not None]
    missing = [v for v in items if v.get(name) is None]
    try:
        present.sort(key=lambda v: v[name], reverse=desc)
    except TypeError:
        present.sort(key=lambda v: str(v[name]), reverse=desc)
    return present + missing


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)
