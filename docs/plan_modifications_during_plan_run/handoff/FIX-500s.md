# FIX-500s — Two pre-existing Execution 500s (mobile-added exercise, null load)

- **Date:** 2026-11-29
- **Branch / commit:** `fix/execution-500s` / the commit that adds this file
  (`fix(be): two execution 500s (mobile-added exercise, null load)`), based on `master` `d7120d9`
- **Status:** done (awaiting review)

Outside the run-plan feature; the two rows of "Follow-ups without a task yet" in
`IMPLEMENTATION_STATUS.md` (found by T6.2 finding 1 and T3.4 "Known gaps"). No migration, no
contract change, no `web-fe` change, `__docs__/api/openapi.yaml` unchanged.

## What exists now

All paths under `be/src/agonez_api/modules/`.

| Where | What |
| --- | --- |
| `execution/service.py` `_latest_exposure` (≈ line 1694) | The latest workout's exercise performances without an exercise track (`exercise_unit_track_id IS NULL`: an exercise added on the phone, `add_unplanned_exercise`) are left out of `latest_exposure.exercises`. Before: the row went out with `exercise_trace_id: null`, `LatestExposureExercise` (`exercise_trace_id: int`) failed validation and `GET /plan-runs/{id}/overview` answered 500 while that workout was the run's latest. |
| `execution/repository.py` `save_exercise_prescription` (≈ line 1297) | `CASE WHEN %s::numeric IS NULL …` for `load_source`. A `None` parameter reaches PostgreSQL untyped, and `$n IS NULL` gives it no type (`IndeterminateDatatype`); a set with `load_kg: null` now saves `prescribed_load_kg NULL`, `load_source NULL`, as intended. The statement's other nine parameters are column values of the `INSERT` (typed by their columns), so they had no such problem; no other `%s IS NULL` exists in `src/` (`COALESCE(%s, column)` takes the column's type). |

### Why "leave it out" and not a nullable `exercise_trace_id`

- Every other desktop Execution read (exercise traces, workout traces, next target, analysis)
  selects performances by exercise track, so a mobile-added exercise is already absent from all of
  them; the overview's comparison table was the only read that tried to show one.
- Each row of that table is a link to the exercise's analysis (`ExecutionOverviewView.vue`:
  `:key` and `query.trace` are `exercise_trace_id`). A row without a trace has nowhere to link to
  and would need a `web-fe` change (type `number`, duplicate `null` keys), which this fix must not
  touch (T4.1 runs in parallel there).
- `latest_exposure` is not part of `04-api-contracts.md`; the schema, the OpenAPI document and the
  web type stay as they are. Smallest change: one predicate.

Mobile reads are not touched by this change.

## How to run / verify

From `<worktree>/be` (2026-11-29, dump `agonez_db_backup_2026-11-28.sql`,
`AGONEZ_TEST_DB_CONTAINER=agonez-it-fix500`):

- Both new tests failed before the fix with the reported errors (`ValidationError … Input should
  be a valid integer … input_value=None` at `service.py:174`; `IndeterminateDatatype: could not
  determine data type of parameter $10`) and pass after it.
- `/home/agonez/be/.venv/bin/ruff check .` — All checks passed!
- `/home/agonez/be/.venv/bin/mypy src` — Success: no issues found in 58 source files
- `/home/agonez/be/.venv/bin/python -m pytest` — 226 passed, 194 skipped (the integration tests,
  without the URL; 192 + the 2 new ones).
- `eval "$(scripts/test_db.sh)"` then `/home/agonez/be/.venv/bin/python -m pytest -m integration`
  — 193 passed, 1 skipped, 226 deselected (230 s); the skip is T1.1's rollback test ("the dump
  already contains 0018"). Golden (`test_migration_golden.py`) is part of it and passes.
- `scripts/test_db.sh stop` afterwards.

## Tests added

`be/tests/integration/test_execution_500s.py` (no ID in `07`; regression tests):

- `test_overview_after_a_mobile_added_exercise` — a mobile workout with one exercise added on the
  phone (one untracked performance in the database, asserted as the precondition); the overview
  answers 200 and `latest_exposure.exercises` lists exactly the run's tracks.
- `test_prescription_save_with_a_null_load` — `PUT …/exercise-prescriptions/{trace}` with loads
  `[40.0, null, 45.0]` answers 200; the rows hold loads `40, NULL, 45` with `load_source`
  `analysis, NULL, analysis`.

`tests/integration/builders.py`: `finalize_session` / `complete_workout` take `added=` (catalog
exercise ids) to add unplanned exercises after the prescribed ones, with one performed set each
(`add_unplanned_exercise` + `upsert_set`, as the phone sends them). Default `()`: existing tests
send the same operations as before.

## Deviations from the design

None (neither path is described in the design folder; `03` §9 already says latest exposure is
per track).

## For the next tasks

- Use `finalize_session(..., added=[exercise_id])` for any test that needs a mobile-added
  exercise.
- An untracked exercise performance (`exercise_unit_track_id IS NULL`) is a normal state after a
  mobile workout; desktop reads keyed by track must filter it out, not assume a track.

## Known gaps / follow-ups

- The desktop overview does not show an exercise added on the phone at all. If the product wants
  it in the comparison table, that needs a contract change (nullable `exercise_trace_id`, a
  non-link row in `ExecutionOverviewView.vue`) — a decision, not a defect; no task owns it.
- Production still has 0 untracked performances (2026-11-28), so bug 1 was latent; bug 2 only
  happens when the PWA sends a set with an empty load.
