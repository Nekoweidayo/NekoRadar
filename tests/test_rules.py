import unittest

import helpers  # noqa: F401  (sys.path)

from nekoradar.models import Deal
from nekoradar.notifiers import render
from nekoradar.rules import Rule, RuleError, compile_expr, eval_expr


def deal(**kw):
    base = dict(store="steam", id="1", title="Hades II", currency="TWD", price_final=150.0, price_original=500.0,
                discount_pct=70, review_pct=95, review_count=50000, tags=["Roguelike", "動作"], source="s")
    base.update(kw)
    return Deal(**base)


class Conditions(unittest.TestCase):
    def rule(self, **kw):
        return Rule.from_config({"name": "r", **kw})

    def test_all_and_any(self):
        conds = [{"field": "discount_pct", "op": ">=", "value": 80}, {"field": "review_pct", "op": ">=", "value": 90}]
        self.assertFalse(self.rule(conditions=conds).matches(deal()))
        self.assertTrue(self.rule(conditions=conds, match="any").matches(deal()))

    def test_list_ops_are_case_insensitive(self):
        r = self.rule(conditions=[{"field": "tags", "op": "contains_any", "value": ["roguelike", "RPG"]}])
        self.assertTrue(r.matches(deal()))
        r = self.rule(conditions=[{"field": "tags", "op": "contains_none", "value": ["動作"]}])
        self.assertFalse(r.matches(deal()))

    def test_none_never_matches_comparison(self):
        r = self.rule(conditions=[{"field": "review_pct", "op": ">=", "value": 50}])
        self.assertFalse(r.matches(deal(review_pct=None)))

    def test_source_and_store_filters(self):
        self.assertFalse(self.rule(sources=["other"]).matches(deal()))
        self.assertFalse(self.rule(stores="epic").matches(deal()))
        self.assertTrue(self.rule(stores=["steam"]).matches(deal()))

    def test_disabled(self):
        self.assertFalse(self.rule(enabled=False).matches(deal()))

    def test_bad_op_and_bad_values(self):
        with self.assertRaises(RuleError):
            self.rule(conditions=[{"field": "x", "op": "~~"}])
        with self.assertRaises(RuleError):
            self.rule(match="some")
        with self.assertRaises(RuleError):
            Rule.from_config({"conditions": []})

    def test_regex_and_in(self):
        self.assertTrue(self.rule(conditions=[{"field": "title", "op": "regex", "value": "^hades"}]).matches(deal()))
        self.assertTrue(self.rule(conditions=[{"field": "store", "op": "in", "value": ["epic", "steam"]}]).matches(deal()))


class Expressions(unittest.TestCase):
    def run_expr(self, text, d=None):
        return eval_expr(compile_expr(text), (d or deal()).fields())

    def test_basic(self):
        self.assertTrue(self.run_expr("discount_pct >= 70 and has(tags, 'roguelike') and not upcoming"))
        self.assertTrue(self.run_expr("'Hades' in title"))
        self.assertTrue(self.run_expr("price_original - price_final == saving"))
        self.assertTrue(self.run_expr("50 < discount_pct <= 70"))
        self.assertTrue(self.run_expr("match('ii$', title)"))

    def test_none_safe(self):
        self.assertFalse(self.run_expr("review_pct > 80", deal(review_pct=None)))
        self.assertTrue(self.run_expr("(review_pct or 0) < 10", deal(review_pct=None)))

    def test_rejects_dangerous_syntax(self):
        for text in ["__import__('os')", "title.__class__", "[x for x in tags]", "lambda: 1", "tags[0]",
                     "open('x')"]:
            with self.subTest(text=text), self.assertRaises(RuleError):
                self.run_expr(text)

    def test_unknown_field(self):
        with self.assertRaises(RuleError):
            self.run_expr("nope > 1")

    def test_syntax_error(self):
        with self.assertRaises(RuleError):
            compile_expr("discount_pct >=")


class Templates(unittest.TestCase):
    def test_render(self):
        v = deal(ends_at=None).fields()
        self.assertEqual(render("{title} -{discount_pct}% {missing}", v), "Hades II -70% ")
        self.assertIn("模板錯誤", render("{title.__class__}", v))
        self.assertIn("免費", render("{price_text}", deal(price_final=0).fields()))


if __name__ == "__main__":
    unittest.main()
