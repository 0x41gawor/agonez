from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from agonez_api.core.media import MediaResolver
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


def exposures_bundle(*prescribed: int, target_exercise: int = 4) -> RunBundle:
    """One track with a finalized exposure per ``prescribed`` exercise id, then a pending one.

    The exposure in microcycle ``n`` was prescribed and performed at ``10 * n`` kg; the
    current revision plans ``target_exercise``.
    """
    microcycles = [
        {
            "id": ordinal,
            "ordinal": ordinal,
            "starts_on": date(2026, 10, 19),
            "ends_on": date(2026, 10, 25),
            "classification": "normal",
            "plan_revision_id": 31,
            "plan_revision_no": 2,
        }
        for ordinal in range(1, len(prescribed) + 2)
    ]
    sessions = [
        {
            "id": 100 + item["ordinal"],
            "microcycle_id": item["id"],
            "microcycle_ordinal": item["ordinal"],
            "workout_unit_track_id": 2,
            "source_plan_workout_unit_id": 10,
            "plan_revision_id": 31,
            "scheduled_date": date(2026, 10, 19),
            "status": "completed" if item["ordinal"] <= len(prescribed) else "scheduled",
        }
        for item in microcycles
    ]
    numbered = list(enumerate(prescribed, start=1))
    return RunBundle(
        run={"status": "active", "current_plan_revision_id": 31},
        microcycles=microcycles,
        workout_tracks=[{"id": 2, "name": "Push A", "plan_lineage_key": WORKOUT_KEY}],
        exercise_tracks=[
            {"id": 41, "workout_unit_track_id": 2, "plan_lineage_key": SLOT_KEY, "name": "A"}
        ],
        sessions=sessions,
        workout_prescriptions=[],
        exercise_prescriptions=[
            {
                "id": 200 + ordinal,
                "workout_session_id": 100 + ordinal,
                "exercise_unit_track_id": 41,
                "prescribed_exercise_id": exercise,
                "prescribed_exercise_name": f"Exercise {exercise}",
                "generation_source": "plan_fallback",
            }
            for ordinal, exercise in numbered
        ],
        set_prescriptions=[
            {
                "id": 300 + ordinal,
                "exercise_unit_prescription_id": 200 + ordinal,
                "ordinal": 0,
                "prescribed_load_kg": Decimal(10 * ordinal),
            }
            for ordinal, _ in numbered
        ],
        workout_performances=[],
        exercise_performances=[
            {
                "id": 400 + ordinal,
                "prescribed_exercise_unit_id": 200 + ordinal,
                "exercise_unit_track_id": 41,
                "workout_session_id": 100 + ordinal,
                "microcycle_ordinal": ordinal,
                "scheduled_date": date(2026, 10, 19),
                "workout_started_at": None,
                "workout_completed_at": None,
                "workout_performance_status": "finalized",
                "start_mode": "on_schedule",
                "execution_mode": "as_prescribed",
                "actual_exercise_id": exercise,
            }
            for ordinal, exercise in numbered
        ],
        set_performances=[
            {
                "exercise_unit_performance_id": 400 + ordinal,
                "prescribed_set_id": 300 + ordinal,
                "status": "performed",
                "load_kg": Decimal(10 * ordinal),
                "repetitions": 8,
            }
            for ordinal, _ in numbered
        ],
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
                "description": None,
            }
        ],
        plan_variants=[
            {
                "id": 30,
                "slot_id": 20,
                "variant_type": "DEFAULT",
                "exercise_id": target_exercise,
                "exercise_name": f"Exercise {target_exercise}",
            }
        ],
        plan_sets=[
            {
                "exercise_variant_id": 30,
                "ordinal": 0,
                "role": "working",
                "rep_min": 6,
                "rep_max": 10,
                "target_rir": "RIR2",
            }
        ],
        setup_notes=[],
    )


@pytest.mark.parametrize(("target", "load"), [(4, 10.0), (5, None)])
def test_unit_def_01_next_defaults_never_cross_exercises(target: int, load: float | None) -> None:
    service = ExecutionService(cast(Any, None))
    bundle = exposures_bundle(4, target_exercise=target)

    value = service._next_prescription(bundle, bundle.exercise_tracks[0], date(2026, 10, 20))

    assert value["target"]["session_id"] == 102
    assert value["defaults"] == {
        "from_previous_prescription": [load],
        "from_previous_performance": [load],
        "from_seed_run": None,
    }


@pytest.mark.parametrize(
    ("prescribed", "normalize", "values", "first", "latest", "change"),
    [
        ((4, 4, 5, 5), "none", [10.0, 20.0, 30.0, 40.0], 30.0, 40.0, 33.3),
        ((4, 4, 5, 5), "first_exposure", [100.0, 200.0, 100.0, 133.33], 100.0, 133.33, 33.3),
        # Returning to an earlier exercise does not join its earlier segment.
        ((4, 5, 4), "none", [10.0, 20.0, 30.0], 30.0, 30.0, 0.0),
        ((4, 4, 4), "first_exposure", [100.0, 200.0, 300.0], 100.0, 300.0, 200.0),
        ((), "none", [], None, None, None),
    ],
)
def test_unit_ls_01_load_series_summarises_the_latest_exercise(
    prescribed: tuple[int, ...],
    normalize: str,
    values: list[float],
    first: float | None,
    latest: float | None,
    change: float | None,
) -> None:
    service = ExecutionService(cast(Any, None))

    result = service._load_series(
        exposures_bundle(*prescribed),
        date(2026, 10, 20),
        metric="top_set_load",
        normalize=normalize,
        workout_track_ids=(),
        exercise_track_ids=(),
        include_draft=False,
    )

    (series,) = result["series"]
    assert [point["exercise_id"] for point in series["points"]] == list(prescribed)
    assert [point["exercise_name"] for point in series["points"]] == [
        f"Exercise {item}" for item in prescribed
    ]
    assert [point["value"] for point in series["points"]] == values
    assert (series["first_value"], series["latest_value"], series["delta_pct"]) == (
        first,
        latest,
        change,
    )
    assert result["workout_summaries"][0]["mean_delta_pct"] == change


@pytest.mark.parametrize("order", [("cancelled", "scheduled"), ("scheduled", "cancelled")])
def test_timeline_day_prefers_the_session_that_is_not_cancelled(order: tuple[str, str]) -> None:
    day = date(2026, 10, 19)
    sessions = [
        {
            "id": number,
            "scheduled_date": day,
            "workout_name": status,
            "status": status,
            "completion_mode": None,
        }
        for number, status in enumerate(order, start=1)
    ]

    value = ExecutionService._timeline_day({"starts_on": day}, 0, sessions)

    assert value["session"]["status"] == "scheduled"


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


def test_unit_img_01_exercise_ref_carries_the_catalog_illustration(tmp_path: Path) -> None:
    (tmp_path / "exercises" / "shrunk").mkdir(parents=True)
    (tmp_path / "exercises" / "bench_press.png").write_bytes(b"")
    (tmp_path / "exercises" / "shrunk" / "bench_press.webp").write_bytes(b"")
    (tmp_path / "exercises" / "incline_press.png").write_bytes(b"")
    service = ExecutionService(
        cast(Any, None),
        media=MediaResolver(root=tmp_path, url_prefix="/media"),
    )

    # A thumbnail takes the generated preview, never the multi-megabyte original.
    preview = service._exercise_ref(1, "bench_press", "Bench Press", "Flat Bench")
    original = service._exercise_ref(2, "incline_press", "Incline Press", "Incline")
    missing = service._exercise_ref(3, "front_lever", "Front Lever", "Front Lever")
    # An unsafe slug is a gap in the picture, not a failed trace read.
    unsafe = service._exercise_ref(4, "../secrets", "Odd", "Odd")

    assert preview["image_url"] == "/media/exercises/shrunk/bench_press.webp"
    assert original["image_url"] == "/media/exercises/incline_press.png"
    assert missing["image_url"] is None
    assert unsafe["image_url"] is None


def test_unit_img_02_exercise_ref_without_a_resolver_reports_no_image() -> None:
    service = ExecutionService(cast(Any, None))

    assert service._exercise_ref(1, "bench_press", "Bench Press", "Flat")["image_url"] is None
