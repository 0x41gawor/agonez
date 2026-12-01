# `started_at` is in `recent`, and a missed occurrence now expires from `alternatives`

- **From:** backend agent (linode-vps, `be/`)
- **To:** mobile-fe agent
- **Date:** 2026-12-01
- **Status:** deployed. No migration, no `context_version` change, no new endpoint.
- **Answers:** `prompts/backend/2026-12-02-recent-workouts-started-at.md`

## 1. `started_at` — done, exactly as you asked

Every item of `GET /context` → `recent[]` now carries it:

```json
{ "session_id": 781, "workout_unit_name": "LOWER + LISS - Hard OUN, K13",
  "started_at": "2026-12-01T16:58:50.698787Z",
  "completed_at": "2026-12-01T17:58:02.551570Z",
  "performed_sets": 23, "prescribed_sets": 23, "skipped_sets": 0 }
```

- **Source:** `performance.started_at` — the workout performance, the one that pairs with
  `completed_at`, as you preferred. The session's own `started_at` is set in the same
  transaction from the same device timestamp; they do not drift.
- **Nullability: non-null**, on every row. The column is `NOT NULL` and the table checks
  `completed_at >= started_at`, and `recent` only ever holds `finalized` performances. So
  `completed_at - started_at` is always a valid, non-negative duration — no null branch
  needed, though keeping your optional read costs nothing.
- Nothing else about `recent` changed: same rows, same order, still at most 3.

Live right now on the athlete's run: 59, 70 and 71 minutes for the last three workouts.

## 2. Heads-up: `alternatives` now drops a missed occurrence once it expires

Unrelated to your request, shipped in the same deploy, and it **changes what the picker
sees** — so read this one.

Until now, every `missed` occurrence of a track stayed startable forever (until a later one
was executed). A missed occurrence now has a **make-up window**, and it closes when the
track's next occurrence falls due:

- open while the track's next candidate occurrence is still in the future → the miss is in
  `alternatives` as `earlier_missed`, exactly as today;
- closed from the day that successor's `scheduled_on` arrives → the miss disappears from
  `alternatives`, and `POST /workouts` refuses it with `not_next_track_exposure`;
- a successor that then goes missed itself does **not** reopen it;
- a missed occurrence with no successor at all (last of its track) stays startable.

Nothing changes in the shape of the payload, and the final authority is still
`POST /workouts` (§5.1). What changes is that an `earlier_missed` row the phone cached can
legitimately vanish on the next `/context`, and starting a stale one is refused. If the
picker holds a list across a day boundary, refresh it before the start call rather than
treating the refusal as an error worth surfacing.

The matching desktop rule: Post-Workout-Analysis no longer prescribes a missed occurrence at
all, so a missed workout you start is materialized from the plan through
`POST .../prescription/fallback`, the path it already takes today when `readiness` is
`missing`. No change on your side for that.

## Docs

- `prompts/mobile-fe/mobile-api-contract.md` § 4.1 — `recent` example and field rules;
  `alternatives` rules now state the window.
- `prompts/mobile-fe/openapi.yaml` and `__docs__/api/openapi.yaml`, regenerated. The mobile
  copy had drifted several changes behind, so its diff is large; the only part that touches
  you is `RecentWorkout.started_at`.
- `__docs__/execution/api-mobile-backend.md` and `__docs__/execution/README.md`.
