from datetime import date
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import pytest

from agonez_api.modules.execution.errors import ExecutionAPIError
from agonez_api.modules.execution.repository import ExecutionRepository, RevisionTree, RunBundle
from agonez_api.modules.execution.run_plan_repository import not_executable
from agonez_api.modules.execution.schemas import ExercisePrescriptionPut, PlanRunCreate
from agonez_api.modules.execution.service import ExecutionService
from agonez_api.modules.plans.executability import ExecutabilityIssue

WORKOUT_KEY = UUID("00000000-0000-4000-8000-000000000002")
SLOT_KEY = UUID("00000000-0000-4000-8000-000000000041")


def revision_tree() -> RevisionTree:
    return RevisionTree(
        revision={
            "plan_revision_id": 31,
            "plan_id": 6,
            "revision_no": 2,
            "status": "released",
            "plan_name": "PPL",
            "plan_code": "P006",
        },
        days=[
            {"id": 1, "ordinal": 0},
            {"id": 2, "ordinal": 1},
            {"id": 3, "ordinal": 2},
        ],
        workouts=[
            {"id": 10, "day_id": 1, "name": "Push A"},
            {"id": 11, "day_id": 3, "name": "Pull A"},
        ],
        slots=[
            {"id": 20, "workout_unit_id": 10},
            {"id": 21, "workout_unit_id": 10},
            {"id": 22, "workout_unit_id": 11},
        ],
        variants=[],
        sets=[],
    )


def test_projection_is_shared_screen_shape() -> None:
    value = ExecutionService._project(revision_tree(), date(2026, 10, 27), 8)

    assert value["microcycle_duration_days"] == 3
    assert value["ends_on"] == date(2026, 11, 19)
    assert value["session_count"] == 16
    assert value["workout_track_count"] == 2
    assert value["exercise_track_count"] == 3
    assert value["first_microcycle"] == [
        {"day_ordinal": 0, "date": date(2026, 10, 27), "workout_unit_name": "Push A"},
        {"day_ordinal": 1, "date": date(2026, 10, 28), "workout_unit_name": None},
        {"day_ordinal": 2, "date": date(2026, 10, 29), "workout_unit_name": "Pull A"},
    ]


def test_exercise_trace_exposes_the_governing_variant_load_step() -> None:
    bundle = RunBundle(
        run={"current_plan_revision_id": 31},
        microcycles=[
            {
                "id": 1,
                "ordinal": 1,
                "plan_revision_id": 31,
                "plan_revision_no": 2,
            }
        ],
        workout_tracks=[
            {"id": 2, "name": "Push A", "logical_key": "day:0", "plan_lineage_key": WORKOUT_KEY}
        ],
        exercise_tracks=[
            {
                "id": 41,
                "workout_unit_track_id": 2,
                "logical_key": "slot:0",
                "plan_lineage_key": SLOT_KEY,
            }
        ],
        sessions=[],
        workout_prescriptions=[],
        exercise_prescriptions=[],
        set_prescriptions=[],
        workout_performances=[],
        exercise_performances=[],
        set_performances=[],
        events=[],
        plan_days=[],
        plan_workouts=[
            {
                "id": 10,
                "revision_id": 31,
                "revision_no": 2,
                "day_ordinal": 0,
                "lineage_key": WORKOUT_KEY,
            }
        ],
        plan_slots=[
            {
                "id": 20,
                "workout_unit_id": 10,
                "lineage_key": SLOT_KEY,
                "ordinal": 0,
                "role": "PRIMARY_PROGRESSIVE",
                "description": None,
            }
        ],
        plan_variants=[
            {
                "id": 30,
                "slot_id": 20,
                "variant_type": "DEFAULT",
                "exercise_id": 4,
                "exercise_slug": "barbell_bench_press",
                "exercise_name": "Bench Press",
                "exercise_name_full": "Barbell Bench Press",
                "progression_model_slug": None,
                "load_step_kg": Decimal("2.500"),
            }
        ],
        plan_sets=[],
        setup_notes=[
            {
                "exercise_unit_track_id": 41,
                "exercise_id": 61,
                "text": "Seat 2, K13",
                "rev": 3,
                "updated_at": None,
                "slug": "bench_press",
                "name": "Bench Press",
            }
        ],
    )
    service = ExecutionService(cast(Any, None))

    value = service._exercise_trace(
        bundle,
        date(2026, 10, 19),
        exercise_track_id=41,
        include_next=False,
    )

    assert value["trace"]["current_plan"]["load_step_kg"] == 2.5
    assert value["trace"]["setup_notes"] == [
        {
            "exercise_id": 61,
            "exercise": {"slug": "bench_press", "name": "Bench Press"},
            "text": "Seat 2, K13",
            "rev": 3,
            "updated_at": None,
        }
    ]


@pytest.mark.asyncio
async def test_preview_rejects_invalid_microcycle_count_before_database_access() -> None:
    service = ExecutionService(cast(Any, None))

    with pytest.raises(ExecutionAPIError) as caught:
        await service.preview_plan_run(
            plan_revision_id=31,
            starts_on=date(2026, 10, 27),
            microcycle_count=0,
        )

    assert caught.value.code == "invalid_microcycle_count"


@pytest.mark.parametrize(
    ("loads", "expected"),
    [
        ([0, 67.5, 1000], []),
        ([-0.01, 67.555, 1000.01], [0, 1, 2]),
    ],
)
def test_load_validation_reports_exact_ordinals(
    loads: list[float],
    expected: list[int],
) -> None:
    payload = ExercisePrescriptionPut.model_validate(
        {
            "based_on_exercise_performance_id": None,
            "sets": [
                {"ordinal": ordinal, "load_kg": load, "comment": None}
                for ordinal, load in enumerate(loads)
            ],
            "prescription_comment": None,
            "expected_version": None,
        }
    )

    assert ExecutionRepository._invalid_load_ordinals(payload) == expected


@pytest.mark.parametrize(
    ("event_type", "exercise_id", "metadata", "code"),
    [
        ("plan_revision_changed", None, {}, "event_type_system_managed"),
        ("personal_record", None, {"load_kg": 75, "repetitions": 9}, "missing_exercise_trace"),
        ("personal_record", 4, {"load_kg": 75}, "missing_exercise_trace"),
    ],
)
def test_user_event_validation(
    event_type: str,
    exercise_id: int | None,
    metadata: dict[str, Any],
    code: str,
) -> None:
    with pytest.raises(ExecutionAPIError) as caught:
        ExecutionRepository._validate_user_event(event_type, exercise_id, metadata)

    assert caught.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize("force", [False, True])
async def test_delete_plan_run_forwards_the_in_progress_override(force: bool) -> None:
    calls: list[tuple[int, bool]] = []

    class Recorder:
        async def delete_plan_run(self, plan_run_id: int, *, force: bool) -> None:
            calls.append((plan_run_id, force))

    service = ExecutionService(cast(Any, Recorder()))

    await service.delete_plan_run(7, force=force)

    assert calls == [(7, force)]


@pytest.mark.asyncio
async def test_create_plan_run_rejects_invalid_microcycle_count_before_database_access() -> None:
    repository = ExecutionRepository(cast(Any, None))
    payload = PlanRunCreate.model_validate(
        {
            "plan_revision_id": 31,
            "name": "Run",
            "starts_on": "2026-10-27",
            "microcycle_count": 53,
        }
    )

    with pytest.raises(ExecutionAPIError) as caught:
        await repository.create_plan_run(payload, as_of=date(2026, 10, 27))

    assert caught.value.code == "invalid_microcycle_count"


@pytest.mark.asyncio
async def test_create_plan_run_returns_the_overview_of_the_created_run() -> None:
    calls: list[tuple[int, date]] = []
    overview = object()

    class Recorder:
        async def create_plan_run(self, payload: PlanRunCreate, *, as_of: date) -> int:
            calls.append((payload.plan_revision_id, as_of))
            return 7

    class Service(ExecutionService):
        async def get_overview(self, plan_run_id: int) -> Any:
            assert plan_run_id == 7
            return overview

    service = Service(cast(Any, Recorder()), today=lambda: date(2026, 10, 27))
    payload = PlanRunCreate.model_validate(
        {"plan_revision_id": 31, "name": "Run", "starts_on": "2026-10-27", "microcycle_count": 2}
    )

    assert await service.create_plan_run(payload) is overview
    assert calls == [(31, date(2026, 10, 27))]


def test_not_executable_error_carries_a_summary_and_every_issue() -> None:
    issues = [
        ExecutabilityIssue(
            "workout_without_exercises",
            "days.2.workout_unit",
            2,
            None,
            'Day 3 "Core": the workout has no exercises.',
        ),
        ExecutabilityIssue(
            "exercise_without_sets",
            "days.0.workout_unit.exercise_slots.1",
            0,
            1,
            'Day 1 "Upper", exercise 2: the exercise has no sets.',
        ),
    ]

    error = not_executable("plan_not_executable", issues)

    assert (error.status_code, error.code) == (422, "plan_not_executable")
    assert error.message == (
        'This plan cannot be started yet. Day 3 "Core": the workout has no exercises. '
        'Day 1 "Upper", exercise 2: the exercise has no sets.'
    )
    assert error.details == {"issues": [issue.as_dict() for issue in issues]}
