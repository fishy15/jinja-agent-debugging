# FIX.md: cause of the BUG.md regression, and where the fix will be planned

Supporting files: `BUG.md` (report), `DIFF.md` (3.1.4 -> 3.1.6 analysis), `repro.py` (nine cases; run with `.venv/bin/python repro.py`).

## Symptom

`meta.find_undeclared_variables` returns `{'control', 'output'}` instead of `{'control'}` for a template that sets `output` in every branch of an `if`/`elif`/`else` and reads it afterwards. 3.1.4 returned `{'control'}`; 3.1.5 and 3.1.6 (HEAD) do not.

## Cause

`meta` is not at fault (`meta.py` is identical in both versions). It reports every `resolve` load in the root scope's symbols (`meta.py:29-31`). The change is in `Symbols.branch_update` (`src/jinja2/idtracking.py:123`), called from `FrameSymbolVisitor.visit_If` after the body, `elif` and `else` have been analysed on separate copies of the symbols.

- **3.1.4** counted how many branches stored each name and skipped the `resolve` load for names stored in *every* branch, leaving an `undefined` load (`l_0_output = missing`).
- **3.1.5 (the #1253 fix)** removed the count. Every branch-stored name now gets `resolve` (`l_0_output = resolve('output')`), which `meta` reports as undeclared.

It was changed for a real reason (#1253). In this template, `a` is read before it is set:

```jinja
{% if True %}{{ a.b }}{% set a = 1 %}{% elif False %}{% set a = 2 %}{% else %}{% set a = 3 %}{% endif %}{{ a }}
```

All three branch copies share the key `l_0_a`. The body copy has the real `resolve` (from the read), the `else` copy has an `undefined` that is only an artifact of its own `set`, and the merge (`loads.update`, body then elif then else) lets the last one win. 3.1.4's skip then left the `undefined` in place, so the read of `a.b` raised `UndefinedError`. 3.1.6 always writes `resolve`, which fixes that but also marks `output` in BUG.md as needing the context, though nothing reads it before it is set. Evidence is in `DIFF.md`.

## Two requirements that currently conflict

| | Read before the `set` on some path? | Needs initial `resolve`? |
|---|---|---|
| #1253 template | yes (`{{ a.b }}` first) | **yes** |
| BUG.md template | no (`{{ output }}` only after the `if`) | **no** |

Both have `set` in all branches, so "set in all branches" cannot be what distinguishes them. The distinguishing fact is whether the name is *read before it is stored* on some path.

## Acceptance criteria

All twelve cases in `repro.py` pass on the fixed code (nine original plus three added while planning: one render test, and two probing a name read in an `elif` condition), plus the existing suite (`.venv/bin/python -m pytest -q`).

Baseline before any change (3.1.6, HEAD): **909 passed, 0 failed**. The suite does not cover the BUG.md case, which is how it shipped. `repro.py` is not collected by that command (not named `test_*.py`).

Neither released version passes all twelve `repro.py` cases:

- 3.1.4 fails four: `test_1253_read_before_set_in_all_branches_renders` (`UndefinedError`), `test_if_else_all_set`, and both `test_elif_condition_reads_name_set_in_all_branches_*` cases.
- 3.1.6 fails two: `test_bug_md_if_elif_else_all_set` and `test_if_else_all_set`.

The elif-condition cases are a second read-before-set scenario in the same family as #1253 (a name read in an `elif` condition, which runs before that path has set it). 3.1.4 gets them wrong and 3.1.6 gets them right, so the fix must keep them passing.

Reverting the #1253 change is therefore not an acceptable fix. The #1253 case already exists in `tests/test_regression.py::test_load_parameter_when_set_in_all_if_branches`, so it should not be added to `tests/` again.

## Open questions for the fix plan

- Where should the "read before store" information come from? The body copy already records it (as its `resolve` load), but the merge discards it.
- Should a plain `if`/`else` where both arms set the name (`test_if_else_all_set`, also broken in 3.1.4) be fixed too? `repro.py` currently expects yes.
- Which parts of the compiler's runtime behaviour depend on these loads, beyond `meta`? (A change here also changes the generated Python.)
- Where do new tests belong once a fix exists (`tests/test_api.py` next to `test_find_undeclared_variables`, and/or `tests/test_idtracking.py`)?

## Fix plan (proposed, not implemented; no repo code has been changed)

### Facts that shape the fix

- `parse_if` (`parser.py:255`) appends every `elif` to the *root* `If`'s `elif_` list as its own `If` node with an empty `else_`; the final `else` goes on the root. So `visit_If` (`idtracking.py:252`) visits each elif as a standalone `if` with no `else`, and that nested `branch_update` marks the name as "stored in some branches", leaving a stray `resolve` on the elif copy even though nothing reads the name.
- `branch_update` has one caller (`idtracking.py:268`), so its contract can change without touching other code in `src/` or `tests/`.

### Rejected: option B (restore the 3.1.4 count check + make the merge keep a real load over `undefined`)

Tried in a scratch copy outside the repo (`repro.py` run against it): fixes #1253 but **still fails** `test_bug_md_if_elif_else_all_set` and `test_if_else_all_set` (7 passed, 2 failed). Cause, from a trace: the elif copy carries the stray `resolve` described above, and the new merge rule preserves it, so the parent ends with `resolve` and `meta` still reports `output`. Preserved loads can't be trusted until the elif handling is fixed.

### Rejected: option C (filter in `meta.py`)

`meta` only sees the final `loads`, not which branches stored what, so it would need its own parallel analysis, and it would leave the underlying analysis unchanged.

### Proposed: option A (all changes in `src/jinja2/idtracking.py`)

1. `FrameSymbolVisitor.visit_If`: build one flat list of branch copies (body, each elif body, else; an empty fall-through copy if there is no `else`) instead of recursing into elif nodes as standalone `if`s. Still visit each elif's test on a copy so reads in conditions are recorded.
2. `Symbols.branch_update`: a name stored in *every* branch is definitely assigned and does not get a forced `resolve`. With the fall-through copy this is only possible when an `else` exists, which also fixes the plain `if`/`else` case.
3. Merge: keep a real load (`resolve`/`alias`) over an `undefined` for the same identifier instead of last-write-wins, so #1253 keeps working.
4. Names stored in only some branches still get `resolve`/`alias`, as in 3.1.6.

Predicted effect (not yet run): BUG.md and plain `if`/`else` leave `output` as `undefined` (not reported); #1253 keeps `resolve`.

Side effect to accept: the generated Python changes for templates where every branch sets a name and nothing reads it first, from `l_0_x = resolve('x')` (3.1.6) back to `l_0_x = missing` (what 3.1.4 produced). The value is overwritten before any read, so this should be harmless at runtime.

### Prototype result (scratch copy outside the repo; repo code still unchanged)

Option A was implemented in a copy of `src/jinja2` under the session scratchpad (`optA/`, via `PYTHONPATH`) and run against the repo's tests:

- `repro.py`: **12 passed, 0 failed**.
- Full suite: **909 passed** (same as the baseline). The scratch copy was confirmed active with `jinja2.__file__` and the generated code, in the same environment; I did not separately print the path from inside pytest.
- BUG.md template now compiles with `l_0_output = missing` (3.1.4's output) instead of `resolve('output')`.

What the prototype changed in `idtracking.py` (only this file):
- `visit_If`: `branches = [body] + [elif test + elif body, one copy each] + [else or empty]`, passed to `branch_update`. Each elif's test is visited on the same copy as its body, so a read in an `elif` condition is recorded. The old code's `inner_visit(node.elif_)` call is gone.
- `branch_update`: per-name count of branches that store it (as in 3.1.4); names stored in every branch skip the forced `resolve`/`alias`; the loads merge keeps a real load over an `undefined` instead of last-write-wins; partially-stored names still get `resolve`/`alias`.

### Verification for the real change

1. `.venv/bin/python repro.py`: all twelve cases ok.
2. `.venv/bin/python -m pytest -q`: still 909 passed.
3. Add tests to `tests/test_api.py` next to `test_find_undeclared_variables` (the two failing meta cases, the elif-condition meta case) and a render test for the all-branches case; do not re-add the #1253 test.
4. Check the generated Python for the BUG.md template and for #1253 (`env.compile(src, raw=True)`).

### Still to decide

- Whether to apply the prototype to the repo as-is, or tidy it first (e.g. comments, a nicer way to build the elif branch than `inner_visit([elif_.test, *elif_.body])`).
- Whether `Symbols.branch_update`'s changed contract needs a docstring: it now assumes the branches are exclusive and that a missing `else` is passed as an empty branch.
- Whether to also try a few edge cases before applying it: nested `if`s inside branches, `if` inside a macro/`for`/`block` (a non-root `Symbols` with a parent, which uses the `alias` path), and `{% set %}` inside `{% for %}` within a branch.
