# FIX-retired-save — Refuse a prescription save for a retired exercise

- **Date:** 2026-11-29
- **Branch / commit:** `impl/FIX-retired-save` / the commit that adds this file
  (`fix(be): refuse a prescription save for a retired exercise`), based on `master` `4765db1`
- **Status:** done (awaiting review)

The former follow-up "PWA prescription save for a retired exercise of a session bound to an older
revision is not refused" (`IMPLEMENTATION_STATUS.md`; handoff/T3.1.md and T3.4.md "Known gaps").
Owner's decision (2026-11-29): **refuse**. Backend only: no migration, no `web-fe` change.

## What exists now

All paths under `be/src/agonez_api/modules/execution/`.

| Where | What |
| --- | --- |
| `repository.py` `ExecutionRepository.save_exercise_prescription` | A retired exercise is refused with 409 `not_next_session`, message "The exercise is no longer part of the run plan", `details {current_target_session_id: null}`. Nothing is written. Order: `session_not_found`, `session_locked`, `exercise_trace_not_found` (unknown trace), **this refusal**, `prescription_blocked`, `not_next_session`, `stale_basis`, set and load validation. |
| `repository.py` `RunBundle` | The rule moved here from `ExecutionService`, so reads and the write share it: `workout_track_of`, `workout_unit`, `slot`, `exercise_placement(track, revision_id)` → `(workout unit, slot, default variant) \| None`, and `is_retired(track)` (no placement in the run's current revision). |
| `service.py` | `_next_prescription` calls `bundle.is_retired`; `_structure_in` builds on `bundle.exercise_placement`; the private `_workout_track_of` / `_workout_unit` / `_slot` are gone. Read behaviour is unchanged. |

Before the fix: a session still bound to an older revision (removed workout) accepted the save
(200) while `…/next` said `none`; an exercise removed from a kept workout answered 404
`exercise_trace_not_found` ("no slot in the target revision").

### Race safety with Apply

The check runs inside the save's transaction, after `SELECT … FOR UPDATE` on the session and the
bundle load that follows it. Apply locks the run row and then **all** of the run's sessions
`ORDER BY id FOR UPDATE` before it reads or writes. So either the save holds its session first and
Apply waits until it commits (then rebases or discards the saved row as usual), or Apply holds it
first and the save waits, then loads the bundle with the new current revision and refuses; a
session Apply deleted answers 404 `session_not_found`. The save locks one session and no run row,
so it adds no lock-order cycle. This is by construction; no new concurrency test.

### DELETE of a prescription

Unchanged: `DELETE …/exercise-prescriptions/{trace}` still removes a saved row of a retired
exercise on a `scheduled` or `missed` session (cleaning up cannot add data for a retired
exercise).

## How to run / verify

From `<worktree>/be` (2026-11-29, dump `agonez_db_backup_2026-11-28.sql`):

- Both new tests failed with the check disabled (RX-11: 404 `exercise_trace_not_found`; RX-12:
  200) and pass with it.
- `/home/agonez/be/.venv/bin/ruff check .` — All checks passed!
- `/home/agonez/be/.venv/bin/mypy src` — Success: no issues found in 58 source files
- `/home/agonez/be/.venv/bin/python -m pytest -o addopts="" -q` — 226 passed, 196 skipped
  (194 + the 2 new ones).
- `eval "$(AGONEZ_TEST_DB_CONTAINER=agonez-it-fixrx scripts/test_db.sh)"` then
  `/home/agonez/be/.venv/bin/python -m pytest -m integration` — 195 passed, 1 skipped,
  226 deselected (255 s); mobile compat and golden are part of it. The skip is T1.1's rollback
  test.
- `AGONEZ_TEST_DB_CONTAINER=agonez-it-fixrx scripts/test_db.sh stop` afterwards.

## Tests added

`be/tests/integration/test_apply_prescriptions.py` (new rows in `07`):

- T-INT-RX-11 `test_int_rx_11_a_save_for_an_exercise_removed_from_a_kept_workout_is_refused`
  (also: the kept exercise still saves on the same session).
- T-INT-RX-12 `test_int_rx_12_a_save_for_a_retired_exercise_on_an_older_revision_is_refused`
  (a recoverable missed session of a removed workout, retained by Apply).

Both use `assert_retired_save_refused`: `…/next` is `none` / `no_future_session`, the save is the
409 above, and `plans.*` and `exec.*` are unchanged.

## Deviations from the design

None. `04` §2 has a new row for the prescription write: a refinement of the existing code
`not_next_session`, not a new code. The decision is recorded in the Deviations table of
`IMPLEMENTATION_STATUS.md`.

## For the next tasks

- Use `RunBundle.is_retired` for "is this exercise retired"; do not write a second rule.
- No web change is needed: `ExecutionAnalysisView.vue` already reloads the trace on
  `not_next_session`.

## Known gaps / follow-ups

- Not changed, from reading the code (no test): an exercise the current revision **does** hold,
  whose resolved target session is bound to a revision without it, still answers 404
  `exercise_trace_not_found` on save while `…/next` says `none`. The save is refused either way;
  only the code differs. No task owns it.
