from pathlib import Path

from agonez_api.app import create_app
from agonez_api.core.config import Settings


def test_openapi_exposes_the_frontend_contract(tmp_path: Path) -> None:
    settings = Settings(
        NOME="atlas_user",
        AGANDSKODE="secret",
        MINA=33327,
        MEDIA_ROOT=tmp_path,
    )
    app = create_app(settings=settings)
    paths = app.openapi()["paths"]

    assert "/api/atlas/exercises" in paths
    assert "/api/atlas/exercises/catalog" in paths
    assert "/api/atlas/exercises/{slug}" in paths
    assert "/api/atlas/exercises/{slug}/videos" in paths
    assert "post" in paths["/api/atlas/exercises/{slug}/videos"]
    assert "/api/atlas/muscles" in paths
    assert "/api/atlas/muscles/{slug}" in paths
    assert "/api/atlas/muscles/{slug}/exercises" in paths
    assert "/api/atlas/meta" in paths
    assert "/assets/anatomy.svg" in paths
    assert "post" in paths["/api/waitlist"]
    assert "post" in paths["/api/plans"]
    assert "get" in paths["/api/plans"]
    assert "get" in paths["/api/plans/catalog/progression-models"]
    assert "post" in paths["/api/plans/import"]
    assert "get" in paths["/api/plans/{plan_id}"]
    assert "delete" in paths["/api/plans/{plan_id}"]
    assert "post" in paths["/api/plans/{plan_id}/duplicate"]
    assert "get" in paths["/api/plans/{plan_id}/draft"]
    assert "put" in paths["/api/plans/{plan_id}/draft"]
    assert "post" in paths["/api/plans/{plan_id}/draft/analysis"]
    assert "post" in paths["/api/plans/{plan_id}/draft/export"]

    execution_methods = {
        "/api/v1/exec/plan-runs": {"get", "post"},
        "/api/v1/exec/plan-runs/preview": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}": {"patch", "delete"},
        "/api/v1/exec/plan-runs/{plan_run_id}/overview": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/run-plan": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/run-plan/revisions/{plan_revision_id}": {
            "get"
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/run-plan/discard": {"post"},
        "/api/v1/exec/plan-runs/{plan_run_id}/run-plan/apply": {"post"},
        "/api/v1/exec/plan-runs/{plan_run_id}/analysis/queue": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/exercise-traces/{exercise_trace_id}": {
            "get"
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/exercise-traces/{exercise_trace_id}/next": {
            "get"
        },
        (
            "/api/v1/exec/plan-runs/{plan_run_id}/sessions/{session_id}"
            "/exercise-prescriptions/{exercise_trace_id}"
        ): {
            "put",
            "delete",
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/sessions/{session_id}/prescription": {
            "patch"
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/workout-traces": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/workout-traces/{workout_trace_id}": {
            "get"
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/microcycles": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/microcycles/{ordinal}": {"patch"},
        "/api/v1/exec/plan-runs/{plan_run_id}/calendar": {"get"},
        "/api/v1/exec/plan-runs/{plan_run_id}/sessions/{session_id}": {"patch"},
        "/api/v1/exec/plan-runs/{plan_run_id}/events": {"get", "post"},
        "/api/v1/exec/plan-runs/{plan_run_id}/events/{event_id}": {
            "patch",
            "delete",
        },
        "/api/v1/exec/plan-runs/{plan_run_id}/load-series": {"get"},
    }
    for path, methods in execution_methods.items():
        assert path in paths
        assert methods <= set(paths[path])

    list_parameters = {
        parameter["name"] for parameter in paths["/api/atlas/exercises"]["get"]["parameters"]
    }
    assert {
        "Accept-Language",
        "q",
        "body_part",
        "target_category",
        "mechanics_tier",
        "resistance_source",
        "sort",
        "order",
        "page",
        "per_page",
    } <= list_parameters

    sort_parameter = next(
        parameter
        for parameter in paths["/api/atlas/exercises"]["get"]["parameters"]
        if parameter["name"] == "sort"
    )
    assert {"created_at", "updated_at"} <= set(sort_parameter["schema"]["enum"])

    schemas = app.openapi()["components"]["schemas"]
    catalog_schema = schemas["ExerciseCatalogItem"]
    assert "created_at" not in catalog_schema["properties"]
    assert "body_part" in catalog_schema["properties"]
    assert "recommended_rep_profile" in catalog_schema["properties"]
    assert "default_load_step_kg" in catalog_schema["properties"]
    assert "recommended_rep_profile" in schemas["ExerciseListItem"]["properties"]
    assert "loading_mode" in schemas["ExerciseSlotDraft"]["properties"]
    assert "loading_cycle" in schemas["SetInfraDraft"]["properties"]
    assert "progression_model_slug" in schemas["ExerciseVariantDraft"]["properties"]
    assert "load_step_kg" in schemas["ExerciseVariantDraft"]["properties"]
    # Run plans (T1.2): additive, read-only artifact fields.
    assert set(schemas["PlanScope"]["enum"]) == {"library", "run"}
    for name in ("PlanDraftArtifact", "PlanDetail"):
        assert {"scope", "source_plan_id", "plan_run_id"} <= set(schemas[name]["required"])
    assert {"scope", "source_plan_id"} <= set(schemas["PlanSummary"]["required"])
    assert "plan_run_id" not in schemas["PlanSummary"]["properties"]
    assert {"scope", "source_plan_id", "plan_run_id"} <= set(
        schemas["PlanDraftUpdate"]["properties"]
    )
    # Promotion (T5.1): the duplicate body and each of its fields are optional.
    duplicate_body = paths["/api/plans/{plan_id}/duplicate"]["post"]["requestBody"]
    assert not duplicate_body.get("required", False)
    assert set(schemas["PlanDuplicateRequest"]["properties"]) == {"name", "source_revision_id"}
    assert "required" not in schemas["PlanDuplicateRequest"]
    # Run plans (T3.2): state, revision read and discard, with the Execution error envelope.
    run_plan = "/api/v1/exec/plan-runs/{plan_run_id}/run-plan"
    for path, method, response in (
        (run_plan, "get", "RunPlanState"),
        (f"{run_plan}/revisions/{{plan_revision_id}}", "get", "PlanRevisionArtifact"),
        (f"{run_plan}/discard", "post", "RunPlanState"),
        (f"{run_plan}/apply", "post", "RunPlanApplyResult"),
    ):
        responses = paths[path][method]["responses"]
        success = responses["200"]["content"]["application/json"]["schema"]
        assert success == {"$ref": f"#/components/schemas/{response}"}
        for status in ("404", "409", "422"):
            failure = responses[status]["content"]["application/json"]["schema"]
            assert failure == {"$ref": "#/components/schemas/ErrorEnvelope"}
    discard_body = paths[f"{run_plan}/discard"]["post"]["requestBody"]
    assert discard_body["required"] is True
    assert schemas["RunPlanDiscard"]["required"] == ["draft_lock_version"]
    assert schemas["RunPlanDiscard"]["additionalProperties"] is False
    # Apply (T3.4): no effective date, so an extra field is a 422 (T-API-AP-02).
    apply_body = paths[f"{run_plan}/apply"]["post"]["requestBody"]
    assert apply_body["required"] is True
    assert set(schemas["RunPlanApply"]["properties"]) == {
        "draft_lock_version",
        "expected_applied_revision_id",
        "note",
        "dry_run",
    }
    assert set(schemas["RunPlanApply"]["required"]) == {
        "draft_lock_version",
        "expected_applied_revision_id",
    }
    assert schemas["RunPlanApply"]["additionalProperties"] is False
    assert set(schemas["RunPlanApplyResult"]["required"]) == {
        "dry_run",
        "already_applied",
        "previous_revision",
        "applied_revision",
        "effective_on",
        "impact",
        "state",
    }
    assert set(
        schemas["RunPlanDiscardedPrescription"]["properties"]["reason"]["enum"]
    ) == {"slot_removed", "exercise_changed", "set_structure_changed", "workout_removed"}
    for name, fields in {
        "RunPlanState": {
            "plan_run_id",
            "run_status",
            "modifiable",
            "run_plan",
            "source_plan",
            "current_revision",
            "draft",
            "history",
        },
        "RunPlanInfo": {"plan_id", "code", "name", "accent", "image_url"},
        "RunPlanCurrentRevision": {
            "plan_revision_id",
            "revision_no",
            "released_at",
            "summary",
        },
        "RunPlanDefinitionSummary": {"days", "workouts", "exercises", "sets"},
        "RunPlanDraftState": {
            "plan_revision_id",
            "revision_no",
            "lock_version",
            "updated_at",
            "has_unapplied_changes",
        },
        "RunPlanHistoryEntry": {
            "plan_revision_id",
            "revision_no",
            "released_at",
            "origin",
            "note",
            "event_id",
            "impact",
        },
        "RunPlanImpactSummary": {
            "sessions_rebound",
            "sessions_added",
            "sessions_removed",
            "sessions_retained",
            "exercises_added",
            "exercises_retired",
            "analysis_rebased",
            "analysis_discarded",
        },
    }.items():
        assert set(schemas[name]["properties"]) == fields, name
        assert set(schemas[name]["required"]) == fields, name
    artifact = set(schemas["PlanDraftArtifact"]["properties"])
    assert set(schemas["PlanRevisionArtifact"]["properties"]) == artifact | {
        "status",
        "released_at",
    }
    assert set(schemas["NextPrescriptionState"]["enum"]) == {
        "editable",
        "blocked",
        "locked",
        "none",
    }
    assert "error" in schemas["ErrorEnvelope"]["properties"]
    assert "expected_version" in schemas["ExercisePrescriptionPut"]["properties"]
    assert schemas["OffSchedule"]["properties"]["mode"]["const"] == "next_track_exposure"
    assert schemas["OffSchedule"]["properties"]["acknowledged"]["const"] is True
    assert set(schemas["WorkoutStartContext"]["properties"]["mode"]["enum"]) == {
        "on_schedule",
        "next_track_exposure",
    }
    assert "start_context" in schemas["ActiveWorkoutSummary"]["required"]
    assert "start_context" in schemas["WorkoutSnapshot"]["required"]
