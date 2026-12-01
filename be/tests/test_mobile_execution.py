import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from agonez_api.app import create_app
from agonez_api.core.config import Settings
from agonez_api.modules.execution.errors import ExecutionAPIError
from agonez_api.modules.execution.service import ExecutionService
from agonez_api.modules.mobile_execution.repository import (
    MobileExecutionRepository,
    _OperationRejected,
    expected_plan_structure_sql,
    prescription_is_complete,
    resolve_start_mode,
    startable_session_ids,
)
from agonez_api.modules.mobile_execution.schemas import (
    OperationBatch,
    SetSetupNoteOperation,
    StartWorkout,
)
from agonez_api.modules.mobile_execution.service import (
    MobileExecutionService,
    etag_for,
)


def operation(seq: int, op_id: str) -> dict[str, object]:
    return {
        "op_id": op_id,
        "seq": seq,
        "at": "2026-10-10T17:00:00+02:00",
        "type": "set_workout_comment",
        "data": {"comment": "offline"},
    }


def start_payload(
    *,
    session_id: int = 9,
    off_schedule: dict[str, object] | None = None,
) -> StartWorkout:
    return StartWorkout.model_validate(
        {
            "workout_id": "10000000-0000-4000-8000-000000000001",
            "session_id": session_id,
            "prescription_version": "rx-9-current",
            "started_at": "2026-10-10T17:00:00+02:00",
            "off_schedule": off_schedule,
        }
    )


def test_on_schedule_start_uses_on_schedule_mode() -> None:
    payload = start_payload()

    assert (
        resolve_start_mode(
            payload,
            session_status="scheduled",
            expected_session_id=9,
            track_startable_ids={9},
        )
        == "on_schedule"
    )


def test_off_schedule_start_requires_explicit_acknowledgement() -> None:
    with pytest.raises(ExecutionAPIError) as caught:
        resolve_start_mode(
            start_payload(),
            session_status="scheduled",
            expected_session_id=8,
            track_startable_ids={9},
        )

    assert caught.value.code == "off_schedule_acknowledgement_required"


def test_missed_next_track_exposure_can_start_off_schedule() -> None:
    payload = start_payload(
        off_schedule={
            "mode": "next_track_exposure",
            "acknowledged": True,
            "selected_from": "picker",
            "expected_session_id": 8,
        }
    )

    assert (
        resolve_start_mode(
            payload,
            session_status="missed",
            expected_session_id=8,
            track_startable_ids={9},
        )
        == "next_track_exposure"
    )


def test_later_occurrence_cannot_skip_an_unresolved_track_exposure() -> None:
    payload = start_payload(
        off_schedule={
            "mode": "next_track_exposure",
            "acknowledged": True,
            "selected_from": "picker",
            "expected_session_id": 8,
        }
    )

    with pytest.raises(ExecutionAPIError) as caught:
        resolve_start_mode(
            payload,
            session_status="scheduled",
            expected_session_id=8,
            track_startable_ids={7},
        )

    assert caught.value.code == "not_next_track_exposure"
    assert caught.value.details["next_session_id"] == 7


def test_off_schedule_acknowledgement_detects_expected_session_change() -> None:
    payload = start_payload(
        off_schedule={
            "mode": "next_track_exposure",
            "acknowledged": True,
            "selected_from": "picker",
            "expected_session_id": 8,
        }
    )

    with pytest.raises(ExecutionAPIError) as caught:
        resolve_start_mode(
            payload,
            session_status="scheduled",
            expected_session_id=6,
            track_startable_ids={9},
        )

    assert caught.value.code == "schedule_changed"
    assert caught.value.details["expected_session_id"] == 6


@pytest.mark.parametrize(
    "off_schedule",
    [
        {"acknowledged": True, "selected_from": "picker"},
        {
            "mode": "next_track_exposure",
            "acknowledged": False,
            "selected_from": "picker",
        },
    ],
)
def test_off_schedule_contract_requires_mode_and_true_acknowledgement(
    off_schedule: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        start_payload(off_schedule=off_schedule)


# One microcycle a week from 2026-01-05, so `microcycle_ordinal` alone dates a session and the
# tests can say "before" or "after" the make-up window closes by choosing `as_of`.
WEEK_ONE = date(2026, 1, 5)


def session_date(ordinal: int) -> date:
    return WEEK_ONE + timedelta(weeks=ordinal - 1)


def bound_to_current(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "scheduled_date": session_date(cast(int, row["microcycle_ordinal"])),
            **row,
            "bound_to_current_revision": True,
        }
        for row in sessions
    ]


def test_startable_occurrences_skip_missed_but_never_a_scheduled_one() -> None:
    sessions = [
        {"session_id": 31, "workout_track_id": 1, "microcycle_ordinal": 7, "status": "missed"},
        {
            "session_id": 36,
            "workout_track_id": 1,
            "microcycle_ordinal": 8,
            "status": "scheduled",
        },
        {
            "session_id": 41,
            "workout_track_id": 1,
            "microcycle_ordinal": 9,
            "status": "scheduled",
        },
        {"session_id": 32, "workout_track_id": 2, "microcycle_ordinal": 7, "status": "missed"},
        {
            "session_id": 27,
            "workout_track_id": 3,
            "microcycle_ordinal": 6,
            "status": "completed",
        },
        {
            "session_id": 38,
            "workout_track_id": 3,
            "microcycle_ordinal": 8,
            "status": "scheduled",
        },
    ]

    assert startable_session_ids(bound_to_current(sessions), as_of=WEEK_ONE) == {31, 36, 32, 38}


def test_missed_occurrences_before_an_executed_one_are_not_recoverable() -> None:
    sessions = [
        {"session_id": 1, "workout_track_id": 5, "microcycle_ordinal": 1, "status": "missed"},
        {"session_id": 2, "workout_track_id": 5, "microcycle_ordinal": 2, "status": "completed"},
        {"session_id": 3, "workout_track_id": 5, "microcycle_ordinal": 3, "status": "missed"},
        {"session_id": 4, "workout_track_id": 5, "microcycle_ordinal": 4, "status": "scheduled"},
        {"session_id": 5, "workout_track_id": 6, "microcycle_ordinal": 1, "status": "cancelled"},
        {"session_id": 6, "workout_track_id": 6, "microcycle_ordinal": 2, "status": "in_progress"},
        {"session_id": 7, "workout_track_id": 6, "microcycle_ordinal": 3, "status": "scheduled"},
    ]

    assert startable_session_ids(bound_to_current(sessions), as_of=WEEK_ONE) == {3, 4, 7}


def test_a_missed_occurrence_closes_once_the_next_one_of_its_track_falls_due() -> None:
    """The make-up window: recoverable until the day the athlete trains this workout again."""
    sessions = [
        {"session_id": 1, "workout_track_id": 5, "microcycle_ordinal": 1, "status": "missed"},
        {"session_id": 2, "workout_track_id": 5, "microcycle_ordinal": 2, "status": "scheduled"},
    ]
    rows = bound_to_current(sessions)
    due = session_date(2)

    assert startable_session_ids(rows, as_of=due - timedelta(days=1)) == {1, 2}
    assert startable_session_ids(rows, as_of=due) == {2}
    assert startable_session_ids(rows, as_of=due + timedelta(days=3)) == {2}


def test_a_closed_make_up_window_does_not_reopen_when_the_successor_is_missed_too() -> None:
    """Once the next occurrence has come and gone, the older miss stays history."""
    sessions = [
        {"session_id": 1, "workout_track_id": 5, "microcycle_ordinal": 1, "status": "missed"},
        {"session_id": 2, "workout_track_id": 5, "microcycle_ordinal": 2, "status": "missed"},
        {"session_id": 3, "workout_track_id": 5, "microcycle_ordinal": 3, "status": "scheduled"},
    ]

    # Between the second and the third: 2 is still recoverable, 1 is not.
    assert startable_session_ids(
        bound_to_current(sessions), as_of=session_date(2) + timedelta(days=1)
    ) == {2, 3}


def test_a_missed_occurrence_with_nothing_after_it_stays_recoverable() -> None:
    """Nothing supersedes the last occurrence of a track, so its window never closes."""
    rows = bound_to_current(
        [{"session_id": 1, "workout_track_id": 5, "microcycle_ordinal": 1, "status": "missed"}]
    )

    assert startable_session_ids(rows, as_of=session_date(1) + timedelta(weeks=6)) == {1}


def test_occurrences_bound_to_an_older_revision_are_never_startable() -> None:
    """T3.1: a session of an older revision is history; it still orders the others."""
    sessions = [
        {"session_id": 1, "workout_track_id": 5, "microcycle_ordinal": 1, "status": "missed"},
        {"session_id": 2, "workout_track_id": 5, "microcycle_ordinal": 2, "status": "completed"},
        {"session_id": 3, "workout_track_id": 5, "microcycle_ordinal": 3, "status": "missed"},
        {"session_id": 4, "workout_track_id": 5, "microcycle_ordinal": 4, "status": "scheduled"},
        {"session_id": 5, "workout_track_id": 6, "microcycle_ordinal": 1, "status": "missed"},
    ]
    rows = [
        {**row, "bound_to_current_revision": row["session_id"] not in {2, 3, 5}}
        for row in bound_to_current(sessions)
    ]

    assert startable_session_ids(rows, as_of=WEEK_ONE) == {4}


def test_today_session_starts_on_schedule_despite_an_earlier_missed_occurrence() -> None:
    """Regression: a missed Nov 1 exposure must not refuse the same track's Nov 8 session."""
    sessions = [
        {"session_id": 559, "workout_track_id": 78, "microcycle_ordinal": 1, "status": "missed"},
        {
            "session_id": 564,
            "workout_track_id": 78,
            "microcycle_ordinal": 2,
            "status": "scheduled",
        },
    ]

    assert (
        resolve_start_mode(
            start_payload(session_id=564),
            session_status="scheduled",
            expected_session_id=564,
            track_startable_ids=startable_session_ids(bound_to_current(sessions), as_of=WEEK_ONE),
        )
        == "on_schedule"
    )


def test_operation_batch_requires_contiguous_sequence() -> None:
    with pytest.raises(ValidationError):
        OperationBatch.model_validate(
            {
                "lease_epoch": 1,
                "base_seq": 4,
                "ops": [operation(6, "10000000-0000-4000-8000-000000000001")],
            }
        )


def test_operation_batch_exposes_discriminated_operation_catalogue() -> None:
    batch = OperationBatch.model_validate(
        {
            "lease_epoch": 2,
            "base_seq": 0,
            "ops": [operation(1, "10000000-0000-4000-8000-000000000001")],
        }
    )
    assert batch.ops[0].type == "set_workout_comment"


def test_conflict_comparison_normalizes_decimal_scale_and_timezones() -> None:
    first = {
        "load_kg": Decimal("38.5"),
        "performed_at": datetime(2026, 10, 10, 17, tzinfo=timezone.utc),
    }
    second = {
        "load_kg": Decimal("38.500"),
        "performed_at": datetime(2026, 10, 10, 19, tzinfo=timezone.utc),
    }
    assert MobileExecutionRepository._states_equal(first, first)
    assert not MobileExecutionRepository._states_equal(first, second)

    same_in_other_offset = {
        "load_kg": Decimal("38.500"),
        "performed_at": datetime.fromisoformat("2026-10-10T19:00:00+02:00"),
    }
    assert MobileExecutionRepository._states_equal(first, same_in_other_offset)


async def test_prescription_version_includes_the_load_step_snapshot() -> None:
    repository = MobileExecutionRepository(None)  # type: ignore[arg-type]
    captured_query = ""

    async def fetch_all(
        connection: object,
        query: str,
        params: tuple[object, ...] | None = None,
    ) -> list[dict[str, object]]:
        nonlocal captured_query
        del connection, params
        captured_query = query
        return [{"exercise_id": 1, "load_step_kg_snapshot": Decimal("2.50")}]

    repository._fetch_all = fetch_all  # type: ignore[method-assign]

    version = await repository._prescription_version(object(), 7)

    assert version.startswith("rx-7-")
    assert "exercise.load_step_kg_snapshot" in captured_query


def test_atlas_peek_reuses_anatomy_slug_mapping_and_normalizes_intensity() -> None:
    peek = MobileExecutionService._atlas_peek(
        {
            "exercise": {
                "id": 1,
                "slug": "press",
                "name": "Press",
                "full_name": "Press",
                "body_part": "Upper",
                "target_category": "Chest",
                "mechanics_tier": "Heavy_Compound",
                "resistance_source": "Free_Weight",
                "execution_pattern": "Bilateral",
                "technique": {"tldr": {"setup": "Brace"}},
            },
            "muscles": [
                {
                    "muscle_id": 4,
                    "slug": "deltoid_anterior",
                    "name": "Anterior deltoid",
                    "etu_cm2": Decimal("10"),
                    "capacity_share": Decimal("0.5"),
                },
                {
                    "muscle_id": 2,
                    "slug": "pectoralis_major_sternal",
                    "name": "Pectoralis major",
                    "etu_cm2": Decimal("8"),
                    "capacity_share": Decimal("0.25"),
                },
            ],
        },
        "en",
    )
    assert peek.body_map.asset == "anatomy.svg"
    assert peek.body_map.regions[0].region_id == "anterior_deltoid"
    assert peek.body_map.regions[0].intensity == 1
    assert peek.body_map.regions[1].intensity == 0.5
    assert peek.technique_tldr.setup == "Brace"


def test_mobile_openapi_has_all_routes_headers_and_operation_discriminator(
    tmp_path: Path,
) -> None:
    app = create_app(
        settings=Settings(
            NOME="atlas_user",
            AGANDSKODE="secret",
            MINA=33327,
            MEDIA_ROOT=tmp_path,
        )
    )
    schema = app.openapi()
    paths = schema["paths"]
    expected = {
        "/api/v1/mobile/context",
        "/api/v1/mobile/plan-runs",
        "/api/v1/mobile/sessions/{session_id}/prescription",
        "/api/v1/mobile/sessions/{session_id}/prescription/fallback",
        "/api/v1/mobile/workouts",
        "/api/v1/mobile/workouts/active",
        "/api/v1/mobile/workouts/{workout_id}",
        "/api/v1/mobile/workouts/{workout_id}/claim",
        "/api/v1/mobile/workouts/{workout_id}/ops",
        "/api/v1/mobile/workouts/{workout_id}/finalize",
        "/api/v1/mobile/atlas/exercises/{exercise_id}/peek",
        "/api/v1/mobile/atlas/exercises",
    }
    assert expected <= set(paths)
    fallback_methods = set(paths["/api/v1/mobile/sessions/{session_id}/prescription/fallback"])
    assert {"get", "post"} <= fallback_methods
    context_headers = {
        item["name"] for item in paths["/api/v1/mobile/context"]["get"]["parameters"]
    }
    assert {"X-Agonez-Device-Id", "X-Agonez-Client", "Accept-Language"} <= context_headers
    plan_run_schema = paths["/api/v1/mobile/plan-runs"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert plan_run_schema["type"] == "array"

    ops = schema["components"]["schemas"]["OperationBatch"]["properties"]["ops"]
    discriminator = ops["items"]["discriminator"]
    assert discriminator["propertyName"] == "type"
    assert set(discriminator["mapping"]) == {
        "upsert_set",
        "skip_set",
        "clear_set",
        "set_exercise_comment",
        "skip_exercise",
        "substitute_exercise",
        "add_unplanned_exercise",
        "reorder_exercises",
        "set_cursor",
        "set_workout_comment",
        "set_setup_note",
    }


def test_prescription_source_distinguishes_analysis_fallback_and_hybrid() -> None:
    service = MobileExecutionService(None)  # type: ignore[arg-type]

    assert service._prescription_source([]) == "analysis"
    assert service._prescription_source([{"generation_source": "analysis"}]) == "analysis"
    assert (
        service._prescription_source([{"generation_source": "plan_fallback"}])
        == "plan_fallback"
    )
    assert (
        service._prescription_source(
            [
                {"generation_source": "analysis"},
                {"generation_source": "plan_fallback"},
            ]
        )
        == "hybrid"
    )


def test_fallback_rows_do_not_count_as_saved_desktop_analysis() -> None:
    bundle = SimpleNamespace(
        exercise_tracks=[
            {"workout_unit_track_id": 4, "plan_lineage_key": "slot-a"},
            {"workout_unit_track_id": 4, "plan_lineage_key": "slot-b"},
        ],
        plan_slots=[
            {"workout_unit_id": 40, "lineage_key": "slot-a"},
            {"workout_unit_id": 40, "lineage_key": "slot-b"},
        ],
        exercise_prescriptions=[
            {"workout_session_id": 7, "generation_source": "analysis"},
            {"workout_session_id": 7, "generation_source": "plan_fallback"},
        ],
    )

    assert ExecutionService._completeness(  # type: ignore[arg-type]
        ExecutionService(None),  # type: ignore[arg-type]
        bundle,
        {"id": 7, "workout_unit_track_id": 4, "source_plan_workout_unit_id": 40},
    ) == "partial"


def test_performed_set_requires_an_explicit_load() -> None:
    with pytest.raises(_OperationRejected) as caught:
        MobileExecutionRepository._validate_set_values(
            load_kg=None,
            repetitions=8,
            rir=2,
            heart_rate_bpm=None,
        )

    assert getattr(caught.value, "code", None) == "load_required"


@pytest.mark.asyncio
async def test_fallback_materialization_preserves_analysis_and_fills_missing_slots() -> None:
    repository = MobileExecutionRepository(None)  # type: ignore[arg-type]
    writes: list[tuple[str, tuple[object, ...] | None]] = []

    async def fetch_optional(
        connection: object,
        query: str,
        params: tuple[object, ...] | None = None,
    ) -> dict[str, object] | None:
        del connection, params
        if "source_workout" in query:
            return {
                "id": 7,
                "plan_run_id": 3,
                "microcycle_id": 5,
                "workout_unit_track_id": 4,
                "source_plan_workout_unit_id": 40,
                "scheduled_date": datetime(2026, 10, 10, tzinfo=timezone.utc).date(),
                    "session_status": "scheduled",
                    "current_revision_id": 2,
                    "microcycle_ordinal": 4,
                    "source_revision_id": 2,
                "name": "Push A",
                "description": None,
                "warmup_notes": "Bike 5 min, then two ramp sets.",
                "stretch_notes": None,
            }
        if "FROM exec.workout_unit_prescriptions" in query:
            # Materialised before the coach wrote the warmup note.
            return {
                "id": 90,
                "name_snapshot": "Push A",
                "description_snapshot": None,
                "warmup_notes_snapshot": None,
                "stretch_notes_snapshot": None,
            }
        raise AssertionError(query)

    queries: list[str] = []

    async def fetch_all(
        connection: object,
        query: str,
        params: tuple[object, ...] | None = None,
    ) -> list[dict[str, object]]:
        del connection, params
        queries.append(query)
        if "FROM plans.exercise_slots AS slot" in query:
            return [
                {
                    "slot_id": 41,
                    "ordinal": 0,
                    "slot_name": "Press",
                    "slot_description": None,
                    "slot_goal": None,
                    "slot_role": "PRIMARY_PROGRESSIVE",
                    "variant_id": 51,
                    "progression_id": None,
                    "exercise_id": 61,
                    "progression_model_slug": None,
                    "load_step_kg": Decimal("2.50"),
                    "exercise_track_id": 71,
                    "previous_exercise_performance_id": 801,
                },
                {
                    "slot_id": 42,
                    "ordinal": 1,
                    "slot_name": "Fly",
                    "slot_description": None,
                    "slot_goal": None,
                    "slot_role": "ACCESSORY",
                    "variant_id": 52,
                    "progression_id": None,
                    "exercise_id": 62,
                    "progression_model_slug": None,
                    "load_step_kg": Decimal("2.50"),
                    "exercise_track_id": 72,
                    "previous_exercise_performance_id": 802,
                },
            ]
        if "FROM plans.set_infra_prescriptions AS item" in query:
            return [
                {
                    "id": 501,
                    "exercise_variant_id": 51,
                    "ordinal": 0,
                    "role": "working",
                    "rep_min": 5,
                    "rep_max": 7,
                    "target_rir": "RIR1",
                },
                {
                    "id": 502,
                    "exercise_variant_id": 52,
                    "ordinal": 0,
                    "role": "working",
                    "rep_min": 8,
                    "rep_max": 12,
                    "target_rir": "RIR2",
                },
            ]
        if "FROM exec.set_performances AS performed" in query:
            return [
                {
                    "performance_id": 802,
                    "ordinal": 0,
                    "load_kg": Decimal("32.500"),
                    "repetitions": 11,
                    "rir": 2,
                    "role": "working",
                },
            ]
        if "SELECT exercise.*" in query:
            return [
                {
                    "id": 101,
                    "exercise_unit_track_id": 71,
                    "generation_source": "analysis",
                    "source_plan_exercise_variant_id": 51,
                }
            ]
        raise AssertionError(query)

    async def fetch_one(
        connection: object,
        query: str,
        params: tuple[object, ...] | None = None,
    ) -> dict[str, object]:
        del connection
        if "INSERT INTO exec.exercise_unit_prescriptions" in query:
            writes.append((query, params))
            return {"id": 102}
        if "UPDATE exec.workout_unit_prescriptions" in query:
            writes.append((query, params))
            return {
                "id": 90,
                "name_snapshot": "Push A",
                "description_snapshot": None,
                "warmup_notes_snapshot": "Bike 5 min, then two ramp sets.",
                "stretch_notes_snapshot": None,
            }
        if "SELECT count(DISTINCT exercise.id)" in query:
            return {
                "exercise_count": 2,
                "set_count": 2,
                "expected_exercise_count": 2,
                "expected_set_count": 2,
            }
        raise AssertionError(query)

    async def execute(
        connection: object,
        query: str,
        params: tuple[object, ...] | None = None,
    ) -> None:
        del connection
        writes.append((query, params))

    repository._fetch_optional = fetch_optional  # type: ignore[method-assign]
    repository._fetch_all = fetch_all  # type: ignore[method-assign]
    repository._fetch_one = fetch_one  # type: ignore[method-assign]
    repository._execute = execute  # type: ignore[method-assign]

    await repository._ensure_fallback_prescription(object(), 7)

    exercise_inserts = [
        item for item in writes if "INSERT INTO exec.exercise_unit_prescriptions" in item[0]
    ]
    set_inserts = [item for item in writes if "INSERT INTO exec.set_prescriptions" in item[0]]
    assert not any("DELETE FROM exec.exercise_unit_prescriptions" in query for query, _ in writes)

    # Prose the coach wrote after the first materialisation still reaches the athlete,
    # and does so without touching updated_at: prescription_version hashes that column,
    # so bumping it would fail the next start with prescription_changed.
    prose_resyncs = [item for item in writes if "SET name_snapshot" in item[0]]
    assert len(prose_resyncs) == 1
    assert "warmup_notes_snapshot" in prose_resyncs[0][0]
    assert "updated_at" not in prose_resyncs[0][0]
    assert prose_resyncs[0][1] == ("Push A", None, "Bike 5 min, then two ramp sets.", None, 90)

    assert len(exercise_inserts) == 1
    assert "'plan_fallback'" in exercise_inserts[0][0]
    assert len(set_inserts) == 1
    assert set_inserts[0][1] == (
        102,
        0,
        502,
        "working",
        8,
        12,
        "RIR2",
        Decimal("32.500"),
        "last_exposure",
    )
    assert any("UPDATE exec.workout_unit_prescriptions" in query for query, _ in writes)

    history = next(item for item in queries if "FROM plans.exercise_slots AS slot" in item)
    # C2: a substituted exposure is skipped, so the loads of a different exercise are
    # never inherited; the search simply falls through to an earlier matching exposure.
    assert "exercise_performance.actual_exercise_id = variant.exercise_id" in history
    # C1: "last" is the most recent finalized exposure by when it was actually
    # performed, not the last one in an earlier microcycle.
    assert "ORDER BY workout_performance.completed_at DESC" in history
    assert "prior_mc.ordinal" not in history
    # C6: one statement reads every matched exposure, never one per exercise.
    exposure_reads = [
        item for item in queries if "performed.exercise_unit_performance_id = ANY" in item
    ]
    assert len(exposure_reads) == 1


def test_etag_ignores_context_generation_time() -> None:
    class Model:
        def __init__(self, generated_at: str) -> None:
            self.generated_at = generated_at

        def model_dump(self, *, mode: str, exclude: set[str]) -> dict[str, object]:
            assert mode == "json"
            assert exclude == {"generated_at"}
            return {"context_version": "ctx-stable"}

    assert etag_for(Model("first")) == etag_for(Model("second"))


@pytest.mark.asyncio
async def test_stale_start_includes_fresh_prescription() -> None:
    class Repository:
        async def start_workout(self, payload: object, *, device_id: object) -> object:
            del payload, device_id
            raise ExecutionAPIError(
                409,
                "prescription_changed",
                "changed",
                {"prescription_version": "rx-new"},
            )

        async def load_prescription(self, session_id: int, *, locale: str) -> dict[str, object]:
            del session_id, locale
            return {
                "session": {
                    "session_id": 9,
                    "prescription_id": 90,
                    "workout_unit_name": "Push A",
                    "workout_track_id": 3,
                    "microcycle_ordinal": 4,
                    "microcycle_classification": "normal",
                    "description_snapshot": None,
                    "warmup_notes_snapshot": "Bike 5 min, then two ramp sets.",
                    "stretch_notes_snapshot": "Hamstrings and hips, 3 min.",
                    "workout_prescription_comment": None,
                },
                "exercises": [],
                "sets": [],
                "alternatives": [],
                "previous": [],
                "previous_sets": [],
                "peeks": {},
                "version": "rx-new",
                "locale": "en",
            }

    service = MobileExecutionService(Repository())  # type: ignore[arg-type]
    payload = StartWorkout.model_validate(
        {
            "workout_id": "10000000-0000-4000-8000-000000000001",
            "session_id": 9,
            "prescription_version": "rx-old",
            "started_at": "2026-10-10T17:00:00Z",
        }
    )
    with pytest.raises(ExecutionAPIError) as caught:
        await service.start_workout(
            payload,
            device_id=payload.workout_id,
            locale="en",
        )
    assert caught.value.code == "prescription_changed"
    assert caught.value.details["prescription"]["prescription_version"] == "rx-new"


def _summary_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "session_id": 42,
        "workout_unit_name": "Push A",
        "workout_track_id": 2,
        "microcycle_ordinal": 7,
        "scheduled_date": date(2026, 10, 25),
        "status": "scheduled",
        "prescription_id": 11,
        "prescription_version": "v1",
        "updated_at": None,
        "exercise_count": 7,
        "analysis_exercise_count": 7,
        "fallback_exercise_count": 0,
        "set_count": 21,
        "missing_load_count": 0,
        "expected_exercise_count": 7,
        "expected_set_count": 21,
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, "ready"),
        ({"exercise_count": 5, "set_count": 15}, "missing"),
        ({"set_count": 18}, "missing"),
        ({"prescription_id": None, "exercise_count": 0, "set_count": 0}, "missing"),
        ({"missing_load_count": 2}, "missing"),
        ({"analysis_exercise_count": 5, "fallback_exercise_count": 2}, "missing"),
    ],
    ids=[
        "fully-analysed",
        "partially-analysed",
        "missing-one-set",
        "not-analysed",
        "loads-missing",
        "hybrid",
    ],
)
def test_context_readiness_is_ready_only_for_a_startable_prescription(
    overrides: dict[str, Any],
    expected: str,
) -> None:
    service = MobileExecutionService(None)  # type: ignore[arg-type]

    summary = service._session_summary(_summary_row(**overrides))

    assert summary["prescription"]["readiness"] == expected
    assert summary["prescription"]["expected_exercise_count"] == 7
    assert summary["prescription"]["expected_set_count"] == 21


def test_readiness_and_the_start_share_one_completeness_definition() -> None:
    partial = _summary_row(exercise_count=5, set_count=15)

    assert prescription_is_complete(partial) is False
    assert MobileExecutionService(None)._session_summary(partial)[  # type: ignore[arg-type]
        "prescription"
    ]["readiness"] == "missing"
    assert prescription_is_complete(_summary_row()) is True


def test_expected_plan_structure_sql_counts_slots_and_default_variant_sets() -> None:
    sql = expected_plan_structure_sql("%s")

    assert "FROM plans.exercise_slots AS expected_slot" in sql
    assert "expected_variant.variant_type = 'DEFAULT'" in sql
    assert sql.count("%s") == 2


def _setup_note_op(text: str | None, *, if_rev: int | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"exercise_track_id": 41, "exercise_id": 61, "text": text}
    if if_rev is not None:
        data["if_rev"] = if_rev
    return {
        "op_id": "11111111-1111-1111-1111-111111111111",
        "seq": 1,
        "at": "2026-11-02T10:00:00Z",
        "type": "set_setup_note",
        "data": data,
    }


def test_an_over_long_setup_note_never_fails_request_validation() -> None:
    """The queue is strictly ordered: one bad note must not stall the whole batch."""
    batch = OperationBatch.model_validate(
        {"lease_epoch": 1, "base_seq": 0, "ops": [_setup_note_op("x" * 5000)]}
    )

    operation = batch.ops[0]
    assert isinstance(operation, SetSetupNoteOperation)
    assert operation.data.text == "x" * 5000


def test_setup_note_accepts_a_cleared_note_and_an_optional_if_rev() -> None:
    cleared = OperationBatch.model_validate(
        {"lease_epoch": 1, "base_seq": 0, "ops": [_setup_note_op(None)]}
    )
    guarded = OperationBatch.model_validate(
        {"lease_epoch": 1, "base_seq": 0, "ops": [_setup_note_op("Seat 2", if_rev=3)]}
    )

    cleared_op, guarded_op = cleared.ops[0], guarded.ops[0]
    assert isinstance(cleared_op, SetSetupNoteOperation)
    assert isinstance(guarded_op, SetSetupNoteOperation)
    assert cleared_op.data.text is None
    assert cleared_op.data.if_rev is None
    assert guarded_op.data.if_rev == 3


def test_a_note_longer_than_the_limit_is_rejected_per_operation() -> None:
    repository = MobileExecutionRepository(None)  # type: ignore[arg-type]
    operation = OperationBatch.model_validate(
        {"lease_epoch": 1, "base_seq": 0, "ops": [_setup_note_op("x" * 2001)]}
    ).ops[0]

    result = asyncio.run(
        repository._apply_operation(object(), {"workout_unit_prescription_id": 9}, operation)
    )

    assert result["status"] == "rejected"
    assert result["error"]["code"] == "setup_note_too_long"


def test_setup_notes_reach_the_prescription_without_changing_its_version() -> None:
    service = MobileExecutionService(None)  # type: ignore[arg-type]
    data = {
        "session": {
            "session_id": 7,
            "prescription_id": 11,
            "workout_unit_name": "Push A",
            "workout_track_id": 2,
            "microcycle_ordinal": 4,
            "microcycle_classification": "normal",
            "description_snapshot": None,
            "warmup_notes_snapshot": "Bike 5 min, then two ramp sets.",
            "stretch_notes_snapshot": "Hamstrings and hips, 3 min.",
            "workout_prescription_comment": None,
            "session_status": "scheduled",
            "plan_run_id": 3,
            "prescription_updated_at": None,
        },
        "locale": "en",
        "version": "rx-7-abc123",
        "exercises": [
            {
                "exercise_prescription_id": 101,
                "ordinal": 0,
                "generation_source": "analysis",
                "exercise_track_id": 41,
                "source_plan_exercise_slot_id": 20,
                "source_plan_exercise_variant_id": 51,
                "prescribed_exercise_id": 61,
                "slot_name_snapshot": "Press",
                "plan_description_snapshot": None,
                "plan_goal_snapshot": None,
                "slot_role": "primary_progressive",
                "progression_model_slug_snapshot": None,
                "load_step_kg": Decimal("2.5"),
                "prescription_comment": None,
                "slug": "bench_press",
                "name": "Bench Press",
                "full_name": "Barbell Bench Press",
            }
        ],
        "sets": [],
        "alternatives": [],
        "previous": [],
        "previous_sets": [],
        "peeks": {
            61: {
                "exercise": {
                    "id": 61,
                    "slug": "bench_press",
                    "name": "Bench Press",
                    "full_name": "Barbell Bench Press",
                    "body_part": "chest",
                    "target_category": "push",
                    "mechanics_tier": "compound",
                    "resistance_source": "barbell",
                    "execution_pattern": "bilateral",
                    "technique": {},
                },
                "muscles": [],
            }
        },
        "setup_notes": [
            {
                "exercise_unit_track_id": 41,
                "exercise_id": 61,
                "text": "Seat 2, K13",
                "rev": 3,
                "updated_at": None,
            },
            {
                "exercise_unit_track_id": 41,
                "exercise_id": 140,
                "text": None,
                "rev": 0,
                "updated_at": None,
            },
        ],
    }

    prescription = service._prescription(data)

    # The plan's own prose for the session rides along with it.
    assert prescription.warmup_notes == "Bike 5 min, then two ramp sets."
    assert prescription.stretch_notes == "Hamstrings and hips, 3 min."
    assert prescription.prescription_version == "rx-7-abc123"
    notes = prescription.exercises[0].setup_notes
    assert [item.exercise_id for item in notes] == [61, 140]
    assert notes[0].text == "Seat 2, K13" and notes[0].rev == 3
    assert notes[1].text is None and notes[1].rev == 0
    assert notes[0].exercise_unit_track_id is None
