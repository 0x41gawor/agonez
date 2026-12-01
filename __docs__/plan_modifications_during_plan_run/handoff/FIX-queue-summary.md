# FIX-queue-summary — No last summary across an exercise change

- **Date:** 2026-11-29
- **Branch / commit:** `impl/FIX-queue-summary` / the commit that adds this file
  (`fix(be): no last summary across an exercise change`), based on `master` `96bdd36`
- **Status:** done (awaiting review)

The former follow-up "Analysis queue `last_summary` shows a replaced exercise's loads under the new
name" (`IMPLEMENTATION_STATUS.md`; handoff/T3.5.md and T4.5.md "Known gaps"). Backend only: no
migration, no `web-fe` change (`AnalysisQueue.vue` already shows "No performed exposure" for
`null`).

## What exists now

All paths under `be/src/agonez_api/modules/execution/`.

| Where | What |
| --- | --- |
| `repository.py` `RunBundle.prescription_of(performance)` | New. The prescription a performance was done against; its `prescribed_exercise_id` is the exercise the performance belongs to (D9), also after a substitution. |
| `service.py` `_queue_exercise` | `last_summary` is `null` when `prescription_of(latest performance).prescribed_exercise_id` differs from the `exercise_id` of `_track_structure`'s variant (the exercise the row names). |
| `service.py` `_load_series` | Uses `prescription_of` instead of its own prescription dictionary. Behaviour unchanged. |

Rule details:

- Only the **latest finalized** performance counts, as before. An older performance of the named
  exercise is not used instead (A → B, performed, → A gives `null` until A is performed again).
- The comparison is with the run's **current** revision: an unapplied working copy changes nothing.
- Identity is the core exercise id: a change of sets, rep range or variant of the same exercise
  keeps the summary.
- The row's other fields and the workout-level `basis_session`, `state` and
  `prescription_completeness` are unchanged (readiness is per track).

## How to run / verify

From `<worktree>/be` (2026-11-29, dump `agonez_db_backup_2026-11-28.sql`).

Golden baseline, saved on the untouched `96bdd36` before any change, outside the repository:

```bash
export AGONEZ_TEST_DB_CONTAINER=agonez-it-fixq
```

```bash
eval "$(scripts/test_db.sh)"
```

```bash
AGONEZ_TEST_DB_DUMP="$(git rev-parse --show-toplevel)/agonez_db_backup_2026-11-28.sql" AGONEZ_GOLDEN_SAVE=<scratch>/golden-before-fixq.json /home/agonez/be/.venv/bin/python -m pytest -m integration tests/integration/test_migration_golden.py -k mig_10
```

1 passed, 1 deselected. On the finished code:

```bash
/home/agonez/be/.venv/bin/ruff check .
```

All checks passed!

```bash
/home/agonez/be/.venv/bin/mypy src
```

Success: no issues found in 58 source files

```bash
/home/agonez/be/.venv/bin/python -m pytest -o addopts="" -q
```

226 passed, 197 skipped (196 + the new one)

```bash
/home/agonez/be/.venv/bin/python -m pytest -m integration
```

196 passed, 1 skipped, 226 deselected (220 s). The skip is T1.1's rollback test. After this run
only the module docstring of `test_analytics_identity.py` was re-wrapped (line length); that file
was run again: 10 passed.

```bash
AGONEZ_TEST_DB_DUMP="$(git rev-parse --show-toplevel)/agonez_db_backup_2026-11-28.sql" AGONEZ_GOLDEN_BASELINE=<scratch>/golden-before-fixq.json AGONEZ_GOLDEN_SAVE=<scratch>/golden-after-fixq.json /home/agonez/be/.venv/bin/python -m pytest -m integration tests/integration/test_migration_golden.py -s
```

2 passed (106 s), 1628 reads compared.

```bash
scripts/test_db.sh stop
```

T-INT-AN-08 was also run with `master`'s `service.py`: it fails (the new exercise's row carries the
old exercise's summary, 40 kg).

## Golden comparison

**No differences.** The two saved captures are equal, including all 1507 analysis-queue exercise
rows (1096 with a non-null `last_summary`). The dump holds no run whose track changed its exercise
(handoff/T3.5.md), so the new rule is covered only by the synthetic test. No `ADDITIVE_FIELDS`
entry or allow-list rule was added.

## Tests added

| ID (`07`) | File / function |
| --- | --- |
| T-INT-AN-08 | `be/tests/integration/test_analytics_identity.py::test_int_an_08_the_queue_shows_no_summary_of_a_replaced_exercise` |

It covers: summaries before the change; the unapplied working copy leaves the queue equal; after
Apply the new name with `null` and the kept exercise's summary unchanged; the new exercise's own
summary after its first exposure; a substitution (by the old exercise) keeps its summary.

## Deviations from the design

None in behaviour. `04` §2 has a new row for the queue (refinement; the field was already
nullable), `07` the row T-INT-AN-08. Recorded in the Deviations table of
`IMPLEMENTATION_STATUS.md`.

## For the next tasks

- Use `RunBundle.prescription_of` for "which exercise does this performance belong to"; do not
  write a second rule.

## Known gaps / follow-ups

- If the athlete did the new exercise only as an Atlas **substitute** before the plan adopted it,
  the row shows `null` ("No performed exposure"): the performance belongs to the exercise that was
  prescribed then. This matches the load series' segments and the load defaults
  (T-INT-AN-06).
- A backend change is live after a deploy whatever the UI flag says. It only matters for a track
  with mixed exercises; the 2026-11-28 dump has none, and production data newer than the dump was
  not checked.
