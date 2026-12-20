"""The gate an interactive figure has to pass before a student's browser sees it."""
import math

import pytest

from app.ai.notes.interactive import (BadExpression, evaluate, parse, sanitise,
                                      sanitise_sections)


def value(expression, **values):
    return evaluate(parse(expression, set(values)), values)


class TestExpressions:
    @pytest.mark.parametrize("expression,expected", [
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("2 ^ 3 ^ 2", 512),          # right associative, not 64
        ("-2 ^ 2", -4),              # the power binds tighter than the sign
        ("2 ^ -1", 0.5),
        ("10 % 3", 1),
        ("log2(1024)", 10),
        ("min(3, 1, 2)", 1),
        ("max(3, 1, 2)", 3),
        ("sqrt(16) + abs(-2)", 6),
        ("floor(2.7) + ceil(0.2) + round(1.5)", 5),
        ("round(2.5) + round(-2.5)", 0),          # half away from zero, as in JS
    ])
    def test_arithmetic(self, expression, expected):
        assert value(expression) == pytest.approx(expected)

    def test_variables_are_substituted(self):
        assert value("n * m", n=1000, m=12) == 12000
        assert value("n + m", n=1000, m=12) == 1012

    @pytest.mark.parametrize("expression", [
        "__import__('os')",
        "open('/etc/passwd')",
        "n.__class__",
        "exec",
        "lambda: 1",
        "n if n else m",
        "n; m",
        "banana(2)",
        "k * 2",                      # k was never declared
        "sqrt",                       # a function used as a quantity
        "2 +",
        "((2)",
        "'text'",
    ])
    def test_nothing_else_parses(self, expression):
        with pytest.raises(BadExpression):
            parse(expression, {"n", "m"})

    def test_an_expression_can_not_be_endless(self):
        with pytest.raises(BadExpression):
            parse("1+" * 200 + "1", set())

    @pytest.mark.parametrize("expression,values", [
        ("1 / n", {"n": 0}),
        ("log2(n)", {"n": 0}),
        ("sqrt(n)", {"n": -4}),
        ("n ^ 0.5", {"n": -4}),
        ("2 ^ n", {"n": 5000}),       # would be a 1500-digit integer
        ("n * m", {"n": 1e11, "m": 1e11}),
    ])
    def test_arithmetic_without_an_answer_returns_none(self, expression, values):
        assert value(expression, **values) is None

    def test_every_answer_is_a_finite_number(self):
        assert math.isfinite(value("2 ^ 39"))


def explorer(**over):
    base = {
        "title": "Comparisons as the text grows",
        "caption": "Move the text length and watch the two costs separate.",
        "variables": [
            {"name": "n", "label": "Text length", "min": 1, "max": 500,
             "step": 1, "value": 100, "unit": "characters"},
            {"name": "m", "label": "Pattern length", "min": 1, "max": 50,
             "step": 1, "value": 8},
        ],
        "outputs": [
            {"label": "Naive", "expression": "n * m", "unit": "comparisons"},
            {"label": "KMP", "expression": "n + m", "unit": "comparisons"},
        ],
        "plot": {"against": "n"},
    }
    base.update(over)
    return base


class TestSanitise:
    def test_a_good_figure_survives_whole(self):
        kept = sanitise(explorer())
        assert kept["title"] == "Comparisons as the text grows"
        assert [v["name"] for v in kept["variables"]] == ["n", "m"]
        assert kept["outputs"][0]["expression"] == "n * m"
        assert kept["plot"] == {"against": "n"}

    @pytest.mark.parametrize("over", [
        {"title": ""},
        {"variables": []},
        {"outputs": []},
        {"variables": [{"name": "n", "label": "N", "min": 5, "max": 5}]},   # empty range
        {"variables": [{"name": "n", "label": "N", "min": 9, "max": 1}]},   # inverted
        {"variables": [{"name": "sqrt", "label": "N", "min": 1, "max": 9}]},
        {"variables": [{"name": "n n", "label": "N", "min": 1, "max": 9}]},
        {"variables": [{"name": "n", "label": "N", "min": 1, "max": float("inf")}]},
    ])
    def test_a_figure_that_could_not_work_is_dropped(self, over):
        assert sanitise(explorer(**over)) is None

    def test_an_output_naming_an_undeclared_quantity_is_dropped(self):
        kept = sanitise(explorer(outputs=[
            {"label": "Good", "expression": "n + m"},
            {"label": "Bad", "expression": "n * k"},
        ]))
        assert [output["label"] for output in kept["outputs"]] == ["Good"]

    def test_a_figure_whose_every_output_is_bad_is_dropped(self):
        assert sanitise(explorer(outputs=[{"label": "Bad", "expression": "k"}])) is None

    def test_a_plot_against_nothing_is_dropped_but_the_figure_stays(self):
        kept = sanitise(explorer(plot={"against": "zzz"}))
        assert "plot" not in kept and kept["outputs"]

    def test_a_slider_is_given_a_usable_step_and_a_starting_value_inside_it(self):
        kept = sanitise(explorer(variables=[
            {"name": "n", "label": "N", "min": 0, "max": 100, "step": 0, "value": 900},
        ], outputs=[{"label": "Cost", "expression": "n"}]))
        variable = kept["variables"][0]
        assert 0 < variable["step"] <= 100
        assert variable["min"] <= variable["value"] <= variable["max"]

    def test_only_three_quantities_and_four_outputs_are_kept(self):
        kept = sanitise(explorer(
            variables=[{"name": f"v{i}", "label": f"V{i}", "min": 1, "max": 9}
                       for i in range(6)],
            outputs=[{"label": f"O{i}", "expression": "v0"} for i in range(9)]))
        assert len(kept["variables"]) == 3 and len(kept["outputs"]) == 4

    @pytest.mark.parametrize("raw", [None, "", 7, [], {"title": "Only a title"}])
    def test_anything_that_is_not_a_figure_is_dropped(self, raw):
        assert sanitise(raw) is None


class TestSections:
    def test_a_broken_figure_leaves_its_section_intact(self):
        sections = [
            {"heading": "One", "interactive": explorer()},
            {"heading": "Two", "interactive": {"title": "Broken"}},
            {"heading": "Three"},
        ]
        sanitise_sections(sections)
        assert "interactive" in sections[0]
        assert "interactive" not in sections[1]
        assert sections[1]["heading"] == "Two"
        assert set(sections[2]) == {"heading"}

    def test_sections_that_are_not_a_list_are_left_alone(self):
        sanitise_sections(None)
        sanitise_sections("sections")


class TestItAgreesWithTheReader:
    """The browser evaluates these expressions again, with its own parser.

    `app/lib/expr.ts` is that parser, and `expr.test.ts` runs this same table.
    Any disagreement is a number that changes when the page loads.
    """

    CASES = [
        ("2 + 3 * 4", {}, 14),
        ("2 ^ 3 ^ 2", {}, 512),
        ("-2 ^ 2", {}, -4),
        ("n * m", {"n": 250, "m": 4}, 1000),
        ("n + m", {"n": 250, "m": 4}, 254),
        ("n * log2(n)", {"n": 8}, 24),
        ("min(n, m) / max(n, m)", {"n": 2, "m": 8}, 0.25),
        ("round(2.5)", {}, 3),
        ("1 / n", {"n": 0}, None),
    ]

    @pytest.mark.parametrize("expression,values,expected", CASES)
    def test_shared_table(self, expression, values, expected):
        result = evaluate(parse(expression, set(values)), values)
        if expected is None:
            assert result is None
        else:
            assert result == pytest.approx(expected)
