# Jinja 3.1.4 -> 3.1.6: changes relevant to BUG.md

Compared with `git diff 3.1.4 3.1.6` (the full diff touches 50 files; almost all of it is unrelated to this bug). Only one hunk matters: `Symbols.branch_update` in `src/jinja2/idtracking.py`.

## Files checked

| File | Relevant? | Notes |
|---|---|---|
| `src/jinja2/meta.py` | no change | `find_undeclared_variables` is identical in both versions. |
| `src/jinja2/idtracking.py` | **yes** | `branch_update` rewritten (below). Other hunks are type-annotation only (`te.Self`, unquoted `Symbols`). |
| `src/jinja2/compiler.py` | no | 98 changed lines: type annotations, `sorted()` for deterministic output, `aclose()` cleanup for async generators, f-string escaping in import error messages, and moving the namespace check from `visit_NSRef` to `visit_Assign`. Nothing touches `if` handling or symbol loads. |
| `tests/test_regression.py` | **yes** | Adds `test_load_parameter_when_set_in_all_if_branches` (the #1253 regression test). |
| `CHANGES.rst` | **yes** | 3.1.5: "Using ``set`` in all branches of ``{% if %}{% elif %}{% else %}`` blocks does not cause the variable to be considered initially undefined. :issue:`1253`" |

## The change: `Symbols.branch_update` (`idtracking.py:123`)

`branch_update` runs after `FrameSymbolVisitor.visit_If` has visited the body, `elif` and `else` each on a copy of the symbols. It merges the copies into the parent scope and decides how names stored inside branches get initialized.

```python
# 3.1.4                                          # 3.1.6
stores: Dict[str, int] = {}                      stores: Set[str] = set()
for branch in branch_symbols:                    for branch in branch_symbols:
    for target in branch.stores:                     stores.update(branch.stores)
        if target in self.stores: continue       stores.difference_update(self.stores)
        stores[target] += 1   # branches storing it
                                                 (merge refs/loads/stores: unchanged)
(merge refs/loads/stores: unchanged)
                                                 for name in stores:
for name, branch_count in stores.items():            target = self.find_ref(name)
    if branch_count == len(branch_symbols):          ... alias to outer ref, or
        continue      # set in ALL branches          self.loads[target] = (VAR_LOAD_RESOLVE, name)
    target = self.find_ref(name)
    ... alias to outer ref, or
    self.loads[target] = (VAR_LOAD_RESOLVE, name)
```

- **3.1.4:** names stored in *every* branch were skipped, keeping whatever `loads` entry the merge left (an `undefined` entry). Only names stored in some branches got `resolve`.
- **3.1.6:** the per-name count is gone. Every name stored in any branch gets `resolve` (or `alias`).

## Why it was changed (#1253)

The regression test added in 3.1.5:

```jinja
{% if True %}{{ a.b }}{% set a = 1 %}
{% elif False %}{% set a = 2 %}
{% else %}{% set a = 3 %}{% endif %}
{{ a }}
```
rendered with `a={"b": 0}`, expecting `"01"`.

Here `a` is **read** (from the render context) before being set in the first branch. Measured:

| | `loads['l_0_a']` | `render(a={'b': 0})` |
|---|---|---|
| 3.1.4 | `('undefined', None)` | `UndefinedError: 'a' is undefined` |
| 3.1.6 | `('resolve', 'a')` | `'01'` |

Mechanism (verified by monkeypatching `Symbols.branch_update` to print each branch copy's `loads` before the merge; run on both versions). The outer `branch_update` for this template receives:

| Branch copy | `loads['l_0_a']` | Why |
|---|---|---|
| body | `resolve` | `{{ a.b }}` calls `load('a')` first, creating a `resolve` entry; the later `set a` finds the ref and changes nothing |
| elif | `resolve` | rewritten by the nested `branch_update` for the `elif` (the parser stores each `elif` as its own `If` node) |
| else | `undefined` | `set a = 3` is the first mention of `a` in that copy, so `store` defines it as `undefined` |

All three copies use the same key (`l_0_a`), and the merge does `self.loads.update(sym.loads)` in order (body, elif, else), so the last write wins: the `else` copy's `undefined` clobbers the body's genuine `resolve`.

- **3.1.4:** the count check (`branch_count == len(branch_symbols)`, 3 == 3 because the `elif` also stored `a`) hits `continue`, so nothing restores `resolve`. Parent result: `undefined`, hence the failing read.
- **3.1.6:** no skip, so the final loop writes `resolve`. Parent result: `resolve`.

The `else` copy's `undefined` is an artifact of that copy's own `set`; the body's `resolve` is the real information (the name is read before being set). The merge order lets whichever branch comes last decide.

### Generated code for the #1253 template

Compiled with `env.compile(src, raw=True)`. The two versions are identical except for the first line shown:

```python
# 3.1.4
l_0_a = missing
# 3.1.6
l_0_a = resolve('a')

# both versions, first branch of the if:
yield str(environment.getattr((undefined(name='a') if l_0_a is missing else l_0_a), 'b'))   # read of a.b
l_0_a = 1                                                                                    # set a, AFTER the read
```

"Set in all branches" is true here, but the first branch reads `a` *before* it sets it. At that read, `l_0_a` still holds its initial value. In 3.1.4 that is `missing`, so `a.b` goes through `undefined(name='a')` and raises `UndefinedError`; the value passed to `render()` was never copied in. In 3.1.6 it was copied with `resolve('a')`. The old shortcut ("every branch stores it, so the initial value is irrelevant") is only valid when nothing reads the name before it is stored.

## Why that causes BUG.md

`meta.find_undeclared_variables` collects every `resolve` load from the symbols (`meta.py:29-31`). Since 3.1.6 unconditionally gives branch-stored names a `resolve` load, `output` is reported even when every branch sets it and nothing reads it first.

## Results on both versions (`repro.py`, nine cases)

Run with `.venv/bin/python repro.py` (3.1.6) and a scratch venv with `jinja2==3.1.4`.

| Case | 3.1.4 | 3.1.6 |
|---|---|---|
| `test_1253_read_before_set_in_all_branches_renders` | **FAIL** (`UndefinedError`) | ok |
| `test_bug_md_if_elif_else_all_set` | ok | **FAIL** |
| `test_if_else_all_set` | **FAIL** | **FAIL** |
| `test_if_else_set_only_in_if_is_undeclared` | ok | ok |
| `test_if_else_set_only_in_else_is_undeclared` | ok | ok |
| `test_if_without_else_is_undeclared` | ok | ok |
| `test_if_elif_without_else_is_undeclared` | ok | ok |
| `test_set_before_if` | ok | ok |
| `test_no_set_at_all` | ok | ok |

Neither released version passes all nine, so reverting the #1253 change is not a fix: it swaps the failing case. The #1253 test already exists in `tests/test_regression.py` (`test_load_parameter_when_set_in_all_if_branches`); it is in `repro.py` only so a candidate fix is checked against both requirements.

`loads['l_0_output']` for `if`/`elif`/`else` all set: 3.1.4 `('undefined', None)`, 3.1.6 `('resolve', 'output')`.

## Notes

- **BUG.md is a real regression, but only for `if`/`elif`/`else`.** A plain `if`/`else` where both branches set the name already reported it in 3.1.4. `branch_symbols` always has three entries (body, `elif`, `else`) and the `elif` entry is empty when there is no `elif`, so `branch_count` could only reach 3 when an `elif` also set the name. So 3.1.4's "set in all branches" check only worked for that one shape.
- **The two requirements pull in opposite directions.** #1253 needs `resolve` when a name is *read before it is set* in some branch. BUG.md needs *no* `resolve` when every path sets the name and nothing reads it first. 3.1.6 satisfies the first by dropping the check that satisfied the second. A fix has to tell those cases apart; this document does not propose one.
