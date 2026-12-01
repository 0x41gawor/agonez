# Implementation Status — Plan Modifications During a Plan Run

The **single source of truth for progress**. Every agent reads this file first and updates it as the
last step of its task. Humans pick the next task from "Next up" and paste the matching prompt from
[AGENT_PROMPTS.md](AGENT_PROMPTS.md).

Last updated: 2026-11-29 — **#12 done: the run-plan UI is enabled** (`9bbcdf5`, `RUN_PLAN_UI_ENABLED = true`). T6.1 passed and is merged (`43a1f7b`); **RD-01 was skipped by owner decision**: the owner tests in production and issues found there become FIX tasks ([RD-01-checklist.md](RD-01-checklist.md) lists the expected behaviour per screen). Web 414 passed with the flag on. Deploy: frontend; kill switch = flag `false` + redeploy the frontend.

---

## Next up

| Order | Task | Can run in parallel with | Notes |
| --- | --- | --- | --- |
| 1 | ~~Deploy #6~~ | — | Deployed 2026-11-28 17:18 UTC; checks per [handoff/T6.2.md](handoff/T6.2.md) passed. The runner's "Applying database migration" INFO line is not printed (logging is configured after the migration step); `agonez_schema_migrations` is the check. Rollback: redeploy `e79fc1d`, never older than `227d3ce`. |
| 2 | ~~T5.1~~ promotion backend | — | Merged `8400aac` 2026-11-28 ([handoff/T5.1.md](handoff/T5.1.md)); no migration. T3.1 rebases on it (shared file: `tests/integration/test_run_creation.py`). |
| 3 | ~~T3.1~~ (#7) | — | Merged `2ac8650` 2026-11-28 ([handoff/T3.1.md](handoff/T3.1.md)); no migration. Deploy: push + `redeploy.sh`; rollback = redeploy `b024385`. |
| 4 | ~~T3.5 ∥ T3.2~~ (#8) | — | Merged 2026-11-28: T3.2 `5b2f58e`, T3.5 `431c078` ([handoff/T3.2.md](handoff/T3.2.md), [handoff/T3.5.md](handoff/T3.5.md)); no migration. Deploy: push + `redeploy.sh`; rollback = redeploy `473dbf5`. |
| 5 | ~~T3.3~~ (#9) Apply | — | Merged `7615141` 2026-11-29 ([handoff/T3.3.md](handoff/T3.3.md)); no migration, no Apply route yet. Deploy: push + `redeploy.sh`; rollback = redeploy `2a5a9ef`. |
| 6 | ~~T3.4~~ (#10) rebase, impact, route | — | Merged `b0c49ad` 2026-11-29 ([handoff/T3.4.md](handoff/T3.4.md)); no migration; the Apply route is live (no client calls it). Deploy: push + `redeploy.sh`; rollback = redeploy `bc0645b`. |
| 7 | **#11 UI hidden** (T4.1 … T4.5, T5.2, T4.6) | Phase 4 tasks per `06` lanes | T4.1 merged `8f6fc12` 2026-11-29 ([handoff/T4.1.md](handoff/T4.1.md)); each later #11 task merges when reviewed, flag stays `false`. |
| 8 | ~~T4.2 ∥ T4.3 ∥ T4.4~~ | — | All merged 2026-11-29 ([handoff/T4.2.md](handoff/T4.2.md), [handoff/T4.3.md](handoff/T4.3.md), [handoff/T4.4.md](handoff/T4.4.md)); T4.4 last, with the wiring (`1d8fa8f`). |
| 9 | ~~T4.5 ∥ T5.2~~ | — | Both merged 2026-11-29: T5.2 `8320253` (fast-forward), T4.5 `ad0eb70` (cherry-picked onto T5.2) ([handoff/T5.2.md](handoff/T5.2.md), [handoff/T4.5.md](handoff/T4.5.md)). |
| 10 | ~~T4.6 ∥ FIX-queue-summary~~ | — | Both merged 2026-11-29: T4.6 `b27ee33` (fast-forward), FIX-queue-summary `9f07503` (cherry-picked) ([handoff/T4.6.md](handoff/T4.6.md), [handoff/FIX-queue-summary.md](handoff/FIX-queue-summary.md)). #11 is complete. |
| 11 | ~~#12 gate: T6.1 ∥ RD-01~~ | — | **T6.1 merged** `43a1f7b` 2026-11-29 ([handoff/T6.1.md](handoff/T6.1.md)): gate green, ≈ 30 s per round (`handoff/T6.1-scripts/gate.sh`; rerun it before any `be/` change that touches Apply, run plans or the phone). **RD-01 skipped** 2026-11-29 by owner decision (the walkthrough was too long, and the dev server over the SSH tunnel was laggy); the prepared checklist is kept as [RD-01-checklist.md](RD-01-checklist.md) (its ids refer to the disposable restore). |
| — | ~~FIX-500s~~ | — | Merged 2026-11-29 ([handoff/FIX-500s.md](handoff/FIX-500s.md)); `be/` only, no migration. Deploy: push + `redeploy.sh`; rollback = redeploy `14c3832`. |
| — | ~~FIX-retired-save~~ | — | Merged `6098ee3` 2026-11-29 ([handoff/FIX-retired-save.md](handoff/FIX-retired-save.md)); `be/` only, no migration. Deploy: push + `redeploy.sh`; rollback = redeploy `ad0eb70`. |
| — | ~~FIX-queue-summary~~ | — | Merged `9f07503` 2026-11-29 ([handoff/FIX-queue-summary.md](handoff/FIX-queue-summary.md)); `be/` only, no migration. Deploy: push + `redeploy.sh`; rollback = redeploy `b27ee33`. |
| — | **#12 flag flip** | — | Merged `9bbcdf5` 2026-11-29; `web-fe/` only, no migration. Deploy: push + `redeploy.sh` (or `redeploy.sh frontend` if the backend of `9f07503` is already live). Rollback: set `RUN_PLAN_UI_ENABLED = false` and redeploy the frontend, or redeploy `baf802d`. Run plans already applied in production stay applied (no data rollback). |

Update this table whenever a task finishes.

### Follow-ups without a task yet

| Follow-up | When | Notes |
| --- | --- | --- |
| Drop `public.agonez_0019_reference_map` with a new migration | One release after #6 (0019 deployed) | Kept for verification and a manual reverse remap (`02` §4.2, handoff/T2.1.md). No task in `06` owns it yet; plain table, no FKs. |
| ~~Workout-trace `top_load_series` / `delta_pct_first_to_latest` span a replaced exercise~~ | Done in T4.5 (merged `ad0eb70`) | Frontend only, behind the flag: the workout trace also reads `load-series` (`include_draft=true`) and applies T3.5's segment rule; `be/` and the contract unchanged (handoff/T4.5.md). The server fields still span the replacement. |
| ~~`execution.editor.planOwned(Week)` tells the athlete to change sets and reps in Plan Creator~~ | Done in T4.6 (merged `b27ee33`) | The note is now `planSource`; the run-plan sentence shows only with the flag on (handoff/T4.6.md) |
| ~~Analysis queue `last_summary` shows a replaced exercise's loads under the new name~~ | Done in FIX-queue-summary (merged `9f07503`) | T3.5 known gap. `be/` only: `last_summary` is null when the latest performance's prescribed exercise is not the one the row names (handoff/FIX-queue-summary.md). |
| ~~Fix `live_mobile_execution_api_scenarios.py` (read-ahead marks sessions missed; `snapshot["exercises"]` → `["performance"]["exercises"]`; needs saved prescriptions)~~ | Done in T6.1 (merged `43a1f7b`) | T6.2's patch applied; `MOBILE_TEST_PREPARE_PRESCRIPTIONS=1` saves the next prescriptions first; passes on converted runs 11 and 17 (handoff/T6.1.md) |
| Translations (T4.6) not read by a native speaker | Open (RD-01 skipped) | Written by the agent; skim `pl` (and others) in production. Terms table in handoff/T4.6.md; RD-01-checklist.md §12 |
| RD-01 walkthrough not done | Owner tests in production; each issue → a FIX task | [RD-01-checklist.md](RD-01-checklist.md) has the expected result per screen (`05` §2–§8), the 700–1000 px toolbar and the owner questions (revision mark on the week of an Apply, the unapplied-changes dot on an ended run). Suggested first Apply: on a throwaway run, not a real one |
| A workout comment on a `scheduled` session of a removed workout is deleted with the session and not reported | Warned in the dialog by T4.4 (merged); listing the comments needs a contract change | handoff/T3.4.md "Known gaps": `04` §1.3 has no report shape for it. T4.4 chose the warning, no impact field: whenever a removed workout has `sessions_removed > 0` the dialog names it and says comments saved on those sessions are deleted and not listed, whether or not one exists (handoff/T4.4.md). |

---

## Merge order on master

Everything lands on `master`, one task at a time, in this order; **every commit on `master` must be
deployable** (details and reasons: `06-implementation-roadmap.md` → "Working on master"). The human
deploys with `./redeploy.sh` from `/home/agonez`; agents never deploy.

| # | Task(s) | Gate before merging | Milestone | Merged |
| --- | --- | --- | --- | --- |
| 1 | T0.1 | review | A | ✓ `dcda3c9` 2026-11-25 |
| 2 | T0.2 | review | A | ✓ `e99336e` 2026-11-25 |
| 3 | T1.1 | review | A | ✓ `e66f5b4` 2026-11-25 |
| 4 | T1.2 | review | A | ✓ `64ce51f` 2026-11-25 |
| 5 | T2.2 | review | B | ✓ `227d3ce` 2026-11-28 |
| 6 | T2.1 + T2.3 (stacked, merged together; + T6.2 docs) | review + **T6.2** (passed, [handoff/T6.2.md](handoff/T6.2.md)) | B | ✓ `e1a0dee` 2026-11-28 |
| 7 | T3.1 | review (mandatory) + T2.3 re-run | B | ✓ `2ac8650` 2026-11-28 |
| 8 | T3.5, T3.2 | review | C | ✓ `431c078` 2026-11-28 |
| 9 | T3.3 | review (mandatory) | C | ✓ `7615141` 2026-11-29 |
| 10 | T3.4 | review (mandatory) | C | ✓ `b0c49ad` 2026-11-29 |
| — | T5.1 (any time after #5) | review | C | |
| 11 | T4.1 … T4.5, T5.2, T4.6 (UI hidden: `RUN_PLAN_UI_ENABLED = false`) | review | D | ✓ `9f07503` 2026-11-29 |
| 12 | Enable the UI (`RUN_PLAN_UI_ENABLED = true`) | **T6.1** (passed 2026-11-29, merged `43a1f7b`, [handoff/T6.1.md](handoff/T6.1.md)); **RD-01 skipped** by owner decision | D | ✓ `9bbcdf5` 2026-11-29 |

---

## Task board

Status values: `todo` · `ready` (dependencies done) · `in progress` · `review` · `done` · `blocked`.

| Task | Title | Depends on | Status | Branch | Commit | Updated |
| --- | --- | --- | --- | --- | --- | --- |
| T0.1 | DB-backed integration test harness | — | done | `impl/T0.1-integration-harness` (deleted) | `dcda3c9` | 2026-11-25 |
| T0.2 | Characterisation tests + preflight | T0.1 | done | `impl/T0.2-characterisation-preflight` (deleted) | `e99336e` | 2026-11-25 |
| T1.1 | Migration 0018 + `plans.copy_revision_tree` | T0.1 | done | `impl/T1.1-run-plans-schema` (deleted) | `e66f5b4` | 2026-11-25 |
| T1.2 | Plans module: loader, copy, fingerprint, scope guards | T1.1 | done | `impl/T1.2-plans-module` (deleted) | `64ce51f` | 2026-11-25 |
| T2.1 | Migration 0019: convert legacy runs | T1.1, T0.2, T2.2 (merge), T6.2 (merge) | done | `impl/T2.1-convert-legacy-runs` (deleted) | merged in `e1a0dee` (#6) | 2026-11-28 |
| T2.2 | Run creation/deletion with run plans | T1.2 | done | `impl/T2.2-run-creation` (deleted) | `227d3ce` | 2026-11-28 |
| T2.3 | Conversion golden comparison | T2.1 (stacked) | done | `impl/T2.3-golden-comparison` (deleted) | merged in `e1a0dee` (#6) | 2026-11-28 |
| T3.1 | Identity and binding refactor (+ run header fields) | T2.1 + T2.3 merged | done | `impl/T3.1-identity-binding` (deleted) | `32a4528`, merged `2ac8650` | 2026-11-28 |
| T3.2 | Run-plan state, revision read, discard | T3.1 merged | done | `impl/T3.2-run-plan-state` (deleted) | `56dcabd`, merged `5b2f58e` | 2026-11-28 |
| T3.3 | Apply: sessions, tracks, validation, concurrency | T3.1, T3.2 | done | `impl/T3.3-apply` (deleted) | `7615141` | 2026-11-29 |
| T3.4 | Prescription rebase, impact, dry run | T3.3 | done | `impl/T3.4-apply-route` (deleted) | `b0c49ad` | 2026-11-29 |
| T3.5 | Exercise-identity analytics fixes | T3.1 | done | `impl/T3.5-exercise-identity` (deleted) | `b04c765`, merged as `0d06c5d` | 2026-11-28 |
| T4.1 | Frontend API client, types, routes, stubs, UI flag | contract `04` | done | `impl/T4.1-frontend-api` (deleted) | `8f6fc12` | 2026-11-29 |
| T4.2 | Run Plan tab | T4.1 | done | `impl/T4.2-run-plan-tab` (deleted) | `0eb6de7`, cherry-picked onto `master` | 2026-11-29 |
| T4.3 | PlanCreator run context | T4.1 | done | `impl/T4.3-plan-creator-run-context` (deleted) | `5e25f78` | 2026-11-29 |
| T4.4 | Apply dialog | T4.1 | done | `impl/T4.4-apply-dialog` (deleted) | `522d435`, `1d8fa8f` | 2026-11-29 |
| T4.5 | Peripheral Execution updates | T4.2, T3.5 | done | `impl/T4.5-execution-updates` (deleted) | `aa8090b`, cherry-picked as `ad0eb70` | 2026-11-29 |
| T4.6 | Translations | T4.2–T4.5, T5.2 | done | `impl/T4.6-translations` (deleted) | `b27ee33` (fast-forward) | 2026-11-29 |
| T5.1 | Promotion backend (duplicate with body) | T1.2, T2.2 merged | done | `impl/T5.1-promotion-duplicate` (deleted) | `feb3cfb`, merged `8400aac` | 2026-11-28 |
| T5.2 | Promote dialog | T5.1, T4.1, T4.2 | done | `impl/T5.2-promote-dialog` (deleted) | `8320253` (fast-forward) | 2026-11-29 |
| FIX-retired-save | Refuse a prescription save for a retired exercise | T3.4 | done | `impl/FIX-retired-save` (deleted) | `3170604`, cherry-picked as `6098ee3` | 2026-11-29 |
| FIX-queue-summary | Analysis queue `last_summary` of a replaced exercise | T3.5 | done | `impl/FIX-queue-summary` (deleted) | `3e833fc`, cherry-picked as `9f07503` | 2026-11-29 |
| T6.2 | Migration 0019 rehearsal (gate for #6) | T0.2, T2.2 merged; T2.1 + T2.3 branch | done | `impl/T6.2-rehearsal` (deleted) | merged in `e1a0dee` (#6) | 2026-11-28 |
| T6.1 | Live lifecycle scenario (gate for #12) | T3.2–T3.5, T5.1 merged | done | `impl/T6.1-live-scenario` (deleted) | `43a1f7b` (fast-forward) | 2026-11-29 |

---

## Decisions log

Open questions from `README.md`. Decide before the task in the last column starts. If undecided at
that point, the agent applies the documented default and records it here.

| ID | Question (short) | Default | Decision | Date | Needed by |
| --- | --- | --- | --- | --- | --- |
| Q1 | Reject non-executable plans at run creation? | No (only Apply validates) | **Yes, reject**: 422 `plan_not_executable` with Apply's issue list (no day-count rule); library plans stay permissive. T2.2 builds `validate_executable`, T3.3 reuses it | 2026-11-25 | T2.2 |
| Q2 | Microcycle length changes out of scope for v1? | Yes | **Default** (T3.3): Apply refuses a working copy whose day count differs from the run's, 422 `run_plan_not_executable` with `day_count_changed` (`details.expected_days`/`actual_days`); T4.3 still locks the day count in the editor | 2026-11-28 | T3.3, T4.3 |
| Q3 | Rebind recoverable missed sessions? | Yes | **Default** (T3.3): rebound; status, date and adherence unchanged; "recoverable" = exactly what mobile start accepts (`startable_session_ids`) | 2026-11-28 | T3.3 |
| Q4 | Analysis prescription with changed set structure: discard or carry loads by role? | Discard and report | **Default** (T3.4): discarded and reported (`set_structure_changed`, with its loads); loads are not carried over by role | 2026-11-29 | T3.4 |
| Q5 | Demo seed `0001_execution_demo.sql` after 0019 | Guard it so it refuses to run | **Default**: guard the seed so it refuses to run once 0019 is applied; plan 6's revision 25 stays | 2026-11-25 | T2.1 |

---

## Deviations from the design

Any intentional difference between the code and docs `00`–`07`. Small local adjustments are allowed
when recorded here (one row each, details in the task's handoff file); contract changes must also
update the affected document section.

| Date | Task | Doc § | Deviation | Reason | Docs updated? |
| --- | --- | --- | --- | --- | --- |
| 2026-11-25 | T0.1 | 06 T0.1 | `snapshot_tables` is async, has an optional `where` filter and prefixes the row count; the harness only accepts a database container started by `test_db.sh` | Async harness connection; run-filtered snapshots; never touch another database | Not needed (handoff/T0.1.md) |
| 2026-11-25 | T0.2 | 06 T0.2, T2.2, T3.1; 07 T-REG | All six characterisation tests are `fixed by T2.2`; T2.2 removes every marker, T3.1 none | They edit the library plan, so run isolation alone fixes R1–R5 as written (verified with simulated isolation) | No (handoff/T0.2.md) |
| 2026-11-25 | T0.2 | 02 §4.1 | The preflight audits only runs without `run_plan_id` | 0019 converts only those; new runs must not block a deploy | No (handoff/T0.2.md) |
| 2026-11-25 | T0.2 | 06 T0.2 | Preflight verified on the 2026-11-25 dump, not 2026-11-19 | The harness restores the newest dump | Not needed |
| 2026-11-25 | T1.2 | 07 T-API-PLANS-03, 04 §2 | Library plan with runs → **409** `PlanInUseError` ("Plan N is still used by a plan run"), not 204; T2.2 turns the test into 204 | Runs reference library rows until T2.2 (new runs) and 0019 (old runs); the task asked for a 4xx instead of 500 | No (handoff/T1.2.md) |
| 2026-11-25 | T1.2 | 02 §3.1, 07 T-IMM-03 | `load_revision_rows`/`copy_revision` are module-level functions; header adds `revision_status`; `PlanRevisionNotFoundError` (404); fingerprint uses the effective `load_step_kg` and catalog ids, has `include_progression_ids`; T-IMM-03 scans all of `src/agonez_api` and lists `delete_plan_image` and the identity update; duplicate names count library plans only | Execution needs the functions without a repository; a GET→PUT of the editor must not look like an unapplied change; T5.1 compares with fresh progression ids | No (handoff/T1.2.md) |
| 2026-11-28 | T2.2 | 02 §3.2, §3.3 | `RunPlanRepository.lock_library_source` (step 1 of §3.3) + `create_run_plan(connection, *, source: Row)` instead of `source_revision_id`; `not_executable(code, issues)` beside them; the repository is built by `ExecutionRepository`, not `app.py` | Read the source once under its `FOR SHARE` lock; one error builder for creation and Apply | No (handoff/T2.2.md) |
| 2026-11-28 | T2.2 | 03 §3, 04 §2 | Issue paths: plan-level `days`, workout `days.<d>.workout_unit`, slot and set issues at the slot path; error `message` summarises the first three issues; `plan_revision_not_library` has `details {plan_revision_id, plan_id}`; unknown revision stays 404 `plan_revision_not_found` | The New Run screen shows `message` as is; the documented path prefix is what the editor maps | No (handoff/T2.2.md) |
| 2026-11-28 | T2.2 | 06 T2.2 (tests) | `live_execution_api_scenarios.py` starts its throwaway run from an executable copy of the demo plan; T1.1's `test_existing_rows_and_todays_writers_get_the_defaults` now expects run creation to write `run_plan_id` and track keys | Demo plan 6 is not executable (Q1); the old test pinned pre-T2.2 creation | No (handoff/T2.2.md) |
| 2026-11-28 | T2.1 | 07 T-API-PLANS-03, 06 T2.2 tests | T2.2's legacy-run tests run on the pre-0019 database (`before_migration`): `test_api_plans_03_…` split into the API-created half (converted template) and `test_api_plans_03_a_legacy_run_still_refuses_the_delete_before_0019`; `test_deleting_a_legacy_run_keeps_its_library_plan` marked. (The pre-T2.2 test stand-in of the first T2.1 commit was removed at the rebase.) | A run without `run_plan_id` cannot exist after 0019 | Not needed (handoff/T2.1.md) |
| 2026-11-28 | T2.1 | 06 T1.1, 07 | `test_existing_rows_and_todays_writers_get_the_defaults` and `test_run_ownership_constraints` (T1.1) run on the pre-0019 database (`before_migration` marker) | They assert the state between 0018 and 0019, which 0019 ends by design | Not needed |
| 2026-11-28 | T2.1 | 06 T2.1, 07 T-MIG | Verified on the 2026-11-28 dump (newest, records 0018) and 2026-11-25, not 2026-11-19; same 7 legacy runs and acceptance facts, no id adjusted. "Before 0019" dumps are chosen dynamically: newest dump whose migrations table lacks 0019 | The harness restores the newest dump; a converted backup committed later must not break the tests | Not needed |
| 2026-11-28 | T2.1 | 02 §4.2, §4.3 | 0019 also locks the plans/exec tables (EXCLUSIVE); the reference map records `workout_plan` and `plan_revision` rows too (not the draft copy), PK + entity CHECK; `released_at` = midnight UTC of the first microcycle start; raises if a run's revisions span two plans; verification requires every F1–F13 reference of **every** run to lie in the run's own run plan | Conceptual SQL made concrete; fail safe on unexpected data | No (handoff/T2.1.md) |
| 2026-11-25 | T1.1 | 02 §2 | `copy_revision_tree` also rejects NULL arguments and missing revisions, locks the target revision, raises with SQLSTATEs 22004/P0002/55000; map entities are `day`, `workout_unit`, `exercise_slot`, `exercise_variant`, `set_infra` (target muscles unmapped); tests copy every non-empty template revision (only one is RELEASED) | Defensive, distinguishable errors; §2 SQL is conceptual; the dump has a single RELEASED revision | Not needed (handoff/T1.1.md) |
| 2026-11-28 | T2.3 | 06 T2.3, 07 T-MIG-10 | The normaliser keeps ids: exec ids compared exactly, plan-row ids translated through the 0019 reference map; expected differences are an allow-list of path + exact change. Reads more than listed (also `exec` tables and views). The re-run after T3.1 compares with a saved baseline (`AGONEZ_GOLDEN_SAVE` / `_BASELINE`) | Dropping ids would not prove the remap; T3.1 code cannot read a database without 0019 | Not needed (handoff/T2.3.md) |
| 2026-11-28 | T3.1 | 02 §3.4 | Plan structures load every applied revision of the run plan (plus session/microcycle revisions); a retired track uses the newest applied revision that holds it. Also (not in the §3.4 table): session exercise counts count only tracks of the bound workout; `/next` of a retired exercise is `none`; `revision_changed_here` follows the event rule in the overview too; transitions keep `effective_on` = microcycle start | Retired tracks need their last revision loaded; completeness must not count removed exercises | 04 §2 traces/fallback rows refined (handoff/T3.1.md) |
| 2026-11-28 | T3.1 | 06 T2.3/T3.1, 07 T-MIG-10, T-INT-ID-08 | Golden tests convert first and capture with the current code (default: answer/stable/no writes/no retired or unapplied; `AGONEZ_GOLDEN_BASELINE` compares, `AGONEZ_GOLDEN_SAVE` saves); the negative test injects its faults after 0019. One non-additive allowed read: whole-read rule `session_not_current`. T-INT-ID-08 is a unit test | T3.1 code cannot read a database without 0019; 0019's own comparison ran at #6 | Not needed (handoff/T3.1.md) |
| 2026-11-28 | T3.5 | 02 §3.5 | Each default array is guarded by its own loads' exercise (prescribed / performed); a load point's exercise is the prescribed one, so substitutions do not split a segment; `normalize=first_exposure` indexes each segment to its own first value | Open points of §3.5; substituted runs keep their deltas | 04 §2, §6 |
| 2026-11-28 | T3.2 | 02 §3.2 | `RunPlanService` also takes the `ExecutionRepository` (reconcile before state and discard, so `GET …/run-plan` writes date-owned statuses like the other run reads); `app.py` builds its own `RunPlanRepository`; the run-header SQL fragments moved to `run_plan_repository.py` | `run_status` must agree with the overview; the new module cannot import from `execution/repository.py`, which imports it | Not needed, `04` unchanged (handoff/T3.2.md) |
| 2026-11-28 | T3.3 | 06 T3.3, 03 §6 | Plan-fallback prescriptions of rebound sessions are cleared already (`fallback_cleared`); only analysis rows and workout-prescription comments raise `NotImplementedError` (T3.4) | T-CONC-03 needs it: mobile start always starts from a prepared fallback | Not needed (handoff/T3.3.md) |
| 2026-11-28 | T3.3 | 06 T3.3/T3.4 | Dry run implemented (`force_rollback`, pre-apply state loaded before the first write, rolled-back ids `null`, `SET CONSTRAINTS ALL IMMEDIATE` at the end); T3.4 keeps invariant 8 with prescriptions | It shapes the transaction; handoff/T3.2.md asked for the pre-apply state | Not needed |
| 2026-11-28 | T3.3 | 04 §1.3, 03 §1 | Replay only for an older applied revision of the run plan (else 409); impact item shapes incl. per-workout `sessions_removed/retained`; exercises of added/removed workouts reported under `workouts`; `expected_days`/`actual_days` beside `issues`; a pending cancellation must be bound to the current revision | Contract details `04` left open; consistent with the un-cancel guard | 04 §1.3 and §2, 03 §1 |
| 2026-11-28 | T3.3 | 04 §3 rule 1 | `PlanRepository.save_draft` checks `lock_version` before `revision_no`, so an editor holding a pre-Apply draft gets 409, not 422 | The documented 409 did not hold after a renumbering | Not needed (code now matches 04) |
| 2026-11-28 | T3.3 | 02 §5, 03 §2 | `ExecutionRepository.reconcile`'s SQL moved unchanged to `run_plan_repository.reconcile_run_dates` (Apply's step 0 runs it in its transaction); new pure module `execution/run_plan_apply.py` imports mobile's `startable_session_ids` | One definition of the date transitions and of "recoverable" | Not needed |
| 2026-11-28 | T3.3 | 07 T-API-AP-01/02, T-CONC-04 | T-API-AP-01 at service level and T-API-AP-02 at model level (no route until T3.4); T-CONC-04 only for a save without an existing prescription; T-INT-AN-07 keeps its SQL re-dating (real-Apply counterpart added) | The route and the rebase are T3.4 | Not needed (handoff/T3.3.md) |
| 2026-11-29 | T3.4 | 03 §6 | A workout prescription with the athlete's workout comment is kept and rebound when no exercise prescription remains; fallback rows of a deleted session are not counted in `fallback_cleared`; a discarded item's `name` is the prescribed name (slot name, else exercise) | The comment is athlete data; nothing regenerates a deleted session's fallback; `exercise_changed` should name the old exercise | 03 §6, 04 §1.3 (handoff/T3.4.md) |
| 2026-11-29 | T3.4 | 02 §5, 03 §2 | Date transitions moved to `execution/lifecycle.py` and lock runs/sessions `ORDER BY id FOR UPDATE` first; `MobileExecutionRepository.reconcile` calls the shared function | Closes the Apply/reconcile deadlock window (handoff/T3.3.md); the mobile module cannot import `run_plan_repository` (import cycle) | Not needed |
| 2026-11-29 | T3.4 | 07 T-CONC-04, T-IMM-02 | T-CONC-04 asserts `version_conflict` only; T-IMM-02 compares the revision header without `based_on_revision_id` | `stale_basis` cannot follow from an Apply (Apply writes no performance); deleting the library plan sets r1's `based_on_revision_id` to NULL by design (0001) | Not needed (handoff/T3.4.md) |
| 2026-11-29 | T4.1 | 06 T4.1, 05 §1 | T4.1 adds the flag, the gated routes and `runPlanEditorRedirect` but renders no Run plan tab and wires no `/plans/:id` redirect; T4.2 (tab) and T4.3 (redirect) do, under the flag, and extend T-FE-FLAG-01's flag-on half | Those files are theirs (`05` §2.1, `06` T4.3); a placeholder tab needs i18n keys in 11 locales | No (handoff/T4.1.md) |
| 2026-11-29 | T4.1 | 04 §6 | Router exports `appRoutes(flag)`/`createAppRouter(history, flag)`; `RunPlanHistoryEntry.impact` is the eight-key `RunPlanImpactSummary` (type alias, assignable to `Record<string, number>`); `RunPlanImpact` spelled out; `ApiError` gains `envelope`/`errorDetails`/`detail`/`validationIssues`, plus `isApiErrorCode`/`runPlanError`; a FastAPI list `detail` becomes a joined message | Tests need both route tables; callers need typed details of both error conventions | Not needed (handoff/T4.1.md) |
| 2026-11-29 | T4.3 | 05 §4.2, 06 T4.3 | `PlanCreatorView` opens the Apply dialog through an `apply-dialog` slot (bindings = T4.4's props and events); the component is plugged in by whoever merges second. The state is re-fetched before it opens; added a refresh-failure message; "Save draft" is primary only when Apply is hidden | The dialog is T4.4's file and not on `master` yet; the dialog needs a current state | Not needed (handoff/T4.3.md) |
| 2026-11-29 | T4.3 | 05 §1, §4.1 | The redirect passes `router.hasRoute('execution-run-plan-editor')` to `runPlanEditorRedirect`; the editor wrapper also reads the run list | Route registered exactly when the flag is on, testable without a module mock; `RunPlanState` has no run name | Not needed |
| 2026-11-29 | T4.3 | 05 §4.4, §10 | Slot issues map to `…slots.<key>.variants` (missing sets: the default variant), workout issues to `….workout`, others to `days`; `WorkoutUnitEditor` also changed; success keys under `plans.runContext`, `saveFirst` left to T5.2 | No field shows a bare slot path; keeps `execution.ts` to T4.2/T4.4 | Not needed (handoff/T4.3.md) |
| 2026-11-29 | T4.2 | 05 §3 | `RunPlanDefinition` renders `PlanGlance` with a new `readonly` prop instead of its own day list (task note): classification colours, role as dot and tooltip, narrow rest-day columns | One plan-at-a-glance view; no second renderer | 05 §3 (handoff/T4.2.md) |
| 2026-11-29 | T4.2 | 05 §3, §9, §10 | "Review & apply…" and "Save as new plan…" are rendered disabled; the run bar is re-read with a new `ExecutionContext.refresh()` instead of `load()`; extra `execution.runPlan.*` keys and a plural `historyImpact`, English text in all 11 locales | The dialogs are T4.4 / T5.2; `load()` unmounts the tab and drops its message; parity test needs every locale | No (handoff/T4.2.md) |
| 2026-11-29 | FIX-retired-save | 04 §2 | Owner decision: a prescription save for a retired exercise is **refused** with 409 `not_next_session`, `current_target_session_id: null` (not accepted); DELETE unchanged | Mirrors `…/next` (`none`, `no_future_session`); the desktop editor already reloads the trace on this code | 04 §2, 07 T-INT-RX-11/12 (handoff/FIX-retired-save.md) |
| 2026-11-29 | FIX-queue-summary | 04 §2, 07 | The analysis queue's `last_summary` is `null` when the latest performance's prescribed exercise differs from the row's current one; no older performance replaces it | A replaced exercise's loads were shown under the new name; same identity rule as the load series (D9) | 04 §2, 07 T-INT-AN-08 (handoff/FIX-queue-summary.md) |
| 2026-11-29 | T6.1 | 07 §5 E2E-02, E2E-03 | E2E-02's session-1 hash leaves out the phone snapshot's setup notes (live per track by design; Apply adds the new exercise's note), the rest of the snapshot is compared path by path and no 304 is asserted; E2E-02 also removes one exercise of a kept workout (the refused retired-exercise save); E2E-03's "next session" is the next Push A exposure, started off schedule, not the next session by date | Setup notes are standing data ("not frozen at start"); the save must hit the case FIX-retired-save changed; only Push A has the replaced exercise and a load basis | Not needed (handoff/T6.1.md) |
| 2026-11-29 | #12 | 06 gate table, 07 §6b RD-01 | The UI is enabled after T6.1 alone: the owner skipped the RD-01 manual walkthrough and tests in production instead; issues found there become FIX tasks. The flag commit also updates `run-plan-flag.test.ts` (the flag-off checks pass `false` explicitly), so it is not one line | Owner decision: the walkthrough was too long and the dev server over SSH laggy; the backend gate (T6.1) and 414 web tests pass, and the flag is a frontend kill switch | No ([RD-01-checklist.md](RD-01-checklist.md) kept for reference) |
| 2026-11-28 | T6.2 | 07 §6b RB-03, RB-06 | RB-03 applied only 0019 (0018 already on the dump, as in production). RB-06 passes only with a patched copy of `live_mobile_execution_api_scenarios.py` (`handoff/T6.2-scripts/live_mobile_t62.diff`) after saving prescriptions; the unpatched script fails identically before 0019 | The script is stale (read-ahead marks sessions missed; wrong snapshot key); real runs have few saved prescriptions | Not needed (handoff/T6.2.md) |
| 2026-11-29 | T4.4 | 05 §4.2, §5, §10, 06 T4.4 | `execution.runPlan.apply.*` keys split and extended (plural counts, `…Week` variants, error and loading copy), English text in all 11 locales; extra warning about workout comments; `close` follows every outcome; a dry run answering `already_applied` counts as success. Wired in the fix round (also replaces T4.2's disabled "Review & apply…" and T4.3's unfilled slot): both screens use `apply.success`/`successPlain` (T4.3's `plans.runContext.applied`/`appliedSessions` removed); on the tab "Show in editor" opens the editor without highlighting | `05` leaves the interface open; the impact cannot report a deleted comment; one pair of success keys; the editor takes no issues from another screen | No (handoff/T4.4.md) |
| 2026-11-29 | T5.2 | 05 §7, §10, 06 T5.2 | The name field holds the default and is sent as shown (blank: omitted); success is shown inside the dialog; both entry points re-read the state first; the editor asks for a save first, shows the conflict banner for a draft saved elsewhere and allows one run dialog at a time; extra `promoteDialog` keys, English text in all 11 locales | "Send the name only if typed" (handoff/T5.1.md) would name an untouched default "<plan> copy"; the duplicate endpoint rejects no outdated state | No (handoff/T5.2.md) |
| 2026-11-29 | T4.5 | 05 §1, §2.2, §8, 06 T4.5 | The §2.2/§8 changes are behind the flag too; the run manager shows the run bar's "Run plan: …" line; New Run lists the server's issue messages (no names built from paths); the workout trace reads `load-series` as well and applies the segment rule; tests in `tests/execution-run-plan.test.ts`; new strings English in all 11 locales | Task note: gate unless `05` §8 says otherwise; the old line showed the run plan's own code; no definition of the selected revision on that page; follow-up row solved without `be/`; the flag mock needs its own file | 05 §1, §2.2 (handoff/T4.5.md) |
| 2026-11-29 | T4.6 | 05 §8, §10 | `execution.editor.planOwned` split: `planSource` always, `planOwned(Week)` (now pointing to the run plan) only while the flag is on, so with the flag off the editor note loses its Plan Creator sentence | Task note: a run executes its run plan since 0019; the Run plan tab does not exist with the flag off | 05 §8 (handoff/T4.6.md) |
| 2026-11-29 | T4.6 | 06 T4.6 | Besides the locale files: `pluralRules` for `pl`/`uk` in `src/i18n/index.ts`; `tests/i18n.test.ts` compares placeholders per plural form and requires three forms there | vue-i18n has no Slavic plural rule by default; the old check counted placeholders over the whole message | 05 §10 (handoff/T4.6.md) |

---

## Handoff notes

One file per finished task in [`handoff/`](handoff/) (`handoff/T0.1.md`, …), written by the agent from
[`handoff/TEMPLATE.md`](handoff/TEMPLATE.md). Separate files keep parallel branches free of merge
conflicts. Before starting, an agent reads the handoff files of every task its own task depends on.

Finished tasks:

- [T0.1](handoff/T0.1.md) — DB-backed integration test harness (merged 2026-11-25, `dcda3c9`).
- [T0.2](handoff/T0.2.md) — characterisation tests and 0019 preflight (merged 2026-11-25, `e99336e`;
  preflight returns zero rows on the 2026-11-25 dump).
- [T1.1](handoff/T1.1.md) — migration 0018 and `plans.copy_revision_tree` (merged 2026-11-25,
  `e66f5b4`; about 15–50 ms at start-up).
- [T1.2](handoff/T1.2.md) — plans module run-plan aware: `load_revision_rows`, `copy_revision`,
  `definition_fingerprint`, scope guards, artifact fields, T-IMM-03 allow-list (merged 2026-11-25,
  `64ce51f`).
- [T2.2](handoff/T2.2.md) — every new run owns a run plan (r1 RELEASED, r2 DRAFT);
  `validate_executable` and 422 `plan_not_executable`; deleting a run deletes its run plan; all six
  T0.2 tests pass (merged 2026-11-28, `227d3ce`).
- [T2.1](handoff/T2.1.md) — migration 0019 (legacy runs → run plans), seed guard (Q5),
  `before_migration` test marker (2026-11-28 on `impl/T2.1-convert-legacy-runs`, rebased on
  `e79fc1d`; migration reviewed, merged in #6; 0.35–0.43 s at start-up on the 2026-11-28 dump).
- [T2.3](handoff/T2.3.md) — golden comparison of all Execution and mobile reads across 0019
  (`golden.py`, T-MIG-10; 2026-11-28 on `impl/T2.3-golden-comparison`, stacked on T2.1, **not
  merged**).
- [T3.1](handoff/T3.1.md) — lineage identity and revision binding in every Execution and mobile
  read/write path, run header `source_plan`/`current_revision`/`has_unapplied_changes`, `retired`
  flags, `session_not_current`; golden re-run against a pre-T3.1 baseline (2026-11-28 on
  merged `2ac8650`).
- [T6.2](handoff/T6.2.md) — migration 0019 rehearsal: RB-01…RB-08 pass on the 2026-11-28 15:10
  dump (0019 ≈ 0.4 s with fsync; rollback to `e79fc1d` rehearsed; deploy steps for #6), 2026-11-28
  merged in #6 (`e1a0dee`).
- [T5.1](handoff/T5.1.md) — promotion backend: duplicate takes `{name?, source_revision_id?}`,
  a duplicated run plan records `source_plan_id` (2026-11-28 on `impl/T5.1-promotion-duplicate`,
  `feb3cfb`, merged `8400aac`).
- [T3.5](handoff/T3.5.md) — load defaults and load-series summaries stay within one core exercise,
  load points carry `exercise_id`/`exercise_name`, the timeline prefers a non-cancelled session;
  T-INT-AN-01…07 (2026-11-28, merged in #8 as `0d06c5d`).
- [T3.2](handoff/T3.2.md) — run-plan state, revision read and discard (`GET …/run-plan`,
  `GET …/run-plan/revisions/{id}`, `POST …/run-plan/discard`; 2026-11-28 on
  `56dcabd`, merged in #8).
- [T3.3](handoff/T3.3.md) — Apply service (`RunPlanService.apply`, no route until T3.4): release
  the working copy, tracks by lineage, session rebind/delete/retain/create, microcycles, event,
  dry run, plan-fallback clearing; un-cancel guard `session_workout_removed`; stale editors get 409
  (2026-11-28 on `impl/T3.3-apply`, merged `7615141`).
- [T3.4](handoff/T3.4.md) — prescription rebase/discard (`03` §6), impact `prescriptions`, dry run
  with invariant 8, `POST …/run-plan/apply` (route live), id-ordered locking of the date
  transitions (`execution/lifecycle.py`); T-INT-RX-01…10, T-MOB-01…05, T-IMM-01/02, T-API-AP-01/02
  over HTTP, T-CONC-04 second half (2026-11-29, merged `b0c49ad`).
- [T4.1](handoff/T4.1.md) — run-plan API client (`executionApi.runPlan/runPlanRevision/applyRunPlan/
  discardRunPlan`, `plansApi.duplicate(id, body?)`), `04` §6 types, both error conventions on
  `ApiError`, `RUN_PLAN_UI_ENABLED = false` with gated routes and stub views, fixtures
  `tests/fixtures/run-plan.ts`; T-FE-API-01…03, T-FE-FLAG-01 (2026-11-29 on
  merged `8f6fc12`).
- [FIX-500s](handoff/FIX-500s.md) — the two pre-existing Execution 500s (former follow-ups):
  run overview after a mobile-added exercise (`latest_exposure` leaves untracked exercises out,
  as every other desktop read; contract unchanged) and the PWA prescription save with
  `load_kg: null` (`%s::numeric`); `tests/integration/test_execution_500s.py` (2026-11-29 on
  `fix/execution-500s`, commit `fix(be): two execution 500s (mobile-added exercise, null load)`,
  merged 2026-11-29; no migration).
- [T4.3](handoff/T4.3.md) — PlanCreator run context: run-plan editor, ownership banner, locked day
  structure, Save draft / Apply to run, server-issue highlighting, `/plans/:id` redirect;
  T-FE-ED-01…09 (2026-11-29, merged `5e25f78`; Apply dialog
  plugged in by T4.4).
- [T4.2](handoff/T4.2.md) — Run plan tab and dot (hidden by the flag), `ExecutionRunPlanView`,
  definition (read-only `PlanGlance`), history, revision drawer, discard, ended runs; T-FE-RP-01…07
  (2026-11-29, merged).
- [T4.4](handoff/T4.4.md) — `RunPlanApplyDialog.vue` (dry run, impact, confirm, every `05` §5
  error branch), opened by the Run plan tab's "Review & apply…" and the editor's "Apply to run…";
  T-FE-AP-01…08 (2026-11-29, merged `1d8fa8f`).
- [T5.2](handoff/T5.2.md) — `RunPlanPromoteDialog.vue` ("Save as new plan…") in the Run plan tab and
  the run-plan editor; T-FE-PR-01…04 (2026-11-29, merged `8320253`).
- [T4.5](handoff/T4.5.md) — peripheral Execution screens behind the flag: run bar and run manager
  name the run plan and its source, New Run copy notice and `plan_not_executable` list, "Removed from
  plan" chips, "Run plan modified" links, un-cancel message, load histories split by exercise
  (incl. the workout trace); T-FE-EX-01…06 (2026-11-29, merged `ad0eb70`).
- [FIX-retired-save](handoff/FIX-retired-save.md) — a prescription save for a retired exercise is
  refused (409 `not_next_session`); the retired rule is `RunBundle.is_retired`; T-INT-RX-11/12
  (2026-11-29, merged `6098ee3`; no migration).
- [T4.6](handoff/T4.6.md) — run-plan strings translated in the 10 non-English locales, `pl`/`uk`
  plural rules, prescription editor note points to the run plan (flag on only) (2026-11-29,
  merged `b27ee33`).
- [FIX-queue-summary](handoff/FIX-queue-summary.md) — the analysis queue shows no last summary
  across an exercise change; the rule is `RunBundle.prescription_of`, shared with the load series;
  T-INT-AN-08 (2026-11-29, merged `9f07503`; no migration).
- [T6.1](handoff/T6.1.md) — live run-plan lifecycle scenario `be/tests/live_run_plan_scenarios.py`
  (E2E-01…06 over HTTP, guard `RUN_PLAN_ALLOW_DESTRUCTIVE_TEST=1` + 127.0.0.1:18161–18169), fixed
  `live_mobile_execution_api_scenarios.py`, gate helpers `handoff/T6.1-scripts/`; **gate passed**
  twice on fresh restores of the 2026-11-29 dump (2026-11-29, merged `43a1f7b`; tests and docs
  only).

## Where things are recorded

Nothing lives only in a chat. Whoever learns something that changes what a later agent must do
writes it down here or in the design, in the same commit:

| What | Where |
| --- | --- |
| Progress, order, "start X only after Y" | "Next up", the task board and the merge-order table in this file; 06 if a task's dependencies change |
| A decision on an open question | Decisions log in this file (and the affected doc section) |
| Code that intentionally differs from the design | Deviations table in this file; the affected doc section if a contract changes |
| Instructions for one specific later task | `AGENT_PROMPTS.md` §4 task notes, or "Next up" notes |
| What a finished task built, how to use it, pitfalls | `handoff/<task>.md` |

## Merge rules

- One task = one short-lived branch `impl/<task>-<slug>` in its own worktree = one commit (or a few)
  = one review.
- After review (and the gate, if the merge-order table lists one): rebase the branch onto `master`, run
  the suites again, then fast-forward `master` in `/home/agonez` (`git merge --ff-only impl/…`, with a
  clean working tree there) and push. Then delete the task branch and its worktree.
- Merge strictly in the merge-order table's order; parallel work waits for its turn.
- A migration file is immutable once it is on `master` (it may be deployed at any moment); fix it with
  a new migration.
- Two parallel branches may both edit the task board above. Adjacent table rows conflict in git:
  resolve by keeping both rows' updates.
- Docs-only changes (this folder) are safe on `master` at any time: `redeploy.sh` builds only `be/` and
  `web-fe/`.

---

## Environment facts (verified 2026-11-22)

- **Production runs on this machine.** PostgreSQL container `agonez-db` (host port from `MINA`) and the
  API container `be-atlas-api-1`. `./redeploy.sh` builds from the working tree of `/home/agonez`, and
  the API applies pending migrations at start-up. Agents never deploy, never run migrations against
  production and never write to it.
- **Migrations are immutable once applied** (`migrations/runner.py` refuses changed checksums). Treat a
  migration as immutable as soon as it is on `master`.
- **Agents work in git worktrees, not in `/home/agonez`** (switching branches there changes what a deploy
  would build).
  - Backend in a worktree: `cd <worktree>/be && /home/agonez/be/.venv/bin/python -m pytest`. pytest's
    `pythonpath = ["src"]` puts the worktree code ahead of the editable install, which points at
    `/home/agonez/be/src`. Lint: `/home/agonez/be/.venv/bin/ruff check .`, types:
    `/home/agonez/be/.venv/bin/mypy src`.
  - Frontend in a worktree: run `npm ci` in `<worktree>/web-fe` first (`node_modules` is not shared).
- Baseline suites (2026-11-29, after T4.6 + FIX-queue-summary, dump `agonez_db_backup_2026-11-28.sql`): backend
  226 passed, 197 skipped (the integration tests, without the URL); `pytest -m integration` 196 passed,
  1 skipped (T1.1's rollback test: the newest dump already records 0018), no xfails, about 3.5 min.
  Golden against a saved baseline (handoff/T2.3.md, T3.1.md, T3.5.md): 2 passed. Web 414 passed
  (36 files, none skipped) after T4.6. `ruff`, `mypy src`, `npm run lint` and `npm run typecheck` are green.
- On the T4.6 branch (2026-11-29, on `96bdd36`): web 414 passed (36 files, none skipped), `npm run
  lint` and `npm run typecheck` green.
- Pre-existing defects found by T6.2 (outside this feature): `live_mobile_execution_api_scenarios.py`
  was out of date; fixed in T6.1 (on real data run it with `MOBILE_TEST_PREPARE_PRESCRIPTIONS=1`,
  handoff/T6.1.md). The run-overview 500 after a mobile-added exercise is fixed by FIX-500s
  (handoff/FIX-500s.md).
- On the T6.1 branch (2026-11-29, on `76eff98`, tests and docs only): backend 226 passed,
  197 skipped; `ruff`, `mypy src` green. Live gate (`handoff/T6.1-scripts/gate.sh`, container
  `agonez-it-t61`, API on 127.0.0.1:18161): two rounds, each about 30 s, all green.
- Review of T6.1 (2026-11-29, on `43a1f7b`): a third gate round on a fresh restore, all green
  (31 s); the scenario against `96bdd36` (before FIX-queue-summary) fails at "queue summary of
  the replaced exercise", as it should. On `master` after the merge: backend 226 passed,
  197 skipped; `ruff`, `mypy` (also on both live scripts) green.
- Library plan 6 (the demo plan "5x week, Push-Pull-Legs…", run 1 "Execution Demo"; revisions 6
  and RELEASED 25) has 5 DEFAULT variants without sets, so it is not executable: from T2.2 on, new
  runs cannot be started from it (run 1 keeps working). Every other library revision (plans 10, 14,
  15, 17, 18, 19, 20, 26) is executable (checked on the 2026-11-28 dump by the agent and in review).
- Since T2.2, each new run's header and the Run manager show the run plan's own code (a new
  `P0xx`, same name) until T3.1/T4.5 (T4.5 replaces it with names only while the UI flag is on); each
  run plan uses a plan id, so new My Plans codes skip numbers.
- Production runs migration 0018 (applied 2026-11-25 21:42 UTC, verified read-only). The newest
  committed dump, `agonez_db_backup_2026-11-28.sql`, records 0018 (so T1.1's rollback test skips
  on it) and still holds the 7 legacy runs.
- On the T2.1 branch (2026-11-28, rebased on `e79fc1d`): backend 189 passed, 67 skipped;
  `pytest -m integration` 66 passed, 1 skipped (67 passed on the 2026-11-25 dump).
- On the T2.3 branch (2026-11-28): backend 189 passed, 69 skipped; `pytest -m integration`
  68 passed, 1 skipped in about 3 min (the golden test takes about 2.5 min of it).
- On the T6.2 branch (2026-11-28, docs only on top of T2.3): backend 189 passed, 69 skipped;
  `pytest -m integration` 68 passed, 1 skipped in 189 s; `ruff`, `mypy src` green.
- On the T5.1 branch (2026-11-28, on `7678784`): backend 199 passed, 83 skipped;
  `pytest -m integration` 82 passed, 1 skipped in 201 s; `ruff`, `mypy src` green.
- The demo seed `migrations/seeds/0001_execution_demo.sql` has not run on the current schema since
  0009 (`client_uuid`); since T2.1 it also refuses to run once 0019 is recorded.
- Integration tests: `eval "$(scripts/test_db.sh)"`, `pytest -m integration`, `scripts/test_db.sh stop`
  (from `be/`; details in `be/README.md`).
- `psql` is not installed on the host. Integration tests restore the newest `agonez_db_backup_*.sql`
  through `psql` inside a disposable `postgres:15` container (T0.1). The dump's owner role is
  `kartezjusz`; it already records migrations up to 0017.
- Docker is available to agents.
