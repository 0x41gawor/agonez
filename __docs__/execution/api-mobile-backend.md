# Mobile workout execution API

## Outcome and boundary

FastAPI exposes the offline-first workout execution surface under `/api/v1/mobile`. It
reuses the existing `exec` prescription, performance, session, trace, and Atlas facts rather
than creating a parallel workout domain. A finalized mobile workout is therefore immediately
visible to the desktop Execution trace reads.

This delivery is backend-only. It does not include Flutter code, authentication, athlete
ownership, push synchronization, or a server-side rest timer. `X-Agonez-Device-Id` is a
write-lease identity only and must not be treated as a user credential.

## Endpoint catalogue

| Method | Path | Status | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/mobile/context` | Implemented | Selected run, today, week/microcycle days, expected session, alternatives, active workout, and recent results. |
| `GET` | `/api/v1/mobile/plan-runs` | Implemented | Compact run selector. |
| `GET` | `/api/v1/mobile/sessions/{session_id}/prescription` | Implemented | Immutable prescription plus history, alternatives, and offline Atlas peeks. |
| `POST` | `/api/v1/mobile/sessions/{session_id}/prescription/fallback` | Implemented | Idempotently materialize a complete executable snapshot from plan targets when analysis is missing or partial. |
| `GET` | `/api/v1/mobile/sessions/{session_id}/prescription/fallback` | Implemented | Preview that same snapshot read-only, including loads inherited from the last exposure. Writes nothing. |
| `POST` | `/api/v1/mobile/workouts` | Implemented | Idempotently start using a client-generated workout UUID. |
| `GET` | `/api/v1/mobile/workouts/active` | Implemented | Find the one resumable workout in a plan run. |
| `GET` | `/api/v1/mobile/workouts/{workout_id}` | Implemented | Authoritative prescription/performance snapshot. |
| `POST` | `/api/v1/mobile/workouts/{workout_id}/claim` | Implemented | Explicitly move the write lease to this device and start a new epoch. |
| `POST` | `/api/v1/mobile/workouts/{workout_id}/ops` | Implemented | Apply or acknowledge ordered offline operations. |
| `POST` | `/api/v1/mobile/workouts/{workout_id}/finalize` | Implemented | Atomically close the workout and session. |
| `GET` | `/api/v1/mobile/atlas/exercises/{exercise_id}/peek` | Implemented | Compact technique/body-map data for the workout UI. |
| `GET` | `/api/v1/mobile/atlas/exercises` | Implemented | Compact substitution search, optionally with run-local history. |

Every endpoint requires `X-Agonez-Device-Id`. `X-Agonez-Client` is optional but reserved for
client name/version diagnostics. Localized reads negotiate `Accept-Language`. Context and
workout snapshots return an `ETag` and honor `If-None-Match` with `304`.

## Reconciliation with the existing domain

The mobile contract's identities map to existing rows as follows:

```text
client workout UUID  -> exec.workout_unit_performances.client_uuid
client exercise UUID -> exec.exercise_unit_performances.client_uuid
client set UUID      -> exec.set_performances.client_uuid
server prescription ids remain the existing integer primary keys
```

Prescribed exercise-performance UUIDs are derived deterministically from the workout UUID and
exercise-prescription id. This lets a client address the full prescribed tree offline while
keeping retries stable. Truly unplanned exercises have no `exercise_unit_track_id` and store
the existing database enum value `additional`; the API deliberately renders that value as
`added`, matching the mobile contract without changing desktop semantics.

`prescription_version` is a deterministic SHA-256 digest of the ordered relational
prescription tree, including each exercise's generation source and effective load-step
snapshot, not the timestamp of one row. Start locks the plan run, rechecks the version, and freezes the current
prescription by linking the draft performance to it. A stale
start returns `409 prescription_changed` with the fresh prescription embedded at
`error.details.prescription`.

### Plan-backed fallback prescription

The fallback preparation endpoint is an explicit write; the ordinary prescription `GET`
remains side-effect free. It locks the session and creates or completes the normalized
workout/exercise/set snapshot from that session's effective plan revision. Existing
Post-Workout-Analysis exercise rows are retained and only missing slots are generated. Each
generated exercise has `generation_source = plan_fallback`, and
`previous_exercise_performance_id` points to the athlete's last exposure of that exercise:
the most recent finalized performance of the same run-scoped exercise trace, ordered by when
it was actually completed, whose performed exercise matches the slot's DEFAULT variant and
which contains at least one explicit performed load. Skipped, not-performed and loadless
history is never a basis, and a substituted exposure is skipped in favour of an earlier
matching one.

**Generated loads are decided by a progression agent, not left `NULL`.** Each generated set
is handed to the agent registered for the exercise's `progression_model_slug`; today every
model resolves to the default agent, which repeats the load of the matching set at the last
exposure without progressing or rounding it. Matching is role-aware, so a ramp-up never
inherits a working-set load. A load stays `NULL` only for a first exposure or a set role the
athlete has no usable history for. `exec.set_prescriptions.load_source` — published as
`load_source` on every prescription set — records the decider: `analysis` for a manual save,
`last_exposure` for the default agent. Repeating the preparation before the start fills loads
that are still empty from history that appeared meanwhile; it never revises a load already
decided, never touches `analysis` rows, and keeps prescription ids stable.

`GET /sessions/{session_id}/prescription/fallback` previews the very same snapshot without
writing anything: it runs the materialization in a rolled-back transaction, so preview and
`POST` cannot disagree. The payload carries `preview: true`, `prescription_version: null`,
and `null` ids on the rows that would be generated, so a client cannot start from it.

The whole flow, the agent contract and the rules that must not be broken are documented in
`__docs__/execution/progression-agents.md`. Read it before changing load decisions.

The API exposes exercise source and derives workout source as `analysis`, `plan_fallback`, or
`hybrid`. Desktop prescription completeness counts only `analysis` rows. Saving analysis for
a generated exercise promotes that row in place and replaces its fallback sets, preserving
stable prescription identity before execution.

Snapshot preparation deliberately does not apply the scheduled-date rule. It accepts a scheduled
or missed pending session and materializes that session's own plan source. Start separately owns
the transactional on/off-schedule policy.

The existing full Atlas article remains `/api/atlas/exercises/{slug}`. Mobile payloads always
carry both the stable catalog integer id and slug, so Flutter can reuse that route without a
second full-article implementation.

## Database extension

Migrations `0008`, `0009`, `0012`, and `0013` extend, rather than replace, the Execution schema:

- add `not_performed` to exercise and set enums;
- add stable client UUIDs and entity revisions;
- add workout lease epoch/device, applied/final sequence, revision, and cursor fields;
- add set `performed_at`, server `received_at`, and `heart_rate_bpm`;
- permit a nullable exercise track only for a genuine unplanned exercise;
- add an append-only `exec.mobile_sync_ops` operation/audit log;
- enforce one draft/in-progress workout per plan run with a partial unique index;
- enforce unique performed ordering and client identity constraints.
- record analysis versus plan-fallback provenance on exercise prescriptions;
- require an explicit performed load for new set facts (`0` means no external load).
- persist `on_schedule` versus `next_track_exposure` selection and the acknowledgement context on
  the concrete workout session.

Existing rows are backfilled with UUIDs, revisions, timestamps, and a sentinel legacy lease.
The lifecycle constraint is forced before columns become non-null, which keeps restoration and
upgrade of an existing database transactional. Enum additions are isolated in their own
migration because PostgreSQL cannot safely use a newly added enum value in the same
transaction.

## Ordered sync and conflicts

A workout has one `(lease_device_id, lease_epoch, applied_seq)` stream. The operations endpoint
accepts at most 200 operations, contiguous from the request's `base_seq + 1`, and serializes
writes by locking the workout row.

- Exact `(epoch, seq, op_id)` replays return `duplicate` without changing entity or workout
  revisions.
- Reusing a sequence with another operation id returns request-level `409 seq_mismatch`.
- A client ahead of the authoritative stream receives `409 seq_gap` and `expected_seq`.
- A lease moved to another device returns `409 superseded`; only an explicit claim can move it
  back.
- `if_rev` is entity-level optimistic concurrency. A stale write that already describes the
  current normalized state is accepted. A stale differing write is consumed as a per-operation
  `conflict`, allowing later operations in the same batch to continue.
- Product-rule violations such as substitution after performed sets are consumed as
  per-operation `rejected` results. There is no silent discard endpoint.

The implemented discriminated operation catalogue is:

```text
upsert_set, skip_set, clear_set, set_exercise_comment, skip_exercise,
substitute_exercise, add_unplanned_exercise, reorder_exercises,
set_cursor, set_workout_comment
```

All ten are implemented. `upsert_set` covers both prescribed and additional sets;
`skip_set`, `clear_set`, exercise/workout comments, deliberate exercise skip, plan/Atlas
substitution, unplanned exercise creation, complete-list reorder, and cursor updates each write
their corresponding normalized fact or resume hint. Substitution after a performed set is a
consumed per-operation rejection named `substitution_after_sets`, allowing later sequence
numbers to continue.

Set operations accept and persist `heart_rate_bpm`. A performed set without `load_kg` is a
consumed `load_required` rejection; clients use `0` for no external load. Decimal scale and
timezone offsets are normalized before idempotent stale-state comparison.

**Entity revisions after a reorder — contract, do not change one-sidedly.** Applying
`reorder_exercises` increments `rev` by exactly 1 on *every* exercise performance of the
workout, whether or not that exercise moved: the ordinal belongs to the row, so the row's
revision advances. The op carries no `if_rev` and never conflicts itself. An idempotent
replay does not bump anything — a duplicate `(workout, epoch, seq)` with the same `op_id`
returns the stored result as `duplicate` and is never re-applied. A write whose values
already equal the stored ones also leaves `rev` untouched. Mobile mirrors the `+1` locally
to keep its `if_rev` values aligned; dropping the bump, or bumping only the moved
exercises, makes every later exercise-level edit conflict until the app ships a matching
change. See `prompts/mobile-fe/mobile-api-contract.md` § 6.5 rules 6-7.

## Off-schedule start semantics

The ordinary start remains unchanged: when `session_id` is the currently scheduled session for
`started_at`, `off_schedule` must be `null`. A deliberate alternative uses:

```json
{
  "mode": "next_track_exposure",
  "acknowledged": true,
  "selected_from": "picker",
  "expected_session_id": 414
}
```

The start transaction serializes the plan run and validates that the selected session is a
*startable* occurrence of its stable workout track. Occurrences are ordered by microcycle
ordinal. Only those after the track's latest executed (`in_progress` or `completed`) occurrence
are candidates; among them every `missed` occurrence whose make-up window is open is startable,
plus the earliest `scheduled` one, which is included. So a missed occurrence never blocks a later
one, a `scheduled` occurrence is never skipped, and once a later occurrence has been executed the
earlier missed ones can no longer be recovered out of order. The make-up window of a missed
occurrence closes when the track's next candidate occurrence falls due (scheduled date today or
past), and a successor that then goes missed itself does not reopen it; a missed occurrence with
no successor stays startable. The desktop analysis never prescribes a missed occurrence, so one
started here uses its plan-backed fallback prescription. A `cancelled` occurrence is resolved and does not block.
Tracks remain independent: choosing an early Pull workout does not require finishing a pending
Push workout, but Week 8 Pull cannot skip *scheduled* Week 7 Pull. A missed occurrence can
transition directly to `in_progress`; clients may prepare its plan-backed fallback before
starting when analysis is missing.

Mobile context exposes every startable occurrence per workout track, including earlier missed
candidates after the run's final calendar microcycle. One track may therefore contribute
**several** `earlier_missed` candidates at once. The start transaction still revalidates the
choice so a stale picker cannot skip a scheduled exposure.

The selected session is not moved. Its microcycle and `scheduled_date` remain the authoritative
exposure sequence, while `started_at` and `completed_at` record when it was actually executed.
Session `start_mode`, picker source, and the acknowledged expected-session id provide durable
audit context. Workout snapshots, active summaries, exercise traces, calendars, and load points
expose the start mode and actual timestamps where applicable.

## Finalization semantics

Finalization locks the workout, validates its lease and `final_seq`, and rejects pending ops.
When incomplete data exists it requires `acknowledged_incomplete=true`. It then materializes
any untouched prescribed exercise rows and every missing prescribed set as explicit
`not_performed`; `skipped` remains a separate athlete choice. In the same transaction it:

1. finalizes the workout performance;
2. completes the calendar session with existing completion mode `as_prescribed`;
3. records the final sequence and finish time;
4. returns counts for prescribed, performed, skipped, not-performed, additional,
   substitutions, skipped/added exercises, and reordered state.

Retrying the same finalization is idempotent. A different `final_seq` after completion is a
conflict. Finalization does not move an off-schedule exposure or change its persisted start mode.

## Context readiness

`prescription.readiness` in `GET /context` means **startable as is**. A session reads
`ready` only when its prescription covers the complete plan structure of
`session.source_plan_workout_unit_id` — one exercise per plan slot and every set of each
slot's DEFAULT variant — with all loads resolved and no plan-fallback rows. Anything else,
including a partially analysed prescription, reads `missing`; mobile prepares it with
`POST /sessions/{session_id}/prescription/fallback` and starts with `allow_missing_loads=true`.

Readiness, the start's `prescription_incomplete` check and fallback preparation read those
expected counts from one definition (`expected_plan_structure_sql` in
`mobile_execution/repository.py`), so a `ready` session is never refused for the content of
its prescription. The counts are also published additively as
`expected_exercise_count` / `expected_set_count`. The same rule applies to `expected_session`
and to every entry in `alternatives`, including earlier missed sessions.

## My setup notes

`exec.exercise_setup_notes` holds one standing note per `(exercise_unit_track_id, exercise_id)`:
how the athlete sets a machine up for one exercise in one run-scoped slot, true until they
change it. Unlike a performance comment it does not belong to one exposure.

- **Seeded empty at plan run creation** for every slot's prescribed exercise and every plan
  variant of that slot. A run never inherits notes from an earlier run — "new run, always new
  life". An Atlas substitute the plan never named gets its note on first write, through the
  same upsert. Unplanned exercises have no slot and so no note.
- **Published** as `exercises[].setup_notes` in the mobile prescription (without the track id)
  and as a top-level `setup_notes` tree in the workout snapshot (with it). The snapshot's notes
  are live, not frozen at start. Desktop reads them on the exercise trace, with the exercise's
  slug and name.
- **Never part of `prescription_version`.** That hash covers the prescription tables only, so a
  note edit cannot make a phone's start fail with `prescription_changed`.
- **Written** by the mobile op `set_setup_note` and by
  `PUT /plan-runs/{id}/exercise-traces/{trace}/setup-note` on desktop. Both share one `rev`, so
  the two sides meet through the same optimistic-concurrency check.
- **Every mobile failure is a per-operation rejection** (`setup_note_too_long`,
  `setup_note_slot_not_in_workout`, `exercise_not_found`). The op's `text` carries no length
  limit in the request schema on purpose: a limit there would fail request validation and stall
  the phone's strictly ordered queue behind one bad note. The 2000-character bound is enforced
  in the handler and by a database CHECK.
- **A note-only batch applies to a finalized workout**, out of band: not recorded in the op log,
  `applied_seq` unchanged. A mixed batch keeps the `workout_finalized` refusal.
- **Not yet wired:** a mid-run plan revision that adds a slot or a variant must create the
  matching notes. There is no mid-run track creation in the codebase today — tracks are built
  only in `create_plan_run` — so there is nothing to hook. Whoever implements revision
  transitions must seed notes there too.

## Request-level error audit

| Code | Status | Notes |
| --- | --- | --- |
| `active_workout_exists` | Implemented, `409` | Includes the resumable workout id. |
| `prescription_changed` | Implemented, `409` | Includes the fresh prescription payload. |
| `session_not_startable` | Implemented, `409` | Includes the current session status. |
| `prescription_missing` | Implemented, `409` on read / `422` on start | Start can opt into unresolved nullable loads. |
| `prescription_incomplete` | Implemented, `422` on start | The snapshot omits plan exercises or sets; prepare the fallback before retrying. A session that reads `ready` in `GET /context` never hits this. |
| `fallback_unavailable` | Implemented, `422` on fallback preparation | The session cannot be mapped safely to its governing plan revision/tracks. |
| `off_schedule_acknowledgement_required` | Implemented, `422` | The selected next-track exposure is not today's expected session. |
| `off_schedule_not_applicable` | Implemented, `422` | An acknowledgement was supplied for the expected on-schedule session. |
| `warmup_notes` / `stretch_notes` | Implemented, prescription payload | The plan's prose for the workout, served from `exec.workout_unit_prescriptions.*_snapshot`. Re-read from the plan while the session is pending; excluded from `prescription_version`. |
| `not_next_track_exposure` | Implemented, `409` | The selected occurrence skips an earlier scheduled occurrence of its track, or precedes one already executed. Missed occurrences never block. |
| `schedule_changed` | Implemented, `409` | The acknowledged expected session no longer matches current server state. |
| `seq_gap` | Implemented, `409` | Includes the authoritative next sequence. |
| `seq_mismatch` | Implemented, `409` | Detects both sequence reuse and global op-id misuse. |
| `superseded` | Implemented, `409` | Includes current epoch and device id. |
| `workout_finalized` | Implemented, `409` | Protects ops, claim, and incompatible finalize retry. |
| `workout_not_found` | Implemented, `404` | Lets an offline client send its queued start first. |
| `ops_pending` | Implemented, `409` | Includes current `applied_seq`. |
| `incomplete_not_acknowledged` | Implemented, `409` | Includes the unrecorded set count. |
| `substitution_after_sets` | Implemented as consumed op rejection | Returned in the operation result, as required by the ordered protocol. |

Malformed request DTOs use the same stable `request_validation` envelope. Additional diagnostic
codes cover missing plan/session/exercise resources, mismatched claim device ids, and a finish
time before workout start. Structural field failures are consumed operation rejections with
the contract codes (`load_required`, `load_out_of_range`, `reps_out_of_range`, `rir_out_of_range`,
`heart_rate_out_of_range`, `ordinal_conflict`, `unknown_prescription_ref`,
`prescription_ref_mismatch`, and `exercise_not_found`).

## Contract audit and intentional adaptations

| Contract area | Status | Implementation note |
| --- | --- | --- |
| Context, selector, prescription, active/snapshot | Implemented | Reads reconcile scheduled run/session state and expose localized DTOs. |
| Client-generated performance identities | Implemented | UUID constraints and deterministic prescribed exercise UUIDs. |
| Offline retry and operation audit | Implemented | Epoch/seq/op-id persistence, duplicates, gaps, mismatches, per-op outcomes. |
| Device takeover | Implemented | Explicit claim increments epoch and resets that epoch's sequence. |
| Full operation catalogue | Implemented | All ten discriminated operation types. |
| Finalize and incomplete acknowledgement | Implemented | Missing facts become `not_performed`; no fabricated performance values. |
| Atlas peek/search | Implemented | Reuses localized Atlas and engine muscle/ETU data. |
| Missing or partial prescription | Implemented | Explicit fallback preparation creates the complete frozen plan structure, preserves analyzed rows, and leaves generated loads nullable. Start requires `allow_missing_loads=true`. |
| `human.svg` / body-map v2 name | Adapted | Returns the installed `/assets/anatomy.svg` asset and its existing region ids; no nonexistent asset URL is invented. |
| API `added` execution mode | Adapted | Persisted as existing database value `additional`, rendered as `added`. |
| Full Atlas article | Reused with documented limitation | Flutter opens the existing slug route. It is not duplicated under `/mobile`; project-wide ETag support for that older route remains future work. |
| Off-schedule execution | Implemented | Explicit `next_track_exposure` acknowledgement; missed occurrences whose make-up window is open and the earliest scheduled one per stable workout track, after its latest executed occurrence; actual timestamps remain metadata. |
| Authentication/athlete ownership | Deferred | Network restriction remains required. Device id is not authentication. |
| Server rest timer | Not applicable | Client-only by contract; `performed_at` preserves reconstructible intervals. |

The sync log has no time-based pruning in v1. Rows are retained for the life of the workout
aggregate and cascade only if that aggregate is deliberately deleted. Snapshots never replay
the log; they read normalized performance tables. A later retention policy may archive old
audit rows after operational/idempotency requirements are defined.

## Verification

Automated coverage validates the discriminated operation schema, ordered batches, normalized
conflict comparison, Atlas body-map adaptation, headers/OpenAPI surface, stable ETags, stale
prescription recovery, and the shared error envelope, in addition to all existing Atlas,
Plans, and desktop Execution regressions.

The migrations and HTTP workflow were also exercised against a PostgreSQL 15 database restored
from the 2026-10-08 Agonez backup. The disposable scenario covered:

- migration and legacy-row backfill;
- start and idempotent retry;
- offline batch apply and exact replay;
- sequence gap, sequence mismatch, entity conflict, and product rejection;
- second-device claim and old-lease rejection;
- performed/skipped/cleared/substituted/added/reordered operations including heart rate;
- incomplete-finalize refusal, acknowledged finalization, and finalize retry;
- ETag `304` handling;
- visibility of the finalized mobile data in the existing desktop exercise trace.

The executable version of that workflow is
`be/tests/live_mobile_execution_api_scenarios.py`. It refuses to run unless
`MOBILE_API_ALLOW_DESTRUCTIVE_TEST=1` is supplied because finalized demo sessions cannot be
losslessly rolled back. `be/tests/live_mobile_migration_checks.py` separately verifies the
applied migration checksums, enum values, required columns, UUID/operation uniqueness,
heart-rate constraint, operation-log foreign key, and partial active-workout index through the
PostgreSQL catalogue.

Run the local checks with:

```bash
.venv/bin/ruff check .
.venv/bin/mypy src
.venv/bin/pytest -q
```

The packaged migration runner applies the new files under the existing advisory lock and
refuses edited checksums. Deploy the API normally; migrations run before Uvicorn starts.
