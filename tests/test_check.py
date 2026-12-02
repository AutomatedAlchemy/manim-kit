"""Stdlib-level tests of manim_kit_check — no manim needed."""

import pytest

import manim_kit_check as mc

MANIM = ["Scene", "Circle", "Create", "Text", "MathTex", "UP", "LIGHT_GREY"]
HEAD = "from manim import *\nclass S(Scene):\n    def construct(self):\n        "


def messages(body):
    return [m for _, m in mc.lint_source(HEAD + body, MANIM)]


def test_lint_accepts_a_clean_scene():
    assert messages("c = Circle()\n        self.play(Create(c))") == []


@pytest.mark.parametrize("body,expected", [
    ("self.play(ShowCreation(Circle()))", "use Create"),
    ("Circle(color=LIGHT_GRAY)", "did you mean LIGHT_GREY"),
    ("axes.get_graph(abs)", "axes.plot"),
    ("self.play(c.animate.shift(UP), c.animate.scale(2))", "two .animate on `c`"),
    ("MathTex('\\frac{1}{2}')", "raw string"),
    ("MathTex(r'$x$')", "math mode"),
])
def test_lint_finds(body, expected):
    assert any(expected in m for m in messages(body))


def test_lint_keeps_quiet_about_names_behind_an_unknown_star_import():
    assert mc.lint_source("from mine import *\nfoo()\n", MANIM) == []


def test_lint_reports_a_syntax_error():
    assert mc.lint_source("def x(:\n")[0][1].startswith("SyntaxError")


def test_short_error_names_the_own_lines(tmp_path):
    f = tmp_path / "scene.py"
    f.write_text("def go():\n    int('x')\n")
    space = {}
    exec(compile(f.read_text(), str(f), "exec"), space)
    with pytest.raises(ValueError) as info:
        space["go"]()
    lines = mc.short_error(info.value, f)
    assert lines[0].startswith("ValueError:")
    assert "  scene.py:2: int('x')" in lines


def test_latex_log_lines(tmp_path):
    log = tmp_path / "a.log"
    log.write_text("noise\n! Undefined control sequence.\nl.3 \\nosuch\nnoise\n")
    out = mc.latex_log_lines(f"latex error, see {log}")
    assert out == ["  latex: ! Undefined control sequence.", "  latex: l.3 \\nosuch"]


def test_outside_edges():
    frame = (-7, 7, -4, 4)
    assert mc.outside_edges((0, 1, 0, 1), frame, 0.05) == ""
    assert mc.outside_edges((6, 8, 0, 1), frame, 0.05) == "right by 1.00"
    assert mc.outside_edges((8, 9, 0, 1), frame, 0.05) == ""  # not on screen at all


def test_segment_hits_box():
    box = (0, 1, 0, 1)
    assert mc.segment_hits_box((-1, 0.5), (2, 0.5), box)
    assert not mc.segment_hits_box((-1, 2), (2, 2), box)
    assert not mc.segment_hits_box((-1, 0.5), (-0.5, 0.5), box)


def test_pick_evenly_keeps_both_ends():
    assert mc.pick_evenly(list(range(10)), 4) == [0, 3, 6, 9]
    assert mc.pick_evenly([1, 2], 4) == [1, 2]
