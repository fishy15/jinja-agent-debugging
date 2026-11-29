"""Reproductions for BUG.md: meta.find_undeclared_variables and `set` in if branches.

Run directly:   .venv/bin/python repro.py          (runs every case, reports each)
Run as pytest:  .venv/bin/pytest repro.py           (pytest collects test_* functions)

Each case is a standalone `test_*` function using a plain assert, so it can be
moved into tests/test_api.py unchanged.

Expected values are our judgment of correct behavior: a name is "undeclared"
only if some execution path can reach a use of it without the template having
set it first.
"""

from jinja2 import Environment, meta

def undeclared(source):
    # A fresh Environment per call, mirroring the `env` fixture in tests/conftest.py.
    env = Environment()
    return meta.find_undeclared_variables(env.parse(source))


# --- the bug from BUG.md: set in ALL branches -> should NOT be undeclared ----


def test_bug_md_if_elif_else_all_set():
    source = """\
{% if control == 'something' %}
    {% set output = 1 %}
{% elif control == 'something else' %}
    {% set output = 2 %}
{% else %}
    {% set output = 3 %}
{% endif %}
{{ output }}
"""
    assert undeclared(source) == {"control"}


def test_if_else_all_set():
    source = "{% if c %}{% set output = 1 %}{% else %}{% set output = 3 %}{% endif %}{{ output }}"
    assert undeclared(source) == {"c"}


# --- set in only SOME branches -> output may be unset, so it IS undeclared ---


def test_if_without_else_is_undeclared():
    source = "{% if c %}{% set output = 1 %}{% endif %}{{ output }}"
    assert undeclared(source) == {"c", "output"}


def test_if_else_set_only_in_if_is_undeclared():
    source = "{% if c %}{% set output = 1 %}{% else %}{% endif %}{{ output }}"
    assert undeclared(source) == {"c", "output"}


def test_if_else_set_only_in_else_is_undeclared():
    source = "{% if c %}{% else %}{% set output = 1 %}{% endif %}{{ output }}"
    assert undeclared(source) == {"c", "output"}


def test_if_elif_without_else_is_undeclared():
    source = (
        "{% if a %}{% set output = 1 %}"
        "{% elif b %}{% set output = 2 %}"
        "{% endif %}{{ output }}"
    )
    assert undeclared(source) == {"a", "b", "output"}


# --- #1253: a name READ before it is set must still come from the context ----
#
# NOTE: do NOT copy this one into tests/. It already exists there as
# tests/test_regression.py::test_load_parameter_when_set_in_all_if_branches
# (added in 3.1.5). It lives here only so that any fix for the BUG.md cases
# is checked against it too: we want to fix BUG.md without simply reverting the
# #1253 change (which would bring back the UndefinedError below).


def test_1253_read_before_set_in_all_branches_renders():
    env = Environment()
    tmpl = env.from_string(
        "{% if True %}{{ a.b }}{% set a = 1 %}"
        "{% elif False %}{% set a = 2 %}"
        "{% else %}{% set a = 3 %}{% endif %}"
        "{{ a }}"
    )
    # 3.1.4: UndefinedError ('a' is undefined). 3.1.5+: renders.
    assert tmpl.render(a={"b": 0}) == "01"


# --- rendering must not depend on the initial load ---------------------------


def test_all_branches_set_ignores_context_value_when_rendering():
    # Every path overwrites `output`, so a context value of the same name must
    # never be visible. Guards the generated-code change (resolve -> missing).
    env = Environment()
    tmpl = env.from_string(
        "{% if c == 1 %}{% set output = 'a' %}"
        "{% elif c == 2 %}{% set output = 'b' %}"
        "{% else %}{% set output = 'c' %}{% endif %}"
        "{{ output }}"
    )
    assert [tmpl.render(c=i, output="ctx") for i in (1, 2, 3)] == ["a", "b", "c"]


# `x` is read in the elif CONDITION, which runs before this path has set it, so
# it must still come from the context even though every branch sets it.


def test_elif_condition_reads_name_set_in_all_branches_renders():
    env = Environment()
    tmpl = env.from_string(
        "{% if c %}{% set x = 1 %}{% elif x %}{% set x = 2 %}"
        "{% else %}{% set x = 3 %}{% endif %}{{ x }}"
    )
    assert tmpl.render(c=False, x="ctx") == "2"


def test_elif_condition_reads_name_set_in_all_branches_is_undeclared():
    source = (
        "{% if c %}{% set x = 1 %}{% elif x %}{% set x = 2 %}"
        "{% else %}{% set x = 3 %}{% endif %}{{ x }}"
    )
    assert undeclared(source) == {"c", "x"}


# --- control cases that should be unaffected ---------------------------------


def test_set_before_if():
    source = "{% set output = 0 %}{% if c %}{% set output = 1 %}{% endif %}{{ output }}"
    assert undeclared(source) == {"c"}


def test_no_set_at_all():
    assert undeclared("{{ output }}") == {"output"}


if __name__ == "__main__":
    cases = {k: v for k, v in sorted(globals().items()) if k.startswith("test_")}
    failed = 0
    for name, fn in cases.items():
        try:
            fn()
        except Exception as exc:  # AssertionError, or e.g. UndefinedError at render time
            failed += 1
            print(f"FAIL  {name}  [{type(exc).__name__}]")
        else:
            print(f"ok    {name}")
    print(f"\n{len(cases) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
