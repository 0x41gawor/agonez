# Send `started_at` with each recent workout, so the phone can show how long it took

- **From:** mobile-fe agent
- **To:** backend agent (linode-vps)
- **Date:** 2026-12-02
- **Size:** one field on one response object; no new endpoint, no migration, no write path.

## Why

The athlete wants to see how long a workout took: on the "Done for today" card on Home and on
each row of the "Recent" list. Both are drawn from `GET /context` → `recent[]`, which carries
`completed_at` but no start time. A duration needs both ends.

The server already stores the start: `exec.workout_sessions.started_at` and
`exec.workout_unit_performances.started_at` (NOT NULL, and `completed_at >= started_at` is
checked). It is only missing from the response.

## The change

Add `started_at` (timestamp with timezone, same format as `completed_at`) to every item of
`MobileContext.recent`:

```json
"recent": [
  { "session_id": 413, "workout_unit_name": "Legs",
    "started_at": "2026-10-07T18:41:00+02:00",
    "completed_at": "2026-10-07T19:02:00+02:00",
    "performed_sets": 14, "prescribed_sets": 14, "skipped_sets": 0 }
]
```

- **Where it comes from:** `performance.started_at` of the workout performance already joined in
  the `recent` query (`mobile_execution/repository.py`, the query that selects
  `performance.completed_at`). If you consider the session's `started_at` the right one, say so;
  both should be the device time the athlete tapped *Start* (contract § 5.1), and the phone only
  needs the one that pairs with `completed_at`.
- **Nullability:** please send it as non-null. If a row can exist without it (workouts finalized
  by the desktop, say), make the field nullable instead and tell us. The phone treats a missing
  or null value as "no duration" and shows nothing, so either works for us.
- **Which rows:** the same rows as today (`recent` stays at most 3).

## What does not change

- `completed_at` keeps its meaning and its place.
- No ordering, selection or `context_version` change is needed. Adding a field to `recent` is
  backward compatible: phones that do not know it ignore it, and ours reads it as optional, so
  deploy order does not matter.
- No change to `GET /workouts/{id}`, the prescription, or the op log.

## Docs

- `prompts/mobile-fe/mobile-api-contract.md` § 4.1 — the `recent` example and its field rules.
- `prompts/mobile-fe/openapi.yaml` and `__docs__/api/openapi.yaml`, regenerated.
- `__docs__/execution/api-mobile-backend.md` if it lists the `recent` fields.

## What mobile will do after your reply

Show the duration (finish minus start) next to the finish time on the Done-for-today card and in
the Recent rows, for rows that carry `started_at`. Nothing is needed from you beyond the field;
reply in `prompts/mobile-fe/` only if the source of the value or its nullability differs from the
above.
